"""
Blogger MCP Server

包裝 tools.blogger_tool.blogger_manager 成標準 MCP server。
傳輸方式：stdio（JSON-RPC 2.0，newline 分隔）
不依賴 mcp 套件，直接實作協議，與 mcp_connector.py 完全相容。

啟動方式（由 mcp_connector 自動呼叫，也可手動測試）：
    python mcp_servers/blogger_mcp_server.py

工具列表：
    - blogger_status
    - blogger_authorize
    - blogger_list_posts
    - blogger_get_post
    - blogger_create_post
    - blogger_update_post
    - blogger_delete_post
    - blogger_upload_image
"""
from __future__ import annotations
import sys
import json
import os

# ── 讓 import 找得到專案根目錄的 tools/ ─────────────────────────
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from tools.blogger_tool import blogger_manager

# ── 工具定義 ─────────────────────────────────────────────────────

BLOGGER_ACTIONS = [
    "status", "authorize", "list_blogs", "list_posts", "get_post",
    "create_post", "update_post", "delete_post", "upload_image",
]

TOOLS = [
    {
        "name": "blogger_status",
        "description": (
            "查詢 Blogger 授權狀態：token 是否存在、imgbb 是否配置、"
            "default_blog_id、expiry 時間。發布前必呼叫此工具。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "blogger_authorize",
        "description": (
            "觸發 Blogger OAuth 授權流程。需在終端機執行，回傳授權 URL。"
            "若 status 顯示 authorized=false，先呼叫此工具。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "blogger_list_posts",
        "description": (
            "列出最近 N 篇文章（預設 20）。用於去重比對：同一事件 12 小時內已寫過 → 改用 update_post。"
            "回傳每篇的 id、title、url、status、published、labels。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_results": {
                    "type": "integer",
                    "description": "回傳篇數，1–50，預設 20",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 50
                },
                "order_by": {
                    "type": "string",
                    "description": "排序方式：PUBLISHED / UPDATED，預設 PUBLISHED",
                    "default": "PUBLISHED",
                    "enum": ["PUBLISHED", "UPDATED"]
                }
            },
            "required": []
        }
    },
    {
        "name": "blogger_get_post",
        "description": (
            "讀取單篇文章內容（含 HTML）。max_chars 截斷長度，預設 12000 字。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "post_id": {
                    "type": "string",
                    "description": "文章 ID（從 list_posts 取得）"
                },
                "max_chars": {
                    "type": "integer",
                    "description": "回傳內容最大字數，預設 12000",
                    "default": 12000
                }
            },
            "required": ["post_id"]
        }
    },
    {
        "name": "blogger_create_post",
        "description": (
            "建立新文章並直接發布（is_draft=False）。"
            "content 必須是合法 HTML，開頭必帶 <style class=\"art-styles\"> 自包含樣式塊。"
            "labels 至少含「台股」與「美股」。"
            "若已存在同事件／同資料日文章，應改用 blogger_update_post。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "文章標題，≤30 字，含具體數字／事件／衝突點"
                },
                "content": {
                    "type": "string",
                    "description": "文章 HTML 內容，必帶 <style class=\"art-styles\"> 自包含樣式塊"
                },
                "labels": {
                    "type": "string",
                    "description": "逗號分隔標籤，至少含「台股」「美股」，例：'台股, 美股, 總經, 事件分析'"
                },
                "is_draft": {
                    "type": "boolean",
                    "description": "是否存草稿，預設 False（直接發布）",
                    "default": False
                },
                "publish_at": {
                    "type": "string",
                    "description": "排程發布 ISO 時間（YYYY-MM-DDTHH:MM:SS±HH:MM），空字串=立即"
                }
            },
            "required": ["title", "content"]
        }
    },
    {
        "name": "blogger_update_post",
        "description": (
            "更新既有文章（保留 post_id 與網址）。"
            "「修改」「修正」「重新發布」都只用此工具，禁止 delete_post + create_post 重建。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "post_id": {
                    "type": "string",
                    "description": "文章 ID（從 list_posts 取得）"
                },
                "title": {
                    "type": "string",
                    "description": "新標題（可省略，保留原標題）"
                },
                "content": {
                    "type": "string",
                    "description": "新 HTML 內容（可省略，保留原內容）"
                },
                "labels": {
                    "type": "string",
                    "description": "新標籤（可省略，保留原標籤）"
                },
                "is_draft": {
                    "type": "boolean",
                    "description": "是否改為草稿，預設 False"
                }
            },
            "required": ["post_id"]
        }
    },
    {
        "name": "blogger_delete_post",
        "description": (
            "刪除文章。需 confirm_delete=true 才真正執行；"
            "建立未滿 10 分鐘的文章需 force_delete_recent=true。"
            "只有使用者明確說「刪除這篇文章」並確認後才可呼叫。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "post_id": {
                    "type": "string",
                    "description": "文章 ID"
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "必須為 true 才真正刪除，預設 false",
                    "default": False
                },
                "force_delete_recent": {
                    "type": "boolean",
                    "description": "允許刪除 10 分鐘內建立的文章，預設 false",
                    "default": False
                }
            },
            "required": ["post_id"]
        }
    },
    {
        "name": "blogger_upload_image",
        "description": (
            "上傳圖片到 imgbb，回傳可內嵌的 URL。"
            "需在 .env 設定 IMGBB_API_KEY。"
            "回傳 url / display_url / thumb_url / delete_url。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_path": {
                    "type": "string",
                    "description": "圖片路徑（相對於專案根目錄或絕對路徑），例：'output/five_day_YYYYMMDD.png'"
                }
            },
            "required": ["image_path"]
        }
    },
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
    try:
        if tool_name == "blogger_status":
            result = blogger_manager(action="status")
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_authorize":
            result = blogger_manager(action="authorize")
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_list_posts":
            max_results = int(arguments.get("max_results", 20))
            order_by = arguments.get("order_by", "PUBLISHED")
            result = blogger_manager(
                action="list_posts",
                max_results=max_results,
                order_by=order_by,
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_get_post":
            post_id = arguments.get("post_id", "")
            max_chars = int(arguments.get("max_chars", 12000))
            if not post_id:
                err(req_id, -32602, "缺少必要參數：post_id")
                return
            result = blogger_manager(
                action="get_post",
                post_id=post_id,
                max_chars=max_chars,
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_create_post":
            title = arguments.get("title", "")
            content = arguments.get("content", "")
            if not title or not content:
                err(req_id, -32602, "缺少必要參數：title 或 content")
                return
            labels = arguments.get("labels", "")
            is_draft = arguments.get("is_draft", False)
            publish_at = arguments.get("publish_at", "")
            result = blogger_manager(
                action="create_post",
                title=title,
                content=content,
                labels=labels,
                is_draft=is_draft,
                publish_at=publish_at,
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_update_post":
            post_id = arguments.get("post_id", "")
            if not post_id:
                err(req_id, -32602, "缺少必要參數：post_id")
                return
            result = blogger_manager(
                action="update_post",
                post_id=post_id,
                title=arguments.get("title", ""),
                content=arguments.get("content", ""),
                labels=arguments.get("labels", ""),
                is_draft=arguments.get("is_draft", False),
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_delete_post":
            post_id = arguments.get("post_id", "")
            if not post_id:
                err(req_id, -32602, "缺少必要參數：post_id")
                return
            result = blogger_manager(
                action="delete_post",
                post_id=post_id,
                confirm_delete=arguments.get("confirm_delete", False),
                force_delete_recent=arguments.get("force_delete_recent", False),
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

        elif tool_name == "blogger_upload_image":
            image_path = arguments.get("image_path", "")
            if not image_path:
                err(req_id, -32602, "缺少必要參數：image_path")
                return
            result = blogger_manager(
                action="upload_image",
                image_path=image_path,
            )
            ok(req_id, {"content": [{"type": "text", "text": result}]})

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
                "serverInfo": {"name": "blogger_mcp_server", "version": "1.0.0"}
            })

        # ── tools/list ──
        elif method == "tools/list":
            ok(req_id, {"tools": TOOLS})

        # ── tools/call ──
        elif method == "tools/call":
            params = req.get("params", {})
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
