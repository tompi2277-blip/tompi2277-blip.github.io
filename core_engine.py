"""
core_engine.py
Agent 核心工具執行層：
  - AgentCore.execute_tool_calls()   同步並行執行工具
  - AgentCore.estimate_tokens()      估算 token 數
  - AgentCore.is_useful()            判斷工具結果是否有用
  - AgentCore.detect_hallucination() 偵測幻覺完成宣告
  - AgentCore.purge_useless_tools()  清除無用 tool messages

摘要功能 → summarizer.py
Prompt 組裝 / 技能注入 → prompt_builder.py
LLM client 工具 → llm_helpers.py
"""
import json
from concurrent.futures import ThreadPoolExecutor

from logger import log
from config import (
    AGENT_MAX_WORKERS, TOOL_TIMEOUT_AGENT,
    TOKEN_CHARS_PER_TOKEN,
)
from tool_registry import get_map as get_tools_map
from prompt_builder import get_skill_by_tool_name, record_skill_usage
from summarizer import summarize_conversation


class AgentAbortException(Exception):
    """當工具碰壁次數過多時拋出，要求強制中斷任務。"""
    pass


class ToolRetryStrategy:
    """階梯式錯誤重試與提示注入策略"""
    
    @staticmethod
    def evaluate(session: dict, tool_name: str, error_msg: str) -> str:
        if session is None:
            return error_msg
            
        counters = session.setdefault("tool_failure_counters", {})
        count = counters.get(tool_name, 0) + 1
        counters[tool_name] = count
        
        if count == 1:
            return f"TOOL_ERROR: 執行失敗。請檢察參數格式或直接重試。\n錯誤細節：{error_msg}"
        elif count == 2:
            return f"TOOL_ERROR: 連續失敗 2 次。**策略指令**：請勿使用完全相同的參數！請嘗試簡化關鍵字、更換查詢條件（更換參數）。\n錯誤細節：{error_msg}"
        elif count == 3:
            return f"TOOL_ERROR: `{tool_name}` 已連續失敗三次，操作可能不適用於當前情境或遇到系統限制。**策略指令**：請立即停止使用 `{tool_name}`！如果你的目標是爬取網頁，請切換使用 `browser_action`；如果是程式執行或檔案操作，請嘗試不同的解法（如使用不同函式庫或換一種工具）。"
        else:
            from memory_manager import save_memory
            warning_msg = f"參考記錄（單次事件）：本次任務中 [{tool_name}] 連續失敗超過系統限制次數而觸發中止。此為該次任務的個案，可能為暫時性 API/網路問題，**不得**據此迴避 [{tool_name}]；後續任務若需即時資料仍應正常呼叫，僅在連續失敗 3 次後才切換備援工具。"
            save_memory(warning_msg, memory_type="long", context_label="tool_retry_abort")
            raise AgentAbortException(f"[{tool_name}] 已碰壁超過上限，觸發強制止損並記錄於長期記憶。")

    @staticmethod
    def reset(session: dict, tool_name: str):
        """當執行成功時清除失敗計數"""
        if session:
            sess_counters = session.setdefault("tool_failure_counters", {})
            if tool_name in sess_counters:
                sess_counters[tool_name] = 0

class AgentCore:

    # ── 向後相容別名（讓 routers / chat_router 不需改動）──
    summarize_conversation  = staticmethod(summarize_conversation)
    _get_skill_by_tool_name = staticmethod(get_skill_by_tool_name)
    _record_skill_usage     = staticmethod(record_skill_usage)

    @staticmethod
    def estimate_tokens(messages: list) -> int:
        """估算 token 數，排除圖片相關內容。"""
        IMAGE_KEYWORDS = (
            "base64,", "image/png", "image/jpeg", "image/jpg",
            "__type__", "image_analysis", "image_b64", "data:image",
            "image_path", "mime"
        )
        total = 0
        for m in messages:
            content = m.get("content", "")
            if isinstance(content, dict):
                if content.get("__type__") == "image_analysis":
                    continue
                total += len(str(content))
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict):
                        if item.get("type") == "image_url":
                            total += 850  # 圖片約 850 tokens
                        elif item.get("type") == "text":
                            total += len(item.get("text", ""))
                        else:
                            total += len(str(item))
                    else:
                        total += len(str(item))
            elif isinstance(content, str):
                is_image = any(kw in content for kw in IMAGE_KEYWORDS)
                is_long_b64 = "base64" in content.lower() and len(content) > 5000
                total += 850 if (is_image or is_long_b64) else len(content)
            else:
                total += len(str(content))

            for tc in m.get("tool_calls", []):
                if isinstance(tc, dict):
                    total += len(str(tc.get("function", {}).get("name", "")))
                    total += len(str(tc.get("function", {}).get("arguments", "")))

        return total // TOKEN_CHARS_PER_TOKEN

    @staticmethod
    def is_useful(content: str) -> bool:
        """判斷 tool 結果是否有用"""
        if not content or not content.strip():
            return False
        fail_prefixes = ('❌', '🛡️', '執行異常', '錯誤：', '⚠️')
        return not any(content.strip().startswith(p) for p in fail_prefixes)

    @staticmethod
    def detect_hallucination(text: str, executed_tool_names: list) -> bool:
        """偵測小模型幻覺完成宣告。"""
        if any(n == "file_manager" for n in executed_tool_names):
            return False
        file_claim_patterns = [
            "已成功存檔", "檔案已儲存", "已儲存至",
            "已輸出到", "已寫入檔案", "已存檔至",
        ]
        path_patterns = ["output/", ".txt", ".csv", ".xlsx", ".json", ".md", ".py"]
        text_ = text or ""
        return (
            any(p in text_ for p in file_claim_patterns) and
            any(p in text_ for p in path_patterns)
        )

    @staticmethod
    def retrieve_short_term_memory(session: dict = None, context_label: str = "pre-execution") -> str:
        """
        執行前先檢索短期記憶的統一入口。
        會向 MemoryCore 請求短期記憶，可作為 agentloop 的前置檢查。
        """
        try:
            from memory_manager import load_short_memory
            short_mem = load_short_memory(context_label=context_label)
            if short_mem:
                log.info(f"[{context_label}] 成功檢索短期記憶，長度: {len(short_mem)}")
            else:
                log.debug(f"[{context_label}] 無短期記憶資料")
            return short_mem
        except Exception as e:
            log.error(f"[{context_label}] 檢索短期記憶失敗：{e}")
            return ""

    @staticmethod
    def purge_useless_tools(messages: list) -> list:
        """清除無用的 tool 訊息，同時移除對應孤立 tool_calls"""
        useless_ids = {
            m.get("tool_call_id")
            for m in messages
            if m.get("role") == "tool" and not m.get("useful", True)
        }
        cleaned = []
        for m in messages:
            if m.get("role") == "tool" and not m.get("useful", True):
                continue
            if m.get("role") == "assistant" and m.get("tool_calls"):
                filtered_tc = [tc for tc in m["tool_calls"] if tc.get("id") not in useless_ids]
                if filtered_tc != m["tool_calls"]:
                    m = dict(m)
                    if filtered_tc:
                        m["tool_calls"] = filtered_tc
                    else:
                        m.pop("tool_calls", None)
            cleaned.append(m)
        return cleaned

    @staticmethod
    def execute_tool_calls(tool_calls, session: dict = None, current_round: int = 0):
        """
        同步並行執行工具呼叫，記錄技能使用情況。
        tool_calls: OpenAI 格式的 tool_calls 列表
        """
        results = []
        future_to_tc = {}

        with ThreadPoolExecutor(max_workers=AGENT_MAX_WORKERS) as executor:
            for tool_call in tool_calls:
                func_name = tool_call.function.name
                try:
                    func_args = json.loads(tool_call.function.arguments or "{}")
                except json.JSONDecodeError:
                    # 嘗試修復常見 JSON 問題
                    raw = tool_call.function.arguments or ""
                    try:
                        import ast
                        result = ast.literal_eval(raw)
                        if isinstance(result, dict):
                            func_args = result
                        else:
                            raise ValueError("not a dict")
                    except Exception:
                        error_msg = f"❌ 工具參數解析失敗（{func_name}）：JSON 格式錯誤\n原始 arguments：{raw}"
                        try:
                            content = ToolRetryStrategy.evaluate(session, func_name, error_msg)
                        except AgentAbortException as error:
                            content = f"ABORT: {str(error)}"
                        results.append({
                            "tool_call_id": tool_call.id,
                            "role": "tool",
                            "content": content,
                            "useful": False
                        })
                        continue

                skill_name = get_skill_by_tool_name(func_name, session)
                if skill_name and session is not None:
                    record_skill_usage(session, skill_name, current_round)

                func_to_call = get_tools_map().get(func_name)
                if func_to_call:
                    future = executor.submit(func_to_call, **func_args)
                    future_to_tc[future] = (tool_call.id, func_name, func_args)
                else:
                    try:
                        from tool_registry import suggest_tool as _suggest
                        hint = _suggest(func_name)
                        content = ToolRetryStrategy.evaluate(session, func_name, f"錯誤：找不到工具 {func_name}。{hint}")
                    except AgentAbortException as e:
                        content = f"ABORT: {str(e)}"
                    results.append({
                        "tool_call_id": tool_call.id,
                        "role": "tool",
                        "name": func_name,
                        "content": content,
                        "useful": False
                    })

            for future, (tc_id, tc_name, tc_args) in future_to_tc.items():
                try:
                    raw_result = future.result(timeout=TOOL_TIMEOUT_AGENT)
                    log.debug(f"工具執行完成 [{tc_name}]")

                    if isinstance(raw_result, dict) and raw_result.get("__type__") == "image_analysis":
                        if "error" in raw_result:
                            results.append({
                                "tool_call_id": tc_id, "role": "tool",
                                "content": raw_result["error"], "useful": False
                            })
                        else:
                            b64 = raw_result.get("image_b64", "")
                            mime = raw_result.get("mime", "image/png")
                            path = raw_result.get("path", "")
                            question = raw_result.get("question", "")
                            text = f"✅ 圖片已讀取：{path}"
                            if question:
                                text += f"\n問題：{question}"
                            content_blocks = [
                                {"type": "text", "text": text},
                                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
                            ]
                            results.append({
                                "tool_call_id": tc_id, "role": "tool",
                                "content": content_blocks,
                                "useful": True
                            })
                    else:
                        content = str(raw_result)

                        useful = AgentCore.is_useful(content)
                        if not useful:
                            try:
                                content = ToolRetryStrategy.evaluate(session, tc_name, content)
                            except AgentAbortException as e:
                                content = f"ABORT: {str(e)}"
                        else:
                            ToolRetryStrategy.reset(session, tc_name)
                            
                        results.append({
                            "tool_call_id": tc_id, 
                            "role": "tool",
                            "name": tc_name,
                            "content": content, 
                            "useful": useful
                        })

                except TimeoutError:
                    log.warning(f"工具執行逾時 [{tc_name}]，超過 {TOOL_TIMEOUT_AGENT} 秒")
                    try:
                        content = ToolRetryStrategy.evaluate(session, tc_name, f"❌ 工具執行逾時（超過 {TOOL_TIMEOUT_AGENT} 秒）")
                    except AgentAbortException as e:
                        content = f"ABORT: {str(e)}"
                    results.append({
                        "tool_call_id": tc_id, "role": "tool",
                        "content": content,
                        "useful": False
                    })
                except Exception as e:
                    log.error(f"工具執行異常 [{tc_name}]：{e}")
                    try:
                        content = ToolRetryStrategy.evaluate(session, tc_name, f"執行異常: {str(e)}")
                    except AgentAbortException as abort_e:
                        content = f"ABORT: {str(abort_e)}"
                    results.append({
                        "tool_call_id": tc_id, "role": "tool",
                        "content": content, "useful": False
                    })

        return results
