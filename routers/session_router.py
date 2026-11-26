"""
routers/session_router.py
Session、Token、技能、記憶相關 API：
  GET  /api/session/tokens
  GET  /api/session/config
  POST /api/session/config
  POST /api/session/clear
  POST /api/session/abort
  GET  /api/session/history
  GET  /api/session/analysis
  GET  /api/session/similar
  GET  /api/session/log
  GET  /api/session/id
  GET  /api/tools/stats
  GET  /api/session/tool-stats
  GET  /api/skills
  GET  /api/memory
"""
import os
import json
import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from config import (
    COMPRESS_RATIO,
    SKILLS_DIR, CORE_RULE_FILE, SKILL_DRAFTS_DIR, SKILL_SCAN_EXCLUDE_DIRS,
)
from core_engine import AgentCore
from logger import log
from context_helper import update_context_size_async
from mcp_session_state import SessionState
from providers import get_provider, sess_provider

router = APIRouter(tags=["session"])

# 由 app.py 注入
_session_mgr = None
_tool_executor = None

def init(session_mgr, tool_executor):
    global _session_mgr, _tool_executor
    _session_mgr = session_mgr
    _tool_executor = tool_executor


# ── Token 使用量 ──
@router.get("/api/session/tokens")
def get_token_count(sid: str = "default"):
    """回傳目前 context 的 token 使用量，以及壓縮相關資訊"""
    from mcp_session_manager import SessionManager
    sess = _session_mgr.get_session(sid)
    real_tokens = sess.get("real_prompt_tokens", 0)
    estimated = AgentCore.estimate_tokens(sess["messages"])
    prompt_tokens = max(real_tokens, estimated)

    ctx_size = sess.get("context_size", 8192)
    compress_threshold = int(ctx_size * COMPRESS_RATIO)
    remaining = max(ctx_size - prompt_tokens, 0)
    usage_pct = round(prompt_tokens / ctx_size * 100, 1) if ctx_size > 0 else 0

    to_compress_threshold = max(compress_threshold - prompt_tokens, 0)
    compress_pct = round(prompt_tokens / compress_threshold * 100, 1) if compress_threshold > 0 else 0
    will_compress = prompt_tokens > compress_threshold

    _provider_cfg_tok = get_provider(sess_provider(sess))
    _provider_max_tok = _provider_cfg_tok.get("max_output_tokens", 8192)
    next_max_tokens = min(_provider_max_tok, max(1024, ctx_size - prompt_tokens - 500))

    return {
        "prompt_tokens": prompt_tokens,
        "is_real": real_tokens > 0,
        "context_size": ctx_size,
        "compress_threshold": compress_threshold,
        "remaining": remaining,
        "to_compress": to_compress_threshold,
        "usage_pct": usage_pct,
        "compress_pct": compress_pct,
        "will_compress": will_compress,
        "next_max_tokens": next_max_tokens,
        "cumulative_prompt": sess.get("cumulative_prompt_tokens", 0),
        "cumulative_completion": sess.get("cumulative_completion_tokens", 0),
        "cumulative_total": sess.get("cumulative_prompt_tokens", 0) + sess.get("cumulative_completion_tokens", 0)
    }


# ── Session 設定 ──
@router.post("/api/session/config")
async def set_config(request: Request):
    body = await request.json()
    sid = body.get("sid", "default")
    sess = _session_mgr.get_session(sid)

    model_changed = False

    from providers import PROVIDER_REGISTRY, set_system_provider

    if "use_gemini" in body:
        # 向後相容舊前端
        sess["use_gemini"] = body["use_gemini"]
        sess["provider"] = "gemini" if body["use_gemini"] else "local"
        set_system_provider(sess["provider"])
    if "provider" in body:
        # 新介面：直接指定 provider 名稱
        p = body["provider"]
        if p in PROVIDER_REGISTRY:
            sess["provider"] = p
            sess["use_gemini"] = (p == "gemini")
            sess["model_name"] = PROVIDER_REGISTRY[p].get("default_model")
            # provider 有預設推理強度且前端沒顯式指定時自動套用（如切到 IFM → low）
            _def_effort = PROVIDER_REGISTRY[p].get("default_reasoning_effort")
            if _def_effort and "reasoning_effort" not in body:
                sess["reasoning_effort"] = _def_effort
                log.info(f"[Session] 推理強度已套用預設（{p}）：{_def_effort}")
            set_system_provider(p)
    if "model_name" in body:
        old_model = sess.get("model_name")
        sess["model_name"] = body["model_name"]
        if old_model != body["model_name"]:
            model_changed = True
    if "thinking_enabled" in body:
        sess["thinking_enabled"] = body["thinking_enabled"]
    if "reasoning_effort" in body:
        sess["reasoning_effort"] = body["reasoning_effort"]

    if model_changed or "provider" in body or "use_gemini" in body:
        from providers import get_provider, sess_provider
        cfg = get_provider(sess_provider(sess))
        if cfg.get("context_size_from_lm"):
            try:
                asyncio.create_task(update_context_size_async(sid, _session_mgr))
            except Exception as e:
                log.warning(f"[Session] create_task(update_context_size_async) 失敗: {e}")
        elif cfg.get("context_size") or "model_context_sizes" in cfg:
            # 非 local provider，從 registry 套用（支援依模型配置）
            model_name = sess.get("model_name", cfg.get("default_model", ""))
            ctx_size = cfg.get("model_context_sizes", {}).get(model_name)
            if ctx_size is None:
                ctx_size = cfg.get("context_size", 8192)
            sess["context_size"] = ctx_size
            log.info(f"[Session] context size 已套用（{sess_provider(sess)} - {model_name}）：{ctx_size}")

    return {"ok": True}


@router.get("/api/session/config")
def get_config(sid: str = "default"):
    sess = _session_mgr.get_session(sid)
    from providers import sess_provider, get_reasoning_mode
    _provider   = sess_provider(sess)
    _model      = sess.get("model_name", "local-model")
    _r_mode     = get_reasoning_mode(_provider, _model)
    return {
        "provider":          _provider,
        "use_gemini":        sess.get("use_gemini", False),  # 向後相容
        "model_name":        _model,
        "thinking_enabled":  sess.get("thinking_enabled", False),
        "reasoning_effort":  sess.get("reasoning_effort", "medium"),
        "reasoning_mode":    _r_mode,                        # "none" | "toggle" | "effort"
        "is_effort_model":   _r_mode == "effort",            # 向後相容前端
        "context_size":      sess.get("context_size", 8192),
    }


# ── 清除對話 ──
@router.post("/api/session/clear")
async def clear_session(request: Request):
    body = await request.json()
    sid = body.get("sid", "default")
    _session_mgr.clear_session(sid)
    return {"ok": True}


# ── 強制停止 Agent ──
@router.post("/api/session/abort")
async def abort_session(request: Request):
    body = await request.json()
    sid = body.get("sid", "default")
    _session_mgr.set_abort_flag(sid)
    return {"ok": True}


# ── 對話歷史 ──
@router.get("/api/session/history")
def get_history(sid: str = "default", filter_tool: str = None, limit: int = 20):
    """取得對話歷史，可按技能過濾"""
    sess = _session_mgr.get_session(sid)
    messages = sess.get("messages", [])

    if filter_tool:
        messages = [
            msg for msg in messages
            if msg.get("role") == "assistant" and any(
                tc.get("name") == filter_tool
                for tc in msg.get("tool_calls", [])
            )
        ]

    return {
        "messages": messages[-limit:],
        "total": len(messages),
        "filter": filter_tool
    }


# ── 會話分析 ──
@router.get("/api/session/analysis")
def get_session_analysis(sid: str = "default"):
    """取得會話的綜合分析"""
    sess = _session_mgr.get_session(sid)
    return _session_mgr.get_session_analysis(sess)


# ── 相似會話 ──
@router.get("/api/session/similar")
def get_similar_sessions(sid: str = "default", limit: int = 3):
    """找出與當前會話相似的過去會話（基於使用的工具和對話主題）"""
    sess = _session_mgr.get_session(sid)
    tools_used_set = set(sess.get("tools_used", []))

    similar = []
    all_sessions = SessionState.get_all_sessions()
    for other_sid, other_sess in list(all_sessions.items())[::-1]:
        if other_sid == sid:
            continue
        other_tools_set = set(other_sess.get("tools_used", []))
        overlap = len(tools_used_set & other_tools_set)
        if overlap > 0:
            similar.append({
                "session_id": other_sess.get("session_id", "unknown"),
                "tools_overlap": overlap,
                "tools_used": other_sess.get("tools_used", [])
            })

    return {
        "current_session": sess.get("session_id", "unknown"),
        "similar_sessions": sorted(similar, key=lambda x: x["tools_overlap"], reverse=True)[:limit]
    }


# ── 對話日誌 ──
@router.get("/api/session/log")
def get_session_log(sid: str = "default"):
    """回傳當前 session 的所有摘要記錄"""
    sess = _session_mgr.get_session(sid)
    session_id = sess.get("session_id", "unknown")
    records = _session_mgr.read_session_log(session_id)
    return {"session_id": session_id, "records": records, "count": len(records)}


@router.get("/api/session/id")
def get_session_id(sid: str = "default"):
    sess = _session_mgr.get_session(sid)
    return {"session_id": sess.get("session_id", "unknown")}


# ── 工具統計 ──
@router.get("/api/tools/stats")
def get_tool_stats():
    """取得全局工具統計"""
    return _tool_executor.get_stats()


@router.get("/api/session/tool-stats")
def get_session_tool_stats(sid: str = "default"):
    """取得當前會話的工具統計"""
    sess = _session_mgr.get_session(sid)
    try:
        from search_cache import cache_stats
        sc_stats = cache_stats()
    except Exception:
        sc_stats = {}
    return {
        "session_id": sess.get("session_id", "unknown"),
        "tool_stats": sess.get("tool_stats", {}),
        "tools_used": sess.get("tools_used", []),
        "search_cache": sc_stats
    }


# ── 技能列表 ──
@router.get("/api/skills")
def list_skills():
    if not os.path.exists(SKILLS_DIR):
        return {"skills": []}
    skills = []
    for root, dirs, files in os.walk(SKILLS_DIR):
        dirs[:] = [
            d for d in dirs
            if os.path.join(root, d) != SKILL_DRAFTS_DIR
            and d not in SKILL_SCAN_EXCLUDE_DIRS
        ]
        for file in files:
            if not file.endswith(".md") or file == "README.md":
                continue
            rel_path = os.path.relpath(os.path.join(root, file), SKILLS_DIR).replace("\\", "/")
            if rel_path == CORE_RULE_FILE.replace("\\", "/"):
                continue
            skills.append(rel_path)
    return {"skills": skills}


# ── 長期記憶 ──
@router.get("/api/memory")
def get_memory():
    """提供給前端的長期記憶檢視 API"""
    try:
        from memory_manager import core_memory
        records = []
        if os.path.exists(core_memory.long_file):
            with open(core_memory.long_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            records.append(json.loads(line))
                        except Exception:
                            continue
        records.reverse()
        return {"memories": records, "count": len(records), "ok": True}
    except Exception as e:
        log.error(f"取得長期記憶失敗：{e}")
        return JSONResponse({"error": str(e)}, status_code=500)
