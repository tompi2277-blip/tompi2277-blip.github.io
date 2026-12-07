# -*- coding: utf-8 -*-
"""台股指數抓取器 - TAIEX + 報酬指數 + 成交金額

由 Colab notebook 移植為本地 Python 腳本。
依「年月」逐月向 TWSE 後市統計 JSON API 抓取：
  - FMTQIK：加權價格指數 + 成交金額
  - MFI94U：台指報酬率指數

用法：
  python skills/scripts/fetch_taiex_indices.py --start 2023/3 --end 2026/10
  python skills/scripts/fetch_taiex_indices.py --start 2023/3 --end 2026/10 --out output/taiex_報酬_加權_成交金額.csv

輸出預設：output/taiex_報酬_加權_成交金額.csv（utf-8-sig，可直接用 Excel 開啟）
"""
import argparse
import json
import os
import random
import time
import warnings
from datetime import datetime

import pandas as pd
import requests
from dateutil.relativedelta import relativedelta

warnings.filterwarnings("ignore")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0"
}


def roc_to_iso(roc_str):
    # "115/03/20" -> "2026-03-20"
    try:
        roc_str = roc_str.strip().replace(" ", "")
        y, m, d = map(int, roc_str.split("/"))
        return f"{y + 1911:04d}-{m:02d}-{d:02d}"
    except Exception:
        return None


def fetch_fmtqik(yyyymm):
    """抓加權價格指數 + 成交金額（TWSE 後市統計）"""
    url = (
        "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
        f"?date={yyyymm}01&response=json"
    )
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        j = r.json()
        data = j.get("data", [])
        rows = []
        for row in data:
            # row: [日期, 成交股數, 成交金額, 成交筆數, 指數, 漲跌]
            iso = roc_to_iso(row[0])
            if not iso:
                continue
            taiex = (
                float(str(row[4]).replace(",", ""))
                if row[4] not in (None, "")
                else None
            )
            trade_val = (
                int(str(row[2]).replace(",", ""))
                if row[2] not in (None, "")
                else None
            )
            rows.append(
                {"日期": iso, "台指加權價格指數": taiex, "成交金額": trade_val}
            )
        return rows
    except Exception as e:
        print(f"[WARN] FMTQIK {yyyymm} fail: {e}")
        return []


def fetch_mfi94u(yyyymm):
    """抓台指報酬率指數"""
    url = (
        "https://www.twse.com.tw/rwd/zh/TAIEX/MFI94U"
        f"?date={yyyymm}01&response=json"
    )
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        j = r.json()
        data = j.get("data", [])
        rows = []
        for row in data:
            # row: [日期, 報酬指數]
            iso = roc_to_iso(row[0])
            if not iso:
                continue
            tr = (
                float(str(row[1]).replace(",", ""))
                if row[1] not in (None, "")
                else None
            )
            rows.append({"日期": iso, "台指報酬率指數": tr})
        return rows
    except Exception as e:
        print(f"[WARN] MFI94U {yyyymm} fail: {e}")
        return []


def build_months(start_ym: str, end_ym: str):
    start_dt = datetime.strptime(start_ym, "%Y/%m")
    end_dt = datetime.strptime(end_ym, "%Y/%m")
    if start_dt > end_dt:
        raise ValueError("start_ym 不可大於 end_ym")
    months = []
    cur = start_dt
    while cur <= end_dt:
        months.append(cur.strftime("%Y%m"))
        cur += relativedelta(months=1)
    return months


def fetch_all(months):
    all_fmt, all_mfi = [], []
    total = len(months)
    for i, ym in enumerate(months, 1):
        print(f"[{i}/{total}] 抓取 {ym}...")
        all_fmt.extend(fetch_fmtqik(ym))
        time.sleep(random.uniform(0.5, 1.0))
        all_mfi.extend(fetch_mfi94u(ym))
        time.sleep(random.uniform(0.8, 1.5))
    return all_fmt, all_mfi


def merge_data(all_fmt, all_mfi):
    df_fmt = pd.DataFrame(all_fmt)
    df_mfi = pd.DataFrame(all_mfi)
    df = pd.merge(df_fmt, df_mfi, on="日期", how="outer")
    df = df.sort_values("日期")
    df = df.drop_duplicates(subset=["日期"])
    # 固定欄位順序（缺欄補空）
    for col in ["台指報酬率指數", "台指加權價格指數", "成交金額"]:
        if col not in df.columns:
            df[col] = None
    df = df[["日期", "台指報酬率指數", "台指加權價格指數", "成交金額"]]
    return df


def main():
    parser = argparse.ArgumentParser(
        description="抓取台加權指數、台指報酬率指數與成交金額（TWSE 後市統計）"
    )
    parser.add_argument(
        "--start",
        type=str,
        default="2023/3",
        help="起始年月，格式 YYYY/M，例如 2023/3（預設 2023/3）",
    )
    parser.add_argument(
        "--end",
        type=str,
        default=datetime.now().strftime("%Y/%m"),
        help="結束年月，格式 YYYY/M，例如 2026/10（預設本月）",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="輸出 CSV 路徑（預設 output/taiex_報酬_加權_成交金額.csv）",
    )
    args = parser.parse_args()

    months = build_months(args.start, args.end)
    print(f"共 {len(months)} 個月（{args.start} ~ {args.end}）")

    all_fmt, all_mfi = fetch_all(months)
    df = merge_data(all_fmt, all_mfi)

    print("\n=== 前 5 筆 ===")
    print(df.head().to_string(index=False))
    print(f"\n共 {len(df)} 筆交易日")

    out_path = args.out or "output/taiex_報酬_加權_成交金額.csv"
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    df.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"CSV 已存至：{out_path}")


if __name__ == "__main__":
    main()
