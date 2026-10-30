"""
Web MCP Server

包裝 web_search、fetch_webpage、read_rss 成標準 MCP server。
傳輸方式：stdio（JSON-RPC 2.0，newline 分隔）
不依賴 mcp 套件，直接實作協議，與 mcp_connector.py 完全相容。

注意：直接從 tools/web_tools.py import，繞過 tools/__init__.py，
避免連帶載入 browser_tool、memory_manager 等不必要的依賴。

啟動方式（由 mcp_connector 自動呼叫，也可手動測試）：
    python mcp_servers/web_mcp_server.py
"""
from __future__ import annotations
import sys
import json
import os

# ── 讓 import 找得到根目錄的 tools/ 與 config.py ─────────────────
# 此檔在 mcp_servers/，往上一層才是專案根目錄
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

# 直接 import web_tools，不走 tools/__init__.py
from tools.web_tools import web_search, fetch_webpage, read_rss

# ── 工具定義 ─────────────────────────────────────────────────────
TOOLS = [
    {
        "name": "web_search",
        "description": (
            "搜尋網路取得即時資訊。支援中英文查詢，自動偵測語言並切換搜尋區域。"
            "回傳網頁標題、連結與摘要列表。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜尋關鍵字，例如：台積電 2024 法說會"
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "fetch_webpage",
        "description": (
            "深度抓取特定 URL 的高品質內容 (Markdown 格式)。"
            "具備自動去廣告與正文提取能力，是深入閱讀網頁內容的最佳選擇。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "要抓取的網頁 URL"
                }
            },
            "required": ["url"]
        }
    },
    {
        "name": "read_rss",
        "description": (
            "讀取 RSS Feed 或進行 Google News RSS 搜尋。"
            "這是獲取最新時事、財經、科技動態的首選工具。"
            "支援 topic（主題）、query（關鍵字搜尋）、url（手動指定）三種模式。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "主題名稱，對應 topics.json 的 key（選填）"
                },
                "query": {
                    "type": "string",
                    "description": "搜尋關鍵字，自動組合成 Google News RSS 搜尋 URL（選填）"
                },
                "url": {
                    "type": "string",
                    "description": "手動指定 RSS URL（選填）"
                },
                "max_items": {
                    "type": "integer",
                    "default": 10,
                    "description": "回傳條目數量，預設 10"
                }
            }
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
# 子進程卡住 = 父進程 pipe 被拖死（code=N/A 誤判）。這裡給每個工具一個
# 上限（< 父進程 90s），超時直接回錯誤而不是卡住整條 pipe。
_TOOL_TIMEOUT = 80.0


def _call_with_timeout(func, timeout: float, *args, **kwargs) -> str:
    import concurrent.futures as _cf
    _ex = _cf.ThreadPoolExecutor(max_workers=1)
    fut = _ex.submit(func, *args, **kwargs)
    try:
        return fut.result(timeout=timeout)
    except _cf.TimeoutError:
        return f"⚠️ 工具執行逾時（{timeout:.0f}s 未完成，已中斷等待）。可能為對方網站過慢或 LLM 摘要（含降級）耗時，請稍後重試或換 URL/關鍵字。"
    finally:
        try:
            _ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            _ex.shutdown(wait=False)


def _self_check():
    """啟動自檢：把 env/依賴狀態打到 stderr（父進程會轉發到 log），缺失早發現。"""
    import sys as _sys
    msgs = []
    try:
        from config import TAVILY_API_KEY as _t, EXA_API_KEY as _e
        msgs.append(f"TAVILY_API_KEY={'OK' if _t else 'MISSING'} EXA_API_KEY={'OK' if _e else 'MISSING'}")
    except Exception as e:
        msgs.append(f"config載入異常:{e}")
    for mod in ("trafilatura", "lxml", "html2text", "bs4"):
        try:
            __import__(mod)
            msgs.append(f"{mod}=OK")
        except Exception:
            msgs.append(f"{mod}=MISSING")
    try:
        from tools.web_tools import web_search as _w, fetch_webpage as _f, read_rss as _r  # noqa
        msgs.append("web_tools import=OK")
    except Exception as e:
        msgs.append(f"web_tools import=FAIL:{e}")
    _sys.stderr.write("[web_mcp_server self_check] " + " ".join(msgs) + "\n")
    _sys.stderr.flush()


def handle_tool_call(req_id, tool_name: str, arguments: dict):
    try:
        if tool_name == "web_search":
            query = arguments.get("query", "")
            if not query:
                err(req_id, -32602, "缺少必要參數：query")
                return
            result = _call_with_timeout(web_search, _TOOL_TIMEOUT, query)
            ok(req_id, {
                "content": [{"type": "text", "text": result}]
            })

        elif tool_name == "fetch_webpage":
            url = arguments.get("url", "")
            if not url:
                err(req_id, -32602, "缺少必要參數：url")
                return
            result = _call_with_timeout(fetch_webpage, _TOOL_TIMEOUT, url)
            ok(req_id, {
                "content": [{"type": "text", "text": result}]
            })

        elif tool_name == "read_rss":
            result = _call_with_timeout(
                read_rss, _TOOL_TIMEOUT,
                url=arguments.get("url", ""),
                query=arguments.get("query", ""),
                topic=arguments.get("topic", ""),
                max_items=int(arguments.get("max_items", 10)),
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
    _self_check()
    while True:
        try:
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
                        "serverInfo": {"name": "web_mcp_server", "version": "1.0.0"}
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

            break  # stdin 關閉（EOF），正常結束

        except (SystemExit, KeyboardInterrupt):
            raise  # 允許正常退出 / 中斷
        except BaseException as e:
            log_msg = f"[web_mcp_server] 非預期錯誤，進程續活: {e}"
            try:
                import logging
                logging.warning(log_msg)
            except Exception:
                pass


if __name__ == "__main__":
    main()
