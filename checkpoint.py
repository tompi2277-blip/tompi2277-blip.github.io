import json
import os
import time
from datetime import datetime, timezone
from typing import Optional, Any
from logger import log

CHECKPOINT_DIR = "output/checkpoints"
DEFAULT_TTL = 86400  # 1 天


def _ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)


def _path(mission_id: str, phase: str, base_dir: str = CHECKPOINT_DIR) -> str:
    return os.path.join(base_dir, f"{mission_id}_{phase}.json")


class CheckpointManager:
    """任務中斷點管理。支援儲存、恢復、列舉、清理過期。

    Usage:
        mgr = CheckpointManager()
        mgr.save("mission_001", "planner", {"plan": {...}})
        state = mgr.load("mission_001", "planner")
    """

    def __init__(self, base_dir: str = CHECKPOINT_DIR, ttl: int = DEFAULT_TTL):
        self.base_dir = base_dir
        self.ttl = ttl

    def save(self, mission_id: str, phase: str, state: dict, meta: Optional[dict] = None) -> str:
        _ensure_dir(self.base_dir)
        record = {
            "mission_id": mission_id,
            "phase": phase,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "state": state,
            "meta": meta or {},
        }
        filepath = _path(mission_id, phase, self.base_dir)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
        log.debug(f"[Checkpoint] saved {mission_id}/{phase} → {filepath}")
        return filepath

    def load(self, mission_id: str, phase: str) -> Optional[dict]:
        filepath = _path(mission_id, phase, self.base_dir)
        if not os.path.exists(filepath):
            return None
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                record = json.load(f)
            return record.get("state")
        except (json.JSONDecodeError, OSError) as e:
            log.warning(f"[Checkpoint] load failed {filepath}: {e}")
            return None

    def delete(self, mission_id: str, phase: str) -> bool:
        filepath = _path(mission_id, phase, self.base_dir)
        if os.path.exists(filepath):
            os.remove(filepath)
            log.debug(f"[Checkpoint] deleted {filepath}")
            return True
        return False

    def delete_mission(self, mission_id: str):
        for phase in ("planner", "executor", "reviewer", "mission"):
            self.delete(mission_id, phase)

    def list_checkpoints(self, mission_id: Optional[str] = None) -> list[dict]:
        _ensure_dir(self.base_dir)
        results = []
        for fname in os.listdir(self.base_dir):
            if not fname.endswith(".json"):
                continue
            if mission_id and not fname.startswith(mission_id):
                continue
            filepath = os.path.join(self.base_dir, fname)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    record = json.load(f)
                results.append({
                    "mission_id": record.get("mission_id"),
                    "phase": record.get("phase"),
                    "timestamp": record.get("timestamp"),
                    "file": fname,
                })
            except Exception:
                results.append({"mission_id": mission_id or "?", "file": fname, "error": "corrupt"})
        return results

    def prune_expired(self) -> int:
        _ensure_dir(self.base_dir)
        now = time.time()
        count = 0
        for fname in os.listdir(self.base_dir):
            filepath = os.path.join(self.base_dir, fname)
            try:
                mtime = os.path.getmtime(filepath)
                if now - mtime > self.ttl:
                    os.remove(filepath)
                    count += 1
            except OSError:
                continue
        return count
