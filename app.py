import sys
from env_check import ensure_venv
ensure_venv()

import asyncio

# ── Windows 專用：必須在任何非同步循環啟動前設置 Proactor 策略 ──
if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import BASE_DIR
from logger import log
from performance_monitor import get_token_monitor
from mcp_session_manager import SessionManager
from mcp_tool_executor import ToolExecutor
from mcp_stream_adapter import RealtimeToSSEAdapter
from mission_manager import MissionManager
from mcp_connector import connect as mcp_connect, disconnect_all as mcp_disconnect_all

from routers import chat_router, session_router, mission_router, system_router, conversation_router

# ── 共用元件（單例）──
session_mgr   = SessionManager()
sse_adapter   = RealtimeToSSEAdapter()
tool_executor = ToolExecutor()
mission_mgr   = MissionManager()

# ── 注入依賴到各 router ──
chat_router.init(session_mgr, sse_adapter, tool_executor)
session_router.init(session_mgr, tool_executor)
mission_router.init(mission_mgr)
system_router.init(session_mgr)
conversation_router.init(session_mgr)

@asynccontextmanager
async def lifespan(app_):
    # ── 診斷 Windows 事件循環類型 ──
    loop_type = type(asyncio.get_running_loop()).__name__
    log.info(f"🚀 系統啟動 | Event Loop: {loop_type}")
    
    # ── 啟動 Token 速度監控 ──
    token_monitor = get_token_monitor()

    async def _on_model_reloaded():
        """模型重載並確認就緒後的回調，引導語將在下次 LLM 呼叫時自動注入。"""
        log.info("🔄 on_reload_callback 觸發：模型已就緒，引導語將在下次 LLM 呼叫時自動注入。")

    token_monitor.on_reload_callback = _on_model_reloaded
    token_monitor.start_monitoring()
    log.info("✅ Token 速度監控已啟動（閾值 3 t/s，自動重新載入已啟用）")

    # ── MissionManager ──
    mission_mgr.start_scheduler()
    asyncio.create_task(mission_mgr.watchdog_loop())
    log.info("✅ MissionManager scheduler & watchdog 已啟動")

    # ── 短期記憶治理背景任務 ──
    async def _memory_governance_loop():
        while True:
            await asyncio.sleep(3600)
            try:
                from memory_manager import prune_short_memory
                result = prune_short_memory()
                if not result.get("skipped"):
                    log.info(f"[Memory] 短期記憶清理完成: {result}")
            except Exception as e:
                log.debug(f"[Memory] 短期記憶清理異常: {e}")
    asyncio.create_task(_memory_governance_loop())
    log.info("✅ 短期記憶清理背景任務已啟動（每 3600s）")

    # ── MCP Servers（失敗只記 log，不 crash）──
    _mcp_servers = [
        {
            "name": "finance_tools",
            "command": sys.executable,
            "args": [os.path.join(BASE_DIR, "mcp_servers", "finance_mcp_server.py")],
        },
        {
            "name": "web_tools",
            "command": sys.executable,
            "args": [os.path.join(BASE_DIR, "mcp_servers", "web_mcp_server.py")],
        },
        {
            "name": "browser_tools",
            "command": sys.executable,
            "args": [os.path.join(BASE_DIR, "mcp_servers", "browser_mcp_server.py")],
        },
        {
            "name": "blogger_tools",
            "command": sys.executable,
            "args": [os.path.join(BASE_DIR, "mcp_servers", "blogger_mcp_server.py")],
        },
    ]
    for srv in _mcp_servers:
        try:
            ok = await mcp_connect(
                srv["name"],
                transport="stdio",
                command=srv["command"],
                args=srv["args"],
            )
            if ok:
                log.info(f"✅ MCP server 連接成功：{srv['name']}")
            else:
                log.warning(f"⚠️ MCP server 連接失敗（已略過）：{srv['name']}")
        except Exception as _e:
            log.warning(f"⚠️ MCP server 啟動異常（已略過）：{srv['name']} → {_e}")

    yield

    # ── 關閉監控 ──
    token_monitor.stop_monitoring()
    log.info("Token 速度監控已停止")

    # ── 關閉所有 MCP server 子進程 ──
    await mcp_disconnect_all()
    log.info("✅ 所有 MCP server 已關閉")

app = FastAPI(lifespan=lifespan)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    tb = traceback.format_exc()
    log.critical(f"未捕獲的頂層異常: {exc}\n{tb}")
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal Server Error: {exc}"}
    )

# ── 靜態檔案 ──
static_dir = os.path.join(BASE_DIR, "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

# ── 任務報告 HTML 可直接透過 /reports/ 存取 ──
reports_dir = os.path.join(BASE_DIR, "output", "missions")
os.makedirs(reports_dir, exist_ok=True)
app.mount("/reports", StaticFiles(directory=reports_dir), name="reports")

# ── 掛載 Routers ──
app.include_router(chat_router.router)
app.include_router(session_router.router)
app.include_router(mission_router.router)
app.include_router(conversation_router.router)
app.include_router(system_router.router)


# ── 首頁 ──
@app.get("/", response_class=HTMLResponse)
async def index():
    html_path = os.path.join(static_dir, "index.html")
    if os.path.exists(html_path):
        with open(html_path, "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>找不到 static/index.html</h1>"


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=8000,
        reload=False,  # Windows ProactorEventLoop + reload=True 會導致啟動後立刻 shutdown
        loop="asyncio",
    )
