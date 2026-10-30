"""
Tool Registry - 統一管理本地工具與外部 MCP server 工具

職責：
  - 持有本地 TOOLS_MAP / TOOLS_SCHEMA（從 tools/ 搬來）
  - 支援動態掛載 / 卸載 MCP server 工具
  - 提供統一的 get_map() / get_schema() 給 app.py、core_engine、tool_executor 使用
"""
from __future__ import annotations
import asyncio
from typing import Callable
from logger import log

# ── 從原有 tools/ 載入本地工具 ──────────────────────────────────
from tools import TOOLS_MAP as _LOCAL_MAP, TOOLS_SCHEMA as _LOCAL_SCHEMA
from config import LOG_SKIP_DUPLICATE_TOOLS

# ── 內部狀態 ────────────────────────────────────────────────────
# 本地工具（永遠存在，不可被移除）
_local_map:    dict[str, Callable] = dict(_LOCAL_MAP)
_local_schema: list[dict]          = list(_LOCAL_SCHEMA)

# MCP server 動態工具（key = server_name）
_mcp_map:    dict[str, dict[str, Callable]] = {}   # {server_name: {tool_name: fn}}
_mcp_schema: dict[str, list[dict]]          = {}   # {server_name: [schema, ...]}


# ── 對外 API ────────────────────────────────────────────────────

def get_map() -> dict[str, Callable]:
    """回傳合併後的工具 map（本地 + 所有已掛載 MCP）"""
    merged = dict(_local_map)
    for tools in _mcp_map.values():
        merged.update(tools)
    return merged


def get_schema() -> list[dict]:
    """回傳合併後的工具 schema（本地 + 所有已掛載 MCP），同名工具本地優先，自動去重"""
    merged = list(_local_schema)
    for schemas in _mcp_schema.values():
        merged.extend(schemas)

    seen: set[str] = set()
    deduped: list[dict] = []
    for tool in merged:
        name = tool.get("function", {}).get("name", "")
        if name and name not in seen:
            seen.add(name)
            deduped.append(tool)
        elif name in seen:
            if LOG_SKIP_DUPLICATE_TOOLS:
                log.debug(f"[Registry] 跳過重複工具：{name}")
            pass  # 同名工具本地優先，自動去重，不需重複記錄

    return deduped


def list_servers() -> list[str]:
    """列出目前已掛載的 MCP server 名稱"""
    return list(_mcp_map.keys())


def get_tool(name: str) -> Callable | None:
    """取得單一工具函式（找不到回傳 None）"""
    return get_map().get(name)


# 舊 skill 工具名 → 真實工具名的糾錯對應（conv_5d7bdbc59f34 回歸）
TOOL_NAME_HINTS: dict[str, str] = {
    "bash": "本系統無 bash，請改用 run_python(code='...') / run_python_file(filepath='...') / file_manager",
    "python_execution": "python_execution 已更名為 run_python，請改呼叫 run_python(code='...')",
    "python": "請改呼叫 run_python(code='...')",
    "shell": "本系統無 shell，請改用 run_python / run_python_file / file_manager",
    "exec": "請改呼叫 run_python(code='...')",
}


def suggest_tool(name: str) -> str:
    """對不存在的工具名回傳 did-you-mean 建議（供錯誤訊息使用）。"""
    if not name:
        return ""
    if name in TOOL_NAME_HINTS:
        return TOOL_NAME_HINTS[name]
    import difflib
    candidates = list(get_map().keys())
    close = difflib.get_close_matches(name, candidates, n=2, cutoff=0.6)
    if close:
        return f" did you mean: {', '.join(close)}？"
    return ""


# ── MCP server 動態掛載 / 卸載 ───────────────────────────────────

def register_mcp_server(
    server_name: str,
    tool_map: dict[str, Callable],
    tool_schema: list[dict],
):
    """
    將一個 MCP server 的工具掛載進 registry。
    由 mcp_connector.connect() 呼叫，不需手動呼叫。

    Params:
        server_name: 識別用的名稱，例如 "finance_tools"
        tool_map:    {tool_name: callable}
        tool_schema: OpenAI function schema 列表
    """
    _mcp_map[server_name]    = tool_map
    _mcp_schema[server_name] = tool_schema
    tool_names = list(tool_map.keys())
    log.info(f"[Registry] MCP server 已掛載：{server_name}，工具：{tool_names}")


def unregister_mcp_server(server_name: str):
    """卸載一個 MCP server 的所有工具"""
    if server_name in _mcp_map:
        del _mcp_map[server_name]
        del _mcp_schema[server_name]
        log.info(f"[Registry] MCP server 已卸載：{server_name}")
    else:
        log.warning(f"[Registry] 嘗試卸載不存在的 server：{server_name}")


# ── 狀態查詢 ────────────────────────────────────────────────────

def status() -> dict:
    """回傳目前 registry 狀態，供 /api/tools 等端點使用"""
    return {
        "local_tools":  list(_local_map.keys()),
        "mcp_servers": {
            name: list(tools.keys())
            for name, tools in _mcp_map.items()
        },
        "total_tools": len(get_map()),
    }
