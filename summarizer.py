"""
summarizer.py
LLM 輔助摘要功能：
  - summarize_webpage()   網頁內容壓縮
  - summarize_search()    搜尋結果壓縮
  - summarize_conversation()  對話歷史壓縮（非同步）
"""
import json
import asyncio
import re as _re

from logger import log
from config import (
    SUMMARY_WEBPAGE_INPUT_LIMIT, SUMMARY_WEBPAGE_MAX_TOKENS, SUMMARY_WEBPAGE_FALLBACK_LEN,
    SUMMARY_CONV_TRUNCATE_LEN, SUMMARY_CONV_MAX_TOKENS,
)
from llm_helpers import (
    is_think_model, strip_think_blocks,
    get_sync_client, resolve_model_name, build_completion_kwargs,
)
from providers import (
    get_sync_client as _provider_sync_client,
    resolve_model, get_fallback_chain, get_system_provider,
    mark_quota_blocked,
)


def _is_quota_exhausted_text(err_text: str) -> bool:
    """P2: 與 llm_client 同規則的輕量配額判別（避免循環 import）。"""
    t = err_text.lower()
    return any(m in t for m in (
        "generaterequestsperday",
        "generate_content_free_tier_requests",
        "freetier",
        "quota exceeded for metric",
        "quotavalue",
    )) and ("429" in t or "quota" in t or "exhausted" in t)


def _extract_retry_delay_text(err_text: str) -> float | None:
    """P2: 從錯誤文字解析 'Please retry in Xs' / retryDelay（同 llm_client 邏輯）。"""
    m = _re.search(r"retry in\s+(\d+(?:\.\d+)?)\s*s", err_text, _re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except (TypeError, ValueError):
            pass
    m = _re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)\s*s", err_text, _re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except (TypeError, ValueError):
            pass
    return None


def _mark_quota_if_exhausted(provider: str, model: str, err: Exception) -> None:
    """P2: summarizer 撞到配額也記一筆斷路器，讓主鏈路感知。"""
    try:
        if _is_quota_exhausted_text(str(err)):
            mark_quota_blocked(provider, model, _extract_retry_delay_text(str(err)))
    except Exception:
        pass


def _try_sync_llm(prompt: list, model: str, provider: str, max_tokens: int) -> str | None:
    """嘗試同步 LLM 呼叫，成功回傳結果，失敗回傳 None"""
    try:
        response = _provider_sync_client(provider).chat.completions.create(
            model=model,
            messages=prompt,
            max_tokens=max_tokens,
            **build_completion_kwargs(model, provider=provider)
        )
        raw = response.choices[0].message.content or ""
        return strip_think_blocks(raw) if is_think_model(model) else raw
    except Exception as e:
        _mark_quota_if_exhausted(provider, model, e)
        return None


def summarize_webpage(content: str, model_name: str = None, provider: str = None) -> str:
    """把網頁原文壓縮成結構式摘要（含降級鏈 fallback）"""
    _provider = provider or get_system_provider()
    prompt = [
        {"role": "system", "content": (
            "你是資料萃取助手。請將以下網頁內容整理成結構式摘要，格式如下：\n"
            "來源：（網站名稱）\n"
            "重點：（最重要的 1~2 句話）\n"
            "數據：（所有具體數字、價格、日期、人名）\n"
            "結論：（一句話總結）\n\n"
            "字數限制 150 字以內。沒有的欄位直接省略。"
        )},
        {"role": "user", "content": content[:SUMMARY_WEBPAGE_INPUT_LIMIT]}
    ]
    mdl = resolve_model(_provider, model_name)
    max_tok = 2048 if is_think_model(mdl) else SUMMARY_WEBPAGE_MAX_TOKENS

    result = _try_sync_llm(prompt, mdl, _provider, max_tok)
    if result is not None:
        return result if result.strip() else content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"

    # 降級嘗試
    for fb_prov, fb_model, fb_label in get_fallback_chain(_provider, mdl):
        fb_max_tok = 2048 if is_think_model(fb_model) else SUMMARY_WEBPAGE_MAX_TOKENS
        result = _try_sync_llm(prompt, fb_model, fb_prov, fb_max_tok)
        if result is not None:
            log.warning(f"Summarizer 降級（webpage）：{_provider}/{mdl} → {fb_prov}/{fb_model} ({fb_label})")
            return result if result.strip() else content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"

    return content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"


def summarize_search(content: str, model_name: str = None, provider: str = None) -> str:
    """把 web_search 結果壓縮成結構式摘要，強制保留每條來源的原始 URL"""
    _provider = provider or get_system_provider()
    prompt = [
        {"role": "system", "content": (
            "你是資料萃取助手。請將以下搜尋結果整理成結構式摘要，格式如下：\n"
            "搜尋結果摘要：\n"
            "- 來源1：重點一句話、關鍵數字｜URL: <原始網址>\n"
            "- 來源2：重點一句話、關鍵數字｜URL: <原始網址>\n"
            "- 來源3：重點一句話、關鍵數字｜URL: <原始網址>\n\n"
            "【重要】每條來源的原始 URL 必須完整保留，禁止省略或縮短。\n"
            "若搜尋結果沒有 URL，則標記為「URL: 無」。\n"
            "字數限制 200 字以內（URL 不計入字數）。"
        )},
        {"role": "user", "content": content[:SUMMARY_WEBPAGE_INPUT_LIMIT]}
    ]
    mdl = resolve_model(_provider, model_name)
    max_tok = 2048 if is_think_model(mdl) else SUMMARY_WEBPAGE_MAX_TOKENS

    result = _try_sync_llm(prompt, mdl, _provider, max_tok)
    if result is not None:
        return result if result.strip() else content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"

    for fb_prov, fb_model, fb_label in get_fallback_chain(_provider, mdl):
        fb_max_tok = 2048 if is_think_model(fb_model) else SUMMARY_WEBPAGE_MAX_TOKENS
        result = _try_sync_llm(prompt, fb_model, fb_prov, fb_max_tok)
        if result is not None:
            log.warning(f"Summarizer 降級（search）：{_provider}/{mdl} → {fb_prov}/{fb_model} ({fb_label})")
            return result if result.strip() else content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"

    return content[:SUMMARY_WEBPAGE_FALLBACK_LEN] + "...(摘要失敗，僅保留前段)"


def validate_paths(content: str) -> tuple[str, list[str]]:
    """
    路徑完整性驗證與修復。
    檢查 output/、uploads/ 等關鍵路徑是否被截斷，並嘗試修復。
    
    Args:
        content: 原始內容字串
        
    Returns:
        (修復後內容，修復記錄列表)
    """
    repaired = content
    repair_log = []
    
    # 危险模式：可能被截斷的路徑特徵
    dangerous_patterns = [
        r"(output|uploads)/[^'\"`]+\.{1,}",      # output/ 或 uploads/ 路徑被截斷 (...)
        r"https://[^'\"`]*key=\w{3}\.{1,}",  # API key 被截斷 (...)
    ]
    
    for pattern in dangerous_patterns:
        matches = list(_re.finditer(pattern, repaired))
        if not matches:
            continue
            
        for match in reversed(matches):
            segment = match.group()
            start = match.start()
            
            # 嘗試修復：移除截斷符號，檢查是否完整
            cleaned = _re.sub(r'\.{1,}\s*$', '', segment)
            
            if not cleaned.endswith(('...', '...')):
                repaired = repaired.replace(segment, cleaned, 1)
                repair_log.append(f"修復截斷路徑：{segment} -> {cleaned}")
    
    return repaired, repair_log

async def summarize_conversation(
    messages: list,
    model_config: dict = None,
    extra_context: str = None,
) -> str | None:
    """
    對話壓縮機制（非同步）：
    - 保留 user/assistant/tool 交錯排列，剔除 system 訊息
    - assistant 超長內容截短
    - 推理模型：剔除 <think> 區塊、加 /no_think、調高 max_tokens
    回傳壓縮摘要字串，失敗回傳 None。
    """
    if model_config is None:
        model_config = {}

    _provider        = model_config.get("provider") or "local"
    model_name       = model_config.get("model_name")
    reasoning_effort = model_config.get("reasoning_effort")
    thinking_enabled = model_config.get("thinking_enabled", False)

    # ── 保留含重要數字的 tool 結果 ──
    important_tool_results = []
    if extra_context:
        important_tool_results.append(f"[重要補充上下文]\n{extra_context}")

    # ── 整理待壓縮內容 (第一遍：收集核心數據) ──
    for m in messages:
        if m.get("role") != "tool":
            continue
        c = m.get("content", "")
        # 檢查是否有數字且內容足夠長，判定為重要數據
        if _re.search(r"[\d]+\.?\d*[%°,]?", str(c)) and len(str(c)) > 20:
            snippet = str(c)[:200].replace("\n", " ")
            important_tool_results.append(f"[工具數據] {snippet}")

    # ── 整理待壓縮內容 (第二遍：處理角色和截斷) ──
    to_summarize = []
    for m in messages:
        role    = m.get("role")
        content = m.get("content", "")
        if not content or role not in ("user", "assistant", "tool"):
            continue

        processed_content = str(content)
        
        # A. 處理 Assistant 角色：清除 <think> 和截斷長度
        if role == "assistant":
            temp_content = content
            if thinking_enabled:
                temp_content = _re.sub(
                    r"<think>[\s\S]*?</think>", "", str(temp_content), flags=_re.IGNORECASE
                ).strip()
            
            # 內容截短邏輯
            if len(temp_content) > SUMMARY_CONV_TRUNCATE_LEN:
                processed_content = temp_content[:SUMMARY_CONV_TRUNCATE_LEN] + "...(略)"
            else:
                processed_content = temp_content

        # B. 處理 Tool 結果：數據截斷和路徑修復
        elif role == "tool":
            temp_content = content
            max_detail = 200 # 設定一個適當的上下文長度限制
            if len(temp_content) > max_detail:
                processed_content = temp_content[:max_detail//2] + " ... [中間略] ... " + temp_content[-max_detail//2:]
            else:
                processed_content = temp_content

        # C. 統一執行路徑完整性驗證與修復 (適用於所有角色)
        try:
             # 此處統一執行修復，並將結果記錄下來
            processed_content, repair_log = validate_paths(processed_content)
            if repair_log:
                extra_context = (extra_context or "") + "\n" + "\n".join(repair_log)
        except Exception as e:
            log.debug(f"[Summarizer] validate_paths 修復失敗，保留原始內容: {e}")  # 如果修復過程出錯，至少保留原始內容
            pass 

        to_summarize.append({"role": role, "content": processed_content})


    if important_tool_results:
        # 將所有重要數據集合到一個單獨的 'system' 消息中
        to_summarize.append({
            "role": "system",
            "content": "【核心數據補強】遺忘前必須記住的數據：\n" + "\n".join(important_tool_results)
        })

    # ── 組裝 prompt ──
    no_think_prefix = "/no_think\n" if thinking_enabled else ""
    summary_prompt = [
        {"role": "system", "content": (
            f"{no_think_prefix}"
            "你是資深任務協調官。請將下述執行過程壓縮為一份「任務狀態報告 (Mission Status Report)」，作為後續執行背景。規則如下：\n"
            "1. 🎯【目前核心目標】：用一句話描述當前最終任務。\n"
            "2. ✅【已確認的關鍵事實/數據】：列出所有已獲取的數據、路徑、URL等具體資訊。禁止描述工具調用過程。\n"
            "3. ⏳【接下來的具體步驟】：條列緊接在後要執行的 2-3 個動作。\n"
            "   - **【防迴路機制】**：若同一種工具（如 web_search）已執行多次且已獲得多個結果，請「禁止」在具體步驟中再次建議執行該工具。應轉向「內容擷取 (fetch_webpage)」或「彙整分析」。\n"
            "4. ⚠️【注意事項】：避免重複的坑、或提醒 AI 已進入哪個執行階段。            "
            "【截斷優先級規則】\n"
            "1. **最高優先級**：路徑（output/、uploads/）、URL、API Key - 禁止截斷\n"
            "2. **高優先級**：數字、日期、錯誤碼、狀態代碼\n"
            "3. **中優先級**：人名、網站名稱、文件標題\n"
            "4. **低優先級**：冗長描述、解釋性文字\n"
            "**若字數不足，請優先保留高優先級內容！**\n\n"
            "【重要提醒】這份報告是給下一階段的你參考用的背景資訊。若目前資訊已足以回答或推進，應直接在步驟 3 中建議進入結案或深度分析。下一階段你應作為「執行者」直接行動，嚴禁重複說明計畫。"
        )},
        {"role": "user", "content": json.dumps(to_summarize, ensure_ascii=False)}
    ]

    # ── 呼叫 LLM（含降級鏈 fallback）──
    curr_model      = resolve_model(_provider, model_name)
    model_is_think  = thinking_enabled or is_think_model(curr_model)
    max_tok         = 4096 if model_is_think else SUMMARY_CONV_MAX_TOKENS

    def _sync_call(pvd, mdl, mtok):
        return _provider_sync_client(pvd).chat.completions.create(
            model=mdl,
            messages=summary_prompt,
            max_tokens=mtok,
            **build_completion_kwargs(mdl, reasoning_effort, provider=pvd)
        )

    # 嘗試主模型
    try:
        response = await asyncio.to_thread(_sync_call, _provider, curr_model, max_tok)
        raw    = response.choices[0].message.content or ""
        result = strip_think_blocks(raw) if model_is_think else raw
        if not result:
            log.warning("摘要生成為空（推理 token 耗盡？），嘗試降級...")
        else:
            return result
    except Exception as e:
        _mark_quota_if_exhausted(_provider, curr_model, e)
        log.warning(f"摘要生成失敗（{_provider}/{curr_model}）：{e}，嘗試降級...")

    # 降級嘗試
    for fb_prov, fb_model, fb_label in get_fallback_chain(_provider, curr_model):
        fb_think = thinking_enabled or is_think_model(fb_model)
        fb_max_tok = 4096 if fb_think else SUMMARY_CONV_MAX_TOKENS
        try:
            response = await asyncio.to_thread(_sync_call, fb_prov, fb_model, fb_max_tok)
            raw    = response.choices[0].message.content or ""
            result = strip_think_blocks(raw) if fb_think else raw
            if result:
                log.warning(f"Summarizer 降級（conversation）：{_provider}/{curr_model} → {fb_prov}/{fb_model} ({fb_label})")
                return result
        except Exception as e2:
            _mark_quota_if_exhausted(fb_prov, fb_model, e2)
            log.warning(f"降級模型也失敗（{fb_prov}/{fb_model}）：{e2}")
            continue

    log.error("摘要生成全部失敗（主模型與降級模型均失敗），回傳 None")
    return None

