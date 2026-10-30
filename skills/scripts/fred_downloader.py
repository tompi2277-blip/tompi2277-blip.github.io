import sys
import argparse
import json
import os
import warnings
from datetime import datetime, timedelta

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
from dotenv import load_dotenv
from fredapi import Fred

warnings.filterwarnings("ignore")

load_dotenv()

FRED_API_KEY = os.getenv("FRED_API_KEY")
if not FRED_API_KEY:
    print(json.dumps({"status": "error", "message": "FRED_API_KEY 未在 .env 中設定"}))
    sys.exit(1)


def fetch_fred_data(series_id, days):
    try:
        fred = Fred(api_key=FRED_API_KEY)

        end_date = datetime.now()
        start_date = end_date - timedelta(days=days)

        data = fred.get_series(series_id, observation_start=start_date.strftime('%Y-%m-%d'))

        if data.empty:
            return {"status": "error", "message": f"找不到系列 {series_id} 的數據"}

        records = []
        for date, value in data.items():
            if pd.notna(value):
                records.append({
                    "Date": date.strftime('%Y-%m-%d'),
                    "Value": round(float(value), 4)
                })

        latest = records[-1] if records else None

        output_dir = "output"
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)

        json_path = os.path.join(output_dir, f"fred_{series_id}.json")
        report = {
            "status": "success",
            "series_id": series_id,
            "latest": latest,
            "data_count": len(records),
            "history": records,
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        plt.rcParams['font.family'] = 'Microsoft JhengHei'
        fig, ax = plt.subplots(figsize=(12, 5))
        dates = [r["Date"] for r in records]
        values = [r["Value"] for r in records]
        ax.plot(dates, values, marker='o', linestyle='-', color='#1f77b4', linewidth=1.5, markersize=2)
        ax.set_title(f"FRED: {series_id} (最近 {days} 天) - 數據日期: {datetime.now().strftime('%Y-%m-%d')}", fontsize=14)
        ax.set_xlabel("日期")
        ax.set_ylabel("數值")
        ax.grid(True, alpha=0.3)
        ax.xaxis.set_major_locator(mdates.AutoDateLocator())
        fig.autofmt_xdate()

        chart_path = os.path.join(output_dir, f"fred_{series_id}_trend.png")
        plt.savefig(chart_path, dpi=150, bbox_inches='tight')
        plt.close()

        report["chart_path"] = chart_path
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        return report

    except Exception as e:
        error_msg = {"status": "error", "message": str(e)}
        print(json.dumps(error_msg))
        return error_msg


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="FRED 經濟數據下載器")
    parser.add_argument("--series", type=str, required=True, help="FRED 系列代號 (如 DGS1、GDP、UNRATE)")
    parser.add_argument("--days", type=int, default=365, help="查詢天數 (預設 365 天)")
    args = parser.parse_args()

    result = fetch_fred_data(args.series, args.days)

    if result["status"] == "success":
        print(f"成功！數據已存至 output/fred_{args.series}.json")
        print(f"最新數據: {result['latest']['Date']} = {result['latest']['Value']}")
        print(f"共 {result['data_count']} 筆資料")
    else:
        print(f"失敗: {result['message']}")
        sys.exit(1)
