"""
context_helper.py
從 LM Studio 查詢並更新 context size 的工具函式。
"""
import asyncio
from config import LM_STUDIO_URL
from logger import log


def _extract_loaded_ctx(model: dict) -> int:
    """從 LM Studio 模型物件取出使用者設定的 context 大小。
    優先取 loaded_context_length（使用者滑桿設定值），
    fallback 才取模型最高支援值。"""
    return (
        model.get("loaded_context_length") or   # 使用者在 LM Studio 設定的值
        model.get("n_ctx") or                    # llama.cpp 載入時的實際值
        model.get("context_length") or           # 模型最高支援（fallback）
        model.get("max_context_length") or
        model.get("context_size") or
        model.get("max_total_tokens")
    )


async def update_context_size_async(sid: str, session_mgr):
    """非同步從 LM Studio 更新使用者設定的 context size"""
    try:
        import httpx
        sess = session_mgr.get_session(sid)

        from providers import get_provider, sess_provider
        if not get_provider(sess_provider(sess)).get("context_size_from_lm"):
            return

        current_model = sess.get("model_name", "local-model")
        ctx_size = None

        async with httpx.AsyncClient() as client:
            # ── 優先：/api/v0/models（含 loaded_context_length）──
            try:
                resp = await client.get(f"{LM_STUDIO_URL}/api/v0/models", timeout=3.0)
                if resp.status_code == 200:
                    for model in resp.json().get("data", []):
                        if model.get("id") == current_model or model.get("path", "").endswith(current_model):
                            ctx_size = _extract_loaded_ctx(model)
                            break
            except Exception as e:
                log.debug(f"[ContextHelper] /api/v0/models 查詢失敗: {e}")

            # ── Fallback：/v1/models 清單 ──
            if not ctx_size:
                try:
                    resp2 = await client.get(f"{LM_STUDIO_URL}/v1/models", timeout=3.0)
                    if resp2.status_code == 200:
                        for model in resp2.json().get("data", []):
                            if model.get("id") == current_model:
                                ctx_size = _extract_loaded_ctx(model)
                                break
                except Exception as e:
                    log.debug(f"[ContextHelper] /v1/models 查詢失敗: {e}")

            # ── Fallback：/v1/models/{id} ──
            if not ctx_size:
                try:
                    resp3 = await client.get(f"{LM_STUDIO_URL}/v1/models/{current_model}", timeout=3.0)
                    if resp3.status_code == 200:
                        ctx_size = _extract_loaded_ctx(resp3.json())
                except Exception as e:
                    log.debug(f"[ContextHelper] /v1/models/{{id}} 查詢失敗: {e}")

        if ctx_size:
            sess["context_size"] = ctx_size
            log.info(f"非同步更新 context size：{ctx_size}（模型：{current_model}）")
    except Exception as e:
        log.debug(f"非同步更新 context size 失敗：{e}")
