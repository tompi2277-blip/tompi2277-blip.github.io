"""
routers/mission_router.py
自主任務（Missions）相關 API：
  GET    /api/missions
  POST   /api/missions
  PATCH  /api/missions/{mid}
  DELETE /api/missions/{mid}
  POST   /api/missions/{mid}/run
  GET    /api/missions/{mid}/reports
  GET    /api/missions/{mid}/reports/{filename}
  GET    /api/missions/{mid}/checkpoint     — checkpoint 狀態
  POST   /api/missions/{mid}/checkpoint     — 手動儲存 checkpoint
  GET    /api/missions/{mid}/trace          — 取得執行軌跡
  GET    /api/memory/stats                  — 記憶治理統計
  POST   /api/memory/prune                  — 手動觸發記憶清理
"""
import os
import glob
import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from fastapi import Request

from config import BASE_DIR
from mission_storage import MISSIONS_OUTPUT_DIR

router = APIRouter(tags=["missions"])

# 由 app.py 注入
_mission_mgr = None

def init(mission_mgr):
    global _mission_mgr
    _mission_mgr = mission_mgr


@router.get("/api/missions")
def list_missions():
    """列出所有任務，即時計算未執行任務的模型路由"""
    from datetime import datetime
    from model_router import ModelRouter
    from providers import get_system_provider, PROVIDER_REGISTRY
    router = ModelRouter()
    missions = _mission_mgr.missions
    default_provider = get_system_provider()
    default_model = PROVIDER_REGISTRY[default_provider].get("default_model", "agnes-3.0-flash")
    for m in missions:
        mt = m.get("template") or "general"
        m["model_routing"] = router.select_model(mt, default_provider, default_model)
    return {"missions": missions}


@router.post("/api/missions")
async def create_mission(request: Request):
    """建立新任務"""
    try:
        body = await request.json()
        topic        = body.get("topic", "").strip()
        requirements = body.get("requirements", "").strip()
        frequency    = int(body.get("frequency", 60))
        skills       = body.get("skills", [])
        thinking_enabled = body.get("thinking_enabled", False)
        reasoning_effort = body.get("reasoning_effort", "medium")
        model_override = (body.get("model_name") or body.get("model_override") or "").strip() or None
        provider_override = (body.get("provider") or body.get("provider_override") or "").strip() or None
        required_tool = (body.get("required_tool") or "").strip() or None
        required_tool_action = (body.get("required_tool_action") or "").strip() or None
        max_steps = body.get("max_steps") or None
        schedule_time = (body.get("schedule_time") or "").strip() or None
        if not topic or not requirements:
            return JSONResponse({"error": "topic 與 requirements 必填"}, status_code=400)
        mission = _mission_mgr.add_mission(topic, requirements, frequency, skills,
                                            thinking_enabled=thinking_enabled,
                                            reasoning_effort=reasoning_effort,
                                            model_override=model_override,
                                            provider_override=provider_override,
                                            required_tool=required_tool,
                                            required_tool_action=required_tool_action,
                                            max_steps=max_steps,
                                            schedule_time=schedule_time)
        return {"ok": True, "mission": mission}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.patch("/api/missions/{mid}")
async def update_mission(mid: str, request: Request):
    """更新任務（狀態 / 頻率等）"""
    try:
        body    = await request.json()
        updated = _mission_mgr.update_mission(mid, body)
        if updated:
            return {"ok": True, "mission": updated}
        return JSONResponse({"error": f"找不到任務：{mid}"}, status_code=404)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.get("/api/missions/{mid}")
def get_mission(mid: str):
    """取得單一任務詳情（含 checkpoint 狀態）"""
    from checkpoint import CheckpointManager
    mission = _mission_mgr.get_mission(mid)
    if not mission:
        return JSONResponse({"error": f"找不到任務：{mid}"}, status_code=404)
    ckpt = CheckpointManager()
    checkpoints = ckpt.list_checkpoints(mid)
    mission = dict(mission)
    mission["checkpoint_count"] = len(checkpoints)
    mission["has_checkpoint"] = len(checkpoints) > 0
    return {"mission": mission}


@router.delete("/api/missions/{mid}")
def delete_mission(mid: str):
    """刪除任務"""
    _mission_mgr.delete_mission(mid)
    return {"ok": True}


@router.post("/api/missions/{mid}/run")
async def run_mission_now(mid: str, request: Request):
    """立即執行指定任務（不等下次排程）"""
    from logger import log
    mission = _mission_mgr.get_mission(mid)
    if not mission:
        return JSONResponse({"error": f"找不到任務：{mid}"}, status_code=404)
    if mid in _mission_mgr._scheduled:
        return {"ok": False, "message": "任務已在排程佇列中"}
    existing = _mission_mgr.running_tasks.get(mid)
    if existing and not existing.done():
        return {"ok": False, "message": "任務正在執行中"}

    try:
        body = await request.json()
    except Exception:
        body = {}
    model_override = body.get("model_name")
    provider_override = body.get("provider")
    asyncio.create_task(_mission_mgr.run_now_with_semaphore(mission, model_override=model_override, provider_override=provider_override))
    log.info(f"🚀 [Manual] 任務 {mid} ({mission['topic']}) 手動觸發 | model={model_override}")
    return {"ok": True, "message": f"任務 {mid} 已啟動", "model_routing": mission.get("model_routing")}


@router.get("/api/missions/{mid}/reports")
def get_mission_reports(mid: str):
    """取得指定任務的所有報告清單"""
    report_dir = os.path.join(MISSIONS_OUTPUT_DIR, mid)
    if not os.path.exists(report_dir):
        return {"reports": []}
    files = sorted(glob.glob(os.path.join(report_dir, "*.md")), reverse=True)
    reports = []
    for fp in files:
        fname = os.path.basename(fp)
        try:
            with open(fp, "r", encoding="utf-8") as f:
                preview = f.read(300)
        except Exception:
            preview = ""
        reports.append({"filename": fname, "preview": preview})
    return {"reports": reports}


@router.get("/api/missions/{mid}/reports/{filename}")
def get_mission_report_content(mid: str, filename: str):
    """取得單一報告的完整內容"""
    report_dir = os.path.join(MISSIONS_OUTPUT_DIR, mid)
    filepath   = os.path.join(report_dir, filename)
    if not os.path.exists(filepath):
        return JSONResponse({"error": "報告不存在"}, status_code=404)
    with open(filepath, "r", encoding="utf-8") as f:
        return {"content": f.read()}


@router.get("/api/missions/{mid}/evaluations")
def get_mission_evaluations(mid: str):
    """取得指定任務的所有評估記錄"""
    try:
        from auto_evaluator import get_mission_evaluations as _get_evals
        evals = _get_evals(mid)
        return {"evaluations": evals}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.get("/api/evolution/rules")
def get_evolution_rules():
    """取得當前演化規則"""
    try:
        from evolution_engine import EvolutionEngine
        evo = EvolutionEngine()
        return {"rules": evo.rules}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.post("/api/evolution/rules")
async def add_evolution_rule(request: Request):
    """新增手動演化規則"""
    try:
        body = await request.json()
        trigger = body.get("trigger", "").strip()
        instruction = body.get("instruction", "").strip()
        if not instruction:
            return JSONResponse({"error": "instruction 必填"}, status_code=400)
        from evolution_engine import EvolutionEngine
        evo = EvolutionEngine()
        evo.add_manual_rule(trigger, instruction)
        return {"ok": True, "message": "手動規則已新增"}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ── Checkpoint API ─────────────────────────────────────────


@router.get("/api/missions/{mid}/checkpoint")
def get_mission_checkpoint(mid: str):
    """取得指定任務的 checkpoint 狀態"""
    try:
        from checkpoint import CheckpointManager
        ckpt = CheckpointManager()
        checkpoints = ckpt.list_checkpoints(mid)
        return {"mission_id": mid, "checkpoints": checkpoints, "count": len(checkpoints)}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.post("/api/missions/{mid}/checkpoint")
async def save_mission_checkpoint(mid: str, request: Request):
    """手動建立 checkpoint（保留當前狀態快照）"""
    try:
        body = await request.json()
        phase = body.get("phase", "manual")
        state = body.get("state", {})
        from checkpoint import CheckpointManager
        ckpt = CheckpointManager()
        path = ckpt.save(mid, phase, state, meta={"source": "api"})
        return {"ok": True, "path": path}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.get("/api/missions/{mid}/trace")
def get_mission_trace(mid: str):
    """取得指定任務的最新執行軌跡"""
    try:
        from run_trace import RunTracer
        trace_dir = "output/runs"
        tracers = RunTracer.load_by_mission(mid, log_dir=trace_dir)
        if not tracers:
            return {"mission_id": mid, "traces": [], "message": "無執行軌跡"}
        return {
            "mission_id": mid,
            "traces": [
                {
                    "run_id": t.run_id,
                    "events": [e.to_dict() for e in t.events[-50:]],
                    "summary": t.summary(),
                }
                for t in tracers[:5]
            ]
        }
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ── 記憶治理 API ─────────────────────────────────────────


@router.get("/api/memory/stats")
def get_memory_stats():
    """取得記憶治理統計資料"""
    try:
        from memory_manager import governance_stats
        stats = governance_stats()
        return {"ok": True, "stats": stats}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@router.post("/api/memory/prune")
def trigger_memory_prune():
    """手動觸發記憶治理清理"""
    try:
        from memory_manager import governance_prune
        result = governance_prune()
        return {"ok": True, "result": result}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
