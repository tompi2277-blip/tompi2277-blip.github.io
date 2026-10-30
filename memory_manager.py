import os
import json
import re
import time
from datetime import datetime, timezone
from config import BASE_DIR, MEMORY_DIR, MEMORY_LONG_MAX_ITEMS, MEMORY_QUERY_MAX_ITEMS
from providers import get_system_provider
from logger import log

# 記憶合成門檻：新增多少條碎片後觸發一次提煉
MEMORY_CONSOLIDATION_THRESHOLD = 10

# ── 記憶治理參數 ──────────────────────────────────
MEMORY_LONG_BUDGET = 500       # 長期記憶最大條數
MEMORY_SHORT_BUDGET = 200      # 短期記憶最大條數
MEMORY_TTL_DAYS = 90           # 長期記憶最長保留天數
MEMORY_CLEANUP_INTERVAL = 300  # 最短清理間隔（秒），避免頻繁 I/O

class MemoryCore:
    """記憶統一管理中心：處理所有長期、短期記憶層次的存取，並進行統一日誌記錄。"""
    
    def __init__(self):
        self.short_file = os.path.join(MEMORY_DIR, "short.jsonl")
        self.long_file  = os.path.join(MEMORY_DIR, "long.jsonl")
        os.makedirs(MEMORY_DIR, exist_ok=True)

        self._long_keywords  = [
            "偏好", "習慣", "喜歡", "不喜歡", "設定", "記住", "路徑", "風格", "always", "never",
            "規則", "避坑", "邏輯", "SOP", "流程", "修正", "原理", "機制", "優先級", "常用", "URL",
            "經驗", "教訓", "發現", "注意", "重點"
        ]
        self._short_keywords = ["正在", "目前", "這次", "暫時", "剛才", "這個任務", "測試中"]
        
        # 追蹤新增數量，用於觸發自動合成
        self._new_long_count = 0
        # 上次清理時間（避免頻繁 I/O）
        self._last_cleanup_time = 0.0

    def _log_access(self, action: str, memory_type: str, context_label: str, message: str = ""):
        """記錄每次記憶存取的時間戳與上下文標籤"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        suffix = f" {message}" if message else ""
        log.info(f"[{timestamp}] [MemoryCore/{memory_type.upper()}] [Action: {action}] [Context: {context_label}]{suffix}")

    def _trace(self, event_type: str, memory_type: str, label: str, data: dict = None):
        """記錄到 RunTracer（若整合則使用）。"""
        if data is None:
            data = {}
        data["memory_type"] = memory_type
        data["label"] = label
        from run_trace import RunTracer
        t = RunTracer(run_id=f"memory_{datetime.now().strftime('%Y%m%d_%H%M%S')}", log_dir="output/runs")
        t.add_event(event_type, summary=f"memory/{memory_type}/{label}", data=data, elapsed=0.0)
        t.save()

    def classify_memory(self, content: str) -> dict:
        """自動判定記憶的類別與建議重要度"""
        category = "task_knowledge"
        importance = 3
        
        # 用戶偏好判定
        pref_kws = ["喜歡", "不喜歡", "習慣", "偏好", "設定", "風格", "不要", "總是", "務必"]
        if any(kw in content for kw in pref_kws):
            category = "user_preference"
            importance = 5
            
        # 工具經驗判定
        tool_kws = ["報錯", "失敗", "成功", "解決", "修正", "原理", "機制", "坑", "注意"]
        if any(kw in content for kw in tool_kws):
            category = "tool_experience"
            importance = 4

        # 事實/數據判定
        fact_kws = ["路徑", "URL", "網址", "日期", "數據", "結果"]
        if any(kw in content for kw in fact_kws):
            category = "fact"
            importance = 3

        return {"category": category, "importance": importance}

    def save_memory(self, content: str, memory_type: str = "auto", context_label: str = "general", 
                    category: str = None, importance: int = None) -> str:
        if not content or not content.strip():
            return "❌ 記憶內容不能為空"

        # 自動分類
        auto_meta = self.classify_memory(content)
        final_category = category or auto_meta["category"]
        final_importance = importance if importance is not None else auto_meta["importance"]

        if memory_type == "auto":
            # 根據關鍵字決定存入 long 還是 short
            is_long = any(kw in content for kw in self._long_keywords)
            memory_type = "long" if is_long else "short"

        self._log_access("save", memory_type, context_label, f"[{final_category}/Imp:{final_importance}] Preview: {content[:30]}...")

        record = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": memory_type,
            "label": context_label,
            "category": final_category,
            "importance": final_importance,
            "content": content.strip()
        }

        target_file = self.long_file if memory_type == "long" else self.short_file

        try:
            # 檢查重複
            if os.path.exists(target_file):
                with open(target_file, "r", encoding="utf-8") as f:
                    for line in f:
                        try:
                            old_record = json.loads(line)
                            old_content = old_record.get("content", "")
                            if old_content == content.strip():
                                self._log_access("skip_save", memory_type, context_label, "重複記錄已忽略")
                                return f"✅ 記憶已存在（{memory_type}）"
                        except Exception:
                            continue

            with open(target_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

            self._trace("memory_save", memory_type, context_label, 
                         data={"category": final_category, "importance": final_importance})
            
            # 若存入長期記憶，增加計數器
            if memory_type == "long":
                self._new_long_count += 1
                if self._new_long_count >= MEMORY_CONSOLIDATION_THRESHOLD:
                    log.info(f"長期記憶已達門檻 ({MEMORY_CONSOLIDATION_THRESHOLD})，啟動背景合成...")
                    self.consolidate_memory()
                    self._new_long_count = 0

            return f"✅ 記憶已儲存（{memory_type}/{final_category}）：{content[:50]}"
        except Exception as e:
            log.error(f"記憶儲存失敗：{e}")
            return f"❌ 記憶儲存失敗：{str(e)}"

    def consolidate_memory(self):
        """記憶合成：讀取長期記憶，提煉、合併並更新檔案。"""
        if not os.path.exists(self.long_file):
            return
        
        try:
            all_records = []
            with open(self.long_file, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        all_records.append(json.loads(line))
                    except: continue
            
            if len(all_records) < MEMORY_CONSOLIDATION_THRESHOLD:
                return

            # 取出最近的 N 條進行合成
            to_process = all_records[-MEMORY_CONSOLIDATION_THRESHOLD:]
            others = all_records[:-MEMORY_CONSOLIDATION_THRESHOLD]
            
            # 準備發給 LLM 的文本
            fragment_text = "\n".join([
                f"- [{r.get('category', 'unknown')}] {r.get('content')}" 
                for r in to_process
            ])
            
            # 呼叫 LLM 進行總結
            summary = self._call_llm_for_consolidation(fragment_text)
            if not summary:
                log.warning("記憶合成失敗：LLM 未回傳內容")
                return

            # 解析 LLM 回傳的多條知識點 (假設每行一條或 JSON)
            new_contents = [s.strip() for s in summary.split("\n") if s.strip() and len(s) > 5]
            
            new_records = []
            for c in new_contents:
                # 去除 LLM 可能帶有的標號 (1., -, *)
                c = re.sub(r'^(\d+\.|\-|\*)\s*', '', c)
                meta = self.classify_memory(c)
                new_records.append({
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "type": "long",
                    "label": "consolidated",
                    "category": meta["category"],
                    "importance": meta["importance"],
                    "content": f"[提煉] {c}"
                })
            
            # 寫回檔案
            with open(self.long_file, "w", encoding="utf-8") as f:
                for r in (others + new_records):
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            
            log.info(f"✅ 記憶合成完成：將 {len(to_process)} 條碎片提煉為 {len(new_records)} 條精華。")
            self._trace("memory_consolidate", "long", "consolidated",
                         data={"fragments": len(to_process), "distilled": len(new_records)})
            
        except Exception as e:
            log.error(f"記憶合成過程出錯：{e}")

    def _call_llm_for_consolidation(self, text: str) -> str:
        """同步呼叫 LLM 進行內容提煉"""
        from providers import get_sync_client, resolve_model, get_system_provider
        from llm_helpers import build_completion_kwargs, strip_think_blocks
        
        # 由於是背景合成，優先使用系統全域設定的 provider
        provider = get_system_provider()
        client = get_sync_client(provider)
        model = resolve_model(provider)
        
        prompt = [
            {"role": "system", "content": (
                "你是記憶管理助手。請分析以下記憶碎片，將重複資訊合併，將衝突資訊更新，並提煉成 2-3 條精簡的結構化知識。\n"
                "規則：\n"
                "1. 保持原文核心事實、URL 或路徑。\n"
                "2. 僅輸出提煉後的句子，每行一條，不要加解釋性文字。\n"
                "3. 如果內容互不相關，則原樣保留但精簡文字。"
            )},
            {"role": "user", "content": text}
        ]
        
        try:
            response = client.chat.completions.create(
                model=model,
                messages=prompt,
                max_tokens=1024,
                **build_completion_kwargs(model, provider=provider)
            )
            raw = response.choices[0].message.content or ""
            return strip_think_blocks(raw)
        except Exception as e:
            log.error(f"記憶合成 LLM 呼叫失敗：{e}")
            return ""

    def load_long_memory(self, max_items: int = MEMORY_LONG_MAX_ITEMS, 
                         context_label: str = "general", category: str = None) -> str:
        self._log_access("load_long", "long", context_label, f"Filter: {category or 'None'}")
        if not os.path.exists(self.long_file):
            return ""
        try:
            records = []
            with open(self.long_file, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        records.append(json.loads(line))
                    except: continue
            if not records:
                return ""

            # 分層檢索策略
            # 1. 優先匹配類別
            if category:
                matched = [r for r in records if r.get("category") == category]
                others  = [r for r in records if r.get("category") != category]
            else:
                # 預設：優先匹配 label，其次依重要度排序
                matched = [r for r in records if r.get("label") == context_label]
                others  = [r for r in records if r.get("label") != context_label]

            # 2. 重要度加權：重要度高的優先保留
            matched.sort(key=lambda x: (x.get("importance", 3), x.get("time", "")), reverse=True)
            others.sort(key=lambda x: (x.get("importance", 3), x.get("time", "")), reverse=True)

            half = max(1, max_items // 2)
            recent = matched[:half] + others[:(max_items - len(matched[:half]))]
            
            # 依時間重新排序回時序
            recent.sort(key=lambda r: r.get("time", ""))

            lines = []
            for r in recent:
                cat_tag = f"[{r.get('category', '一般')}]"
                lines.append(f"- {cat_tag} {r['content']}")
                
            return "【長期記憶 (精選)】\n" + "\n".join(lines)
        except Exception as e:
            log.error(f"讀取長期記憶失敗：{e}")
            return ""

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
        self._log_access("load_short", "short", context_label)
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
        self._log_access("clear_short", "short", context_label)
        try:
            if os.path.exists(self.short_file):
                os.remove(self.short_file)
            return "✅ 短期記憶已清除"
        except Exception as e:
            log.error(f"清除短期記憶失敗：{e}")
            return f"❌ 清除失敗：{str(e)}"

    # ── 記憶治理 v1 ────────────────────────────────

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

    def governance_stats(self) -> dict:
        """回傳記憶體統計資訊。"""
        long_recs = self._read_all(self.long_file)
        short_recs = self._read_all(self.short_file)
        try:
            from search_cache import cache_count
            search_cache_n = cache_count()
        except Exception:
            search_cache_n = 0
        now = time.time()
        long_ages = []
        cat_counts = {}
        for r in long_recs:
            cat = r.get("category", "unknown")
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
            t_str = r.get("time", "")
            if t_str:
                try:
                    dt = datetime.fromisoformat(t_str)
                    long_ages.append(now - dt.timestamp())
                except (ValueError, TypeError):
                    pass
        return {
            "long_count": len(long_recs),
            "short_count": len(short_recs),
            "long_budget": MEMORY_LONG_BUDGET,
            "short_budget": MEMORY_SHORT_BUDGET,
            "search_cache_count": search_cache_n,
            "by_category": cat_counts,
            "avg_age_days": round(sum(long_ages) / len(long_ages) / 86400, 1) if long_ages else 0,
            "max_age_days": round(max(long_ages) / 86400, 1) if long_ages else 0,
        }

    def governance_prune(self) -> dict:
        """執行記憶清理：TTL 過期 + 低重要度裁減 + 短記昨日清除。"""
        now = time.time()
        if now - self._last_cleanup_time < MEMORY_CLEANUP_INTERVAL:
            return {"skipped": True}
        self._last_cleanup_time = now

        removed_ttl = 0
        removed_low_imp = 0

        # 1. 長期記憶：TTL + budget
        long_recs = self._read_all(self.long_file)
        if long_recs:
            before = len(long_recs)
            # TTL 過期
            kept = []
            for r in long_recs:
                t_str = r.get("time", "")
                if t_str:
                    try:
                        dt = datetime.fromisoformat(t_str)
                        if now - dt.timestamp() > MEMORY_TTL_DAYS * 86400:
                            removed_ttl += 1
                            continue
                    except (ValueError, TypeError):
                        pass
                kept.append(r)
            long_recs = kept
            # 超 budget 時依重要度裁減
            if len(long_recs) > MEMORY_LONG_BUDGET:
                long_recs.sort(key=lambda r: (r.get("importance", 3), r.get("time", "")), reverse=True)
                long_recs = long_recs[:MEMORY_LONG_BUDGET]
                removed_low_imp = before - removed_ttl - len(long_recs)
            if before != len(long_recs):
                self._write_all(self.long_file, long_recs)
                log.info(f"記憶治理：長期 {before}→{len(long_recs)}（TTL:{removed_ttl} 低重要度:{removed_low_imp}）")
                self._trace("prune_long", "long", "governance",
                             data={"before": before, "after": len(long_recs),
                                   "ttl_removed": removed_ttl, "low_imp_removed": removed_low_imp})
                if hasattr(self, '_log_access'):
                    self._log_access("prune_long", "long", "governance",
                                     f"{before}→{len(long_recs)}")

        # 2. 短期記憶：只留今日 + budget
        short_recs = self._read_all(self.short_file)
        if short_recs:
            before = len(short_recs)
            today_prefix = datetime.now().strftime("%Y-%m-%d")
            kept = [r for r in short_recs if r.get("time", "").startswith(today_prefix)]
            removed_ttl_short = before - len(kept)
            if len(kept) > MEMORY_SHORT_BUDGET:
                kept = kept[-MEMORY_SHORT_BUDGET:]
            if before != len(kept):
                self._write_all(self.short_file, kept)
                log.info(f"記憶治理：短期 {before}→{len(kept)}（過期:{removed_ttl_short}）")
                self._trace("prune_short", "short", "governance",
                             data={"before": before, "after": len(kept),
                                   "expired_removed": removed_ttl_short})
                if hasattr(self, '_log_access'):
                    self._log_access("prune_short", "short", "governance",
                                     f"{before}→{len(kept)}")

        return {
            "skipped": False,
            "long_removed_ttl": removed_ttl,
            "long_removed_low_importance": removed_low_imp,
            "short_removed_expired": removed_ttl_short if short_recs else 0,
        }

    def load_memory(self, memory_type: str = "long", context_label: str = "general") -> str:
        self._log_access("load", memory_type, context_label)
        target_file = self.long_file if memory_type == "long" else self.short_file
        if not os.path.exists(target_file):
            return f"（目前沒有{memory_type}記憶）"
        try:
            records = []
            with open(target_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            records.append(json.loads(line))
                        except Exception:
                            continue
            if not records:
                return f"（目前沒有{memory_type}記憶）"
            lines = [f"[{r['time']}] {r['content']}" for r in records[-MEMORY_QUERY_MAX_ITEMS:]]
            return "\n".join(lines)
        except Exception as e:
            log.error(f"查詢記憶失敗：{e}")
            return f"❌ 查詢失敗：{str(e)}"

    def delete_memory(self, content_keyword: str, memory_type: str = "long", context_label: str = "general") -> str:
        self._log_access("delete", memory_type, context_label, f"Keyword: {content_keyword}")
        if not content_keyword or not content_keyword.strip():
            return "❌ 刪除關鍵字不能為空"
        target_file = self.long_file if memory_type == "long" else self.short_file
        if not os.path.exists(target_file):
            return f"（目前沒有{memory_type}記憶檔案，無法執行刪除）"
        try:
            deleted_count = 0
            preserved_records = []
            with open(target_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line: continue
                    try:
                        record = json.loads(line)
                        if content_keyword in record.get("content", ""):
                            deleted_count += 1
                        else:
                            preserved_records.append(line)
                    except Exception:
                        preserved_records.append(line)
            if deleted_count == 0:
                return f"❓ 找不到包含「{content_keyword}」的{memory_type}記憶內容。"
            with open(target_file, "w", encoding="utf-8") as f:
                for line in preserved_records:
                    f.write(line + "\n")
            msg = f"✅ 已成功刪除 {deleted_count} 筆包含「{content_keyword}」的{memory_type}記憶。"
            self._log_access("delete_success", memory_type, context_label, f"Deleted {deleted_count} records")
            return msg
        except Exception as e:
            log.error(f"刪除記憶失敗：{e}")
            return f"❌ 刪除失敗：{str(e)}"

# ============================================================
# 實例化全域 MemoryCore 供向下相容使用
# ============================================================
core_memory = MemoryCore()

def classify_memory(content: str) -> str:
    return core_memory.classify_memory(content)

def save_memory(content: str, memory_type: str = "auto", context_label: str = "general", 
                category: str = None, importance: int = None) -> str:
    return core_memory.save_memory(content, memory_type, context_label, category, importance)

def load_long_memory(max_items: int = MEMORY_LONG_MAX_ITEMS, context_label: str = "general", category: str = None) -> str:
    return core_memory.load_long_memory(max_items, context_label, category)

def load_short_memory(context_label: str = "general") -> str:
    return core_memory.load_short_memory(context_label)

def clear_short_memory(context_label: str = "general") -> str:
    return core_memory.clear_short_memory(context_label)

def load_memory(memory_type: str = "long", context_label: str = "general") -> str:
    return core_memory.load_memory(memory_type, context_label)

def delete_memory(content_keyword: str, memory_type: str = "long", context_label: str = "general") -> str:
    return core_memory.delete_memory(content_keyword, memory_type, context_label)

# ── 記憶治理 v1 ──────────────────────────────────
def governance_stats() -> dict:
    """取得記憶治理統計資料。"""
    return core_memory.governance_stats()

def governance_prune() -> dict:
    """執行記憶治理清理。"""
    return core_memory.governance_prune()
