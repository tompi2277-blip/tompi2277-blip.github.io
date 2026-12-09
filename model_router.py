"""
model_router.py
P2: 追蹤 (task_type, provider, model) 表現
P3: 根據歷史數據自動選最佳模型
"""
import os
import json
from datetime import datetime
from logger import log
from config import BASE_DIR
from providers import is_quota_blocked

PERF_FILE = os.path.join(BASE_DIR, "data", "model_performance.json")
MIN_SAMPLES = 5       # 最低信心門檻：至少 5 次樣本才信任歷史數據


class ModelPerformanceTracker:
    """P2: 追蹤並聚合每個 (task_type, provider, model) 的表現"""

    def __init__(self):
        self.data = self._load()

    def _load(self) -> dict:
        try:
            if os.path.exists(PERF_FILE):
                with open(PERF_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            log.warning(f"[ModelRouter] 讀取 model_performance.json 失敗，使用空資料: {e}")
        return {"version": 1, "last_updated": None, "performance": {}}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(PERF_FILE), exist_ok=True)
            self.data["last_updated"] = datetime.now().isoformat()
            with open(PERF_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log.warning(f"[ModelRouter] 儲存 model_performance.json 失敗: {e}")

    def _key(self, task_type, provider, model) -> str:
        return f"{task_type or 'general'}/{provider}/{model}"

    def update(self, task_type, provider, model, score, elapsed, success=True):
        """更新一個 (task_type, provider, model) 的聚合指標"""
        if not provider or not model:
            return
        key = self._key(task_type, provider, model)
        entry = self.data["performance"].setdefault(key, {
            "avg_score": 0.0,
            "sample_count": 0,
            "total_elapsed": 0.0,
            "success_count": 0,
            "last_updated": None,
        })
        n = entry["sample_count"]
        old_avg = entry["avg_score"]
        entry["avg_score"] = round((old_avg * n + score) / (n + 1), 1)
        entry["sample_count"] = n + 1
        entry["total_elapsed"] = round(entry.get("total_elapsed", 0) + elapsed, 1)
        if success:
            entry["success_count"] = entry.get("success_count", 0) + 1
        entry["last_updated"] = datetime.now().isoformat()
        self._save()
        log.debug(f"[ModelRouter] 更新追蹤: {key} → avg={entry['avg_score']}, samples={entry['sample_count']}")

    def query(self, task_type) -> list:
        """查詢指定 task_type 的所有 (provider, model) 表現，按分數排序"""
        results = []
        tt_filter = task_type or "general"
        for key, entry in self.data["performance"].items():
            parts = key.split("/", 2)
            if len(parts) < 3:
                continue
            tt, prov, mdl = parts[0], parts[1], parts[2]
            # 匹配：精確 task_type 或 "general" 通用
            if tt != tt_filter and tt != "general":
                continue
            if entry["sample_count"] < MIN_SAMPLES:
                continue
            reliability = entry["success_count"] / entry["sample_count"]
            avg_elapsed = entry["total_elapsed"] / entry["sample_count"]
            results.append({
                "provider": prov,
                "model": mdl,
                "task_type": tt,
                "avg_score": entry["avg_score"],
                "sample_count": entry["sample_count"],
                "reliability": round(reliability, 3),
                "avg_elapsed": round(avg_elapsed, 1),
            })
        results.sort(key=lambda x: (-x["avg_score"], -x["reliability"]))
        return results

    def get_stats(self) -> dict:
        """回傳所有追蹤數據的摘要"""
        perf = self.data.get("performance", {})
        total_entries = len(perf)
        total_samples = sum(e.get("sample_count", 0) for e in perf.values())
        return {
            "total_entries": total_entries,
            "total_samples": total_samples,
            "last_updated": self.data.get("last_updated"),
        }


# 定時任務預設使用的模型（各任務類型未特別指定時共用）
DEFAULT_MISSION_PROVIDER = "nvidia"
DEFAULT_MISSION_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

MISSION_TYPE_MODEL_MAP = {
    "general":  (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL),
    "news":     (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL),
    "research": (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL),
    "analysis": (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL),
    "log_scan": (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL),
}


class ModelRouter:
    """P3: 根據歷史表現自動選最佳模型"""

    def __init__(self):
        self.tracker = ModelPerformanceTracker()

    def select_model(self, task_type, current_provider=None, current_model=None) -> dict:
        """
        固定指定模型（關閉演化學習）。
        一律回傳 MISSION_TYPE_MODEL_MAP 中該任務類型的固定 (provider, model)。
        P2: 若映射模型正被配額斷路器阻擋（當日 RPD 用盡），自動改派 gemini-3.5-flash-lite。
        """
        mapped_prov, mapped_model = MISSION_TYPE_MODEL_MAP.get(
            task_type, (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL)
        )
        if is_quota_blocked(mapped_prov, mapped_model):
            log.warning(
                f"[ModelRouter] 原映射模型配額斷路中，自動改派："
                f"{mapped_prov}/{mapped_model} → gemini/gemini-3.5-flash-lite（任務類型「{task_type}」）"
            )
            return {
                "provider": "gemini",
                "model": "gemini-3.5-flash-lite",
                "reason": f"原映射模型 {mapped_prov}/{mapped_model} 配額斷路中，自動改派 Gemini 3.5 Flash-Lite（任務類型「{task_type}」）",
                "confidence": 1.0,
                "source": "reroute-quota",
                "candidates_count": 0,
            }
        return {
            "provider": mapped_prov,
            "model": mapped_model,
            "reason": f"固定指定模型（任務類型「{task_type}」）",
            "confidence": 1.0,
            "source": "fixed",
            "candidates_count": 0,
        }

    def _default_result(self, task_type, provider, model):
        mapped_prov, mapped_model = MISSION_TYPE_MODEL_MAP.get(
            task_type, (DEFAULT_MISSION_PROVIDER, DEFAULT_MISSION_MODEL)
        )
        return {
            "provider": mapped_prov or provider or DEFAULT_MISSION_PROVIDER,
            "model": mapped_model or model or DEFAULT_MISSION_MODEL,
            "reason": f"無足夠歷史數據，依任務類型「{task_type}」使用預設",
            "confidence": 0,
            "source": "default",
            "candidates_count": 0,
        }
