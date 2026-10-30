import re
import httpx
from datetime import datetime
from logger import log
from config import (
    LM_STUDIO_URL, TOKEN_CHARS_PER_TOKEN, COMPRESS_RATIO, 
    COMPRESS_KEEP_ROUNDS, COMPRESS_FALLBACK_MSGS, WORKING_MEMORY_KEEP_HISTORY,
    SKILL_INJECT_TAG
)
from mcp_session_state import SessionState
from memory_manager import save_memory

class ContextEngine:
    @staticmethod
    async def get_real_context_size(model_name: str = "local-model") -> int:
        """從 LM Studio 獲取使用者設定的 context size"""
        def _extract(m: dict) -> int:
            return (
                m.get("loaded_context_length") or
                m.get("n_ctx") or
                m.get("context_length") or
                m.get("max_context_length") or
                m.get("context_size") or
                m.get("max_total_tokens")
            )
        try:
            async with httpx.AsyncClient() as client:
                ctx_size = None
                try:
                    resp = await client.get(f"{LM_STUDIO_URL}/api/v0/models", timeout=3.0)
                    if resp.status_code == 200:
                        matched = None
                        first_loaded = None
                        for model in resp.json().get("data", []):
                            if model.get("state", "") != "loaded": continue
                            sz = _extract(model)
                            if sz and first_loaded is None: first_loaded = sz
                            if sz and (model.get("id") == model_name or model.get("path", "").endswith(model_name)):
                                matched = sz
                                break
                        ctx_size = matched or first_loaded
                except Exception as e:
                    log.debug(f"[ContextEngine] /api/v0/models 查詢失敗: {e}")

                if not ctx_size:
                    try:
                        resp2 = await client.get(f"{LM_STUDIO_URL}/v1/models", timeout=3.0)
                        if resp2.status_code == 200:
                            matched = None
                            first = None
                            for model in resp2.json().get("data", []):
                                sz = _extract(model)
                                if sz and first is None: first = sz
                                if sz and model.get("id") == model_name:
                                    matched = sz
                                    break
                            ctx_size = matched or first
                    except Exception as e:
                        log.debug(f"[ContextEngine] /v1/models 查詢失敗: {e}")
                
                if ctx_size:
                    log.info(f"獲取 context size：{ctx_size}（模型：{model_name}）")
                    return ctx_size
        except Exception as e:
            log.debug(f"獲取 context size 失敗：{e}")
        return 8192

    @staticmethod
    async def update_session_context_size(sess: dict):
        """更新 Session 的 Context Size"""
        from providers import get_provider, sess_provider
        cfg = get_provider(sess_provider(sess))

        # 非 local provider：從 registry 讀固定的 context_size
        if not cfg.get("context_size_from_lm"):
            model = sess.get("model_name")
            provider_ctx = None
            if model and "model_context_sizes" in cfg:
                provider_ctx = cfg["model_context_sizes"].get(model)
            if not provider_ctx:
                provider_ctx = cfg.get("context_size")
                
            if provider_ctx:
                sess["context_size"] = provider_ctx
                log.info(f"更新 session context size（{sess_provider(sess)} {model}）：{provider_ctx}")
            return

        # local：從 LM Studio 查詢
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(f"{LM_STUDIO_URL}/api/v0/models", timeout=3.0)
                if resp.status_code == 200:
                    for model in resp.json().get("data", []):
                        if model.get("state", "") != "loaded": continue
                        sz = (model.get("loaded_context_length") or model.get("n_ctx") or model.get("context_length"))
                        if sz:
                            sess["context_size"] = sz
                            real_id = model.get("id") or ""
                            if real_id and real_id != "local-model": sess["model_name"] = real_id
                            log.info(f"更新 session：model={sess['model_name']}, context={sz}")
                            return
        except Exception as e:
            log.debug(f"[ContextEngine] update_session_context_size 失敗: {e}")
        
        real_size = await ContextEngine.get_real_context_size(sess.get("model_name", "local-model"))
        if real_size and real_size != sess.get("context_size", 8192):
            sess["context_size"] = real_size

    @staticmethod
    def estimate_tokens(messages: list) -> int:
        """估算 token 數"""
        total = 0
        IMAGE_KEYWORDS = ("base64,", "image/png", "image/jpeg", "image/jpg", "__type__", "image_analysis", "image_b64", "data:image", "image_path", "mime")
        for m in messages:
            content = m.get("content", "")
            if isinstance(content, dict):
                if content.get("__type__") == "image_analysis": continue
                total += len(str(content))
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict):
                        if item.get("type") == "image_url": total += 850  # 圖片約 850 tokens
                        elif item.get("type") == "text": total += len(item.get("text", ""))
                        else: total += len(str(item))
                    else: total += len(str(item))
            elif isinstance(content, str):
                is_image = content.startswith("data:image/") and ";base64," in content
                total += 850 if is_image else len(content)
            else:
                total += len(str(content))
            for tc in m.get("tool_calls", []):
                if isinstance(tc, dict):
                    total += len(str(tc.get("function", {}).get("name", "")))
                    total += len(str(tc.get("function", {}).get("arguments", "")))
            # IFM 多輪回放欄位亦佔 context，一併估算（他家在發送層已剝離，此處多算只會提早壓縮，偏保守）
            _rc = m.get("reasoning_content", "")
            if isinstance(_rc, str) and _rc:
                total += len(_rc)
        return total // TOKEN_CHARS_PER_TOKEN

    @staticmethod
    def should_compress(sess: dict) -> bool:
        if sess.get("_just_compressed"):
            sess["_just_compressed"] = False
            return False
        real_tokens = sess.get("real_prompt_tokens", 0)
        estimated = ContextEngine.estimate_tokens(sess["messages"])
        check_tokens = max(real_tokens, estimated)
        ctx_size = sess.get("context_size", 8192)
        return check_tokens > int(ctx_size * COMPRESS_RATIO)

    @staticmethod
    def apply_compression(sess: dict, summary: str, build_prompt_func, get_skills_func, extract_skill_func):
        """應用對話壓縮"""
        session_id = sess.get("session_id", "unknown")
        real_tokens = sess.get("real_prompt_tokens", 0)
        estimated = ContextEngine.estimate_tokens(sess["messages"])
        check_tokens = max(real_tokens, estimated)
        ctx_size = sess.get("context_size", 8192)
        current_round = sess.get("current_round", 0)
        
        MAX_SUMMARY_CHARS = 800
        if len(summary) > MAX_SUMMARY_CHARS:
            summary = summary[:MAX_SUMMARY_CHARS] + "…（已截斷）"
        
        # 針對定時任務 (mission_開頭)，不儲存中間壓縮日誌，只留最終結論報告
        if not session_id.startswith("mission_"):
            seq = len(SessionState.read_session_log(session_id)) + 1
            SessionState.append_session_log(session_id, {
                "session": session_id, "seq": seq, "type": "summary",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "content": summary,
            })
        
        # 動態事實同步
        try:
            facts_match = re.search(r'✅【已確認的關鍵事實/數據】：\n([\s\S]+?)(?=\n\n|\n\d\.|\n⏳|$)', summary)
            if facts_match:
                for line in facts_match.group(1).strip().splitlines():
                    line = line.strip().lstrip("- ").lstrip("* ").strip()
                    if len(line) > 5: save_memory(line, memory_type="short", context_label=f"compress_{session_id}")
        except Exception as e:
            log.debug(f"[ContextEngine] 壓縮時同步 short memory 失敗: {e}")
        
        if "working_memory" not in sess: sess["working_memory"] = []
        sess["working_memory"].append(summary)
        sess["working_memory"] = sess["working_memory"][-WORKING_MEMORY_KEEP_HISTORY:]
        # 🛡️ 限制 working_memory 總字數 ≤ 2000，避免 system prompt 膨脹
        _wm_total = sum(len(w) for w in sess["working_memory"])
        while _wm_total > 2000 and len(sess["working_memory"]) > 1:
            sess["working_memory"].pop(0)
            _wm_total = sum(len(w) for w in sess["working_memory"])
        
        skills_to_keep = get_skills_func(sess, current_round)
        system_msg = {"role": "system", "content": build_prompt_func(sess)}
        bridge_msgs = [{"role": "user", "content": f"【系統通知】對話已自動壓縮（{check_tokens} tokens）。\n⛔ 禁止碎嘴。立刻執行。"}]
        
        compress_threshold = int(ctx_size * COMPRESS_RATIO)
        safe_limit = compress_threshold * 0.75
        current_estimated = ContextEngine.estimate_tokens([system_msg, *bridge_msgs])
        
        recent_msgs = []
        user_count = 0
        
        for m in reversed(sess["messages"]):
            if m.get("role") == "system":
                content = m.get("content", "")
                if SKILL_INJECT_TAG in content:
                    skill_name = extract_skill_func(content)
                    if skill_name and skill_name in skills_to_keep:
                        recent_msgs.insert(0, m)
                continue
            
            msg_tokens = ContextEngine.estimate_tokens([m])
            if current_estimated + msg_tokens > safe_limit and len(recent_msgs) > 0: break
            if m.get("role") == "user": user_count += 1
            recent_msgs.insert(0, m)
            current_estimated += msg_tokens
            if user_count >= COMPRESS_KEEP_ROUNDS: break
            
        # 清理不完整的工具呼叫序列 (避免 "Message has tool role, but no previous assistant message" 錯誤)
        while recent_msgs and recent_msgs[0].get("role") == "tool":
            recent_msgs.pop(0)

        if not recent_msgs:
            recent_msgs = [{"role": "user", "content": "請繼續執行未完成的任務。"}]
            
        sess["messages"] = [system_msg, *bridge_msgs, *recent_msgs]
        sess["real_prompt_tokens"] = 0
        sess["_just_compressed"] = True
        log.info(f"壓縮完成：{session_id} seq={seq}，保留技能 {skills_to_keep}")

    @staticmethod
    def prune_visual_context(messages: list, keep_count: int = 1) -> int:
        """物理清理歷史訊息中的圖片數據"""
        num_pruned = 0
        found_count = 0
        B64_PATTERN = re.compile(r'data:image/[^;]+;base64,[A-Za-z0-9+/=]{500,}')
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i]
            content = m.get("content", "")
            has_image = False
            if isinstance(content, str):
                if "base64," in content or "__image__" in content: has_image = True
            elif isinstance(content, list):
                if any(isinstance(item, dict) and item.get("type") == "image_url" for item in content): has_image = True
            elif isinstance(content, dict):
                if content.get("__type__") == "image_analysis" or "image_b64" in content: has_image = True
            
            if has_image:
                found_count += 1
                if found_count > keep_count:
                    if isinstance(content, str):
                        new_content = B64_PATTERN.sub("[Image Data Purged for Performance]", content)
                        if new_content != content:
                            messages[i]["content"] = new_content
                            num_pruned += 1
                    elif isinstance(content, list):
                        messages[i]["content"] = [{"type": "text", "text": "[Image Data Purged]"}]
                        num_pruned += 1
        return num_pruned
