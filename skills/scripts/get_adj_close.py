import sys
import argparse
import json
import os
import re
import warnings
import matplotlib.pyplot as plt
import yfinance as yf
import pandas as pd

# 1. 抑制不必要的警告
warnings.filterwarnings("ignore")

def safe_validate(symbol):
    """防止非法字元注入"""
    if not re.match(r"^[A-Za-z0-9\.]+$", symbol):
        raise ValueError("非法股票代號格式")

def fetch_data(symbol, days):
    try:
        safe_validate(symbol)
        
        # 2. 獲取數據
        period = f"{days}d"
        stock = yf.Ticker(symbol)
        # 使用 history 獲取自動調整後的價格 (Adj Close)
        df = stock.history(period=period, interval="1d")
        
        if df.empty:
            return {"status": "error", "message": f"找不到代號 {symbol} 的數據"}

        # 3. 數據規範化 (格式匹配 garch_engine.py)
        # 建立純淨的價格列表，供 GARCH 引擎直接使用
        prices_for_garch = []
        for date, row in df.iterrows():
            prices_for_garch.append({
                "Date": date.strftime('%Y-%m-%d'),
                "Close": round(float(row['Close']), 2)
            })
        
        latest_price = prices_for_garch[-1]['Close']

        # 4. 繪圖 (使用繁體中文友和環境)
        plt.rcParams['font.family'] = 'Microsoft JhengHei'
        plt.figure(figsize=(10, 5))
        plt.plot(df.index, df['Close'], marker='o', linestyle='-', color='#1f77b4', label='Adj Close')
        plt.title(f"{symbol} 價格趨勢 ({period}) - 數據日期: 2026-03-27", fontsize=14)
        plt.xlabel("日期")
        plt.ylabel("價格 (USD)")
        plt.legend()
        plt.grid(True, alpha=0.3)
        
        if not os.path.exists("output"):
            os.makedirs("output")
            
        img_path = "output/adj_close_trend.png"
        plt.savefig(img_path)
        plt.close()

        # 5. 輸出兩種格式的 JSON
        # 格式 A：完整報告版
        full_report = {
            "status": "success",
            "symbol": symbol,
            "latest_price": latest_price,
            "data_count": len(prices_for_garch),
            "history": prices_for_garch,
            "chart_path": img_path
        }
        
        # 儲存 A：供一般查看
        with open("output/stock_report.json", "w", encoding="utf-8") as f:
            json.dump(full_report, f, ensure_ascii=False, indent=2)
            
        # 儲存 B：純數據版 (專供 garch_engine.py 使用)
        with open("output/stock_prices_for_garch.json", "w", encoding="utf-8") as f:
            json.dump(prices_for_garch, f, ensure_ascii=False, indent=2)
            
        return full_report

    except Exception as e:
        error_msg = {"status": "error", "message": str(e)}
        print(json.dumps(error_msg))
        return error_msg

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="獲取股票調整後收盤價並對接 GARCH 引擎")
    parser.add_argument("--ticker", type=str, required=True, help="股票代號 (如 TSM)")
    parser.add_argument("--days", type=int, default=365, help="獲取天數 (預設 365 天)")
    
    args = parser.parse_args()
    result = fetch_data(args.ticker, args.days)
    
    if result["status"] == "success":
        print(f"成功！數據已存至 output/stock_prices_for_garch.json")
        print(f"最新價格: {result['latest_price']}")