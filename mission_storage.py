import os
import json
import uuid
import shutil
from datetime import datetime, timedelta
from logger import log
from config import BASE_DIR
from providers import get_sync_client, get_system_provider, PROVIDER_REGISTRY

MISSIONS_FILE = os.path.join(BASE_DIR, "data", "missions.json")
MISSIONS_OUTPUT_DIR = os.path.join(BASE_DIR, "output", "missions")

# 不寫入快取的工具（二進位或不需要快取）
CACHE_EXCLUDE_TOOLS = {"read_image", "screenshot"}

MISSION_TYPE_OPTIONS = ["general", "news", "research", "analysis", "log_scan"]


def compute_next_run(frequency_minutes, schedule_time=None, now=None):
    """計算下一次執行時間。

    schedule_time 格式為 "HH:MM"；有設定時對齊每日固定時刻，
    否則沿用舊行為（現在 + frequency 分鐘）。
    """
    now = now or datetime.now()
    raw = (schedule_time or "").strip()
    if raw:
        try:
            hh, mm = (int(x) for x in raw.split(":", 1))
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                raise ValueError("time out of range")
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            return target.isoformat()
        except (ValueError, TypeError) as e:
            log.warning(f"[Mission] schedule_time 格式錯誤 ({raw}): {e}，改用 frequency")
    return (now + timedelta(minutes=int(frequency_minutes))).isoformat()

def auto_classify_mission_type(topic: str, requirements: str) -> str:
    """根據任務主題與要求，自動分類 mission_type。若 LLM 呼叫失敗則回傳 general"""
    prompt = [
        {"role": "system", "content": (
            "你是一個任務分類助手。請根據任務的主題與要求，判斷最適合的任務類型。\n"
            "請直接輸出以下其中一個分類（不要其他文字）：\n"
            "- general：一般任務，無特定分類\n"
            "- news：新聞摘要、即時資訊收集\n"
            "- research：深度研究、多方分析、推演預測\n"
            "- analysis：數據分析、市場分析、財報解讀\n"
            "- log_scan：系統日誌掃描與分析"
        )},
        {"role": "user", "content": f"主題：{topic}\n要求：{requirements[:500]}"}
    ]
    try:
        prov = get_system_provider()
        mdl = PROVIDER_REGISTRY[prov].get("default_model", "agnes-3.0-flash")
        client = get_sync_client(prov)
        resp = client.chat.completions.create(
            model=mdl,
            messages=prompt,
            max_tokens=20,
            temperature=0,
        )
        raw = (resp.choices[0].message.content or "").strip().lower()
        for t in MISSION_TYPE_OPTIONS:
            if t in raw:
                log.info(f"[Mission] AI 自動分類：{topic} → {t}")
                return t
        log.warning(f"[Mission] AI 分類結果無法解析：{raw}，退回 general")
        return "general"
    except Exception as e:
        log.warning(f"[Mission] AI 分類呼叫失敗 ({topic}): {e}，退回 general")
        return "general"

class MissionStorage:
    def __init__(self):
        self.missions = []
        self.load_missions()

    def load_missions(self):
        if os.path.exists(MISSIONS_FILE):
            try:
                with open(MISSIONS_FILE, "r", encoding="utf-8") as f:
                    self.missions = json.load(f)
            except Exception as e:
                log.error(f"Failed to load missions: {e}")
                self.missions = []
        else:
            self.missions = []

    def save_missions(self):
        os.makedirs(os.path.dirname(MISSIONS_FILE), exist_ok=True)
        try:
            with open(MISSIONS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.missions, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log.error(f"Failed to save missions: {e}")

    def get_mission(self, mission_id):
        for m in self.missions:
            if m["id"] == mission_id:
                return m
        return None

    def add_mission(self, topic, requirements, frequency, skills=None, template=None,
                     thinking_enabled=False, reasoning_effort="medium",
                     model_override=None, provider_override=None, required_tool=None,
                     required_tool_action=None, max_steps=None, schedule_time=None):
        if template is None:
            template = auto_classify_mission_type(topic, requirements)
        mid = str(uuid.uuid4())[:8]
        mission = {
            "id": mid,
            "topic": topic,
            "requirements": requirements,
            "frequency": int(frequency),
            "schedule_time": (schedule_time or "").strip() or None,
            "status": "enabled",
            "skills": skills or [],
            "template": template,
            "thinking_enabled": thinking_enabled,
            "reasoning_effort": reasoning_effort,
            "model_override": model_override or None,
            "provider_override": provider_override or None,
            "required_tool": required_tool or None,
            "required_tool_action": required_tool_action or None,
            "max_steps": int(max_steps) if max_steps else None,
            "last_run": None,
            "next_run": compute_next_run(frequency, schedule_time),
            "created_at": datetime.now().isoformat(),
            "avg_score": None,
            "eval_count": 0,
            "last_score": None,
            "best_score": None,
        }
        self.missions.append(mission)
        self.save_missions()
        return mission

    def delete_mission(self, mission_id):
        self.missions = [m for m in self.missions if m["id"] != mission_id]
        self.save_missions()
        report_dir = os.path.join(MISSIONS_OUTPUT_DIR, mission_id)
        if os.path.exists(report_dir):
            try:
                shutil.rmtree(report_dir)
                log.info(f"已刪除任務報告資料夾：{report_dir}")
            except Exception as e:
                log.error(f"刪除報告資料夾失敗 [{mission_id}]: {e}")

    def update_mission(self, mission_id, updates):
        for m in self.missions:
            if m["id"] == mission_id:
                m.update(updates)
                self.save_missions()
                return m
        return None

    # --- Cache Management ---

    def write_to_cache(self, mission_id: str, tool_name: str, arguments: dict, content: str):
        if tool_name in CACHE_EXCLUDE_TOOLS:
            return
        if len(content) < 300:
            return
        
        try:
            cache_dir = os.path.join(MISSIONS_OUTPUT_DIR, mission_id, "cache")
            os.makedirs(cache_dir, exist_ok=True)
            cache_path = os.path.join(cache_dir, f"mission_{mission_id}_cache.md")
            
            url = arguments.get("url", "")
            query = arguments.get("query", "")
            selector = arguments.get("selector", "")
            marker = url or query or selector or tool_name
            
            MAX_CACHE_SIZE = 8000
            
            with open(cache_path, "a", encoding="utf-8") as cf:
                cf.write(f"\n\n## [{tool_name}] {marker[:100]}\n")
                cf.write(f"執行時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                
                if len(content) > MAX_CACHE_SIZE:
                    cf.write(content[:MAX_CACHE_SIZE//2])
                    cf.write(f"\n... [中間省略 {len(content) - MAX_CACHE_SIZE} 字] ...\n")
                    cf.write(content[-MAX_CACHE_SIZE//2:])
                else:
                    cf.write(content)
                cf.write("\n---\n")
            
            log.info(f"[Mission {mission_id}] 已寫入快取：{tool_name} ({len(content)} 字)")
        except Exception as e:
            log.warning(f"[Mission {mission_id}] 快取寫入失敗：{e}")

    def read_cache(self, mission_id: str) -> str:
        cache_path = os.path.join(MISSIONS_OUTPUT_DIR, mission_id, "cache", f"mission_{mission_id}_cache.md")
        if not os.path.exists(cache_path):
            return ""
        
        try:
            with open(cache_path, "r", encoding="utf-8") as cf:
                content = cf.read().strip()
            if content:
                log.info(f"[Mission {mission_id}] 讀取快取：{len(content)} 字")
                # 從尾部讀取，保留最新 N 筆搜尋結果（重要：新資料比舊資料有價值）
                MAX_CACHE_READ = 8000
                if len(content) > MAX_CACHE_READ:
                    # 找最近的 "---\n\n## " 作為分段點，確保不切斷 entry
                    tail = content[-MAX_CACHE_READ:]
                    sep = tail.find("---\n\n## ")
                    if sep != -1:
                        content = tail[sep + 5:]
                    else:
                        content = tail
                    log.info(f"[Mission {mission_id}] 快取截斷至最新 {len(content)} 字")
            return content
        except Exception as e:
            log.warning(f"[Mission {mission_id}] 讀取快取失敗：{e}")
            return ""

    def clear_cache(self, mission_id: str):
        cache_path = os.path.join(MISSIONS_OUTPUT_DIR, mission_id, "cache", f"mission_{mission_id}_cache.md")
        if os.path.exists(cache_path):
            try:
                os.remove(cache_path)
                log.info(f"[Mission {mission_id}] 已清除舊快取")
            except Exception as e:
                log.warning(f"[Mission {mission_id}] 清除快取失敗：{e}")
