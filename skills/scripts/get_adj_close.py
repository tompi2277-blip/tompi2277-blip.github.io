# -*- coding: utf-8 -*-
"""抓取單一股票代號的調整後收盤價 (Adj Close)，輸出 JSON 供 GARCH 引擎使用。

與舊版的差異（2026-11-12 修正）：
  1. 移除圖形輸出（原 output/adj_close_trend.png 與 matplotlib 相依全數刪除）。
  2. 新增缺口偵測：以交易所參考指數 (^TWII / ^GSPC) 的交易日為日曆基準，
     偵測「該日開市但本標的缺價」的日子 —— 絕不靜默丟資料。
  3. 缺口修補：台股 (.TW) 缺口若為 TWSE OpenAPI 最新官方交易日，
     以官方收盤價補回（只補缺、不覆蓋 Yahoo 既有資料；.TWO 上櫃股不在此 API 範圍）。
  4. NaN 防護：Close 為 NaN 的列一律剔除並記錄筆數；JSON 寫入 allow_nan=False，
     絕不輸出非法 JSON。
  5. 索引正規化：去除 tz（保留交易所當地日期）、去重、排序，
     latest_price 取「最後交易日的價格」而非盲取最後一列。
  6. status 誠實化：零缺口才回 "success"；有未修補缺口回 "data_gaps" 並附明細。

輸出（維持原路徑，相容既有下游）：
  output/stock_report.json            完整報告（含缺口稽核欄位）
  output/stock_prices_for_garch.json  純數據版 [{Date, Close}, ...]
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

import pandas as pd
import yfinance as yf

sys.stdout.reconfigure(encoding="utf-8")

OUT_DIR = "output"
REPORT_PATH = os.path.join(OUT_DIR, "stock_report.json")
GARCH_PATH = os.path.join(OUT_DIR, "stock_prices_for_garch.json")

TWSE_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"


def safe_validate(symbol):
    """防止非法字元注入。"""
    if not re.match(r"^[A-Za-z0-9\.\^\-]+$", symbol):
        raise ValueError(f"非法股票代號格式: {symbol}")


def roc_to_ad(s):
    """民國日期 '1151111' / '115/11/11' → '2026-11-11'；格式不符回 None。"""
    t = str(s).replace("/", "").replace("-", "").strip()
    if len(t) != 7 or not t.isdigit():
        return None
    y, m, d = int(t[:3]), int(t[3:5]), int(t[5:7])
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return None
    return f"{y + 1911:04d}-{m:02d}-{d:02d}"


def _clean_history(df):
    """正規化 history 索引：去 tz（保留當地日期）、去重、排序。
    回傳 (clean_df, dropped_nan_rows, dropped_dup_rows)。"""
    dropped_nan = int(df["Close"].isna().sum())
    df = df.dropna(subset=["Close"])
    idx = df.index
    if idx.tz is not None:
        # tz_localize(None)：去掉 tzinfo 但保留交易所當地時間，日期不偏移
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    dropped_dup = int(df.index.duplicated(keep="last").sum())
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df, dropped_nan, dropped_dup


def fetch_series(symbol, days):
    """抓主標的 adj close。回傳 (df 或 None, stat_dict)。"""
    stat = {"symbol": symbol, "period": f"{days}d", "fetched_at":
            datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        df = yf.Ticker(symbol).history(period=f"{days}d", interval="1d",
                                       auto_adjust=True)
    except Exception as e:
        return None, {**stat, "error": f"yfinance 抓取失敗: {type(e).__name__}: {e}"}
    if df is None or df.empty:
        return None, {**stat, "error": f"找不到代號 {symbol} 的數據"}
    df, dropped_nan, dropped_dup = _clean_history(df)
    if df.empty:
        return None, {**stat, "error": f"代號 {symbol} 的數據全為 NaN"}
    stat.update({
        "dropped_nan_rows": dropped_nan,
        "dropped_duplicate_rows": dropped_dup,
        "date_start": df.index[0].strftime("%Y-%m-%d"),
        "date_end": df.index[-1].strftime("%Y-%m-%d"),
        "row_count": len(df),
    })
    return df, stat


def fetch_calendar_dates(symbol, days):
    """抓參考指數的交易日集合（作為『應該有交易』的日曆基準）。
    台股用加權指數 ^TWII，美股用 S&P500 ^GSPC。失敗回 (None, reason)。"""
    ref = "^TWII" if symbol.upper().endswith((".TW", ".TWO")) else "^GSPC"
    try:
        df = yf.Ticker(ref).history(period=f"{days}d", interval="1d",
                                    auto_adjust=True)
        df, _, _ = _clean_history(df)
        if df.empty:
            return None, f"參考指數 {ref} 無資料"
        return set(df.index.date), f"{ref}（{len(df)} 個交易日）"
    except Exception as e:
        return None, f"參考指數 {ref} 抓取失敗: {type(e).__name__}"


def twse_latest_day_prices():
    """TWSE OpenAPI 當日全市場收盤 → {(code, 'YYYY-MM-DD'): close}。
    注意：此端點只提供「最新一個官方交易日」的行情。"""
    import requests
    r = requests.get(TWSE_OPENAPI, headers={"User-Agent": "Mozilla/5.0"},
                     timeout=60)
    r.raise_for_status()
    out = {}
    for row in r.json():
        code, d = row.get("Code"), roc_to_ad(row.get("Date"))
        if code and d:
            try:
                out[(code, d)] = float(row["ClosingPrice"])
            except (TypeError, ValueError):
                continue
    return out


def detect_gaps(df, cal_dates, cal_desc):
    """以日曆基準偵測缺口。回傳 (missing_dates, extra_dates, calendar_used)。"""
    if cal_dates is None:
        return [], [], False
    series_dates = set(df.index.date)
    lo, hi = df.index[0].date(), df.index[-1].date()
    window = {d for d in cal_dates if lo <= d <= hi}
    # missing：日曆有、標的沒有 → 真缺口
    missing = sorted(d.isoformat() for d in window - series_dates)
    # extra：標的有、日曆沒有 → 不一定是錯（參考指數本身可能缺根），
    # 只揭露警告、不擋 success
    extra = sorted(d.isoformat() for d in series_dates - cal_dates)
    return missing, extra, True


def patch_from_twse(df, missing):
    """嘗試用 TWSE OpenAPI 官方收盤價補缺口（僅 .TW，僅最新交易日可補）。
    回傳 (df, patched, unpatched)。只補缺列，絕不覆蓋既有資料。"""
    patched, unpatched = [], []
    if not missing:
        return df, patched, unpatched
    try:
        prices = twse_latest_day_prices()
    except Exception as e:
        for d in missing:
            unpatched.append({"date": d, "reason": f"TWSE OpenAPI 連線失敗: {e}"})
        return df, patched, unpatched
    code = df.attrs.get("code") or ""
    for d in missing:
        key = (code, d)
        if key in prices:
            ts = pd.Timestamp(d)
            df.loc[ts, "Close"] = prices[key]
            patched.append({"date": d, "close": prices[key],
                            "source": "TWSE OpenAPI STOCK_DAY_ALL（官方收盤價）"})
        else:
            reason = ("TWSE OpenAPI 僅提供最新官方交易日，此缺口無法由此端點補回"
                      ) if code else "無法解析台股代號"
            unpatched.append({"date": d, "reason": reason})
    return df.sort_index(), patched, unpatched


def fetch_data(symbol, days):
    try:
        safe_validate(symbol)
        os.makedirs(OUT_DIR, exist_ok=True)

        df, stat = fetch_series(symbol, days)
        if df is None:
            return {"status": "error", "message": stat.get("error", "抓取失敗")}
        df.attrs["code"] = symbol.split(".")[0]

        cal_dates, cal_desc = fetch_calendar_dates(symbol, days)
        missing, extra, calendar_used = detect_gaps(df, cal_dates, cal_desc)

        patched, unpatched = [], []
        if missing and symbol.upper().endswith(".TW"):
            df, patched, unpatched = patch_from_twse(df, missing)

        # 修補後重算缺口狀態
        remaining = [d for d in missing
                     if d not in {p["date"] for p in patched}]
        prices_for_garch = [{"Date": d.strftime("%Y-%m-%d"),
                             "Close": round(float(df.loc[d, "Close"]), 4)}
                            for d in df.index]

        latest_date = df.index[-1].strftime("%Y-%m-%d")
        latest_price = round(float(df["Close"].iloc[-1]), 4)
        full_report = {
            "status": "success" if not remaining else "data_gaps",
            "symbol": symbol,
            "latest_date": latest_date,
            "latest_price": latest_price,
            "data_count": len(prices_for_garch),
            "date_start": stat.get("date_start"),
            "date_end": stat.get("date_end"),
            "requested_period": stat.get("period"),
            "history": prices_for_garch,
            "audit": {
                "calendar_reference": cal_desc if calendar_used
                else f"無法取得日曆基準（{cal_desc}）",
                "calendar_used": calendar_used,
                "missing_dates": remaining,
                "unpatched_gaps": unpatched,
                "extra_dates_vs_calendar": {
                    "dates": extra,
                    "note": ("標的有資料但參考指數沒有 —— 可能是參考指數本身缺根"
                             "（實測 ^TWII 缺 2026-10-23，但個股/ETF 當日正常），"
                             "僅揭露、不視為缺口"),
                },
                "patched": patched,
                "dropped_nan_rows": stat.get("dropped_nan_rows", 0),
                "dropped_duplicate_rows": stat.get("dropped_duplicate_rows", 0),
            },
        }

        # JSON 寫入：NaN 一律擋下（避免輸出非法 JSON）
        with open(REPORT_PATH, "w", encoding="utf-8") as f:
            json.dump(full_report, f, ensure_ascii=False, indent=2,
                      allow_nan=False)
        with open(GARCH_PATH, "w", encoding="utf-8") as f:
            json.dump(prices_for_garch, f, ensure_ascii=False, indent=2,
                      allow_nan=False)
        return full_report

    except Exception as e:
        return {"status": "error", "message": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="獲取股票調整後收盤價並對接 GARCH 引擎（含缺口稽核）")
    parser.add_argument("--ticker", type=str, required=True,
                        help="股票代號 (如 TSM / 0050.TW)")
    parser.add_argument("--days", type=int, default=365,
                        help="獲取天數 (預設 365 天)")
    args = parser.parse_args()
    result = fetch_data(args.ticker, args.days)
    print(json.dumps({k: v for k, v in result.items() if k != "history"},
                     ensure_ascii=False, indent=2))
    if result["status"] == "success":
        print("成功！數據已存至 output/stock_prices_for_garch.json")
        print(f"最新價格: {result['latest_price']} ({result['latest_date']})")
    elif result["status"] == "data_gaps":
        print("⚠ 有未修補的資料缺口，詳見 audit 欄位（output/stock_report.json）")
        sys.exit(2)
    else:
        sys.exit(1)
