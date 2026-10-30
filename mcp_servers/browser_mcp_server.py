"""
Browser MCP Server

包裝 browser_tool.browser_action 成標準 MCP server。
傳輸方式：stdio（JSON-RPC 2.0，newline 分隔）
不依賴 mcp 套件，直接實作協議，與 mcp_connector.py 完全相容。

在這個獨立進程中，直接呼叫 browser_tool 的同步 wrapper（它內部已維護
自己的 asyncio event loop thread），無需另行處理非同步。

前提：
    pip install playwright==1.40.0
    playwright install chromium

啟動方式（由 mcp_connector 自動呼叫，也可手動測試）：
    python mcp_servers/browser_mcp_server.py
"""
from __future__ import annotations
import sys
import json
import os

# ── 讓 import 找得到根目錄的 browser_tool、config、logger ──────────
# 此檔在 mcp_servers/，往上一層才是專案根目錄
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

# ── 載入 browser_tool（Playwright 同步 wrapper）──
try:
    from browser_tool import browser_action
    _browser_available = True
except ImportError as _ie:
    _browser_available = False
    _import_error = str(_ie)

# ── 工具定義 ─────────────────────────────────────────────────────
TOOLS = [
    {
        "name": "browser_action",
        "description": (
            "控制真實 Chrome 瀏覽器執行操作。適合以下情境：\n"
            "- 需要 JavaScript 渲染的動態頁面（fetch_webpage 抓不到）\n"
            "- 需要登入才能查看的內容（session 自動保存，下次啟動自動還原）\n"
            "- 無限捲動頁面（捲動後才載入內容）\n"
            "- 需要填表、點擊互動的操作\n"
            "- 需要同時操作多個頁面（多分頁管理）\n\n"
            "基本流程：\n"
            "  goto（含 wait_for / wait_for_text）→ click/fill/scroll → get_text（自動截圖）\n\n"
            "fill 後自動截圖供確認；get_text 後自動截圖供頁面視覺確認。\n"
            "多分頁：new_tab 開新頁 → switch_tab 切換 → close_tab 關閉。\n"
            "操作歷史：get_history 可查最近 20 筆操作記錄。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "goto", "click", "fill", "press", "scroll",
                        "get_text", "screenshot", "get_url",
                        "new_tab", "switch_tab", "close_tab", "list_tabs",
                        "save_session", "get_history", "close"
                    ],
                    "description": (
                        "goto=前往網址, click=點擊元素, fill=填入文字（自動截圖驗證）, "
                        "press=按鍵, scroll=捲動頁面, get_text=取得文字（自動截圖驗證）, "
                        "screenshot=截圖存檔, get_url=取得目前網址, "
                        "new_tab=開新分頁, switch_tab=切換分頁, close_tab=關閉分頁, "
                        "list_tabs=列出所有分頁, save_session=手動保存登入狀態, "
                        "get_history=查詢操作歷史, close=關閉瀏覽器"
                    )
                },
                "url": {
                    "type": "string",
                    "description": "目標網址（goto / new_tab 時使用），例如：https://www.google.com"
                },
                "selector": {
                    "type": "string",
                    "description": (
                        "CSS 選擇器或元素文字，click / fill / get_text 時使用，"
                        "例如：#search-input, .btn-submit, 登入"
                    )
                },
                "text": {
                    "type": "string",
                    "description": (
                        "填入的文字（fill 時使用）；"
                        "按鍵名稱（press 時使用，例如：Enter, Tab, Escape）；"
                        "scroll 時填 top 可回到頂部；"
                        "switch_tab / close_tab 時填分頁 id"
                    )
                },
                "scroll_y": {
                    "type": "integer",
                    "description": "捲動到指定 Y 座標（scroll 時使用），0 表示捲到底部"
                },
                "screenshot": {
                    "type": "boolean",
                    "description": "操作完成後是否額外截圖，預設 false（fill / get_text 已自動截圖）"
                },
                "wait_for": {
                    "type": "string",
                    "description": (
                        "goto 後等待某個 CSS 選擇器出現再繼續（智慧等待），"
                        "例如：.search-results"
                    )
                },
                "wait_for_text": {
                    "type": "string",
                    "description": (
                        "goto 後等待頁面出現某段文字才繼續（智慧等待），"
                        "適合動態載入資料，例如：'加權指數'"
                    )
                },
                "tab_id": {
                    "type": "string",
                    "description": (
                        "分頁識別 id（多分頁）：new_tab 時指定新分頁名稱；"
                        "switch_tab / close_tab 時指定目標分頁"
                    )
                },
                "timeout": {
                    "type": "integer",
                    "description": "等待逾時毫秒數，預設 15000（15秒）"
                }
            },
            "required": ["action"]
        }
    }
]

# ── JSON-RPC helpers ─────────────────────────────────────────────

def send(obj: dict):
    """輸出一行 JSON 到 stdout，flush 確保 mcp_connector 能即時讀到"""
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def ok(req_id, result: dict):
    send({"jsonrpc": "2.0", "id": req_id, "result": result})


def err(req_id, code: int, message: str):
    send({"jsonrpc": "2.0", "id": req_id,
          "error": {"code": code, "message": message}})


# ── 工具執行 ─────────────────────────────────────────────────────

def handle_tool_call(req_id, tool_name: str, arguments: dict):
    if not _browser_available:
        err(req_id, -32603,
            f"Playwright 未安裝，請執行：pip install playwright && playwright install chromium\n"
            f"錯誤訊息：{_import_error}")
        return

    try:
        if tool_name == "browser_action":
            action = arguments.get("action", "")
            if not action:
                err(req_id, -32602, "缺少必要參數：action")
                return

            # 呼叫同步 wrapper，內部已維護自己的 asyncio event loop thread
            result = browser_action(
                action=action,
                url=arguments.get("url", ""),
                selector=arguments.get("selector", ""),
                text=arguments.get("text", ""),
                scroll_y=int(arguments.get("scroll_y", 0)),
                screenshot=bool(arguments.get("screenshot", False)),
                wait_for=arguments.get("wait_for", ""),
                wait_for_text=arguments.get("wait_for_text", ""),
                tab_id=arguments.get("tab_id", ""),
                timeout=int(arguments.get("timeout", 15000)),
            )
            ok(req_id, {
                "content": [{"type": "text", "text": result}]
            })

        else:
            err(req_id, -32601, f"未知工具：{tool_name}")

    except Exception as e:
        err(req_id, -32603, f"工具執行失敗 [{tool_name}]：{str(e)}")


# ── 主迴圈 ───────────────────────────────────────────────────────

def main():
    """
    從 stdin 逐行讀取 JSON-RPC 請求，處理後寫回 stdout。
    支援：initialize / tools/list / tools/call / ping
    """
    for raw_line in sys.stdin:
        raw_line = raw_line.strip()
        if not raw_line:
            continue

        try:
            req = json.loads(raw_line)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method", "")

        # ── initialize ──
        if method == "initialize":
            ok(req_id, {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "browser_mcp_server", "version": "1.0.0"}
            })

        # ── tools/list ──
        elif method == "tools/list":
            ok(req_id, {"tools": TOOLS})

        # ── tools/call ──
        elif method == "tools/call":
            params    = req.get("params", {})
            tool_name = params.get("name", "")
            arguments = params.get("arguments", {})
            handle_tool_call(req_id, tool_name, arguments)

        # ── ping（健康檢查）──
        elif method == "ping":
            ok(req_id, {})

        # ── 未知 method ──
        else:
            if req_id is not None:
                err(req_id, -32601, f"未支援的 method：{method}")


if __name__ == "__main__":
    main()
