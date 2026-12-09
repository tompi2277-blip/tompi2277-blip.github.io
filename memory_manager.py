import os
import json
import time
from datetime import datetime
from config import MEMORY_DIR
from logger import log

# ── 短期記憶治理參數 ──────────────────────────────
MEMORY_SHORT_BUDGET = 200      # 短期記憶最大條數
MEMORY_CLEANUP_INTERVAL = 300  # 最短清理間隔（秒），避免頻繁 I/O


class ShortMemoryCore:
    """短期記憶管理中心：只保留當日任務關鍵事實與數據。"""

    def __init__(self):
        self.short_file = os.path.join(MEMORY_DIR, "short.jsonl")
        os.makedirs(MEMORY_DIR, exist_ok=True)

        # 上次清理時間（避免頻繁 I/O）
        self._last_cleanup_time = 0.0

    def _log_access(self, action: str, context_label: str, message: str = ""):
        """記錄每次記憶存取的時間戳與上下文標籤"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        suffix = f" {message}" if message else ""
        log.info(f"[{timestamp}] [MemoryCore/SHORT] [Action: {action}] [Context: {context_label}]{suffix}")

    def _trace(self, event_type: str, label: str, data: dict = None):
        """記錄到 RunTracer（若整合則使用）。"""
        if data is None:
            data = {}
        data["memory_type"] = "short"
        data["label"] = label
        try:
            from run_trace import RunTracer
            t = RunTracer(run_id=f"memory_{datetime.now().strftime('%Y%m%d_%H%M%S')}", log_dir="output/runs")
            t.add_event(event_type, summary=f"memory/short/{label}", data=data, elapsed=0.0)
            t.save()
        except Exception as e:
            log.debug(f"記憶 trace 寫入失敗（已忽略）：{e}")

    def save_short_memory(self, content: str, context_label: str = "general") -> str:
        if not content or not content.strip():
            return "❌ 記憶內容不能為空"

        content = content.strip()
        self._log_access("save", context_label, f"Preview: {content[:30]}...")

        record = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": "short",
            "label": context_label,
            "content": content,
        }

        try:
            # 檢查重複
            if os.path.exists(self.short_file):
                with open(self.short_file, "r", encoding="utf-8") as f:
                    for line in f:
                        try:
                            old_record = json.loads(line)
                            if old_record.get("content", "") == content:
                                self._log_access("skip_save", context_label, "重複記錄已忽略")
                                return "✅ 記憶已存在（short）"
                        except Exception:
                            continue

            with open(self.short_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

            self._trace("memory_save", context_label)
            return "✅ 記憶已儲存（short）"
        except Exception as e:
            log.error(f"記憶儲存失敗：{e}")
            return f"❌ 記憶儲存失敗：{str(e)}"

    def _prune_short_memory_file(self):
        if not os.path.exists(self.short_file):
            return
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            with open(self.short_file, "r", encoding="utf-8") as f:
                all_lines = f.readlines()
            today_lines = []
            for line in all_lines:
                line_stripped = line.strip()
                if not line_stripped:
                    continue
                try:
                    r = json.loads(line_stripped)
                    if r.get("time", "").startswith(today):
                        today_lines.append(line_stripped)
                except Exception:
                    continue
            with open(self.short_file, "w", encoding="utf-8") as f:
                for line in today_lines:
                    f.write(line + "\n")
            removed = len(all_lines) - len(today_lines)
            if removed > 0:
                log.info(f"短期記憶自動清理：已移除 {removed} 筆過期（非今日）記錄")
        except Exception as e:
            log.warning(f"短期記憶自動清理失敗：{e}")

    def load_short_memory(self, context_label: str = "general") -> str:
        self._log_access("load_short", context_label)
        if not os.path.exists(self.short_file):
            return ""
        self._prune_short_memory_file()
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            records = []
            with open(self.short_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            r = json.loads(line)
                            if r.get("time", "").startswith(today):
                                records.append(r)
                        except Exception:
                            continue
            if not records:
                return ""
            recent = records[-20:]
            lines = [f"- [{r['time']}] {r['content']}" for r in recent]
            return "【📌 今日任務關鍵事實與數據】\n" + "\n".join(lines)
        except Exception as e:
            log.error(f"讀取短期記憶失敗：{e}")
            return ""

    def clear_short_memory(self, context_label: str = "general") -> str:
        self._log_access("clear_short", context_label)
        try:
            if os.path.exists(self.short_file):
                os.remove(self.short_file)
            return "✅ 短期記憶已清除"
        except Exception as e:
            log.error(f"清除短期記憶失敗：{e}")
            return f"❌ 清除失敗：{str(e)}"

    # ── 記憶治理 ────────────────────────────────

    def _read_all(self, filepath: str) -> list[dict]:
        if not os.path.exists(filepath):
            return []
        records = []
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            records.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
        except OSError:
            pass
        return records

    def _write_all(self, filepath: str, records: list[dict]):
        with open(filepath, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def prune_short_memory(self) -> dict:
        """執行短期記憶清理：只留今日 + budget。"""
        now = time.time()
        if now - self._last_cleanup_time < MEMORY_CLEANUP_INTERVAL:
            return {"skipped": True}
        self._last_cleanup_time = now

        short_recs = self._read_all(self.short_file)
        removed_expired = 0
        if short_recs:
            before = len(short_recs)
            today_prefix = datetime.now().strftime("%Y-%m-%d")
            kept = [r for r in short_recs if r.get("time", "").startswith(today_prefix)]
            removed_expired = before - len(kept)
            if len(kept) > MEMORY_SHORT_BUDGET:
                kept = kept[-MEMORY_SHORT_BUDGET:]
            if before != len(kept):
                self._write_all(self.short_file, kept)
                log.info(f"記憶治理：短期 {before}→{len(kept)}（過期:{removed_expired}）")
                self._trace("prune_short", "governance",
                            data={"before": before, "after": len(kept),
                                  "expired_removed": removed_expired})
                self._log_access("prune_short", "governance", f"{before}→{len(kept)}")

        return {
            "skipped": False,
            "short_removed_expired": removed_expired,
        }


# ============================================================
# 實例化全域短期記憶核心
# ============================================================
core_memory = ShortMemoryCore()


def save_short_memory(content: str, context_label: str = "general") -> str:
    return core_memory.save_short_memory(content, context_label)


def load_short_memory(context_label: str = "general") -> str:
    return core_memory.load_short_memory(context_label)


def clear_short_memory(context_label: str = "general") -> str:
    return core_memory.clear_short_memory(context_label)


def prune_short_memory() -> dict:
    """執行短期記憶治理清理。"""
    return core_memory.prune_short_memory()
