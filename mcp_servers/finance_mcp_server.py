"""
Finance MCP Server

包裝 garch_engine 與 get_adj_close 成標準 MCP server。
傳輸方式：stdio（JSON-RPC 2.0，newline 分隔）
不依賴 mcp 套件，直接實作協議，與 mcp_connector.py 完全相容。

啟動方式（由 mcp_connector 自動呼叫，也可手動測試）：
    python mcp_servers/finance_mcp_server.py
"""
from __future__ import annotations
import sys
import json
import os

# ── 讓 import 找得到 skills/scripts ──────────────────────────────
# 此檔在 mcp_servers/，往上一層才是專案根目錄
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(BASE_DIR, "skills", "scripts")
sys.path.insert(0, SCRIPTS_DIR)

from garch_engine import run_garch_pipeline
from get_adj_close import fetch_data

# ── 工具定義 ─────────────────────────────────────────────────────
TOOLS = [
    {
        "name": "run_garch",
        "description": (
            "對指定股票執行 AR(1)-GJR-GARCH(1,1,1) 波動率分析（Student's t 分佈）。"
            "回傳 ADF 平穩性檢定、模型係數、p-value 等完整 JSON 報告。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {
                    "type": "string",
                    "description": "股票代號，例如：2330.TW、AAPL、^GSPC"
                },
                "start_date": {
                    "type": "string",
                    "description": "資料起始日期，格式 YYYY-MM-DD，例如：2022-01-01"
                },
                "prices_json": {
                    "type": "string",
                    "description": "外部傳入的價格 JSON 字串（格式：[{\"date\":\"YYYY-MM-DD\",\"Close\":123.4},...] ）。若提供則略過 Yahoo Finance 抓取。"
                },
            },
            "required": ["ticker", "start_date"]
        }
    },
    {
        "name": "get_stock_price",
        "description": (
            "抓取指定股票的調整後收盤價歷史資料，並產生走勢圖存至 output/。"
            "回傳最新收盤價、歷史價格列表與圖表路徑。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "股票代號，例如：2330.TW、AAPL"
                },
                "days": {
                    "type": "integer",
                    "description": "往回抓取的天數，預設 30",
                    "default": 30
                },
            },
            "required": ["symbol"]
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
        if tool_name == "run_garch":
            ticker      = arguments.get("ticker", "")
            start_date  = arguments.get("start_date", "")
            prices_json = arguments.get("prices_json", None)
            if not ticker or not start_date:
                err(req_id, -32602, "缺少必要參數：ticker 或 start_date")
                return
            result_json = run_garch_pipeline(ticker, start_date, prices_json)
            ok(req_id, {
                "content": [{"type": "text", "text": result_json}]
            })

        elif tool_name == "get_stock_price":
            symbol = arguments.get("symbol", "")
            days   = int(arguments.get("days", 30))
            if not symbol:
                err(req_id, -32602, "缺少必要參數：symbol")
                return
            result = fetch_data(symbol, days)
            ok(req_id, {
                "content": [{"type": "text",
                             "text": json.dumps(result, ensure_ascii=False, indent=2)}]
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
                "serverInfo": {"name": "finance_mcp_server", "version": "1.0.0"}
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
