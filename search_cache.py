"""
search_cache.py
每日搜尋快取層：將當天已完成的 web_search / read_rss / fetch_webpage 摘要暫存於獨立檔案，
讓同一天內跨 session（定時任務 / 單次對話 / MCP 子進程）的相同查詢可直接命中，節省搜尋開銷。

設計：
- 獨立檔案 MEMORY_DIR/search_cache.jsonl，不污染短期記憶 short.jsonl。
- 「當天內」有效：讀取時懶清理非今日記錄（比照 _prune_short_memory_file）。
- 統計（命中/未命中/寫入）落地於 MEMORY_DIR/search_cache_stats.json，
  因為工具在 MCP 子進程執行，純記憶體統計對主進程 UI 形同虛設；檔案可跨進程共享。
- 失敗安全：所有 I/O 皆 try/except，快取出錯僅記錄、絕不影響正常搜尋。
"""
import os
import json
from datetime import datetime

from config import MEMORY_DIR
from logger import log

SEARCH_CACHE_FILE = os.path.join(MEMORY_DIR, "search_cache.jsonl")

try:
    from config import SEARCH_CACHE_ENABLED
except ImportError:
    SEARCH_CACHE_ENABLED = True

# ── 當日命中統計（檔案落地，跨進程共享；依日期跨午夜歸零）──────
SEARCH_CACHE_STATS_FILE = os.path.join(MEMORY_DIR, "search_cache_stats.json")

_DEFAULT_STATS = {
    "hits": {"ws": 0, "rss": 0, "wp": 0},
    "misses": {"ws": 0, "rss": 0, "wp": 0},
    "saves": {"ws": 0, "rss": 0, "wp": 0},
}


def _fresh_stats(date: str = "") -> dict:
    return {
        "date": date,
        "hits": dict(_DEFAULT_STATS["hits"]),
        "misses": dict(_DEFAULT_STATS["misses"]),
        "saves": dict(_DEFAULT_STATS["saves"]),
    }


def _load_stats() -> dict:
    """從檔案載入統計；檔案不存在或異常時回傳預設（含今日 date）。"""
    try:
        if os.path.exists(SEARCH_CACHE_STATS_FILE):
            with open(SEARCH_CACHE_STATS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.setdefault("date", _today())
            for field in ("hits", "misses", "saves"):
                data.setdefault(field, {})
                for k in _DEFAULT_STATS[field]:
                    data[field].setdefault(k, 0)
            return data
    except Exception as e:
        log.debug(f"搜尋快取統計載入異常：{e}")
    return _fresh_stats(_today())


def _save_stats(stats: dict):
    try:
        os.makedirs(MEMORY_DIR, exist_ok=True)
        with open(SEARCH_CACHE_STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False)
    except OSError as e:
        log.debug(f"搜尋快取統計寫入失敗：{e}")


def _roll_day():
    """跨午夜自動歸零當日計數（僅今日統計）。"""
    today = _today()
    stats = _load_stats()
    if stats["date"] != today:
        stats["date"] = today
        for field in ("hits", "misses", "saves"):
            for k in stats[field]:
                stats[field][k] = 0
        _save_stats(stats)


def _bump(kind: str, field: str):
    if kind not in _DEFAULT_STATS.get(field, {}):
        return
    _roll_day()
    stats = _load_stats()
    stats[field][kind] += 1
    _save_stats(stats)


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def normalize_query(*parts) -> str:
    """將查詢/參數正規化為快取 key（去空白、轉小寫、壓縮空白）。"""
    joined = " ".join(p for p in parts if p and str(p).strip())
    return " ".join(joined.split()).strip().lower()


def _read_all() -> list[dict]:
    if not os.path.exists(SEARCH_CACHE_FILE):
        return []
    records = []
    try:
        with open(SEARCH_CACHE_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return records


def _write_all(records: list[dict]):
    try:
        os.makedirs(MEMORY_DIR, exist_ok=True)
        with open(SEARCH_CACHE_FILE, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning(f"搜尋快取寫入失敗：{e}")


def _prune_expired():
    """移除非今日記錄，只保留當天快取。"""
    if not os.path.exists(SEARCH_CACHE_FILE):
        return
    today = _today()
    try:
        with open(SEARCH_CACHE_FILE, "r", encoding="utf-8") as f:
            all_lines = [ln for ln in f.readlines() if ln.strip()]
        kept = []
        for line in all_lines:
            try:
                r = json.loads(line)
                if r.get("time", "").startswith(today):
                    kept.append(line)
            except json.JSONDecodeError:
                continue
        if len(kept) != len(all_lines):
            with open(SEARCH_CACHE_FILE, "w", encoding="utf-8") as f:
                for line in kept:
                    f.write(line)
            log.info(f"搜尋快取自動清理：已移除 {len(all_lines) - len(kept)} 筆過期（非今日）記錄")
    except OSError as e:
        log.warning(f"搜尋快取自動清理失敗：{e}")


def cache_get(kind: str, key: str):
    """取得當天已存在的快取摘要；無命中或已過期回傳 None。"""
    if not SEARCH_CACHE_ENABLED or not key:
        return None
    try:
        _prune_expired()
        today = _today()
        records = _read_all()
        for r in reversed(records):
            if r.get("kind") == kind and r.get("key") == key and r.get("time", "").startswith(today):
                _bump(kind, "hits")
                return r.get("summary", "")
    except Exception as e:
        log.debug(f"搜尋快取讀取異常：{e}")
    _bump(kind, "misses")
    return None


def cache_put(kind: str, key: str, summary: str) -> bool:
    """寫入當天快取；相同 kind+key 以最新內容覆寫，避免累積多筆。"""
    if not SEARCH_CACHE_ENABLED or not key or not summary or not summary.strip():
        return False
    try:
        _prune_expired()
        records = _read_all()
        records = [r for r in records if not (r.get("kind") == kind and r.get("key") == key)]
        records.append({
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "key": key,
            "summary": summary.strip(),
        })
        _write_all(records)
        _bump(kind, "saves")
        log.info(f"搜尋快取已寫入：{kind}/{key[:40]}（{len(summary)} 字元）")
        return True
    except Exception as e:
        log.debug(f"搜尋快取寫入異常：{e}")
        return False


def cache_count() -> int:
    """回傳目前快取記錄總數（含當天已清理邏輯）。"""
    try:
        _prune_expired()
        return len(_read_all())
    except Exception:
        return 0


def cache_stats() -> dict:
    """回傳當日統計（檔案落地，跨進程共享；跨午夜自動歸零）。"""
    _roll_day()
    stats = _load_stats()
    hits_total = sum(stats["hits"].values())
    misses_total = sum(stats["misses"].values())
    lookups = hits_total + misses_total
    hit_rate = round(hits_total / lookups * 100) if lookups > 0 else 0
    return {
        "date": stats["date"],
        "hits": dict(stats["hits"]),
        "misses": dict(stats["misses"]),
        "saves": dict(stats["saves"]),
        "hit_rate": hit_rate,
        "count": cache_count(),
    }
