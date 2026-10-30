"""
MCP 工具執行層 - 接收 tool_call event，執行工具，回傳結果
支持工具統計、效能監控、版本管理、結構化錯誤分類
"""
import json
import time
import asyncio
import inspect
import traceback
from collections import defaultdict
from datetime import datetime
from typing import Optional

from logger import log
from tool_registry import get_map as get_tools_map
from config import LOG_TOOL_CALL_PARAMETERS, TOOL_OUTPUT_MAX_CHARS
from error_types import ErrorCategory, ErrorInfo, ToolResult


def _image_to_content_blocks(result: dict) -> list:
    """將 image_analysis 結果轉為 OpenAI multimodal content blocks。"""
    b64 = result.get("image_b64", "")
    mime = result.get("mime", "image/png")
    path = result.get("path", "")
    question = result.get("question", "")
    text = f"✅ 圖片已讀取：{path}"
    if question:
        text += f"\n問題：{question}"
    return [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ]


def _classify_tool_error(tool_name: str, exc: Exception, elapsed: float) -> ErrorInfo:
    """將工具執行異常分類為結構化錯誤資訊。"""
    exc_name = type(exc).__name__
    exc_str = str(exc)

    if isinstance(exc, asyncio.TimeoutError):
        return ErrorInfo(ErrorCategory.TOOL_TIMEOUT, f"工具逾時: {exc_str}",
                         source="mcp_tool_executor", context={"tool": tool_name, "elapsed": elapsed})
    if isinstance(exc, PermissionError):
        return ErrorInfo(ErrorCategory.PERMISSION_DENIED, f"權限不足: {exc_str}",
                         source="mcp_tool_executor", context={"tool": tool_name})
    if isinstance(exc, FileNotFoundError):
        return ErrorInfo(ErrorCategory.TOOL_EXEC_ERROR, f"檔案不存在: {exc_str}",
                         source="mcp_tool_executor", context={"tool": tool_name})
    if isinstance(exc, (TypeError, ValueError)):
        return ErrorInfo(ErrorCategory.TOOL_BAD_ARGS, f"參數錯誤: {exc_str}",
                         source="mcp_tool_executor", context={"tool": tool_name})
    if "timeout" in exc_name.lower():
        return ErrorInfo(ErrorCategory.TOOL_TIMEOUT, f"工具逾時: {exc_str}",
                         source="mcp_tool_executor", context={"tool": tool_name, "elapsed": elapsed})

    return ErrorInfo(ErrorCategory.TOOL_EXEC_ERROR, f"{exc_name}: {exc_str}",
                     source="mcp_tool_executor", context={"tool": tool_name, "elapsed": elapsed})


class ToolExecutor:
    """MCP 工具執行引擎 - 帶統計、錯誤分類、版本管理"""

    _global_stats = defaultdict(lambda: {
        "count": 0, "success": 0, "total_time": 0.0, "errors": 0, "avg_time": 0.0,
    })
    _error_stats = defaultdict(int)  # {error_category_name: count}
    _skill_versions = {}

    @staticmethod
    async def execute_tool(tool_name: str, arguments: dict, session_id: str = None) -> str:
        """[Legacy] 執行單個工具，回傳字串結果（向後相容）。
        
        新程式請使用 execute_tool_structured() 取得結構化 ToolResult。
        """
        result = await ToolExecutor.execute_tool_structured(tool_name, arguments, session_id)
        return result.to_llm_text()

    @staticmethod
    async def execute_tool_structured(tool_name: str, arguments: dict,
                                       session_id: str = None) -> ToolResult:
        """[Async] 執行單個工具，回傳結構化 ToolResult。"""
        func = get_tools_map().get(tool_name)
        if not func:
            ToolExecutor._record_stat(tool_name, False, 0.0)
            try:
                from tool_registry import suggest_tool as _suggest
                hint = _suggest(tool_name)
            except Exception:
                hint = ""
            msg = f"找不到工具：{tool_name}。{hint}" if hint else f"找不到工具：{tool_name}"
            return ToolResult(
                ok=False, tool=tool_name,
                error=ErrorInfo(ErrorCategory.TOOL_NOT_FOUND, msg,
                                source="mcp_tool_executor"),
                summary=f"❌ {msg}",
            )

        if arguments.get("__parse_error__"):
            raw = arguments.get("raw", "")[:500]
            err_msg = arguments.get("error_msg", "")
            ToolExecutor._record_stat(tool_name, False, 0.0)
            return ToolResult(
                ok=False, tool=tool_name,
                error=ErrorInfo(ErrorCategory.TOOL_BAD_ARGS,
                                f"工具參數解析失敗：{err_msg}",
                                source="mcp_tool_executor",
                                context={"raw": raw}),
                summary=f"❌ 工具參數解析失敗（{tool_name}）：LLM 回傳格式損壞\n原始參數：{raw}\n錯誤：{err_msg}",
            )

        start = time.time()
        success = False
        try:
            if LOG_TOOL_CALL_PARAMETERS:
                log.info(f"[Tool] 執行 [{tool_name}] | 參數：{json.dumps(arguments, ensure_ascii=False)}")
            else:
                log.info(f"[Tool] 執行 [{tool_name}]")

            if inspect.iscoroutinefunction(func):
                result = await func(**arguments)
            else:
                result = await asyncio.to_thread(func, **arguments)

            elapsed = time.time() - start
            success = True

            if isinstance(result, dict) and result.get("__type__") == "image_analysis":
                content_blocks = _image_to_content_blocks(result)
                log.info(f"[Tool] 完成 [{tool_name}] | {elapsed:.2f}s | 圖片格式")
                tr = ToolResult(
                    ok=True, tool=tool_name, data=content_blocks,
                    summary=content_blocks[0]["text"] if content_blocks else "",
                    elapsed=elapsed,
                )
                ToolExecutor._record_stat(tool_name, True, elapsed)
                return tr

            if isinstance(result, dict):
                result_str = json.dumps(result, ensure_ascii=False, indent=2)
            else:
                result_str = str(result)

            log.info(f"[Tool] 完成 [{tool_name}] | {elapsed:.2f}s | {len(result_str)} chars")

            # 全域輸出上限：防止單筆工具輸出過大直接爆掉 context
            if len(result_str) > TOOL_OUTPUT_MAX_CHARS:
                full_len = len(result_str)
                result_str = result_str[:TOOL_OUTPUT_MAX_CHARS] + (
                    f"\n...⚠️ 輸出已截斷（全長 {full_len} 字元，僅顯示前 {TOOL_OUTPUT_MAX_CHARS} 字元）。"
                    f"若為大型檔案讀取，請使用分頁/選欄參數，或改用 run_python 進行分析。"
                )
                log.info(f"[Tool] 輸出截斷 [{tool_name}]：{full_len} -> {TOOL_OUTPUT_MAX_CHARS} chars")

            if not result_str.strip():
                ToolExecutor._record_stat(tool_name, False, elapsed)
                return ToolResult(
                    ok=False, tool=tool_name,
                    error=ErrorInfo(ErrorCategory.TOOL_EMPTY_RESULT, "工具回傳空結果",
                                    source="mcp_tool_executor",
                                    context={"tool": tool_name}),
                    summary=f"❌ 工具 [{tool_name}] 回傳空結果",
                    elapsed=elapsed,
                )

            ToolExecutor._record_stat(tool_name, True, elapsed)
            return ToolResult(ok=True, tool=tool_name, data=result, summary=result_str, elapsed=elapsed)

        except Exception as e:
            elapsed = time.time() - start
            err_info = _classify_tool_error(tool_name, e, elapsed)
            log.error(f"[Tool] 異常 [{tool_name}]：{err_info}")
            ToolExecutor._error_stats[str(err_info.category)] += 1
            ToolExecutor._record_stat(tool_name, False, elapsed)
            return ToolResult(
                ok=False, tool=tool_name,
                error=err_info,
                summary=f"❌ [Tool] 執行異常 [{tool_name}]：{e} | 耗時：{elapsed:.2f}s",
                elapsed=elapsed,
            )

    @staticmethod
    def _record_stat(tool_name: str, success: bool, elapsed: float):
        stat = ToolExecutor._global_stats[tool_name]
        stat["count"] += 1
        if success:
            stat["success"] += 1
        else:
            stat["errors"] += 1
        stat["total_time"] += elapsed
        stat["avg_time"] = stat["total_time"] / max(stat["count"], 1)

    @staticmethod
    async def execute_tool_calls(tool_calls: list, session_id: str = None) -> list:
        """執行多個工具呼叫（循序），回傳 LLM messages 格式。"""
        results = []
        for tool_call in tool_calls:
            tool_id = tool_call.get("id", "")
            func_name = tool_call.get("function", {}).get("name", "")

            try:
                raw_args = tool_call.get("function", {}).get("arguments", "{}")
                if isinstance(raw_args, str):
                    func_args = json.loads(raw_args)
                else:
                    func_args = raw_args
            except json.JSONDecodeError as e:
                err_info = ErrorInfo(ErrorCategory.TOOL_BAD_ARGS, f"參數 JSON 解析失敗：{e}",
                                     source="mcp_tool_executor",
                                     context={"tool": func_name, "raw_args": raw_args[:200]})
                results.append({
                    "tool_call_id": tool_id,
                    "role": "tool",
                    "content": err_info.message
                })
                continue

            tool_result = await ToolExecutor.execute_tool_structured(func_name, func_args, session_id)

            results.append({
                "tool_call_id": tool_id,
                "role": "tool",
                "content": tool_result.to_llm_text()
            })

        return results

    @staticmethod
    def get_stats() -> dict:
        stats = {}
        for name, stat in ToolExecutor._global_stats.items():
            stats[name] = {
                "count": stat["count"], "success": stat["success"],
                "errors": stat["errors"],
                "success_rate": (stat["success"] / max(stat["count"], 1) * 100),
                "avg_time": round(stat["avg_time"], 3),
                "total_time": round(stat["total_time"], 3),
            }
        return stats

    @staticmethod
    def get_error_stats() -> dict:
        return dict(ToolExecutor._error_stats)

    @staticmethod
    def reset_stats():
        ToolExecutor._global_stats.clear()
        ToolExecutor._error_stats.clear()

    @staticmethod
    def register_skill_version(skill_name: str, version: str, metadata: dict = None):
        ToolExecutor._skill_versions[skill_name] = {
            "version": version,
            "updated": datetime.now().isoformat(),
            "metadata": metadata or {}
        }

    @staticmethod
    def get_skill_versions() -> dict:
        return ToolExecutor._skill_versions
