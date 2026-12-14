"""
MCP Client 層 - OpenAI Realtime API 呼叫與事件流處理
"""
import json
import asyncio
import re
import time
import random
from datetime import datetime
from typing import AsyncGenerator, Optional
from logger import log
from providers import get_async_client, get_provider, resolve_model, sess_provider, get_reasoning_mode, get_fallback_chain, mark_quota_blocked, is_quota_blocked
from mission_utils import fix_broken_markdown
from error_types import ErrorCategory, ErrorInfo
from performance_monitor import get_token_monitor
from openai import (
    NotFoundError,
    RateLimitError,
    APIStatusError,
    APIConnectionError,
    APITimeoutError,
)


# ── 思考標籤識別（含 K2-Horizon 的 <ifm|think[_fast|_faster]> 全系）──
# 標籤內容忍屬性／換行（如實測出現過的 </ifm|think\n>），legacy <think_fast>/<think_faster> 亦涵蓋。
_THINK_START_RE = re.compile(r'<(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|<thought[^>]*>', re.IGNORECASE)
_THINK_END_RE = re.compile(r'</(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|</thought[^>]*>', re.IGNORECASE)
_THINK_TAG_ONLY_RE = re.compile(r'</?(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|</?thought[^>]*>', re.IGNORECASE)
# chunk 交界處標籤殘段保留窗：最長標籤 </ifm|think_faster>（19 字）＋緩衝
_THINK_TAG_HOLD = 24


def _repair_json(raw: str) -> str:
    """嘗試修復工具參數 JSON 的常見格式問題（單引號、True/False/None、尾端逗號）"""
    if not raw:
        return "{}"
    s = raw.strip()
    if not s:
        return "{}"
    # ast.literal_eval 可處理 Python 風格 True/False/None 及單引號字串
    try:
        import ast
        result = ast.literal_eval(s)
        if isinstance(result, dict):
            return json.dumps(result, ensure_ascii=False)
    except Exception:
        pass
    # 移除尾端逗號後重試
    import re
    s = re.sub(r',\s*}', '}', s)
    s = re.sub(r',\s*\]', ']', s)
    return s


def _validate_arguments_json(raw: str) -> str:
    """確保工具參數 arguments 一定是合法 JSON 字串。

    - 已是合法 JSON → 原樣回傳（並正規化縮排）
    - 解析失敗 → 嘗試 _repair_json 修復
    - 修復仍失敗 → 回退為 "{}"，避免壞 JSON 進入歷史導致上游 400
    """
    if not raw or not raw.strip():
        return "{}"
    try:
        json.loads(raw)
        return raw
    except json.JSONDecodeError:
        pass
    try:
        repaired = _repair_json(raw)
        json.loads(repaired)
        log.warning(f"工具參數 JSON 修復成功 (歷史回寫): {raw[:120]}... → {repaired[:120]}...")
        return repaired
    except json.JSONDecodeError:
        log.error(f"工具參數 JSON 無法修復，回退為 {{}} (歷史回寫): {raw[:200]}")
        return "{}"


# ── Gemini 非標準 finish_reason 截斷判定（conv_f55673f62cb2）──
# 經 v1beta/openai/ 相容層會原樣透出原生值：SAFETY / RECITATION /
# MALFORMED_FUNCTION_CALL / content_filter 等，本專案過去只認 length，
# 半截輸出會被當正常 done 存檔。另含圍欄/粗體未閉合的結構性截斷檢查。
_TRUNC_FINISH_REASONS = frozenset({
    "length",
    "safety", "recitation", "blocked", "sensitive",
    "malformed_function_call", "malformed-function-call",
    "content_filter", "content-filter", "contentfilter",
})


def _looks_truncated(clean_text: str, finish_reason) -> tuple[bool, str]:
    """回傳 (是否疑似截斷, 原因字串)。短答（無未閉合結構）不誤判。"""
    fr = str(finish_reason or "").strip().lower()
    if fr in _TRUNC_FINISH_REASONS:
        return True, f"finish_reason={finish_reason}"
    if not clean_text:
        return False, ""
    # 結構性未閉合：fence 奇數個 ```、粗體 ** 奇數次、表格頭缺分隔列
    if clean_text.count("```") % 2 == 1:
        return True, f"unclosed-fence finish={finish_reason}"
    if clean_text.count("**") % 2 == 1:
        return True, f"unclosed-bold finish={finish_reason}"
    # 無 finish_reason 卻有正文：上游提前斷流（4 秒斷流即此類）
    if not fr and len(clean_text) >= 30:
        return True, "missing-finish_reason"
    return False, ""


def _is_transient_upstream_error(err: Exception, provider: str | None = None) -> bool:
    return _classify_upstream_error(err, provider) == ErrorCategory.PROVIDER_TRANSIENT


def _is_nvidia_congestion(err: Exception | None) -> bool:
    """判斷是否為 NVIDIA NIM 的 worker 池飽和錯誤（ResourceExhausted）。"""
    if err is None:
        return False
    t = str(err).lower()
    return ("resourceexhausted" in t or "request limit reached" in t
            or "all workers are busy" in t)


def _classify_upstream_error(err: Exception, provider: str | None = None) -> ErrorCategory:
    """將上游 API 錯誤分類為 ErrorCategory。
    
    429 / 5xx / 網路中斷/逾時 → PROVIDER_TRANSIENT
    400 BadRequest / 401 / 403 → PROVIDER_CONFIG
    404 → PROVIDER_NOT_FOUND（agnes 除外，會抖 404 視為 TRANSIENT）
    410 Gone / end of life → PROVIDER_NOT_FOUND（模型永久下架，應降級而非重試）
    """
    if isinstance(err, (RateLimitError, APIConnectionError, APITimeoutError)):
        return ErrorCategory.PROVIDER_TRANSIENT
    status = getattr(err, "status_code", None)
    if status is None:
        status = getattr(getattr(err, "response", None), "status_code", None)
    if isinstance(status, int):
        if status == 429 or status >= 500:
            return ErrorCategory.PROVIDER_TRANSIENT
        if status in (400, 401, 403):
            return ErrorCategory.PROVIDER_CONFIG
        if status == 410:
            return ErrorCategory.PROVIDER_NOT_FOUND
        if status == 404:
            return ErrorCategory.PROVIDER_TRANSIENT if provider == "agnes" else ErrorCategory.PROVIDER_NOT_FOUND
    # NVIDIA NIM 等 gRPC 型服務常在 HTTP 200 + SSE stream 內嵌錯誤，
    # OpenAI SDK 會拋出無 status_code 的裸 APIError（status=None），
    # 改以錯誤文字內容判定是否為暫時性錯誤
    _err_text = str(err).lower()
    # 410 EOL 文字型（無 status_code 時）：永久下架 → NOT_FOUND，可降級
    _NOT_FOUND_TEXT_MARKERS = (
        "end of life",
        "no longer available",
        "has been removed",
        "model_not_found",
    )
    if any(m in _err_text for m in _NOT_FOUND_TEXT_MARKERS) or (
        "gone" in _err_text and "410" in _err_text
    ):
        return ErrorCategory.PROVIDER_NOT_FOUND
    _TRANSIENT_TEXT_MARKERS = (
        "resourceexhausted",
        "request limit reached",
        "all workers are busy",
        "overloaded",
        "internal_server_error",
        "rate limit",
    )
    if any(m in _err_text for m in _TRANSIENT_TEXT_MARKERS):
        return ErrorCategory.PROVIDER_TRANSIENT
    return ErrorCategory.UNKNOWN


def _is_fallbackable_error(err: Exception, provider: str | None = None) -> bool:
    """是否可走降級鏈：暫時性錯誤 或 模型下架（410/404 NOT_FOUND）皆可降級。"""
    cat = _classify_upstream_error(err, provider)
    return cat in (ErrorCategory.PROVIDER_TRANSIENT, ErrorCategory.PROVIDER_NOT_FOUND)


def _is_quota_exhausted(err: Exception) -> bool:
    """是否為每日配額用盡（FreeTier RPD），命中即不應重試、應直接降級+斷路。"""
    t = str(err).lower()
    return any(m in t for m in (
        "generaterequestsperday",
        "generate_content_free_tier_requests",
        "freetier",
        "quota exceeded for metric",
        "quotavalue",
    )) and ("429" in t or "quota" in t or "exhausted" in t)


def _extract_retry_after(err: Exception) -> float | None:
    """取值順序：Retry-After header → body 'Please retry in Xs' → 'retryDelay: Xs'。
    P1 修復：原本只讀 header，導致 Gemini 回傳的 43s 被忽略、永遠只等 1.5s。"""
    import re
    resp = getattr(err, "response", None)
    if resp is not None and hasattr(resp, "headers"):
        try:
            val = resp.headers.get("Retry-After")
            if val:
                return float(val)
        except (TypeError, ValueError, AttributeError):
            pass
    text = str(err)
    # 'Please retry in 43.352244888s.' / 'retryDelay': '43s'
    for pat in (r"retry in\s+(\d+(?:\.\d+)?)\s*s", r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)\s*s"):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except (TypeError, ValueError):
                continue
    return None


def _normalize_image_messages(messages: list) -> list:
    """
    將 tool 訊息中殘留的 image_analysis JSON 字串轉為 OpenAI multimodal content blocks。
    防止 base64 被當純文字消耗大量 context token。
    """
    for i, msg in enumerate(messages):
        if msg.get("role") != "tool":
            continue
        content = msg.get("content", "")
        if not isinstance(content, str):
            continue
        if "__type__" not in content or "image_b64" not in content:
            continue
        try:
            data = json.loads(content)
            if data.get("__type__") != "image_analysis":
                continue
        except (json.JSONDecodeError, TypeError):
            continue
        b64 = data.get("image_b64", "")
        mime = data.get("mime", "image/png")
        path = data.get("path", "")
        question = data.get("question", "")
        text = f"✅ 圖片已讀取：{path}"
        if question:
            text += f"\n問題：{question}"
        messages[i] = dict(msg)
        messages[i]["content"] = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
        ]
    return messages


def _sanitize_messages_for_provider(final_messages: list, provider: str) -> list:
    """
    將 preprocessed 的 final_messages 依 provider 特性進行格式正規化。
    gemini 有嚴格的格式要求（tool 消息需轉為 user 消息）；
    其他 provider 使用標準 OpenAI 格式。
    """
    sanitized = []
    for i, msg in enumerate(final_messages):
        new_msg = dict(msg)

        if provider == "gemini":
            # 他家 provider 不外洩 IFM 回放欄位
            new_msg.pop("reasoning_content", None)
            new_msg.pop("reasoning", None)
            if new_msg.get("role") == "assistant" and new_msg.get("tool_calls"):
                if new_msg.get("content"):
                    new_msg.pop("tool_calls", None)
                    sanitized.append(new_msg)
                continue
            elif new_msg.get("role") == "tool":
                tool_call_id = new_msg.get("tool_call_id")
                invoked_cmd = new_msg.get("name", "Unknown tool")
                for prev_msg in reversed(final_messages[:i]):
                    if prev_msg.get("role") == "assistant" and prev_msg.get("tool_calls"):
                        for tc in prev_msg["tool_calls"]:
                            if tc.get("id") == tool_call_id:
                                fn = tc.get("function", {})
                                invoked_cmd = f"{fn.get('name')}({fn.get('arguments')})"
                                break
                new_msg["role"] = "user"
                new_msg["content"] = f"[System Note: 你剛剛呼叫了工具 `{invoked_cmd}`]\n\n[執行結果]:\n{new_msg.get('content', '')}"
                new_msg.pop("tool_call_id", None)
                new_msg.pop("name", None)
                sanitized.append(new_msg)
            else:
                if new_msg.get("role") == "assistant" and new_msg.get("content") == "":
                    new_msg["content"] = None
                sanitized.append(new_msg)
        else:
            if new_msg.get("role") == "assistant" and new_msg.get("tool_calls"):
                if new_msg.get("content") == "":
                    new_msg["content"] = None
                # 保險：確保歷史中所有 tool_calls 的 arguments 皆為合法 JSON（防殘留壞 JSON → 上游 400）
                for tc in new_msg["tool_calls"]:
                    fn = tc.get("function") or {}
                    if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
                        fn["arguments"] = _validate_arguments_json(fn["arguments"])
            if isinstance(new_msg.get("content"), list):
                text_parts = []
                for block in new_msg["content"]:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text_parts.append(block.get("text", ""))
                    elif isinstance(block, dict) and block.get("type") == "image_url":
                        text_parts.append("[圖片資料]")
                new_msg["content"] = "\n".join(text_parts) if text_parts else ""
            # ── IFM 多輪回放：assistant 必須帶 reasoning_content（"" 有效，null 非法）──
            # 他家 provider 一律剝離，避免外洩新欄位被拒。
            if provider == "ifm":
                if new_msg.get("role") == "assistant":
                    rc = new_msg.get("reasoning_content", "")
                    new_msg["reasoning_content"] = "" if rc is None else rc
                    # 僅 ifm：tool-call assistant 的 null content 轉 ""（避開 null 爭議）
                    if new_msg.get("content") is None and new_msg.get("tool_calls"):
                        new_msg["content"] = ""
            else:
                new_msg.pop("reasoning_content", None)
                new_msg.pop("reasoning", None)
            sanitized.append(new_msg)
    # ── Gemini 交替規範：不允許連續同 role（user,user / assistant,assistant）──
    # conv_f55673f62cb2 實例：安全網歷史出現 assistant,assistant 連發，經 OpenAI 相容層
    # 轉給 Gemini 原生時易提早 stop 而輸出半截。此處以 "\n\n" 合併同 role 相鄰訊息
    # （system 不合併；含 tool_calls 的 assistant 不參與合併以免破壞工具鏈）。
    if provider == "gemini" and sanitized:
        merged: list = []
        for msg in sanitized:
            if (merged and msg.get("role") in ("user", "assistant")
                    and merged[-1].get("role") == msg.get("role")
                    and not msg.get("tool_calls") and not merged[-1].get("tool_calls")):
                prev = merged[-1]
                pc = prev.get("content")
                cc = msg.get("content")
                pc_s = "" if pc is None else (pc if isinstance(pc, str) else str(pc))
                cc_s = "" if cc is None else (cc if isinstance(cc, str) else str(cc))
                prev["content"] = (pc_s + "\n\n" + cc_s).strip() or None
                log.debug(f"[LLM] Gemini 合併連續 {msg.get('role')} 訊息")
            else:
                merged.append(msg)
        sanitized = merged
    # ── Gemini 結尾安全檢查：不允許以 assistant 結尾 ──
    if provider == "gemini" and sanitized and sanitized[-1].get("role") == "assistant":
        sanitized.pop()
    return sanitized


def _build_api_params(provider: str, model: str, sanitized_messages: list,
                      tools_schema: list, max_tokens: int,
                      temperature: float, top_p: float, top_k: int,
                      thinking_enabled: bool, reasoning_effort: str) -> dict:
    """
    為指定 provider/model 組裝完整的 API 參數 dict。
    用於初次呼叫與降級時重建參數。
    """
    cfg = get_provider(provider)
    reasoning_mode = get_reasoning_mode(provider, model)

    _is_thinking_active = (
        (reasoning_mode == "toggle" and thinking_enabled) or
        (reasoning_mode == "effort" and reasoning_effort != "none")
    )

    api_params = {
        "model":      model,
        "messages":   sanitized_messages,
        "stream":     True,
        "max_tokens": max_tokens,
    }

    # ── Gemini OpenAI 相容層：max_tokens 與 max_completion_tokens 互斥，只能留一個 ──
    # conv_f55673f62cb2 教訓：舊版只送 max_tokens 可能被靜默忽略；改送非棄用的標準參數
    # max_completion_tokens。注意：v1beta/openai/ 只吃標準 OpenAI 欄位，禁止塞自訂
    # extra_body（如 google.thinking_config 會直接 400 Unknown name "google"），
    # thinking 控制沿用既有的 /no_thinking system 指令。
    # 適用 gemini-4-hydrogen / gemini-3.5-flash-lite / gemini-3.8-flash 共用。
    if provider == "gemini":
        api_params.pop("max_tokens", None)
        api_params["max_completion_tokens"] = max_tokens

    if reasoning_mode == "effort":
        if reasoning_effort != "none":
            if cfg.get("effort_via_chat_template"):
                # K2-Horizon 等模型：經 chat_template_kwargs 選強度（官方文件做法）
                api_params["extra_body"] = {
                    **api_params.get("extra_body", {}),
                    "chat_template_kwargs": {"reasoning_effort": reasoning_effort},
                }
            else:
                api_params["reasoning_effort"] = reasoning_effort
    elif reasoning_mode == "toggle":
        if "minimax" in model.lower():
            api_params["extra_body"] = {
                "chat_template_kwargs": {"thinking_mode": "enabled" if thinking_enabled else "disabled"}
            }
        elif cfg.get("supports_chat_template_thinking") or "qwen" in model.lower():
            api_params["extra_body"] = {
                "chat_template_kwargs": {"enable_thinking": thinking_enabled}
            }
        api_params["temperature"] = temperature
        api_params["top_p"] = top_p
        if top_k is not None and cfg.get("supports_top_k"):
            api_params["extra_body"] = {**api_params.get("extra_body", {}), "top_k": top_k}
    else:
        api_params["temperature"] = temperature
        api_params["top_p"] = top_p
        if top_k is not None and cfg.get("supports_top_k"):
            api_params["extra_body"] = {"top_k": top_k}

    if tools_schema:
        api_params["tools"] = tools_schema
        if not provider.startswith("openrouter"):
            api_params["tool_choice"] = "auto"

    if cfg.get("extra_body"):
        existing = api_params.get("extra_body", {})
        api_params["extra_body"] = {**cfg["extra_body"], **existing}

    if "mistral" in model.lower() and sanitized_messages and sanitized_messages[-1].get("role") == "assistant":
        api_params["extra_body"] = {**api_params.get("extra_body", {}), "add_generation_prompt": False, "continue_final_message": True}

    if cfg.get("stream_options"):
        api_params["stream_options"] = {"include_usage": True}

    return api_params


async def stream_mcp_response(
    messages: list,
    tools_schema: list,
    model_name: str = "local-model",
    use_gemini: bool = False,        # 保留向後相容，建議改用 provider
    provider: str = None,            # 優先使用：直接指定 provider 名稱
    reasoning_effort: str = "medium",
    thinking_enabled: bool = False,
    temperature: float = 0.2,
    top_p: float = 0.8,
    top_k: int = 40,
    max_tokens: Optional[int] = None,
) -> AsyncGenerator[dict, None]:
    """
    呼叫 LLM API，逐個 yield MCP 事件。
    provider 優先；未指定時向後相容 use_groq / use_gemini。
    """
    # ── 解析 provider ──
    if provider is None:
        if use_gemini:
            provider = "gemini"
        else:
            provider = "local"

    cfg = get_provider(provider)
    is_local = cfg.get("is_local", False)
    # ── 取得監控器實例 ──
    token_monitor = get_token_monitor()
    
    # 🛡️ 模型重載防護：僅限 local（LM Studio）
    if is_local and token_monitor.is_reloading:
        log.info("⏳ 系統偵測到模型重啟中，對話請求進入等待隊列...")
        _wait_start = time.time()
        while token_monitor.is_reloading:
            await asyncio.sleep(2.0)
            if time.time() - _wait_start > 120:
                log.warning("⚠️ 等待模型重啟逾時，嘗試冒險繼續...")
                break
        log.info(f"✅ 模型重載完成（等待了 {time.time() - _wait_start:.1f}s），繼續發送請求。")

    client = get_async_client(provider)
    model  = resolve_model(provider, model_name)
    log.info(f"[LLM] provider={provider} | model_name={model_name} | resolved={model}")

    # ── 推理模式解析（單一入口，不再散落各處）──
    reasoning_mode = get_reasoning_mode(provider, model)
    # reasoning_mode: "none" | "toggle" | "effort"

    _is_thinking_active = (
        (reasoning_mode == "toggle" and thinking_enabled) or
        (reasoning_mode == "effort" and reasoning_effort != "none")
    )

    if max_tokens is not None:
        _final_max_tokens = max_tokens
    else:
        provider_max = cfg.get("max_output_tokens", 4096)
        _final_max_tokens = provider_max

    # ── messages 前置處理（provider 相依）──
    def _preprocess_messages(_provider, _model, _cfg):
        """針對指定 provider 建立 final_messages（含推理引導、效能保護等）"""
        _rm = get_reasoning_mode(_provider, _model)
        _thinking_active = (
            (_rm == "toggle" and thinking_enabled) or
            (_rm == "effort" and reasoning_effort != "none")
        )
        _fm = messages.copy()
        _normalize_image_messages(_fm)
        if _cfg.get("is_local") and get_token_monitor().consume_continue_prompt():
            log.info("🚀 檢測到剛發生過效能重開，正在注入『請繼續』引導語...")
            _fm.append({
                "role": "user",
                "content": (
                    "（系統通知：剛才偵測到生成速度過慢，已自動重新初始化模型環境。請以此訊息為起點，"
                    "『接續』你剛才的工作進度、思考路徑與回覆內容繼續執行。不要重新載入技能、不要重複已完成的部分，"
                    "如果剛才正在呼叫工具或是撰寫程式，請直接繼續下一個步驟。）"
                )
            })
        if _thinking_active and _fm and _fm[0].get("role") == "system":
            prefix = "請在回答前先進行深度推理與思考，確保答案準確完整。\n\n"
            sys_msg = _fm[0].copy()
            if not str(sys_msg.get("content", "")).startswith(prefix):
                sys_msg["content"] = prefix + str(sys_msg.get("content", ""))
                _fm[0] = sys_msg
        if _rm == "toggle" and not thinking_enabled:
            no_think_instr = _cfg.get("no_thinking_instruction")
            if no_think_instr and _fm:
                if _fm[0].get("role") == "system":
                    sys_msg = _fm[0].copy()
                    if no_think_instr not in str(sys_msg.get("content", "")):
                        sys_msg["content"] = str(sys_msg.get("content", "")) + f"\n\n{no_think_instr}"
                        _fm[0] = sys_msg
                else:
                    _fm.insert(0, {"role": "system", "content": no_think_instr})
        return _fm

    final_messages = _preprocess_messages(provider, model, cfg)

    sanitized_messages = _sanitize_messages_for_provider(final_messages, provider)
    log.debug(f"[LLM] Preprocessed: count={len(sanitized_messages)}, roles={[m.get('role') for m in sanitized_messages]}")
    api_params = _build_api_params(
        provider, model, sanitized_messages, tools_schema,
        _final_max_tokens, temperature, top_p, top_k,
        thinking_enabled, reasoning_effort,
    )

    # ── 降級鏈 ──
    _fallback_chain = get_fallback_chain(provider, model)
    _fallback_idx = 0
    _fallback_used = False
    _original_provider = provider
    _original_model = model

    try:
        # ── 淨化 messages 格式（依 provider 特性）──
        sanitized_messages = _sanitize_messages_for_provider(final_messages, provider)
        log.debug(f"[LLM] API call: model={api_params.get('model')} msgs={len(sanitized_messages)} max_tokens={api_params.get('max_tokens')}")
        api_params["messages"] = sanitized_messages

        # ── 部分 provider（nvidia/minimax）JSON parser 較嚴格，逐步降級參數 ──
        _attempt_params_list = [api_params]

        # 若 provider 非 local/gemini，準備降級選項
        if provider not in ("local", "gemini"):
            # 降級1：移除 stream_options（部分 proxy 不支援 include_usage）
            p1 = {k: v for k, v in api_params.items() if k != "stream_options"}
            if p1 != api_params:
                _attempt_params_list.append(p1)
            # 降級2：再移除 tool_choice
            p2 = {k: v for k, v in p1.items() if k != "tool_choice"}
            if p2 != p1:
                _attempt_params_list.append(p2)
            # 降級3：只留必要參數 (model, messages, max_tokens)
            p3 = {k: v for k, v in p2.items() if k in ("model", "messages", "max_tokens")}
            if p3 != p2:
                _attempt_params_list.append(p3)

        # ── 重試設定 ──
        _MAX_TRANSIENT_RETRIES = 3
        _RETRY_BACKOFF_BASE = 1.5  # 秒（指數退避基底：1.5 → 3 → 6）
        # NVIDIA NIM 擁塞（ResourceExhausted：worker 池飽和）需要較久清空，
        # 使用更長退避序列（15→30→60→60，含 jitter）並提高重試上限
        _NVIDIA_CONGESTION_BACKOFFS = [15.0, 30.0, 60.0, 60.0]  # 秒
        _NVIDIA_CONGESTION_RETRIES = len(_NVIDIA_CONGESTION_BACKOFFS)

        _last_err = None
        _transient_attempt = 0
        response = None

        # 外層：暫時性上游錯誤重試（指數退避）；內層：參數降級
        while True:
            response = None
            for attempt_idx, attempt_params in enumerate(_attempt_params_list):
                try:
                    response = await client.chat.completions.create(**attempt_params)
                    break  # 成功取得回應
                except Exception as api_err:
                    _last_err = api_err
                    err_str = str(api_err)
                    debug_params = {k: v for k, v in attempt_params.items() if k != "messages"}
                    log.warning(f"API 呼叫失敗 (attempt {attempt_idx+1})。參數: {debug_params} | 錯誤: {api_err}")
                    # 若錯誤非 JSON 格式，不再降級，結束內層迴圈
                    if "Unterminated string" not in err_str and "JSON" not in err_str:
                        break
                    # JSON 格式錯誤：嘗試降級參數；若已是最後一組仍失敗則結束
                    if attempt_idx == len(_attempt_params_list) - 1:
                        break

            if response is not None:
                break  # 成功取得回應，跳出外層

            # P1: 每日配額用盡 → 不重試，直接標記斷路器走降級（避免浪費 3 次重試）
            if _is_quota_exhausted(_last_err):
                wait = _extract_retry_after(_last_err)
                mark_quota_blocked(provider, model, wait)
                log.warning(
                    f"⛔ 配額用盡（不重試，直接降級）：{provider}/{model} "
                    f"retryDelay={wait}s | 錯誤: {str(_last_err)[:200]}"
                )
                # 跳過下方重試，直接進入降級分支
            else:
                # 內層全部失敗：判斷是否為暫時性錯誤並可重試
                _retry_cap = _NVIDIA_CONGESTION_RETRIES if _is_nvidia_congestion(_last_err) else _MAX_TRANSIENT_RETRIES
                if _is_transient_upstream_error(_last_err, provider) and _transient_attempt < _retry_cap:
                    _transient_attempt += 1
                    wait = _extract_retry_after(_last_err)
                    if wait is None:
                        if _is_nvidia_congestion(_last_err):
                            idx = min(_transient_attempt - 1, len(_NVIDIA_CONGESTION_BACKOFFS) - 1)
                            wait = _NVIDIA_CONGESTION_BACKOFFS[idx] + random.uniform(0, 2)
                        else:
                            wait = _RETRY_BACKOFF_BASE * (2 ** (_transient_attempt - 1))
                    log.warning(
                        f"偵測到暫時性上游錯誤（404/429/5xx/ResourceExhausted），第 {_transient_attempt}/{_retry_cap} "
                        f"次重試，等待 {wait:.1f}s..."
                    )
                    await asyncio.sleep(wait)
                    continue

            # ── 跨 Provider 降級：暫時性錯誤/模型下架且重試耗盡（或配額用盡）→ 嘗試備援模型 ──
            # P1: 410 Gone / 404 NOT_FOUND 也可降級；跳過被配額斷路器擋住的備援目標
            if _is_fallbackable_error(_last_err, provider):
                while _fallback_idx < len(_fallback_chain) and is_quota_blocked(*_fallback_chain[_fallback_idx][:2]):
                    _skip = _fallback_chain[_fallback_idx]
                    log.warning(f"⏭️ 跳過配額用盡備援目標：{_skip[0]}/{_skip[1]}")
                    _fallback_idx += 1
            if _is_fallbackable_error(_last_err, provider) and _fallback_idx < len(_fallback_chain):
                fb_provider, fb_model, fb_label = _fallback_chain[_fallback_idx]
                _fallback_idx += 1
                _fallback_used = True
                log.warning(
                    f"🔄 模型降級：{provider}/{model} → {fb_provider}/{fb_model} ({fb_label}) "
                    f"| 原因: {_last_err}"
                )
                # 切換到備援模型
                provider = fb_provider
                model = fb_model
                client = get_async_client(provider)
                cfg = get_provider(provider)
                _transient_attempt = 0  # 重置重試計數
                # 重建 api_params（新 provider 的 messages 格式不同）
                final_messages = _preprocess_messages(provider, model, cfg)
                sanitized_messages = _sanitize_messages_for_provider(final_messages, provider)
                api_params = _build_api_params(
                    provider, model, sanitized_messages, tools_schema,
                    _final_max_tokens, temperature, top_p, top_k,
                    thinking_enabled, reasoning_effort,
                )
                _attempt_params_list = [api_params]
                if provider not in ("local", "gemini"):
                    p1 = {k: v for k, v in api_params.items() if k != "stream_options"}
                    if p1 != api_params:
                        _attempt_params_list.append(p1)
                    p2 = {k: v for k, v in p1.items() if k != "tool_choice"}
                    if p2 != p1:
                        _attempt_params_list.append(p2)
                    p3 = {k: v for k, v in p2.items() if k in ("model", "messages", "max_tokens")}
                    if p3 != p2:
                        _attempt_params_list.append(p3)
                # 通知前端（非阻塞，透過 yield 在外層處理）
                yield {
                    "event_type": "fallback",
                    "from_provider": _original_provider,
                    "from_model": _original_model,
                    "to_provider": provider,
                    "to_model": model,
                    "label": fb_label,
                    "reason": str(_last_err)[:200],
                }
                continue

            log.error(f"API 呼叫最終失敗。錯誤: {_last_err}")
            raise _last_err

        tool_calls_map = {}
        streamed_text = ""        # 含 <think> 的完整原始文字（存 messages 用）
        display_text = ""         # 剔除 <think> 後的乾淨文字（送前端用）
        _reasoning_accum = ""     # IFM 多輪回放用：累積 reasoning_content 原文（"" 有效，不可刪）
        _had_tool_calls = False   # 本輪是否發出過結構化工具呼叫（觀測用）
        _in_think_block = False    # 追蹤是否在 <think> 區塊內
        _think_buf = ""            # 跨 chunk 邊界暫存
        _think_len = 0             # 推理累計字數
        force_abort = False        # 是否強制中斷
        _abort_reason = ""         # 中斷原因："" | "repeat_loop" | "think_overflow"

        # 重複迴圈偵測：同一輪 streaming 內滑窗偵測（最近 7 塊皆相同且夠長才視為鎖死）
        REPEAT_WINDOW = 7           # 滑窗大小：連續 N 塊相同才算鎖死
        REPEAT_MIN_LEN = 8          # 單塊最短長度：避免短重複 token 誤判
        _consecutive = 0            # 連續相同 chunk 計數
        _last_chunk = ""            # 上一個 visible chunk

        # 純結構字元集合：畫圖/框線用的重複字元不作死循環判據（避免 ASCII 圖誤判）
        _STRUCTURAL_CHARS = frozenset(chr(c) for c in range(0x2500, 0x2580))
        _EXTRA_STRUCTURAL = frozenset("=-_*#|+~.·°：: ")

        def _is_struct_only(s: str) -> bool:
            return all(ch in _STRUCTURAL_CHARS or ch in _EXTRA_STRUCTURAL for ch in s)

        
        finish_reason = None
        
        # 取得 token 監控器實例
        token_monitor = get_token_monitor()
        
        # ⚡ 視覺模式偵測：若訊息中包含圖片，開啟 vision_mode 以寬限超時閾值
        def _msg_has_image(m):
            content = m.get("content", "")
            if isinstance(content, list):
                return any(isinstance(item, dict) and item.get("type") == "image_url" for item in content)
            if isinstance(content, str):
                return "base64" in content or "__image__" in content
            return False
        _has_img = any(_msg_has_image(m) for m in final_messages)
        token_monitor.set_vision_mode(_has_img)
        
        token_monitor.set_generating(True)
        
        try:
            async for chunk in response:
                # 只要收到實質 chunk，就確保監控器未暫停
                token_monitor.set_paused(False)
                # === 處理 Usage ===
                if hasattr(chunk, "usage") and chunk.usage:
                    yield {
                        "event_type": "usage",
                        "usage": {
                            "prompt_tokens": chunk.usage.prompt_tokens,
                            "completion_tokens": chunk.usage.completion_tokens,
                            "total_tokens": chunk.usage.total_tokens
                        }
                    }

                if not chunk.choices:
                    continue

                choice = chunk.choices[0]
                delta = choice.delta
                
                # 記錄最後一個 finish_reason
                if choice.finish_reason:
                    finish_reason = choice.finish_reason

                # === Native Reasoning (OpenAI / LM Studio 支援) ===
                reasoning_chunk = getattr(delta, "reasoning_content", None)
                if reasoning_chunk:
                    _reasoning_accum += str(reasoning_chunk)
                    _think_len += len(reasoning_chunk)
                    
                    # ✅ 記錄推理 token（用於效能監控）
                    token_monitor.record_token(len(reasoning_chunk))
                    
                    # 發送字數進度事件
                    yield {
                        "event_type": "thinking",
                        "len": _think_len,
                        "overflow": _think_len > 4000
                    }
                    if _think_len > 16000:
                        force_abort = True
                        break

                # === 文字增量 ===
                if delta and getattr(delta, "content", None):
                    content = delta.content
                    streamed_text += content
                    
                    # ✅ 記錄文字 token（用於效能監控）
                    token_monitor.record_token(len(content))

                    # 過濾思考區塊（含 <ifm|think[_fast|_faster]> 全系），不送到前端顯示
                    _think_buf += content
                    visible = ""
                    while True:
                        if _in_think_block:
                            m_end = _THINK_END_RE.search(_think_buf)
                            if m_end:
                                _in_think_block = False
                                _think_len += m_end.start()
                                _think_buf = _think_buf[m_end.end():]
                            else:
                                lt_idx = _think_buf.rfind("<")
                                if lt_idx != -1 and len(_think_buf) - lt_idx < _THINK_TAG_HOLD:
                                    # 可能遇到被切斷的標籤，先保留
                                    _think_len += lt_idx
                                    _think_buf = _think_buf[lt_idx:]
                                else:
                                    _think_len += len(_think_buf)
                                    _think_buf = ""
                                break
                        else:
                            m_start = _THINK_START_RE.search(_think_buf)
                            if m_start:
                                visible += _think_buf[:m_start.start()]
                                _in_think_block = True
                                _think_buf = _think_buf[m_start.end():]
                            else:
                                lt_idx = _think_buf.rfind("<")
                                # 為了防止標籤在 chunk 交界處被拆散，遇到疑似標籤先保留
                                if lt_idx != -1 and len(_think_buf) - lt_idx < _THINK_TAG_HOLD:
                                    visible += _think_buf[:lt_idx]
                                    _think_buf = _think_buf[lt_idx:]
                                else:
                                    visible += _think_buf
                                    _think_buf = ""
                                break
                    
                    # 若正在推理中，發送字數進度事件
                    if _in_think_block:
                        yield {
                            "event_type": "thinking",
                            "len": _think_len,
                            "overflow": _think_len > 4000
                        }
                        if _think_len > 16000:
                            force_abort = True
                            _abort_reason = "think_overflow"
                            break
                    
                    display_text += visible
                    
                    # ── 單輪 streaming 重複迴圈偵測（滑窗）──
                    if visible:
                        _clean_chunk = visible.strip()
                        if _clean_chunk:
                            # 純線條/框線 chunk（如 ──────、│…│）不參與重複偵測，
                            # 避免畫圖與建立表格時被誤判為死循環
                            if _is_struct_only(_clean_chunk):
                                _consecutive = 0
                                _last_chunk = ""
                            else:
                                # 滑窗：僅在「連續相同 chunk」時累積，否則清空重置
                                if _clean_chunk == _last_chunk:
                                    _consecutive += 1
                                else:
                                    _consecutive = 1
                                _last_chunk = _clean_chunk

                            # 鎖死判定：連續相同塊達窗大小、且該塊有足夠長度
                            if (_consecutive >= REPEAT_WINDOW
                                    and len(_clean_chunk) >= REPEAT_MIN_LEN):
                                log.warning(f"🔁 偵測到 streaming 重複迴圈（連續 {_consecutive} 次相同 chunk: {_clean_chunk[:50]}），強制中斷")
                                force_abort = True
                                _abort_reason = "repeat_loop"
                                break
                    
                    if visible:
                        # 攔截上游串流把 4-byte emoji 切壞時產生的孤立 U+FFFD
                        _clean_visible = visible.replace("\ufffd", "")
                        if _clean_visible:
                            yield {
                                "event_type": "text_delta",
                                "content": _clean_visible
                            }

                # === 工具呼叫解析與階段性日誌 ===
                tool_calls = (getattr(delta, "tool_calls", None) if delta else None) or []
                for tool_call in tool_calls:
                    # 支援物件屬性或字典存取 (相容不同版本的 Proxy/Client)
                    if isinstance(tool_call, dict):
                        tc_idx = tool_call.get("index")
                    else:
                        tc_idx = getattr(tool_call, "index", None)

                    if tc_idx is None:
                        tc_idx = len(tool_calls_map)  # Gemini 不回傳 index 時自動編號
                    if tc_idx not in tool_calls_map:
                        tool_calls_map[tc_idx] = {
                            "id": "",
                            "type": "function",
                            "name": "",
                            "arguments": ""
                        }

                    if tc := getattr(tool_call, "id", None):
                        tool_calls_map[tc_idx]["id"] = tc

                    fn = getattr(tool_call, "function", None)
                    if fn:
                        fn_name = getattr(fn, "name", None)
                        fn_args = getattr(fn, "arguments", None)
                        if fn_name:
                            tool_calls_map[tc_idx]["name"] += fn_name
                            log.debug(f"正在串流解析工具名稱: {tool_calls_map[tc_idx]['name']}")
                        if fn_args:
                            tool_calls_map[tc_idx]["arguments"] += fn_args

                # === 關鍵修正：強化工具觸發判斷 ===
                # 不再僅限於 tool_calls 或 stop，只要有累積工具呼叫且出現 finish_reason 就處理
                if choice.finish_reason is not None and tool_calls_map:
                    log.info(f"偵測到模型輸出結束條件: {choice.finish_reason}，準備處理工具呼叫...")
                    
                    # 檢查是否為異常結束 (例如 length)，記錄警告但仍嘗試執行已有的工具
                    if choice.finish_reason == "length":
                        log.warning("⚠️ 模型因 Token 長度限制中斷，將執行目前已解析的工具。")

                    # 發出 assistant_tool_calls 事件
                    assistant_tool_calls = []
                    for idx, tc_data in sorted(tool_calls_map.items()):
                        raw_args = tc_data["arguments"] or "{}"
                        repaired_args = _validate_arguments_json(raw_args)
                        assistant_tool_calls.append({
                            "id": tc_data["id"] if tc_data["id"] else f"call_{idx}_{int(datetime.now().timestamp())}",
                            "type": "function",
                            "function": {
                                "name": tc_data["name"],
                                "arguments": repaired_args
                            }
                        })
                    
                    # ⚡ 準備執行工具：暫停監控
                    token_monitor.set_paused(True)

                    _had_tool_calls = True
                    yield {
                        "event_type": "assistant_tool_calls",
                        "tool_calls": assistant_tool_calls,
                        # K2 等模型在 tool turn 的 content 前後帶裸換行，先 strip 免得氣泡首行空白
                        "content": display_text.strip() or None,  # 乾淨文字（已去除思考鏈），避免污染對話歷史
                        "reasoning_content": _reasoning_accum,  # IFM 多輪回放用（tool turn 亦須回放）
                    }

                    # 逐一發出各工具呼叫事件，並加入詳細日誌
                    for list_pos, (idx, tc_data) in enumerate(sorted(tool_calls_map.items())):
                        raw_args = tc_data["arguments"] or "{}"
                        try:
                            args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            repaired = _repair_json(raw_args)
                            try:
                                args = json.loads(repaired)
                                log.warning(f"工具參數 JSON 修復成功: {raw_args[:100]}... → {str(args)[:100]}...")
                            except json.JSONDecodeError as e:
                                log.error(f"工具參數 JSON 解析失敗 (修復後仍失敗): {raw_args} | 錯誤: {e}")
                                yield {
                                    "event_type": "tool_call",
                                    "tool_id": assistant_tool_calls[list_pos]["id"],
                                    "tool_name": tc_data["name"],
                                    "arguments": {"__parse_error__": True, "raw": raw_args, "error_msg": str(e)}
                                }
                                continue

                        log.info(f"💎 [LLM] 發動工具呼叫: {tc_data['name']} | 參數數目: {len(args)}")
                        
                        yield {
                            "event_type": "tool_call",
                            "tool_id": assistant_tool_calls[list_pos]["id"],
                            "tool_name": tc_data["name"],
                            "arguments": args
                        }
                    
                    # 清空以防重複觸發
                    tool_calls_map = {}
                    streamed_text = ""

        finally:
            token_monitor.set_generating(False)
            token_monitor.set_paused(False)      # 確保退出時狀態正確
            token_monitor.set_vision_mode(False) # 重置模式

        # === 對話完成 ===
        import re as _re
        # 1. 先從已累積的顯示文字中去除殘留標籤（防止標籤洩漏）
        clean_text = display_text.strip()
        clean_text = _THINK_TAG_ONLY_RE.sub("", clean_text).strip()
        
        if force_abort:
            # 保留已生成的報告文字，僅在末尾附加中斷注記，避免整份輸出被丟棄。
            if _abort_reason == "repeat_loop":
                abort_note = "（系統偵測到疑似內容重複，已提前結束輸出。）"
            else:
                abort_note = "（AI 推理過長，系統已強制中斷以防資源耗盡。）"
            # 若完全沒有可保留的正文，才以完整警告取代
            if clean_text:
                clean_text = f"{clean_text}\n\n{abort_note}"
            else:
                clean_text = abort_note
            finish_reason = "stop"
        elif not clean_text and streamed_text:
            # 2. 如果沒東西（可能全部被過濾了），則嘗試從原始串流中提取有效回覆
            # 先嘗試移除整個思考區塊（含 ifm 全系）
            clean_text = re.sub(
                r'<(?:ifm\|)?think(?:_fast|_faster)?[^>]*>[\s\S]*?</(?:ifm\|)?think(?:_fast|_faster)?[^>]*>'
                r'|<thought[^>]*>[\s\S]*?</thought[^>]*>',
                "", streamed_text, flags=re.IGNORECASE).strip()
            if not clean_text:
                # 若移除後還是空的，嘗試取結束標籤之後的內容
                m = re.search(
                    r'</(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|</thought[^>]*>\s*([\s\S]+)',
                    streamed_text, flags=re.IGNORECASE)
                clean_text = m.group(1).strip() if m and m.lastindex else ""
            # 最後再清理一次殘留標籤
            clean_text = _THINK_TAG_ONLY_RE.sub("", clean_text).strip()
        
        # 截斷保護：若推理耗盡 token 卻沒結果，回傳給用戶明確提示
        if finish_reason == "length" and not clean_text:
            clean_text = "❌ 推理內容過長導致回答中斷。建議簡化問題或關閉 Thinking 模式。"
        
        # 兜底邏輯：如果完全沒文字 (可能只有思維鏈)，給予一個基本的狀態回傳
        if not clean_text and finish_reason == "stop":
            # 檢查是否有思維鏈文字，有的話從中提取一點摘要
            if streamed_text and _THINK_START_RE.search(streamed_text):
                clean_text = "💡 (模型已完成思維規劃，正準備執行下一步)"
            else:
                clean_text = "✅ 任務環節處理完畢。"
        
        if not clean_text and finish_reason == "length":
             clean_text = "❌ 推理內容過長（超過限制），請嘗試分段執行。"

        clean_text = fix_broken_markdown(clean_text)
        # 攔截上游串流把 4-byte emoji 切壞時產生的孤立 U+FFFD（避免污染存檔）
        clean_text = clean_text.replace("\ufffd", "")

        # ── 觀測：IFM 零工具輪＋文字形工具呼叫偵測（不自動執行，只記錄）──
        if provider == "ifm" and not _had_tool_calls:
            log.info(
                f"[LLM] IFM 無工具輪 | model={model} effort={reasoning_effort} "
                f"finish={finish_reason} 有正文={bool(clean_text)} thinking_len={_think_len}"
            )
        if provider == "ifm" and "<ifm|tool_call" in clean_text.lower():
            log.warning(f"[LLM] IFM 文字形工具呼叫未執行（僅記錄待查）：{clean_text[:300]}")

        # ── 截斷觀測 + 續寫訊號（Gemini 3.7/3.8 共用；conv_f55673f62cb2）──
        _truncated, _trunc_reason = _looks_truncated(clean_text, finish_reason)
        # length 有正文卻被當正常是最大誤報源，明確打 warning
        if _truncated or (finish_reason and str(finish_reason).lower() != "stop"
                          and str(finish_reason).lower() != "tool_calls"):
            log.warning(
                f"[LLM] 輸出疑似截斷 | provider={provider} model={model} "
                f"finish={finish_reason} trunc={_truncated} reason={_trunc_reason} "
                f"len={len(clean_text)} thinking={_think_len} "
                f"tools={len(tool_calls_map)} tail={clean_text[-80:]!r}"
            )
        else:
            log.info(
                f"[LLM] 輪結束 | provider={provider} model={model} "
                f"finish={finish_reason} len={len(clean_text)} thinking={_think_len}"
            )

        yield {
            "event_type": "done",
            "final_text": clean_text,
            "tool_calls_map": tool_calls_map,
            "finish_reason": finish_reason,
            "fallback_used": _fallback_used,
            "reasoning_content": _reasoning_accum,  # IFM 多輪回放用（"" 有效，不可刪）
            "truncated": _truncated,
            "truncated_reason": _trunc_reason,
        }

    except Exception as e:
        category = _classify_upstream_error(e, provider)
        err_info = ErrorInfo(category, str(e), source="llm_client",
                             context={"provider": provider, "model": model,
                                      "fallback_used": _fallback_used,
                                      "fallback_tried": _fallback_idx,
                                      "step": _transient_attempt})
        log.error(f"Realtime API 呼叫失敗 [{category}]（fallback_used={_fallback_used}）：{e}")
        yield {
            "event_type": "error",
            "error": str(e),
            "error_category": str(category),
            "error_info": err_info.to_dict(),
        }
