"""
routers/chat_router.py
SSE 對話串流 API：
  POST /api/chat
"""
import json
import asyncio
import re
import time as _time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse, JSONResponse

from config import (
    AGENT_MAX_STEPS, AGENT_MAX_STEPS_HARD,
    AGENT_TEMPERATURE, AGENT_TOP_P, AGENT_TOP_K,
    SEARCH_BUDGET_WEB_SEARCH, SEARCH_BUDGET_READ_RSS, SEARCH_BUDGET_FETCH_WEBPAGE,
    SAFETY_SUMMARY_MIN,
)
from core_engine import AgentCore
from tool_registry import get_schema
from stall_detector import detect_stall
from logger import log
from performance_monitor import get_token_monitor
from llm_client import stream_mcp_response, _classify_upstream_error, _is_fallbackable_error, _is_quota_exhausted, _extract_retry_after
from mcp_session_manager import SessionManager
from providers import sess_provider, get_provider, get_fallback_chain, resolve_model, mark_quota_blocked
from error_types import ErrorCategory, ErrorInfo
from conversation_manager import ConversationManager

router = APIRouter(tags=["chat"])

# 由 app.py 注入
_session_mgr = None
_sse_adapter = None
_tool_executor = None

def init(session_mgr, sse_adapter, tool_executor):
    global _session_mgr, _sse_adapter, _tool_executor
    _session_mgr   = session_mgr
    _sse_adapter   = sse_adapter
    _tool_executor = tool_executor


async def _eval_chat_session(sess, prompt, chat_start):
    try:
        from auto_evaluator import evaluate_chat, load_evaluations
        from evolution_engine import EvolutionEngine
        elapsed = _time.monotonic() - chat_start
        await evaluate_chat(sess, prompt, elapsed)
        all_evals = load_evaluations()
        evo = EvolutionEngine()
        evo.extract_lessons(all_evals)
    except Exception as e:
        log.warning(f"[Chat] 自我評估異常（已忽略）: {e}")

async def _auto_save_conversation(sid: str):
    """對話完成後自動儲存（非背景執行，不阻塞主流程）"""
    try:
        sess = _session_mgr.get_session(sid)
        messages = sess.get("messages", [])
        non_system = [m for m in messages if m.get("role") != "system"]
        if len(non_system) < 2:
            return

        conv_id = sess.get("saved_conv_id")
        is_new = not conv_id

        if is_new:
            conv_id = "conv_" + uuid.uuid4().hex[:12]

        ConversationManager.save_conversation(conv_id, sess)

        if is_new:
            sess["saved_conv_id"] = conv_id
    except Exception as e:
        log.warning(f"[Chat] 自動儲存對話異常（已忽略）: {e}")


@router.post("/api/chat")
async def chat(request: Request):
    """
    Realtime MCP 對話端點。
    使用 OpenAI Realtime API 進行工具呼叫和流式傳輸。
    """
    body   = await request.json()
    sid    = body.get("sid", "default")
    prompt = body.get("message", "").strip()

    log.info(f"[Chat] 收到請求 | sid={sid} | prompt={prompt[:50]}...")

    if not prompt:
        return JSONResponse({"error": "empty message"}, status_code=400)

    sess = _session_mgr.get_session(sid)

    # ── 初始化 system prompt ──
    if not sess["messages"]:
        system_content = _session_mgr.build_system_prompt(sess)
        sess["messages"].append({"role": "system", "content": system_content})

    # ── 檢查是否回想 ──
    if _session_mgr.inject_session_log(sess):
        log.info(f"觸發回想注入：{prompt[:30]}")

    sess["messages"].append({"role": "user", "content": prompt})

    _chat_start = _time.monotonic()

    async def _stream():
        """MCP Realtime 事件流 → SSE (具備自動重試功能的強健流程)"""
        _round = 0
        _total_rounds = 0
        _consecutive_short_rounds = 0
        _SHORT_ABORT_THRESHOLD = 5
        _final_pending = ""
        _done_yielded = False
        # 本次執行各輪 assistant 的敘述文字。正常收尾時不會用到（final_pending
        # 就是完整答案），但硬上限中途打斷時 _final_pending 只有最後一句過場句，
        # 直接當 done 送出會讓前端把整段過程文字覆蓋掉 —— 這裡保留全文備用。
        _run_text_parts = []
        # 是否因硬上限被中途打斷（用於標記 done 事件，供前端避免誤覆蓋）
        _cut_off = False

        def _advance_round():
            """單一來源：軟預算輪數 +1，並同步累計總輪數（避免兩處漂移）。"""
            nonlocal _round, _total_rounds
            _round += 1
            _total_rounds += 1

        def _budget_exhausted() -> bool:
            """軟預算是否用盡（用盡應續做，不應直接收尾）。"""
            return _round >= AGENT_MAX_STEPS

        def _hard_limit_reached() -> bool:
            return _total_rounds >= AGENT_MAX_STEPS_HARD

        def _continue_prompt() -> str:
            return (
                "【續做指令】你仍有未完成的任務要做，請從中斷處繼續。"
                "請直接以工具呼叫接續下一步，不要產出總結報告，"
                "也不要重複已經完成的步驟。"
            )

        # 🔒 搜尋工具預算計數器（單次對話任務硬上限，防止 AI 無止盡搜尋）
        _search_calls = {"web_search": 0, "read_rss": 0, "fetch_webpage": 0}
        _SEARCH_LIMITS = {
            "web_search":    SEARCH_BUDGET_WEB_SEARCH,
            "read_rss":      SEARCH_BUDGET_READ_RSS,
            "fetch_webpage": SEARCH_BUDGET_FETCH_WEBPAGE,
        }
        try:
            while not _hard_limit_reached():
                # 軟預算用盡 → 續做而非收尾（conv_10b6f8fed6f9 檢討）。
                # 舊行為是 while 條件失敗直接跳出迴圈，隨後安全網看見一句
                # 58 字過場句就強制產報告，任務在 24 項清單只做完 B1 時被腰斬。
                if _budget_exhausted():
                    log.warning(
                        f"♻️ [Session] 軟預算 {_round}/{AGENT_MAX_STEPS} 用盡"
                        f"（總輪數 {_total_rounds}/{AGENT_MAX_STEPS_HARD}），自動續做"
                    )
                    yield f"data: {json.dumps({'type': 'info', 'content': f'♻️ 步驟預算已用盡（{_round}/{AGENT_MAX_STEPS}），系統自動接續執行未完成的任務...'}, ensure_ascii=False)}\n\n"
                    sess["messages"].append({
                        "role": "user",
                        "content": _continue_prompt(),
                    })
                    _round = 0
                    sess["_urge_count"] = 0

                # 用單調遞增的 _total_rounds，而非會歸零的軟預算 _round：
                # current_round 被技能卸載邏輯當成單調時鐘用
                # （mcp_session_manager._get_skills_to_keep 以
                # current_round - last_round <= SKILL_UNLOAD_KEEP_ROUNDS 判斷），
                # 若填入會歸零的 _round，跨預算重設後該差值會變負，
                # 導致技能被過度保留、注入內容膨脹。
                sess["current_round"] = _total_rounds
                had_tool_calls = False
                did_compress   = False
                is_urge_round  = False
                last_final_text = ""
                _transient_retry = False
                # 本輪 assistant_tool_calls 已寫入的內文（用於 done 事件去重，見下）
                _turn_assistant_text = None

                ctx_size          = sess.get("context_size", 8192)
                current_used      = SessionManager.estimate_tokens(sess["messages"])
                buffer = max(2048, int(current_used * 0.3))
                dynamic_max_tokens = int(max(1024, ctx_size - current_used - buffer))
                provider_cfg = get_provider(sess_provider(sess))
                provider_max = provider_cfg.get("max_output_tokens", 8192)
                max_output_limit = provider_max
                if sess.get("thinking_enabled", False):
                    max_output_limit = provider_max * 2

                dynamic_max_tokens = min(dynamic_max_tokens, max_output_limit)

                log.info(
                    f"🚀 [Session] 第 {_round+1} 輪對話開始 | "
                    f"已用 Token (估計): {current_used} | 此輪上限: {dynamic_max_tokens}"
                )

                try:
                    async for mcp_event in stream_mcp_response(
                        messages=sess["messages"],
                        tools_schema=get_schema(),
                        model_name=sess.get("model_name", "local-model"),
                        provider=sess_provider(sess),
                        thinking_enabled=sess.get("thinking_enabled", False),
                        reasoning_effort=sess.get("reasoning_effort", "medium"),
                        temperature=AGENT_TEMPERATURE,
                        top_p=AGENT_TOP_P,
                        top_k=AGENT_TOP_K,
                        max_tokens=dynamic_max_tokens,
                    ):
                        if _session_mgr.check_and_clear_abort_flag(sid):
                            yield f"data: {json.dumps({'type': 'warning', 'content': '⛔ 已強制停止 Agent。'}, ensure_ascii=False)}\n\n"
                            return

                        event_type = mcp_event.get("event_type")

                        if event_type == "text_delta":
                            sse_json = _sse_adapter.convert_mcp_to_sse(mcp_event)
                            yield f"data: {json.dumps(sse_json, ensure_ascii=False)}\n\n"

                        elif event_type == "thinking":
                            yield f"data: {json.dumps({'type': 'thinking', 'len': mcp_event.get('len'), 'overflow': mcp_event.get('overflow')}, ensure_ascii=False)}\n\n"
                            if mcp_event.get("overflow"):
                                sess["excessive_thinking"] = True

                        elif event_type == "assistant_tool_calls":
                            _turn_assistant_text = mcp_event.get("content") or ""
                            sess["messages"].append({
                                "role": "assistant",
                                "content": _turn_assistant_text,
                                "tool_calls": mcp_event.get("tool_calls", []),
                                # IFM 多輪回放用（"" 有效；缺席由 sanitize 補 ""）
                                "reasoning_content": mcp_event.get("reasoning_content", ""),
                            })

                        elif event_type == "tool_call":
                            had_tool_calls = True
                            tool_id   = mcp_event.get("tool_id")
                            tool_name = mcp_event.get("tool_name")
                            arguments = mcp_event.get("arguments", {})

                            # 🔒 搜尋工具預算守衛：超過硬性上限則攔截，不實際執行工具
                            if tool_name in _SEARCH_LIMITS:
                                _search_calls[tool_name] = _search_calls.get(tool_name, 0) + 1
                                _limit = _SEARCH_LIMITS[tool_name]
                                _count = _search_calls[tool_name]

                                # 達到一半預算時注入早期提醒（只注入一次）
                                _half = max(1, _limit // 2)
                                if _count == _half:
                                    log.info(f"⚠️ [Chat {sid}] {tool_name} 已使用 {_count}/{_limit} 次（達一半預算），注入早期提醒")
                                    sess["messages"].append({
                                        "role": "user",
                                        "content": f"【搜尋進度提醒】你已呼叫 {tool_name} {_count} 次（上限 {_limit} 次）。請評估目前收集的資料是否已足夠，儘量減少後續搜尋，優先進入分析並直接回答使用者。"
                                    })

                                # 超過預算上限：攔截，不執行工具
                                if _count > _limit:
                                    log.warning(f"🚫 [Chat {sid}] {tool_name} 超過預算上限({_limit}次)，第{_count}次呼叫被攔截")
                                    budget_msg = (
                                        f"❌ [搜尋預算耗盡] `{tool_name}` 已達本對話呼叫上限（{_limit} 次）。\n"
                                        f"系統已停止此次搜尋。請根據已收集的資料，立即整理並產出最終完整回答，不要再發起新的搜尋。"
                                    )
                                    sess["messages"].append({
                                        "tool_call_id": tool_id,
                                        "role": "tool",
                                        "name": tool_name,
                                        "content": budget_msg
                                    })
                                    yield f"data: {json.dumps({'type': 'tool_done', 'name': tool_name, 'content': budget_msg}, ensure_ascii=False)}\n\n"
                                    continue

                            tool_result = await _tool_executor.execute_tool_structured(tool_name, arguments)
                            is_multimodal = isinstance(tool_result.data, list)

                            skill_name = AgentCore._get_skill_by_tool_name(tool_name, sess)
                            if skill_name:
                                AgentCore._record_skill_usage(sess, skill_name, _round)

                            success = tool_result.ok
                            should_abort_tool_loop = _session_mgr.track_tool_execution(sess, tool_name, success)

                            content = tool_result.to_llm_text() if not is_multimodal else tool_result.data
                            sess["messages"].append({
                                "tool_call_id": tool_id,
                                "role": "tool",
                                "name": tool_name,
                                "content": content
                            })

                            _display = content if is_multimodal else tool_result.summary[:200]
                            yield f"data: {json.dumps({'type': 'tool_done', 'name': tool_name, 'content': str(_display)}, ensure_ascii=False)}\n\n"

                            if should_abort_tool_loop:
                                yield f"data: {json.dumps({'type': 'error', 'content': f'工具 [{tool_name}] 連續失敗次數過多，已停止執行以防止無限迴圈。'}, ensure_ascii=False)}\n\n"
                                return

                        elif event_type == "usage":
                            usage = mcp_event.get("usage", {})
                            p_tok = usage.get("prompt_tokens", 0)
                            c_tok = usage.get("completion_tokens", 0)
                            sess["real_prompt_tokens"]          = p_tok
                            sess["cumulative_prompt_tokens"]    = p_tok
                            sess["cumulative_completion_tokens"] += c_tok
                            _prev_logged = sess.get("_last_token_log_completion", -1)
                            if c_tok == 0 or c_tok - _prev_logged >= 50:
                                log.info(f"📊 [Token] 更新對話量 | Prompt: {p_tok} | Completion: {c_tok}")
                                sess["_last_token_log_completion"] = c_tok

                        elif event_type == "done":
                            final_text = mcp_event.get("final_text", "")
                            # 截斷旗標透傳（llm_client 判定；供安全網觸發接續）
                            sess["_last_truncated"] = bool(mcp_event.get("truncated"))
                            sess["_last_trunc_reason"] = mcp_event.get("truncated_reason", "")
                            sess["_last_finish"] = mcp_event.get("finish_reason")
                            # 正文長度供安全網判斷截斷可信度（短句常是完整回覆）
                            sess["_last_trunc_len"] = len(final_text or "")
                            # 去重：本輪若已在 assistant_tool_calls 寫過相同內文，
                            # 這裡就不再重複寫入（llm_client 的 clean_text 起始即 display_text.strip()）
                            _suppress_duplicate = (
                                _turn_assistant_text is not None
                                and final_text == _turn_assistant_text
                            )
                            if final_text and not _suppress_duplicate:
                                sess["messages"].append({
                                    "role": "assistant",
                                    "content": final_text,
                                    # IFM 多輪回放用（"" 有效；缺席由 sanitize 補 ""）
                                    "reasoning_content": mcp_event.get("reasoning_content", ""),
                                })
                                last_final_text = final_text
                                # 累積本輪敘述（硬上限打斷時要整段送回前端，
                                # 否則只送最後一句過場句會被前端整段覆蓋）
                                _run_text_parts.append(final_text)

                            if _session_mgr.should_compress(sess):
                                log.info("♻️ [Session] Token 超限，觸發對話壓縮...")
                                summary = await AgentCore.summarize_conversation(
                                    sess["messages"],
                                    {
                                        "provider":         sess_provider(sess),
                                        "model_name":       sess.get("model_name", "local-model"),
                                        "reasoning_effort": "low",
                                        "thinking_enabled": False,
                                    }
                                )
                                if summary:
                                    _session_mgr.apply_compression(sess, summary)
                                    did_compress = True
                                    yield f"data: {json.dumps({'type': 'info', 'content': '💡 對話已達上限，已完成自動壓縮。'}, ensure_ascii=False)}\n\n"

                            if not had_tool_calls and not did_compress and final_text:
                                tool_patterns = [
                                    r'(\w+)\s*\((.*?)\)',
                                    r'```(?:json)?\s*({.*?})\s*```'
                                ]

                                found_repair = False
                                for pattern in tool_patterns:
                                    match = re.search(pattern, final_text, re.DOTALL)
                                    if not match: continue

                                    groups = match.groups()
                                    if len(groups) >= 2:
                                        potential_name = groups[0]
                                        potential_args = groups[1]
                                    else:
                                        potential_name = ""
                                        potential_args = groups[0]

                                    all_tools = [t.get("function", {}).get("name") for t in get_schema()]
                                    target_tool = None
                                    if potential_name in all_tools:
                                        target_tool = potential_name
                                    elif not potential_name:
                                        try:
                                            data = json.loads(potential_args)
                                            if data.get("name") in all_tools:
                                                target_tool = data["name"]
                                                potential_args = json.dumps(data.get("arguments", {}))
                                        except Exception as e:
                                            log.debug(f"[Chat] 補發工具 JSON 解析失敗: {e}")

                                    if target_tool:
                                        log.info(f"🔍 [補發工具] 偵測到模式，嘗試修復調用：{target_tool}")
                                        try:
                                            clean_args = potential_args.replace("'", '"')
                                            try:
                                                args = json.loads(clean_args)
                                            except Exception:
                                                _known_fallbacks = {"save_memory": "content", "send_discord": "message"}
                                                _key = _known_fallbacks.get(target_tool, "raw_input")
                                                args = {_key: potential_args}

                                            # 🔒 預算檢查
                                            if target_tool in _SEARCH_LIMITS:
                                                _search_calls[target_tool] = _search_calls.get(target_tool, 0) + 1
                                                if _search_calls[target_tool] > _SEARCH_LIMITS[target_tool]:
                                                    log.warning(f"🚫 [Chat {sid}] 補發工具 {target_tool} 超過預算上限，跳過補發")
                                                    break

                                            yield f"data: {json.dumps({'type': 'info', 'content': f'🛠️ 偵測到手動工具宣告，正在補發執行：{target_tool}...'}, ensure_ascii=False)}\n\n"

                                            tool_result = await _tool_executor.execute_tool_structured(target_tool, args)

                                            tool_id = f"repair_{int(asyncio.get_event_loop().time())}_{id(pattern)}"
                                            sess["messages"].append({
                                                "role": "assistant",
                                                "content": None,
                                                "tool_calls": [{
                                                    "id": tool_id, "type": "function",
                                                    "function": {"name": target_tool, "arguments": json.dumps(args)}
                                                }]
                                            })
                                            sess["messages"].append({
                                                "role": "tool", "tool_call_id": tool_id, "content": tool_result.to_llm_text()
                                            })

                                            yield f"data: {json.dumps({'type': 'tool_done', 'name': target_tool, 'content': tool_result.summary[:200]}, ensure_ascii=False)}\n\n"

                                            had_tool_calls = True
                                            found_repair = True
                                            break
                                        except Exception as repair_err:
                                            log.warning(f"補發工具失敗：{repair_err}")

                                if found_repair:
                                    _advance_round()
                                    continue

                            # 🛠️ [TOOL_CALLS] 解析：Mistral 模型可能以純文字輸出工具呼叫
                            if final_text and not did_compress:
                                tc_pattern = r'\[TOOL_CALLS\](\w+)\s*(\{.*?\})'
                                all_tool_names = [t.get("function", {}).get("name") for t in get_schema()]
                                for tc_match in re.finditer(tc_pattern, final_text, re.DOTALL):
                                    tc_name = tc_match.group(1)
                                    if tc_name not in all_tool_names:
                                        continue
                                    try:
                                        tc_args = json.loads(tc_match.group(2))
                                    except json.JSONDecodeError:
                                        continue

                                    # 🔒 預算檢查
                                    if tc_name in _SEARCH_LIMITS:
                                        _search_calls[tc_name] = _search_calls.get(tc_name, 0) + 1
                                        if _search_calls[tc_name] > _SEARCH_LIMITS[tc_name]:
                                            log.warning(f"🚫 [Chat {sid}] [TOOL_CALLS] {tc_name} 超過預算上限，跳過補發")
                                            continue

                                    log.info(f"🔍 [Chat] 偵測到 [TOOL_CALLS] 文字工具，補發執行：{tc_name}")
                                    yield f"data: {json.dumps({'type': 'info', 'content': f'🛠️ 偵測到 [TOOL_CALLS] 文字工具，補發執行：{tc_name}...'}, ensure_ascii=False)}\n\n"
                                    tool_id = f"tc_{int(asyncio.get_event_loop().time())}_{id(tc_match)}"
                                    try:
                                        tool_result = await _tool_executor.execute_tool_structured(tc_name, tc_args)
                                        sess["messages"].append({
                                            "role": "assistant", "content": None,
                                            "tool_calls": [{
                                                "id": tool_id, "type": "function",
                                                "function": {"name": tc_name, "arguments": json.dumps(tc_args)}
                                            }]
                                        })
                                        sess["messages"].append({
                                            "role": "tool", "tool_call_id": tool_id, "content": tool_result.to_llm_text()
                                        })
                                        yield f"data: {json.dumps({'type': 'tool_done', 'name': tc_name, 'content': tool_result.summary[:200]}, ensure_ascii=False)}\n\n"
                                        had_tool_calls = True
                                    except Exception as te:
                                        log.warning(f"[Chat] [TOOL_CALLS] 工具 {tc_name} 執行失敗: {te}")

                                urge_count = sess.get("_urge_count", 0)
                                is_stalled = False
                                stall_result = None

                                if final_text and urge_count < 5:
                                    stall_result = detect_stall(
                                        final_text, had_tool_calls,
                                        finish_reason=mcp_event.get("finish_reason")
                                    )
                                    is_stalled = stall_result.is_stalled

                                # 舊條件含 `_round < AGENT_MAX_STEPS - 1`，使最後一輪
                                # （_round = 19）永遠不注入催促而直接 break 收尾 ——
                                # 這正是 conv_10b6f8fed6f9 的安全網殺傷帶被繞過的原因。
                                # 軟預算歸零後此守衛已無意義：催促次數由 urge_count < 5
                                # 把關、總輪數由 AGENT_MAX_STEPS_HARD 把關。
                                if is_stalled:
                                    sess["_urge_count"] = urge_count + 1
                                    stall_type = stall_result.stall_type
                                    log.info(f"🔍 [Session] 偵測到{stall_type}停滯（無工具呼叫），注入催促指令（第 {sess['_urge_count']} 次）")
                                    yield f"data: {json.dumps({'type': 'info', 'content': f'🚀 偵測到{stall_type}停滯，系統已自動授權 Agent 立即執行工具。'}, ensure_ascii=False)}\n\n"

                                    sess["messages"].append({
                                        "role": "user",
                                        "content": stall_result.urge_msg
                                    })
                                    is_urge_round = True
                                    break

                                if not final_text and _round > 0:
                                    final_text = "✅ 任務已處理完畢。"
                                _final_pending = final_text
                                _done_yielded = False
                                break

                        elif event_type == "error":
                            error_msg = mcp_event.get("error", "Unknown error")
                            cat_str = mcp_event.get("error_category", "")
                            try:
                                cat = ErrorCategory[cat_str.upper()] if cat_str else ErrorCategory.UNKNOWN
                            except (KeyError, AttributeError):
                                cat = ErrorCategory.UNKNOWN
                            # 安全網：即使分類遺漏，仍以錯誤文字判斷可降級錯誤
                            # P1: 410 Gone / end of life 也可降級（模型永久下架）
                            if cat not in (ErrorCategory.PROVIDER_TRANSIENT, ErrorCategory.PROVIDER_NOT_FOUND) and any(
                                k in error_msg.lower() for k in ("resourceexhausted", "request limit", "workers are busy", "overloaded", "connection", "disconnected", "end of life", "no longer available", "gone")
                            ):
                                cat = ErrorCategory.PROVIDER_TRANSIENT

                            if cat not in (ErrorCategory.PROVIDER_TRANSIENT, ErrorCategory.PROVIDER_NOT_FOUND):
                                yield f"data: {json.dumps({'type': 'error', 'content': error_msg}, ensure_ascii=False)}\n\n"
                                return

                            # P1: 配額用盡先標記斷路器（當日不再打該模型）
                            if _is_quota_exhausted(Exception(error_msg)):
                                try:
                                    mark_quota_blocked(sess_provider(sess), sess.get("model_name", ""), _extract_retry_after(Exception(error_msg)))
                                except Exception:
                                    pass
                            # 暫時性錯誤/模型下架：嘗試降級備援模型，下一輪以新模型重試
                            log.warning(f"🔄 偵測到暫時性上游錯誤，嘗試降級備援模型：{error_msg[:200]}")
                            yield f"data: {json.dumps({'type': 'info', 'content': f'🔄 模型暫時性錯誤（{error_msg[:80]}），嘗試降級備援模型...'}, ensure_ascii=False)}\n\n"
                            fb_chain = get_fallback_chain(sess_provider(sess), sess.get("model_name", ""))
                            if fb_chain:
                                fb_success = False
                                for fb_prov, fb_model, fb_label in fb_chain:
                                    try:
                                        _old_provider = sess["provider"]
                                        _old_model = sess.get("model_name", "")
                                        sess["provider"] = fb_prov
                                        sess["model_name"] = fb_model
                                        yield f"data: {json.dumps({'type': 'fallback', 'from_provider': _old_provider, 'from_model': _old_model, 'to_provider': fb_prov, 'to_model': fb_model, 'label': fb_label}, ensure_ascii=False)}\n\n"
                                        log.warning(f"🔄 Chat router 降級：{_old_provider}/{_old_model} → {fb_prov}/{fb_model} ({fb_label})")
                                        fb_success = True
                                        break
                                    except Exception as fb_err:
                                        log.warning(f"降級嘗試失敗（{fb_prov}/{fb_model}）：{fb_err}")
                                        sess["provider"] = _old_provider
                                        sess["model_name"] = _old_model
                                        continue
                                if fb_success:
                                    _transient_retry = True
                                    break  # 跳出 for，於下方重啟 while 迴圈（不增加 _round）
                                yield f"data: {json.dumps({'type': 'error', 'content': '❌ 所有模型均暫時性不可用，請稍後重試。'}, ensure_ascii=False)}\n\n"
                                return
                            yield f"data: {json.dumps({'type': 'error', 'content': error_msg}, ensure_ascii=False)}\n\n"
                            return

                except Exception as e:
                    err_str = str(e)
                    provider_name = sess_provider(sess)
                    category = _classify_upstream_error(e, provider_name)

                    if category not in (ErrorCategory.PROVIDER_TRANSIENT, ErrorCategory.PROVIDER_NOT_FOUND) and any(
                        k in err_str for k in ("Model unloaded", "overloaded", "connection", "disconnected", "resourceexhausted", "request limit", "workers are busy", "end of life", "no longer available", "gone")
                    ):
                        category = ErrorCategory.PROVIDER_TRANSIENT

                    err_info = ErrorInfo(category, err_str, source="chat_router",
                                         context={"provider": provider_name, "round": _round})
                    log.error(f"Chat API 異常 [{category}]：{err_str}")

                    if _is_fallbackable_error(e, provider_name):
                        # P1: 配額用盡先標記斷路器
                        if _is_quota_exhausted(e):
                            try:
                                mark_quota_blocked(provider_name, sess.get("model_name", ""), _extract_retry_after(e))
                            except Exception:
                                pass
                        fb_chain = get_fallback_chain(provider_name, sess.get("model_name", ""))
                        if fb_chain:
                            yield f"data: {json.dumps({'type': 'info', 'content': f'🔄 {provider_name} 暫時性錯誤，嘗試降級備援模型...'}, ensure_ascii=False)}\n\n"
                            fb_success = False
                            for fb_prov, fb_model, fb_label in fb_chain:
                                try:
                                    _old_provider = sess["provider"]
                                    _old_model = sess.get("model_name", "")
                                    sess["provider"] = fb_prov
                                    sess["model_name"] = fb_model
                                    yield f"data: {json.dumps({'type': 'fallback', 'from_provider': _old_provider, 'from_model': _old_model, 'to_provider': fb_prov, 'to_model': fb_model, 'label': fb_label}, ensure_ascii=False)}\n\n"
                                    log.warning(f"🔄 Chat router 降級：{_old_provider}/{_old_model} → {fb_prov}/{fb_model} ({fb_label})")
                                    fb_success = True
                                    break
                                except Exception as fb_err:
                                    log.warning(f"降級嘗試失敗（{fb_prov}/{fb_model}）：{fb_err}")
                                    sess["provider"] = provider_name
                                    sess["model_name"] = sess.get("model_name", "")
                                    continue
                            if fb_success:
                                continue
                            # 所有降級模型都失敗
                            yield f"data: {json.dumps({'type': 'error', 'content': f'❌ 所有模型均暫時性不可用，請稍後重試。'}, ensure_ascii=False)}\n\n"
                            return
                        # 無降級鏈：回退到原等待邏輯（本地模型）
                        monitor = get_token_monitor()
                        log.warning("🔄 偵測到暫時性錯誤，啟動自動等待與重試機制...")
                        yield f"data: {json.dumps({'type': 'info', 'content': '🔄 模型正在重啟中，請稍候，任務將自動繼續...'}, ensure_ascii=False)}\n\n"
                        waited = 0
                        retry_interval = 5
                        max_wait = 180
                        while waited < max_wait:
                            if monitor.needs_continue_prompt:
                                log.info(f"✅ 模型就緒（等待 {waited}s），準備自動重試第 {_round+1} 輪...")
                                break
                            await asyncio.sleep(retry_interval)
                            waited += retry_interval
                        else:
                            yield f"data: {json.dumps({'type': 'error', 'content': '❌ 模型重啟逾時，請手動刷新重試。'}, ensure_ascii=False)}\n\n"
                            return
                        continue

                    yield f"data: {json.dumps({'type': 'error', 'content': f'系統發生非預期異常：{err_str}'}, ensure_ascii=False)}\n\n"
                    return

                # 暫時性錯誤已切換備援模型 → 重啟 while 迴圈重試本輪（不增加 _round）
                if _transient_retry:
                    continue

                # 工具呼叫成功 → 重置 urge_count（重新給予空轉預算）
                if had_tool_calls:
                    sess["_urge_count"] = 0
                    _consecutive_short_rounds = 0

                # 無工具呼叫且非催促輪 → 追蹤短回覆次數
                if not had_tool_calls and not did_compress and not is_urge_round:
                    if final_text and len(final_text) < 50:
                        _consecutive_short_rounds += 1
                        if _consecutive_short_rounds >= _SHORT_ABORT_THRESHOLD:
                            log.error(f"🚨 [Session] 連續 {_consecutive_short_rounds} 輪回傳過短，強制中斷")
                            yield f"data: {json.dumps({'type': 'info', 'content': f'⚠️ 連續 {_consecutive_short_rounds} 輪無有效輸出，系統強制中斷並產出摘要。'}, ensure_ascii=False)}\n\n"
                            sess["messages"].append({
                                "role": "user",
                                "content": "【系統強制中斷】任務已連續多輪無有效輸出。請立即根據目前收集的所有資訊，產出最終摘要報告，不需要更多工具呼叫。"
                            })
                            break
                    else:
                        _consecutive_short_rounds = 0
                    break
                _advance_round()

            # 硬上限：軟預算續做後仍達總輪數天花板。此時不產半成品報告，
            # 如實告知任務未完成，讓使用者決定是否再發一輪「繼續」。
            if _hard_limit_reached():
                _cut_off = True
                log.error(
                    f"🚨 [Session] 達硬上限 {AGENT_MAX_STEPS_HARD} 輪，任務未完成，停止執行"
                )
                _notice = (
                    f"\n\n---\n\n⚠️ **任務未完成**：已達總輪數硬上限"
                    f"（{AGENT_MAX_STEPS_HARD} 輪），本次執行停止。\n\n"
                    f"以上是本次執行到目前為止的過程記錄（共 {_total_rounds} 輪）。"
                    f"工具執行結果已保存在對話中，請回覆「繼續」讓我接著做完剩下的步驟。"
                )
                # 送整段過程記錄而非最後一句過場句：此時 _final_pending 只是
                # 一句「接著執行步驟 N…」，前端收到後會整段覆蓋已渲染的內容，
                # 導致整場執行的文字全部消失（實測 9 次工具呼叫的過程全被洗掉）。
                _narration = "\n\n".join(_run_text_parts).strip()
                _final_pending = (_narration + _notice) if _narration else (_final_pending + _notice)
                log.warning(
                    f"🛑 [Session] 硬上限收尾：送出過程記錄 {len(_narration)} 字 + 未完成告知"
                )
                yield f"data: {json.dumps({'type': 'info', 'content': f'🚨 已達總輪數硬上限（{AGENT_MAX_STEPS_HARD} 輪），任務尚未完成。以下為本次執行的過程記錄；若要繼續請直接回覆「繼續」。'}, ensure_ascii=False)}\n\n"

            # ── 任務結尾安全網 (Safety Net）──
            # 語意已變（conv_10b6f8fed6f9 檢討）：本安全網**只處理真正的輸出損壞**
            # （報告被砍斷在半句），不再因「回覆短」或「最後一則是 tool」而啟動。
            # 舊行為下 58 字過場句就會觸發接管，且接管時 tools_schema=[] 使模型
            # 無法續做，等同把任務腰斬成半成品報告。
            # 「繼續做事」改由上方軟預算續做路徑承接（工具維持開啟）。
            if _total_rounds >= 1:
                needs_safety_summary = False
                if sess.get("_last_truncated"):
                    _r = sess.get("_last_trunc_reason", "") or ""
                    _n = sess.get("_last_trunc_len", 0)
                    # 可信截斷：上游明確以 length / content_filter 等結束 → 直接接管
                    _trusted = _r.startswith("finish_reason=")
                    # 圍欄未閉合：程式碼區塊被砍斷的可靠訊號（短文易誤判，加長度門檻）
                    if not _trusted and _r.startswith("unclosed-fence"):
                        _trusted = _n >= 500
                    # 缺 finish_reason：長文才有統計意義；短句多為完整回覆
                    if not _trusted and _r == "missing-finish_reason":
                        _trusted = _n >= 800
                    # unclosed-bold 不再作為觸發依據：markdown 表格/清單中的 ** 極易
                    # 使奇偶計數失準，實測 10 次中 5 次結尾其實是完整句子。
                    if _trusted:
                        log.warning(
                            f"🛡️ [Session] 主迴路輸出確認遭截斷，安全網接續 | "
                            f"finish={sess.get('_last_finish')} reason={_r} len={_n}"
                        )
                        needs_safety_summary = True
                    else:
                        log.info(
                            f"🔇 [Session] 截斷訊號判定為誤報，不觸發安全網 | "
                            f"reason={_r or '-'} len={_n}"
                        )

                if needs_safety_summary:
                    log.info("🛡️ [Session] 啟動任務安全網，接續被截斷的輸出...")
                    _safety_prompts = [
                        "【強制總結指令】目前的對話即將結束，請根據目前已獲得的所有資料與工具執行結果，產出完整且結構化的最終報告（繁體中文）。直接輸出報告內容，不要說明你的思考過程。",
                        "【接續輸出指令】你剛才的報告只輸出到一半就中斷了。請直接從中斷處繼續往下寫，不要重頭開始、不要重複開頭，保持繁體中文與 markdown 格式，寫完完整報告才停止。",
                        "【再次強制總結】你剛才未輸出任何內容。請立即根據對話中已收集到的工具執行結果與資料，產出詳盡最終報告。不允許空白回應。",
                    ]
                    _safety_accum = ""
                    for _safety_attempt, _safety_prompt in enumerate(_safety_prompts):
                        # 第二輪起若已有半截內容，改用接續語。
                        # 舊版此處附上 repr(_safety_accum[-100:])，反而誘發模型把被砍斷的
                        # 半句連同未閉合的 markdown 標記原樣複述一遍
                        # （conv_10b6f8fed6f9 msg120 開頭即為 msg118 尾巴的複製品），
                        # 故只提示「不要複述已輸出內容」，不再回饋原文。
                        if _safety_attempt > 0 and _safety_accum:
                            _safety_prompt = (
                                "【接續輸出指令】你剛才的報告只輸出到一半就中斷了。"
                                "請直接從中斷處繼續往下寫，不要重頭開始、不要重複開頭、"
                                "不要複述任何已經輸出過的內容，保持繁體中文與 markdown 格式，"
                                "寫完完整報告才停止。"
                            )
                        sess["messages"].append({"role": "user", "content": _safety_prompt})
                        _attempt_got_done = False
                        async for mcp_event in stream_mcp_response(
                            messages=sess["messages"],
                            tools_schema=[],
                            model_name=sess.get("model_name", "local-model"),
                            provider=sess_provider(sess),
                            thinking_enabled=False,
                            temperature=0.3,
                        ):
                            if mcp_event.get("event_type") == "text_delta":
                                sse_json = _sse_adapter.convert_mcp_to_sse(mcp_event)
                                yield f"data: {json.dumps(sse_json, ensure_ascii=False)}\n\n"
                            elif mcp_event.get("event_type") == "done":
                                _attempt_got_done = True
                                f_text = mcp_event.get("final_text", "") or ""
                                _trunc = bool(mcp_event.get("truncated"))
                                _trunc_reason = mcp_event.get("truncated_reason", "")
                                _finish = mcp_event.get("finish_reason")
                                log.info(
                                    f"🛡️ [Session] 安全網第{_safety_attempt+1}次結果 | "
                                    f"len={len(f_text)} finish={_finish} trunc={_trunc} reason={_trunc_reason}"
                                )
                                if f_text:
                                    sess["messages"].append({
                                        "role": "assistant",
                                        "content": f_text,
                                        # IFM 多輪回放用（safety-net 路徑無 thinking，存 "" 合法）
                                        "reasoning_content": mcp_event.get("reasoning_content", ""),
                                    })
                                # 截斷或過短（<150）且還有次數 → 保留半截，下一輪接續
                                if (f_text and (_trunc or len(f_text) < SAFETY_SUMMARY_MIN)
                                        and _safety_attempt < len(_safety_prompts) - 1):
                                    _safety_accum += f_text
                                    yield f"data: {json.dumps({'type': 'info', 'content': f'⚠️ 報告疑似截斷（{len(f_text)}字，{_trunc_reason or _finish}），自動接續輸出...'}, ensure_ascii=False)}\n\n"
                                    break
                                if f_text:
                                    _full = (_safety_accum + "\n" + f_text).strip() if _safety_accum else f_text
                                    _final_pending = _full
                                    yield f"data: {json.dumps({'type': 'done', 'content': _full}, ensure_ascii=False)}\n\n"
                                    _done_yielded = True
                                    break
                                break
                        if _done_yielded:
                            break
                        if not _attempt_got_done:
                            log.info(f"🛡️ [Session] 安全網第{_safety_attempt+1}次未產生內容，重試...")

            # ── 最終 done 事件（若 safety net 未產生） ──
            if not _done_yielded:
                # incomplete=True 代表這是被硬上限中途打斷的收尾，內容是過程記錄
                # 而非完整答案；前端據此避免用短片段覆蓋已渲染的文字。
                _done_payload = {"type": "done", "content": _final_pending}
                if _cut_off:
                    _done_payload["incomplete"] = True
                yield f"data: {json.dumps(_done_payload, ensure_ascii=False)}\n\n"

        finally:
            asyncio.create_task(_eval_chat_session(sess, prompt, _chat_start))
            asyncio.create_task(_auto_save_conversation(sid))

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
