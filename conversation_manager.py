import os
import json
import asyncio
from datetime import datetime
from logger import log
from config import CONVERSATIONS_DIR


class ConversationManager:

    @staticmethod
    def _path(conv_id: str) -> str:
        return os.path.join(CONVERSATIONS_DIR, f"{conv_id}.json")

    @staticmethod
    def list_conversations() -> list[dict]:
        """回傳所有歷史對話摘要，依建立時間新→舊排序"""
        if not os.path.isdir(CONVERSATIONS_DIR):
            return []
        results = []
        for fname in os.listdir(CONVERSATIONS_DIR):
            if not fname.endswith(".json"):
                continue
            path = os.path.join(CONVERSATIONS_DIR, fname)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                results.append({
                    "id":           data.get("id", fname[:-5]),
                    "topic":        data.get("topic", "未命名對話"),
                    "created_at":   data.get("created_at", ""),
                    "provider":     data.get("provider", ""),
                    "model":        data.get("model", ""),
                    "message_count": data.get("message_count", 0),
                })
            except Exception as e:
                log.warning(f"讀取歷史對話失敗 [{fname}]: {e}")
        results.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return results

    @staticmethod
    def get_conversation(conv_id: str) -> dict | None:
        """讀取單一完整對話"""
        path = ConversationManager._path(conv_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log.error(f"讀取對話 [{conv_id}] 失敗: {e}")
            return None

    @staticmethod
    def save_conversation(conv_id: str, sess: dict, topic: str = ""):
        """儲存/覆蓋對話到 conversations/{conv_id}.json"""
        messages = sess.get("messages", [])

        topic = ""
        for m in messages:
            if m.get("role") == "user":
                content = str(m.get("content", "")).strip()
                topic = content[:30]
                break
        if not topic:
            topic = "未命名對話"

        path = ConversationManager._path(conv_id)
        display_messages = [m for m in messages if m.get("role") != "system"]
        data = {
            "id":            conv_id,
            "topic":         topic or "未命名對話",
            "created_at":    sess.get("start_time", datetime.now().isoformat()),
            "updated_at":    datetime.now().isoformat(),
            "provider":      sess.get("provider", ""),
            "model":         sess.get("model_name", ""),
            "message_count": len(display_messages),
            "messages":      messages,
            "tool_stats":    sess.get("tool_stats", {}),
            "token_usage": {
                "cumulative_prompt":     sess.get("cumulative_prompt_tokens", 0),
                "cumulative_completion": sess.get("cumulative_completion_tokens", 0),
            },
        }
        os.makedirs(CONVERSATIONS_DIR, exist_ok=True)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            log.info(f"對話已儲存 [{conv_id}]: {topic}")
        except Exception as e:
            log.error(f"儲存對話 [{conv_id}] 失敗: {e}")

    @staticmethod
    def delete_conversation(conv_id: str) -> bool:
        path = ConversationManager._path(conv_id)
        if os.path.exists(path):
            try:
                os.remove(path)
                log.info(f"對話已刪除 [{conv_id}]")
                return True
            except Exception as e:
                log.error(f"刪除對話 [{conv_id}] 失敗: {e}")
                return False
        return False

    @staticmethod
    async def generate_topic(sess: dict) -> str:
        """非同步調用 LLM 生成對話主題（5-15 字），失敗則以第一則用戶訊息當標題"""
        messages = sess.get("messages", [])
        non_system = [m for m in messages if m.get("role") != "system"]
        if len(non_system) < 2:
            return "簡短對話"

        first_user = ""
        for m in messages:
            if m.get("role") == "user":
                first_user = str(m.get("content", ""))[:30]
                break

        try:
            from providers import get_sync_client, resolve_model, sess_provider
            provider = sess_provider(sess)
            model_name = sess.get("model_name", "local-model")
            model = resolve_model(provider, model_name)

            if not model or model == "local-model":
                fallback = first_user or "未命名對話"
                log.info(f"對話主題（跳過LLM，無可用模型）: {fallback}")
                return fallback

            sample = []
            for m in non_system[-6:]:
                role = m.get("role", "")
                content = str(m.get("content", ""))[:300]
                if role in ("user", "assistant"):
                    sample.append(f"[{role}]: {content}")

            prompt_text = "\n".join(sample[-6:])
            topic_prompt = [
                {"role": "system", "content": "你負責為對話下標題。請根據以下對話內容，用5-15個字以繁體中文或英文總結出一個精確的主題標題。嚴格禁止使用簡體中文。只輸出標題本身，不要任何說明或符號。"},
                {"role": "user", "content": prompt_text},
            ]

            def _sync_call():
                return get_sync_client(provider).chat.completions.create(
                    model=model,
                    messages=topic_prompt,
                    max_tokens=30,
                    temperature=0.3,
                    timeout=10,
                )

            response = await asyncio.wait_for(
                asyncio.to_thread(_sync_call),
                timeout=15
            )
            topic = (response.choices[0].message.content or "").strip().strip('"').strip("'")
            if topic:
                log.info(f"對話主題生成: {topic}")
                return topic[:30]

            log.warning("LLM 回傳空主題，改用第一則用戶訊息")
        except asyncio.TimeoutError:
            log.warning("生成對話主題逾時，改用第一則用戶訊息")
        except Exception as e:
            log.warning(f"生成對話主題失敗: {e}，改用第一則用戶訊息")

        fallback = first_user or "未命名對話"
        return fallback
