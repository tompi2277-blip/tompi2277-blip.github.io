"""
routers/system_router.py
系統與效能監控相關 API：
  GET  /api/models
  GET  /api/system/vram
  GET  /api/system/context_size
  GET  /api/system/token_speed
  POST /api/system/reload_model
  POST /api/system/speed_threshold
  POST /api/system/auto_reload
"""
import os
import time
import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from config import LM_STUDIO_URL, COMPRESS_RATIO
from logger import log
from performance_monitor import get_token_monitor
from providers import get_async_client, get_provider, sess_provider
from context_helper import _extract_loaded_ctx

router = APIRouter(tags=["system"])

# session_mgr 由 app.py 在啟動時注入
_session_mgr = None

def init(session_mgr):
    global _session_mgr
    _session_mgr = session_mgr


# ──────────────────────────────────────────────────────────────
# LM Studio 快速探測 + down 狀態快取
# 用途：避免 UI 每次載入都等待 LM Studio timeout，未啟動時立即失敗。
# ──────────────────────────────────────────────────────────────
_LM_PROBE_TIMEOUT  = 0.4   # 探測連線的極短 timeout（秒）
_LM_DOWN_COOLDOWN  = 15    # 探測失敗後記住 down 多久（秒）
_LM_MODEL_TTL      = 15    # 模型清單快取有效時間（秒）
_CTX_CACHE_TTL      = 15   # context_size 快取有效時間（秒）

_lm_down_until   = 0.0     # 時間戳：在此之前視為 LM Studio 不可用
_lm_models_cache = None    # {"ts": float, "models": [...]}
_lm_models_cache_ts = 0.0


def _lm_is_down() -> bool:
    """LM Studio 是否處於已確認的 down 冷卻期（不重複探測）"""
    return time.time() < _lm_down_until


async def _lm_available() -> bool:
    """快速探測 LM Studio 是否可用；失敗則進入 down 冷卻並記住 15 秒。

    回傳 True 表示可用。永不拋例外。
    """
    global _lm_down_until
    if _lm_is_down():
        return False
    try:
        resp = await httpx.get(f"{LM_STUDIO_URL}/v1/models", timeout=_LM_PROBE_TIMEOUT)
        if resp.status_code == 200:
            return True
        _lm_down_until = time.time() + _LM_DOWN_COOLDOWN
        return False
    except Exception:
        _lm_down_until = time.time() + _LM_DOWN_COOLDOWN
        return False


def _lm_down_flag() -> bool:
    """公開的 down 旗標，供 UI 判斷是否顯示重試提示"""
    return _lm_is_down()


@router.get("/api/models")
async def list_models():
    # LM Studio 未啟動 -> 立即回傳，不等待
    if not await _lm_available():
        return {"models": [], "error": "LM Studio 未啟動", "lm_down": True}

    global _lm_models_cache, _lm_models_cache_ts
    now = time.time()
    if _lm_models_cache is not None and (now - _lm_models_cache_ts) < _LM_MODEL_TTL:
        return {"models": _lm_models_cache}

    try:
        client = get_async_client("local")
        models = [m.id for m in (await client.models.list()).data]
        _lm_models_cache = models
        _lm_models_cache_ts = now
        return {"models": models}
    except Exception as e:
        log.error(f"取得模型列表失敗：{e}")
        return {"models": [], "error": str(e), "lm_down": True}


@router.get("/api/providers")
def list_providers():
    """取得所有 Provider 的公開設定（用於 UI 顯示）"""
    from providers import get_public_registry
    return {"providers": get_public_registry()}


@router.get("/api/system/vram")
def get_vram():
    """取得 GPU VRAM 使用狀況"""
    try:
        from gpu_monitor import SystemMonitor
        summary = SystemMonitor.vram_summary()
        return JSONResponse(summary)
    except Exception as e:
        return JSONResponse({"error": str(e), "gpus": [], "total_mb": 0, "used_mb": 0, "free_mb": 0, "used_pct": 0})


@router.get("/api/system/context_size")
async def get_context_size(sid: str = "default"):
    """回傳使用者在 LM Studio 設定的 context 長度（非模型最高值）"""
    sess = _session_mgr.get_session(sid)

    # LM Studio 未啟動 -> 不查外部，直接用 session 預設值，秒回
    if _lm_is_down() or not await _lm_available():
        ctx_size = sess.get("context_size", 8192)
        compress_threshold = int(ctx_size * COMPRESS_RATIO)
        return {
            "model_id": sess.get("model_name", "local-model"),
            "context_size": ctx_size,
            "compress_threshold": compress_threshold,
            "compress_ratio": COMPRESS_RATIO,
            "source": "lm_down"
        }

    # 已查過且有快取 -> 直接回傳 session 值，避免每次載入都重打外部
    _ctx_ts = sess.get("_context_fetched_ts", 0.0)
    if _ctx_ts and (time.time() - _ctx_ts) < _CTX_CACHE_TTL:
        ctx_size = sess.get("context_size", 8192)
        compress_threshold = int(ctx_size * COMPRESS_RATIO)
        return {
            "model_id": sess.get("model_name", "local-model"),
            "context_size": ctx_size,
            "compress_threshold": compress_threshold,
            "compress_ratio": COMPRESS_RATIO,
            "source": "session_cache"
        }

    real_context_size = None
    source = "session_cache"

    try:
        import httpx
        current_model = sess.get("model_name", "local-model")
        _provider = sess_provider(sess)

        if get_provider(_provider).get("context_size_from_lm"):
            try:
                v0_resp = httpx.get(f"{LM_STUDIO_URL}/api/v0/models", timeout=3.0)
                if v0_resp.status_code == 200:
                    for model in v0_resp.json().get("data", []):
                        if model.get("id") == current_model or model.get("path", "").endswith(current_model):
                            real_context_size = _extract_loaded_ctx(model)
                            break
            except Exception as e:
                log.debug(f"[System] /api/v0/models 查詢失敗: {e}")

            if not real_context_size:
                try:
                    r1 = httpx.get(f"{LM_STUDIO_URL}/v1/models", timeout=3.0)
                    if r1.status_code == 200:
                        for model in r1.json().get("data", []):
                            if model.get("id") == current_model:
                                real_context_size = _extract_loaded_ctx(model)
                                break
                except Exception as e:
                    log.debug(f"[System] /v1/models 查詢失敗: {e}")

            if not real_context_size:
                try:
                    r2 = httpx.get(f"{LM_STUDIO_URL}/v1/models/{current_model}", timeout=3.0)
                    if r2.status_code == 200:
                        real_context_size = _extract_loaded_ctx(r2.json())
                except Exception as e:
                    log.debug(f"[System] /v1/models/{{model}} 查詢失敗: {e}")

            if real_context_size:
                sess["context_size"] = real_context_size
                sess["_context_fetched_ts"] = time.time()
                source = "lm_studio"
                log.info(f"取得模型 {current_model} context size：{real_context_size}")

    except Exception as e:
        log.debug(f"無法從 LM Studio 取得 context size：{e}")

    ctx_size = sess.get("context_size", 8192)
    compress_threshold = int(ctx_size * COMPRESS_RATIO)

    return {
        "model_id": sess.get("model_name", "local-model"),
        "context_size": ctx_size,
        "compress_threshold": compress_threshold,
        "compress_ratio": COMPRESS_RATIO,
        "source": source
    }


@router.get("/api/system/token_speed")
async def get_token_speed_stats():
    """取得 Token 生成速度統計"""
    monitor = get_token_monitor()
    return monitor.get_stats()


@router.post("/api/system/reload_model")
async def force_reload_model(request: Request):
    """手動強制重新載入模型"""
    monitor = get_token_monitor()
    success = await monitor.reload_model()
    return {
        "ok": success,
        "message": "模型已重新載入" if success else "重新載入失敗",
        "current_model": monitor.current_model_name if success else None
    }


@router.post("/api/system/speed_threshold")
async def set_speed_threshold(request: Request):
    """動態調整速度閾值（預設 3 t/s）"""
    body = await request.json()
    threshold = body.get("threshold", 3.0)
    monitor = get_token_monitor()
    monitor.set_threshold(threshold)
    return {"ok": True, "threshold": monitor.speed_threshold}


@router.post("/api/system/auto_reload")
async def set_auto_reload(request: Request):
    """啟用/停用自動重新載入"""
    body = await request.json()
    enabled = body.get("enabled", True)
    monitor = get_token_monitor()
    monitor.set_auto_reload(enabled)
    return {"ok": True, "auto_reload_enabled": monitor.auto_reload_enabled}
