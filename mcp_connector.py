"""
MCP Connector - 連接外部 / 本地 MCP server

支援兩種傳輸方式：
  - stdio：啟動本地子進程（例如 python finance_mcp_server.py）
  - sse  ：連接遠端 HTTP MCP server（例如 https://mcp.example.com）

使用方式（在 app.py 啟動時呼叫）：
    from mcp_connector import connect, disconnect_all

    # 連接本地 stdio server
    await connect("finance_tools", transport="stdio",
                  command="python", args=["finance_mcp_server.py"])

    # 連接遠端 SSE server
    await connect("remote_tools", transport="sse",
                  url="https://mcp.example.com/sse")
"""
from __future__ import annotations
import json
import asyncio
import os
import re
import subprocess
from typing import Callable
from logger import log
from tool_registry import register_mcp_server, unregister_mcp_server

# 追蹤已開啟的 stdio 子進程，供 disconnect 時關閉
_stdio_processes: dict[str, asyncio.subprocess.Process] = {}

# 儲存 stdio server 啟動配置，供重啟時使用
_stdio_server_config: dict[str, dict] = {}

# ── P0 修復：per-server 鎖 + 差異化超時 + 指數退避 ──────────────
# stdio 是單 stdin/stdout pipe，併發寫入會互吃 readline，必須序列化。
_stdio_locks: dict[str, asyncio.Lock] = {}
# {server: [timestamps]} 用於重啟退避，避免 40s 風暴連續重啟
_restart_history: dict[str, list[float]] = {}
# web_tools 內含 trafilatura + LLM 摘要（含 fallback），30s 不夠；其餘維持 30s
_STDIO_TIMEOUT: dict[str, float] = {"web_tools": 90.0}
_STDIO_TIMEOUT_DEFAULT = 30.0
_RESTART_BACKOFF_BASE = 2.0
_RESTART_BACKOFF_MAX = 20.0


def _get_lock(server_name: str) -> asyncio.Lock:
    lock = _stdio_locks.get(server_name)
    if lock is None:
        lock = asyncio.Lock()
        _stdio_locks[server_name] = lock
    return lock


def _get_timeout(server_name: str) -> float:
    return _STDIO_TIMEOUT.get(server_name, _STDIO_TIMEOUT_DEFAULT)


def _backoff_delay(server_name: str) -> float:
    """近 5 分鐘內重啟越頻繁，退避越久（2s→20s 上限）。回傳實際 sleep 秒數。"""
    import time as _t
    now = _t.time()
    hist = _restart_history.get(server_name, [])
    hist = [t for t in hist if now - t < 300]
    n = len(hist)
    hist.append(now)
    _restart_history[server_name] = hist[-10:]
    if n == 0:
        return 0.0
    delay = min(_RESTART_BACKOFF_BASE * (2 ** min(n - 1, 3)), _RESTART_BACKOFF_MAX)
    return delay


# ── 主要 API ────────────────────────────────────────────────────

async def connect(
    server_name: str,
    transport: str = "stdio",
    command: str | None = None,
    args: list[str] | None = None,
    url: str | None = None,
) -> bool:
    """
    連接一個 MCP server，並將其工具掛載到 tool_registry。

    Params:
        server_name: 識別名稱，例如 "finance_tools"
        transport:   "stdio" 或 "sse"
        command:     stdio 模式 - 執行指令，例如 "python"
        args:        stdio 模式 - 指令參數，例如 ["finance_mcp_server.py"]
        url:         sse 模式 - server URL

    Returns:
        True = 連接成功，False = 失敗
    """
    try:
        if transport == "stdio":
            return await _connect_stdio(server_name, command, args or [])
        elif transport == "sse":
            return await _connect_sse(server_name, url)
        else:
            log.error(f"[MCP] 不支援的 transport：{transport}")
            return False
    except Exception as e:
        log.error(f"[MCP] 連接失敗 [{server_name}]：{repr(e)}")
        import traceback
        log.debug(f"[MCP] 詳細錯誤堆疊 [{server_name}]：\n{traceback.format_exc()}")
        return False


async def _safe_terminate(proc):
    """安全終止子進程，忽略錯誤"""
    if proc is None:
        return
    try:
        proc.terminate()
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    except Exception:
        pass


_SEVERE_LOG = re.compile(r'\b(?:ERROR|CRITICAL|FATAL|Traceback|Error|Exception)\b', re.IGNORECASE)
_WARN_LOG   = re.compile(r'\b(?:WARNING|WARN|Warning)\b', re.IGNORECASE)


def _create_log_stderr_task(server_name: str, proc: asyncio.subprocess.Process):
    """啟動 stderr 讀取任務，防止 pipe 堵塞"""
    async def _log_stderr(p):
        try:
            while not p.stderr.at_eof():
                line = await p.stderr.readline()
                if not line:
                    break
                text = line.decode('utf-8', errors='replace').strip()
                if not text:
                    continue
                if _SEVERE_LOG.search(text):
                    log.error(f"[MCP {server_name} stderr] {text}")
                elif _WARN_LOG.search(text):
                    log.warning(f"[MCP {server_name} stderr] {text}")
                else:
                    log.info(f"[MCP {server_name} stderr] {text}")
        except Exception as e:
            log.error(f"[MCP {server_name} stderr reader error] {e}")

    asyncio.create_task(_log_stderr(proc))
    log.debug(f"[MCP] stderr 監聽已啟動：{server_name}")


async def disconnect(server_name: str):
    """斷開一個 MCP server 並從 registry 卸載"""
    unregister_mcp_server(server_name)
    _stdio_server_config.pop(server_name, None)
    _stdio_locks.pop(server_name, None)
    _restart_history.pop(server_name, None)
    if server_name in _stdio_processes:
        proc = _stdio_processes.pop(server_name)
        await _safe_terminate(proc)
        log.info(f"[MCP] stdio 進程已終止：{server_name}")


async def disconnect_all():
    """斷開所有 MCP server（app 關閉時呼叫）"""
    for name in list(_stdio_processes.keys()):
        await disconnect(name)


# ── stdio 連接實作 ───────────────────────────────────────────────

async def _connect_stdio(
    server_name: str,
    command: str,
    args: list[str],
) -> bool:
    """
    啟動本地 MCP server 子進程，透過 stdin/stdout 溝通。
    遵循 MCP 協議：initialize → tools/list → 掛載工具
    """
    log.info(f"[MCP] 啟動 stdio server：{command} {' '.join(args)}")

    # 強制子進程使用 UTF-8 輸出，解決繁體中文 Windows (CP950) 編碼問題
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"

    proc = await asyncio.create_subprocess_exec(
        command, *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=child_env,
    )
    _stdio_processes[server_name] = proc
    _stdio_server_config[server_name] = {
        "command": command, "args": args, "env": child_env
    }

    # ── 啟動 stderr 讀取任務，防止 pipe 堵塞 ──
    _create_log_stderr_task(server_name, proc)

    # ── 1. initialize ──
    init_req = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "agent", "version": "1.0"}
        }
    }
    await _stdio_send(proc, init_req)
    init_resp = await _stdio_recv(proc)
    if not init_resp:
        log.error(f"[MCP] initialize 無回應：{server_name}")
        return False

    # ── 2. tools/list ──
    list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    await _stdio_send(proc, list_req)
    list_resp = await _stdio_recv(proc)
    if not list_resp:
        log.error(f"[MCP] tools/list 無回應：{server_name}")
        return False

    tools = list_resp.get("result", {}).get("tools", [])
    if not tools:
        log.warning(f"[MCP] server 回傳空工具列表：{server_name}")

    # ── 3. 建立 callable + schema，掛載到 registry ──
    tool_map, tool_schema = _build_tools(server_name, tools, transport="stdio")
    register_mcp_server(server_name, tool_map, tool_schema)
    return True


async def _restart_stdio(server_name: str) -> asyncio.subprocess.Process | None:
    """重啟一個 stdio MCP 子進程，回傳新 proc 或 None（含指數退避）"""
    config = _stdio_server_config.get(server_name)
    if not config:
        log.error(f"[MCP] 找不到 {server_name} 的啟動配置，無法重啟")
        return None

    # 終止舊進程
    old_proc = _stdio_processes.pop(server_name, None)
    await _safe_terminate(old_proc)

    # 指數退避：短時間內反覆重啟時先冷卻，避免風暴
    delay = _backoff_delay(server_name)
    if delay > 0:
        log.warning(f"[MCP] {server_name} 短時間內多次重啟，退避 {delay:.0f}s 後重試")
        await asyncio.sleep(delay)

    log.info(f"[MCP] 重啟 stdio server：{server_name}")
    try:
        proc = await asyncio.create_subprocess_exec(
            config["command"], *config["args"],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=config["env"],
        )
        _stdio_processes[server_name] = proc
    except Exception as e:
        log.error(f"[MCP] 重啟子進程失敗 [{server_name}]：{e}")
        return None

    # 啟動新的 stderr 監聽
    _create_log_stderr_task(server_name, proc)

    # 重新執行 initialize + tools/list
    init_req = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "agent", "version": "1.0"}}}
    await _stdio_send(proc, init_req)
    init_resp = await _stdio_recv(proc)
    if not init_resp:
        log.error(f"[MCP] 重啟後 initialize 無回應：{server_name}")
        await _safe_terminate(proc)
        _stdio_processes.pop(server_name, None)
        return None

    list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    await _stdio_send(proc, list_req)
    list_resp = await _stdio_recv(proc)
    if not list_resp:
        log.error(f"[MCP] 重啟後 tools/list 無回應：{server_name}")
        await _safe_terminate(proc)
        _stdio_processes.pop(server_name, None)
        return None

    log.info(f"[MCP] 重啟完成：{server_name}")
    return proc


# ── SSE 連接實作 ─────────────────────────────────────────────────

async def _connect_sse(server_name: str, url: str) -> bool:
    """
    連接遠端 HTTP SSE MCP server。
    需要 httpx 套件。
    """
    try:
        import httpx
    except ImportError:
        log.error("[MCP] SSE 模式需要安裝 httpx：pip install httpx")
        return False

    log.info(f"[MCP] 連接 SSE server：{url}")

    # initialize
    async with httpx.AsyncClient() as client:
        init_resp = await client.post(
            url, timeout=10.0,
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "agent", "version": "1.0"}
                }
            }
        )
        if init_resp.status_code != 200:
            log.error(f"[MCP] SSE initialize 失敗：{init_resp.status_code}")
            return False

        # tools/list
        list_resp = await client.post(
            url, timeout=10.0,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        )
        tools = list_resp.json().get("result", {}).get("tools", [])

    tool_map, tool_schema = _build_tools(server_name, tools, url=url, transport="sse")
    register_mcp_server(server_name, tool_map, tool_schema)
    return True


# ── 工具 callable 建構 ───────────────────────────────────────────

def _build_tools(
    server_name: str,
    tools: list[dict],
    url: str | None = None,
    transport: str = "stdio",
) -> tuple[dict, list]:
    """
    把 MCP server 回傳的工具列表，轉成：
      - tool_map:    {name: async callable}  → tool_registry 用
      - tool_schema: [OpenAI function schema] → LLM 用

    對 stdio 模式，callable 會動態從 _stdio_processes 取得子進程，
    並在偵測到子進程死亡時自動重啟 + 重試。
    """
    tool_map    = {}
    tool_schema = []
    call_id     = [10]  # 用 list 讓 closure 可以修改

    for tool in tools:
        name        = tool.get("name", "")
        description = tool.get("description", "")
        input_schema = tool.get("inputSchema", {"type": "object", "properties": {}})

        if not name:
            continue

        # 建立 async callable（closure 捕捉每個工具的 name）
        def make_caller(tool_name: str):
            async def caller(**kwargs) -> str:
                call_id[0] += 1
                req = {
                    "jsonrpc": "2.0",
                    "id": call_id[0],
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": kwargs}
                }
                # 單 pipe 必須序列化，否則併發呼叫會互吃 readline
                lock = _get_lock(server_name)
                timeout = _get_timeout(server_name)

                max_retries = 1  # 最多重啟一次
                for attempt in range(max_retries + 1):
                    try:
                        if transport == "stdio":
                            async with lock:
                                proc = _stdio_processes.get(server_name)
                                # 偵測子進程是否已死亡
                                # returncode is None = 還活著（可能是忙碌中），只有非 None 才是真死
                                if proc is None or proc.returncode is not None:
                                    if attempt < max_retries:
                                        log.warning(f"[MCP] {server_name} 子進程已死 (code={proc.returncode if proc else 'N/A'})，重啟中…")
                                        proc = await _restart_stdio(server_name)
                                        if proc is None:
                                            continue  # 重啟失敗，再試一次（attempt+1 後會回傳錯誤）
                                    else:
                                        return f"❌ MCP [{tool_name}] 呼叫失敗：子進程已終止 (code={proc.returncode if proc else 'N/A'})"

                                await _stdio_send(proc, req)
                                resp = await _stdio_recv(proc, timeout=timeout, server_name=server_name)

                                if resp is None:
                                    # 超時時 proc 通常還活著（returncode is None）= 忙碌而非崩潰：
                                    # 第一次先不等重啟、直接回「忙碌中」讓上層用快取/備援，
                                    # 避免殺掉正在做 LLM 摘要的進程造成連鎖 N/A。
                                    busy = proc.returncode is None
                                    if busy and attempt < max_retries:
                                        log.warning(
                                            f"[MCP] {server_name} 忙碌逾時（{timeout:.0f}s，"
                                            f"code=N/A=活著）且仍在執行 [{tool_name}]，不重啟、回傳忙碌"
                                        )
                                        return (
                                            f"⚠️ MCP [{tool_name}] 忙碌中（{timeout:.0f}s 未回應，"
                                            f"子進程存活）。可能為 Exa/Tavily 慢查詢或 LLM 摘要（含降級）耗時，"
                                            f"請稍後重試或改用已快取資訊。"
                                        )
                                    if attempt < max_retries:
                                        log.warning(f"[MCP] {server_name} 無回應，嘗試重啟")
                                        await _safe_terminate(proc)
                                        if server_name in _stdio_processes:
                                            del _stdio_processes[server_name]
                                        continue
                                    return f"❌ MCP [{tool_name}] 無回應"

                                # 檢查 MCP error 回應
                                if "error" in resp:
                                    err_msg = resp["error"].get("message", str(resp["error"]))
                                    return f"❌ MCP [{tool_name}] 錯誤：{err_msg}"

                        else:
                            import httpx
                            async with httpx.AsyncClient() as client:
                                r = await client.post(url, json=req, timeout=30.0)
                                resp = r.json()

                        # 解析 MCP tools/call 回應格式
                        result = resp.get("result", {})
                        contents = result.get("content", [])
                        parts = []
                        for c in contents:
                            if c.get("type") == "text":
                                parts.append(c.get("text", ""))
                        return "\n".join(parts) if parts else json.dumps(result, ensure_ascii=False)

                    except (ConnectionError, BrokenPipeError, OSError) as e:
                        if attempt < max_retries:
                            log.warning(f"[MCP] {server_name} 連線中斷，嘗試重啟: {e}")
                            await _safe_terminate(_stdio_processes.get(server_name))
                            if server_name in _stdio_processes:
                                del _stdio_processes[server_name]
                            continue
                        return f"❌ MCP [{tool_name}] 呼叫失敗：{e}"
                    except Exception as e:
                        return f"❌ MCP [{tool_name}] 呼叫失敗：{e}"

                return f"❌ MCP [{tool_name}] 呼叫失敗：重啟後仍無法連線"

            caller.__name__ = tool_name
            return caller

        tool_map[name] = make_caller(name)

        # 轉成 OpenAI function schema 格式
        tool_schema.append({
            "type": "function",
            "function": {
                "name": name,
                "description": f"[{server_name}] {description}",
                "parameters": input_schema,
            }
        })

    log.info(f"[MCP] 建立工具：{server_name} → {list(tool_map.keys())}")
    return tool_map, tool_schema


# ── stdio 低層 helpers ───────────────────────────────────────────

async def _stdio_send(proc: asyncio.subprocess.Process, data: dict):
    """送出一條 JSON-RPC 訊息（newline 分隔）"""
    line = json.dumps(data, ensure_ascii=False) + "\n"
    proc.stdin.write(line.encode())
    await proc.stdin.drain()


async def _stdio_recv(
    proc: asyncio.subprocess.Process,
    timeout: float = 30.0,
    server_name: str = "?",
) -> dict | None:
    """讀取一條 JSON-RPC 回應（帶 timeout）"""
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
        if not line:
            return None
        return json.loads(line.decode('utf-8').strip())
    except asyncio.TimeoutError:
        log.warning(f"[MCP] stdio 讀取逾時 [{server_name}]（{timeout:.0f}s）")
        return None
    except json.JSONDecodeError as e:
        log.warning(f"[MCP] JSON 解析失敗：{e}")
        return None
    except (ConnectionError, BrokenPipeError, OSError) as e:
        log.warning(f"[MCP] stdio 連線中斷: {e}")
        return None
