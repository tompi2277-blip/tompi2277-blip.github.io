#!/usr/bin/env python3
"""確定性資訊採集（股票池批量評分 v1.9.2 Hybrid）— 單一來源，勿另存副本。

主路徑（v1.9.2）：`run_python_file(filepath='skills/scripts/fetch_rss_openapi.py')`
無參數執行（該工具不吃 CLI 參數）。嚴禁 `from skills.scripts... import`
（會被 security.py 白名單擋：base `skills` 不在 ALLOWED_IMPORTS）；
`importlib.spec_from_file_location` 僅供本機除錯。

設計：
- 短窗 short/72h 確定性優先：TWSE OpenAPI（t187ap04_L 重大訊息＋t187ap05_L 月營收）
  為主，RSS 為輔（best-effort，死鏈容錯），短窗命中檔<50%時觸發固定模板 web_search 補量。
- mid/30d、long/120d 仍用固定模板 web_search＋ledger 跨月快取（RSS 上限約7天，覆蓋不到）。
- 硬過濾：標題/主旨含代碼或名稱才算該股（Python 做，LLM 不參與）。
- 第一階段去重沿用主 md 的 difflib>0.85＋來源 tier 規則，此處只做採集＋過濾。

v1.9.3（SSL 真因已修＋無參數主路徑）：
- OpenAPI urllib 曾 100% 報 SSL CERTIFICATE_VERIFY_FAILED（Missing Subject Key
  Identifier），使短窗覆蓋率趨近 0（2026-09-30 實測 coverage=0.067、major_fetch_ok=false）。
  v1.9.2 誤判為「TWSE 伺服器憑證缺 SKI、與本機 certifi 無關（2026.7.22 最新版仍失敗，
  已證偽）」。v1.9.3 實測推翻此結論：真因是 Windows + Python 3.13 的預設 context 走
  Windows 憑證存放區（`ssl.get_default_verify_paths()` 實測 cafile=None/capath=None，
  系統路徑沒有 CA 檔），組出的鏈缺 SKI 而被 OpenSSL 3.0.18 拒收；改用 certifi 的
  cacert.pem 即 HTTP 200（詳見 `_ssl_context()` 的實測對照表）。
  **不需要**關閉驗證，`fetch_webpage` 降級路徑僅在真的失敗時才用。
- 每次執行必印 TLS CA 來源（certifi 版本／system-default）並寫入輸出 `_tls`；
  失敗時必印 `_errors` 原文與 `WEBPAGE_FALLBACK` 提示行。
- __main__ 無參數：讀 `output/state/final30.json` 取 codes/names（無則用內建
  Fallback 30 檔），全量跑短窗＋月營收，寫 `output/state/openapi_collected.json`。
"""
import json
import ssl
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

OPENAPI_MAJOR = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
OPENAPI_REVENUE = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"

# RSS 候選清單：best-effort，執行時先驗證，失敗跳過。禁止只靠單一 RSS 下結論。
# 官方源優先，禁 RSSHub 等第三方中介。
RSS_CANDIDATES = [
    "https://money.udn.com/rssfeed/news/1001/5590",  # 2026-09-30 實測：活著，約20則
    "https://www.ctee.com.tw/rssfeed/zh-tw",  # 2026-09-30 實測：403（已有 UA 仍擋），選配
]

SUPPLEMENT_THRESHOLD = 0.5  # 短窗命中檔 <50% 觸發 web_search 補量

TIMEOUT_SEC = 15


def normalize_code(code):
    """正規化股票代碼：去 `.TW`/`.TWO` 後綴＋strip（防 yfinance 代號與 OpenAPI 混用）。"""
    c = str(code).strip().upper()
    for suf in (".TW", ".TWO"):
        if c.endswith(suf):
            c = c[: -len(suf)]
    return c


_TLS_CACHE = {}


def _ssl_context():
    """建立「驗證開啟」的 SSL context，回傳 (ctx, ca_source)。

    v1.9.3 真因修正（推翻 v1.9.2「certifi 已證偽」的錯誤結論）：
    Windows + Python 3.13 的 `ssl.create_default_context()` 走 Windows 憑證存放區
    （`ssl.get_default_verify_paths()` 實測 cafile=None/capath=None，系統路徑根本沒有
    CA 檔），組出的 intermediate 鏈缺 Subject Key Identifier，OpenSSL 3.0.18 直接以
    `CERTIFICATE_VERIFY_FAILED: Missing Subject Key Identifier` 拒絕 → OpenAPI 100% 失敗。

    實測對照（2026-10-01，openapi.twse.com.tw）：
      - urllib 預設 context           → FAIL（SKI）
      - urllib + SECLEVEL=1           → FAIL（SKI，降級安全性仍無效）
      - urllib + certifi CA bundle    → OK  HTTP 200（301,654 bytes）
      - requests（預設即 certifi）    → OK  HTTP 200

    故正確解法是**換 CA bundle，不是關閉驗證**：優先用 certifi 的 cacert.pem，
    沒有 certifi 才退回系統 context。嚴禁 `ssl._create_unverified_context`
    / `verify=False`（MD v1.9.2 曾誤列為 fallback，已廢除）。
    """
    if "ctx" in _TLS_CACHE:
        return _TLS_CACHE["ctx"], _TLS_CACHE["ca"]
    ca_source = "system-default"
    try:
        import certifi
        _TLS_CACHE["ctx"] = ssl.create_default_context(cafile=certifi.where())
        ca_source = f"certifi:{certifi.__version__}"
    except ImportError:
        _TLS_CACHE["ctx"] = ssl.create_default_context()
    _TLS_CACHE["ca"] = ca_source
    return _TLS_CACHE["ctx"], ca_source


def _get_json(url):
    ctx, _ = _ssl_context()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC, context=ctx) as r:
        return json.loads(r.read().decode("utf-8"))


def _norm_rows(rows):
    """把每列的 key 做 strip：TWSE OpenAPI 部分欄位名含尾端空白（如 `主旨 `、
    `說明`），直接 `row.get("主旨")` 會靜默回空字串 —— 該 bug 在 OpenAPI 全數
    SSL 失敗期間不可見，修好 TLS 後才浮現（v1.9.3）。"""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append({str(k).strip(): v for k, v in row.items()})
    return out


def _get_text(url):
    ctx, _ = _ssl_context()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC, context=ctx) as r:
        return r.read().decode("utf-8", errors="ignore")


def _parse_major_pub(row):
    """重大訊息發言日期時間（民國年）轉 datetime；失敗回 None（保留該筆，不靜默丟）。"""
    try:
        d = str(row.get("發言日期", ""))
        roc = int(d[:3])
        dt = datetime(roc + 1911, int(d[3:5]), int(d[5:7]))
        t = str(row.get("發言時間", "0")).zfill(6)
        return dt.replace(hour=int(t[:2]), minute=int(t[2:4]))
    except (ValueError, IndexError):
        return None


def fetch_openapi_major(codes, hours=72):
    """重大訊息：回傳 {code: [item]} ＋ `_errors` ＋ `_counts`。

    呼叫方必須列印 `_errors`；`_errors` 非空時 `_counts["major_hits"]` 不可解讀為
    「官方沒資料」。item 含 source/published_at/title/summary/tier_hint/horizon。
    t187ap04_L 欄位：出表日期/發言日期/發言時間/公司代號/公司名稱/主旨/說明。
    """
    want = {normalize_code(c) for c in codes}
    out = {c: [] for c in (normalize_code(c) for c in codes)}
    errors = []
    try:
        rows = _norm_rows(_get_json(OPENAPI_MAJOR))
    except Exception as e:
        out["_errors"] = [f"openapi t187ap04_L 失敗: {e}"]
        out["_counts"] = {"major_hits": 0, "major_hit_codes": 0,
                          "major_fetch_ok": False}
        return out
    cutoff = datetime.now() - timedelta(hours=hours)
    skipped_old = 0
    empty_title = 0
    undated = 0
    for row in rows:
        code = normalize_code(row.get("公司代號", ""))
        if code not in want:
            continue
        pub_dt = _parse_major_pub(row)
        if pub_dt is not None and pub_dt < cutoff:
            skipped_old += 1
            continue
        if pub_dt is None:
            # 事實發生日/發言時間缺 → 不可拿「現在」冒充發布日（會讓證據永不衰減）。
            # 仍收該則（不漏資訊），但標記 undated 並在 _errors 提示，讓 LLM 與報告可判別。
            undated += 1
        pub = (pub_dt.strftime("%Y-%m-%d %H:%M") if pub_dt is not None
               else datetime.now().strftime("%Y-%m-%d %H:%M"))
        summary = str(row.get("說明", "")).strip()[:500]
        title = str(row.get("主旨", "")).strip().replace("\r\n", " ")
        if not title:
            # 空主旨不可靜默：drivers 與第二階段去重都吃 title
            title = summary[:60]
            empty_title += 1
        out[code].append({
            "source": "TWSE重大訊息-公開資訊觀測站",
            "published_at": pub,
            "published_date_known": pub_dt is not None,
            "title": title,
            "summary": summary,
            "tier_hint": 3,  # 公司公告/交易所公開資訊，第一階段去重 tier 3
            "horizon": "short",
        })
    hits = sum(len(v) for k, v in out.items() if not k.startswith("_"))
    if empty_title:
        errors.append(f"openapi t187ap04_L: {empty_title} 則主旨為空，"
                      f"已用說明前60字補 title（欄位名尾端空白已 strip）")
    if undated:
        errors.append(f"openapi t187ap04_L: {undated} 則缺發布時間，"
                      f"published_date_known=false，published_at 以採集時間暫代"
                      f"（衰減會偏慢，報告須揭露）")
    out["_errors"] = errors
    out["_counts"] = {"major_hits": hits,
                      "major_hit_codes": sum(1 for k, v in out.items()
                                             if not k.startswith("_") and v),
                      "major_fetch_ok": True,
                      "major_skipped_old": skipped_old,
                      "major_empty_title": empty_title,
                      "major_undated": undated}
    return out


def fetch_openapi_revenue(codes):
    """月營收：回傳 {code: item} ＋ `_errors`。t187ap05_L 只回當期，歷史靠每月累積。

    欄位：資料年月/公司代號/公司名稱/營業收入-當月營收/上月營收/去年當月營收/
    上月比較增減(%)/去年同月增減(%)。日期民國年轉西元。月營收屬 mid/30d 窗，
    不做 72h cutoff。
    """
    want = {normalize_code(c) for c in codes}
    out = {}
    try:
        rows = _norm_rows(_get_json(OPENAPI_REVENUE))
    except Exception as e:
        out["_errors"] = [f"openapi t187ap05_L 失敗: {e}"]
        return out
    for row in rows:
        code = normalize_code(row.get("公司代號", ""))
        if code not in want or code in out:
            continue
        try:
            roc_ym = str(row.get("資料年月", ""))
            y, m = int(roc_ym[:3]) + 1911, int(roc_ym[3:5])
            # v1.14.4 修復：資料年月=資料所屬月份（如 11510=10月營收），但公告日是
            # 「次月10日前」（證交所規定）。舊版直接以資料年月標 10 日 → 10 月營收
            # 被標成 2026-10-10，實際公布 2026-11-10，衰減基準差 31 天，mid 窗
            # （半衰期 30 天）下證據權重被砍到 0.46 倍，全池月營收證據系統性低估。
            pub_y, pub_m = (y, m + 1) if m < 12 else (y + 1, 1)
            pub = f"{pub_y}-{pub_m:02d}-10 08:00"
        except (ValueError, IndexError):
            pub = datetime.now().strftime("%Y-%m-%d %H:%M")
        try:
            yoy = float(row.get("營業收入-去年同月增減(%)", 0))
            mom = float(row.get("營業收入-上月比較增減(%)", 0))
        except (ValueError, TypeError):
            yoy, mom = 0.0, 0.0
        out[code] = {
            "source": "TWSE月營收-公開資訊觀測站",
            "published_at": pub,
            "title": f"{row.get('公司名稱','')}月營收 YoY{yoy:+.1f}% MoM{mom:+.1f}%",
            "summary": (f"當月營收{row.get('營業收入-當月營收','')} 上月{row.get('營業收入-上月營收','')} "
                        f"去年同期{row.get('營業收入-去年當月營收','')} 備註:{row.get('備註','-')}"),
            "tier_hint": 3,
            "horizon": "mid",  # 月營收屬 mid/30d 窗
            "yoy": yoy,
            "mom": mom,
        }
    out["_errors"] = []
    return out


def fetch_rss(urls=None):
    """抓 RSS 候選清單，回傳 (items, errors)。失敗的源只記 error，不擋流程。"""
    items, errors = [], []
    for url in urls or RSS_CANDIDATES:
        try:
            xml_text = _get_text(url)
            root = ET.fromstring(xml_text)
            found = 0
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                link = (it.findtext("link") or "").strip()
                pub = (it.findtext("pubDate") or "").strip()
                desc = (it.findtext("description") or "").strip()[:500]
                if not title:
                    continue
                items.append({"source": url, "title": title, "link": link,
                              "published_at": pub, "summary": desc})
                found += 1
            if found == 0:
                errors.append(f"{url}: 空頻道(0則)")
        except Exception as e:
            errors.append(f"{url}: {e}")
    return items, errors


def hard_filter(items, codes, names):
    """硬過濾：標題或摘要含代碼或名稱才保留（Python 做，LLM 不參與）。

    names: {code: 中文簡稱}，例如 {"2330": "台積電"}。代碼自動正規化。
    注意：產業鏈外溢文（未點名個股）會被濾掉，歸屬 mid/long 題材窗另行處理，不在此補回。
    """
    norm_names = {normalize_code(k): v for k, v in (names or {}).items()}
    norm_codes = [normalize_code(c) for c in codes]
    out = []
    for it in items:
        text = f"{it.get('title','')} {it.get('summary','')}"
        for c in norm_codes:
            if c in text or (norm_names.get(c) and norm_names.get(c) in text):
                out.append({**it, "code": c})
                break
    return out


def fetch_short_window(codes, names, rss_urls=None, hours=72):
    """短窗一站式：OpenAPI重大訊息（72h cutoff）＋RSS硬過濾，回傳 dict。

    回傳含 `major`({code:[...]}＋`_errors`＋`_counts`)、`rss_matched`、
    `rss_raw_count`、`rss_errors`、`cutoff`、`_counts`(needs_supplement)。
    呼叫方必須列印 `_errors`＋`rss_errors`；`needs_supplement` 為 True 時觸發
    固定模板 web_search 補量（來源標 supplemental）。

    月營收另調 fetch_openapi_revenue（屬 mid 窗）。
    """
    norm_codes = [normalize_code(c) for c in codes]
    norm_names = {normalize_code(k): v for k, v in (names or {}).items()}
    cutoff = datetime.now() - timedelta(hours=hours)
    major = fetch_openapi_major(norm_codes, hours=hours)
    rss_items, rss_errors = fetch_rss(rss_urls)
    matched = hard_filter(rss_items, norm_codes, norm_names)
    hit_codes = {m["code"] for m in matched} | {
        k for k in norm_codes if major.get(k)}
    coverage = len(hit_codes) / max(len(norm_codes), 1)
    counts = {"major_hits": major.get("_counts", {}).get("major_hits", 0),
              "rss_raw": len(rss_items),
              "rss_matched": len(matched),
              "hit_codes": len(hit_codes),
              "coverage": round(coverage, 3),
              "needs_supplement": coverage < SUPPLEMENT_THRESHOLD,
              "major_fetch_ok": major.get("_counts", {}).get("major_fetch_ok", False)}
    return {
        "major": major,
        "_errors": list(major.get("_errors", [])),
        "rss_matched": matched,
        "rss_raw_count": len(rss_items),
        "rss_errors": rss_errors,
        "_counts": counts,
        "cutoff": cutoff.strftime("%Y-%m-%d %H:%M"),
    }


# Fallback 30 檔（僅 __main__ 找不到 final30.json 時使用，需註明來源）
FALLBACK_CODES = ["2330", "2454", "2317", "2308", "2382", "2303", "2881", "2882",
                  "2886", "2891", "2412", "3711", "3034", "3037", "3231", "6669",
                  "2357", "2327", "3008", "2395", "2379", "3035", "3443", "3661",
                  "1519", "1513", "1605", "2603", "2609", "2615"]


def _load_final30():
    """讀 output/state/final30.json 取 codes/names；無則回 (Fallback, {})。"""
    import os
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = os.path.join(base, "output", "state", "final30.json")
    try:
        with open(p, encoding="utf-8") as f:
            final30 = json.load(f)
        if isinstance(final30, dict):
            items = final30.get("stocks", final30.get("codes", []))
        else:
            items = final30
        codes, names = [], {}
        for s in items:
            if isinstance(s, dict):
                c = normalize_code(s.get("code", ""))
                if c:
                    codes.append(c)
                    if s.get("name"):
                        names[c] = s["name"]
            elif isinstance(s, str):
                codes.append(normalize_code(s))
        if codes:
            return codes, names, f"final30.json({len(codes)}檔)"
    except (OSError, ValueError):
        pass
    return list(FALLBACK_CODES), {}, "Fallback固定30檔"


def main():
    """無參數主路徑：供 run_python_file 執行。全量跑短窗＋月營收並落檔。"""
    import os
    _, ca_source = _ssl_context()
    codes, names, src = _load_final30()
    short = fetch_short_window(codes, names)
    revenue = fetch_openapi_revenue(codes)
    out = {
        "source": src,
        "cutoff": short["cutoff"],
        "_tls": ca_source,
        "major": short["major"],
        "revenue": revenue,
        "rss_matched": short["rss_matched"],
        "rss_raw_count": short["rss_raw_count"],
        "rss_errors": short["rss_errors"],
        "_errors": short["_errors"] + list(revenue.get("_errors", [])),
        "_counts": {**short["_counts"],
                    "revenue_hits": sum(1 for k in codes if revenue.get(k))},
    }
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    state_dir = os.path.join(base, "output", "state")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "openapi_collected.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    # 必印：TLS CA 來源＋錯誤原文＋統計（錯誤誠實規則，不可省略）
    print(f"來源: {src} | cutoff: {short['cutoff']} | TLS_CA: {ca_source}")
    print(f"_errors: {out['_errors'] or '無'}")
    print(f"rss_errors: {short['rss_errors'] or '無'}")
    print(f"_counts: {json.dumps(out['_counts'], ensure_ascii=False)}")
    if out["_errors"]:
        print("WEBPAGE_FALLBACK: OpenAPI urllib 失敗，改用 fetch_webpage 工具抓以下 URL：")
        print(f"  - t187ap04_L: {OPENAPI_MAJOR}")
        print(f"  - t187ap05_L: {OPENAPI_REVENUE}")
    if out["_counts"]["needs_supplement"]:
        print("NEEDS_SUPPLEMENT=True: 觸發固定模板 web_search 補量（來源標supplemental）")
    else:
        print("NEEDS_SUPPLEMENT=False: 短窗覆蓋率已達門檻，不需 web_search 補量")


if __name__ == "__main__":
    main()
