#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import warnings
warnings.filterwarnings("ignore")

import argparse
import json
import sys
import yfinance as yf
import pandas as pd
import numpy as np
from arch import arch_model
from statsmodels.tsa.stattools import adfuller

class NumpyEncoder(json.JSONEncoder):
    """自定義 JSON 編碼器，處理 NumPy 數據類型"""
    def default(self, obj):
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.bool_):
            return bool(obj)
        return super(NumpyEncoder, self).default(obj)

def parse_price_json(prices_json):
    """解析外部傳入的價格 JSON 數據"""
    try:
        raw_data = json.loads(prices_json)
        
        if isinstance(raw_data, dict) and "history" in raw_data:
            data_list = raw_data["history"]
        elif isinstance(raw_data, list):
            data_list = raw_data
        else:
            data_list = raw_data

        df = pd.DataFrame(data_list)
        
        date_col = None
        price_col = None
        
        for col in df.columns:
            col_lower = col.lower()
            if col_lower in ['date', 'datetime', 'timestamp']:
                date_col = col
            elif col_lower in ['close', 'adj_close', 'price', 'adjclose']:
                price_col = col
        
        if date_col is None or price_col is None:
            raise ValueError(f"找不到日期或價格欄位。可用欄位: {list(df.columns)}")
        
        df[date_col] = pd.to_datetime(df[date_col])
        df = df.sort_values(date_col)
        df.set_index(date_col, inplace=True)
        
        result_df = pd.DataFrame({price_col: df[price_col]})
        result_df.columns = ['Close']
        
        return result_df
        
    except Exception as e:
        raise ValueError(f"JSON 解析失敗: {str(e)}")

def run_garch_analysis(ticker, df):
    """執行 GARCH 分析核心邏輯"""
    # 計算日報酬率 (Log Return) 並放大 100 倍以利收斂
    df['Return'] = np.log(df['Close'] / df['Close'].shift(1)) * 100
    returns = df['Return'].dropna()

    if len(returns) < 50:
        return {"status": "error", "message": "數據量不足（需至少 50 筆報酬率資料）"}

    # 1. ADF 平穩性檢定
    adf_result = adfuller(returns)
    adf_pvalue = adf_result[1]
    
    if adf_pvalue > 0.05:
        return {
            "status": "stationarity_failed",
            "message": "數據非平穩，無法進行 GARCH 建模",
            "tests": {"adf_pvalue": adf_pvalue}
        }

    # 2. 建立 AR(1)-GJR-GARCH(1,1,1) 模型 (Student's t 分佈)
    # p=1 (GARCH), o=1 (Asymmetry), q=1 (ARCH)
    model = arch_model(returns, vol='Garch', p=1, o=1, q=1, dist='studentst')
    res = model.fit(disp='off')

    # 3. 提取參數
    params = res.params
    pvalues = res.pvalues

    # 判斷槓桿效應 (gamma 顯著且 > 0)
    leverage_exists = params['gamma[1]'] > 0 and pvalues['gamma[1]'] <= 0.05
    
    # 波動率持久性
    persistence = params['alpha[1]'] + params['beta[1]'] + 0.5 * params['gamma[1]']

    return {
        "status": "success",
        "tests": {
            "adf_pvalue": adf_pvalue,
            "is_stationary": adf_pvalue <= 0.05
        },
        "model_results": {
            "mu": {"coef": params['mu'], "pvalue": pvalues['mu']},
            "omega": {"coef": params['omega'], "pvalue": pvalues['omega']},
            "alpha": {"coef": params['alpha[1]'], "pvalue": pvalues['alpha[1]']},
            "gamma": {"coef": params['gamma[1]'], "pvalue": pvalues['gamma[1]']},
            "beta": {"coef": params['beta[1]'], "pvalue": pvalues['beta[1]']},
            "nu": {"coef": params['nu'], "pvalue": pvalues['nu']}
        },
        "leverage_effect": {
            "exists": leverage_exists,
            "value": params['gamma[1]']
        },
        "volatility_persistence": {
            "value": persistence,
            "level": "High" if persistence > 0.95 else "Medium" if persistence > 0.85 else "Low"
        },
        "model_diagnostics": {
            "converged": res.convergence_flag == 0
        }
    }

def run_garch_pipeline(ticker: str, start_date: str = None, prices_json: str = None) -> str:
    try:
        if prices_json:
            df = parse_price_json(prices_json)
        else:
            if start_date is None:
                stock = yf.Ticker(ticker)
                df = stock.history(period="1y")[['Close']]
            else:
                stock = yf.Ticker(ticker)
                df = stock.history(start=start_date)[['Close']]

        if df.empty:
            return json.dumps({"status": "error", "message": "無有效數據"}, cls=NumpyEncoder, ensure_ascii=False)

        df = df[~df.index.duplicated(keep='first')]
        
        result = run_garch_analysis(ticker, df)
        return json.dumps(result, cls=NumpyEncoder, indent=2, ensure_ascii=False)

    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, cls=NumpyEncoder, ensure_ascii=False)

def main():
    parser = argparse.ArgumentParser(description="GARCH 波動率分析引擎")
    parser.add_argument("--ticker", required=True, help="股票代號")
    parser.add_argument("--prices_json", help="外部 JSON 價格數據")
    parser.add_argument("--start_date", help="資料起始日期 YYYY-MM-DD")
    
    args = parser.parse_args()

    try:
        if args.prices_json:
            df = parse_price_json(args.prices_json)
        else:
            stock = yf.Ticker(args.ticker)
            if args.start_date:
                df = stock.history(start=args.start_date)[['Close']]
            else:
                df = stock.history(period="1y")[['Close']]
        
        if df.empty:
            print(json.dumps({"status": "error", "message": "無有效數據"}, cls=NumpyEncoder, indent=2))
            return

        result = run_garch_analysis(args.ticker, df)
        print(json.dumps(result, cls=NumpyEncoder, indent=2, ensure_ascii=False))

    except Exception as e:
        print(json.dumps({"status": "error", "message": str(e)}, cls=NumpyEncoder, indent=2))

if __name__ == "__main__":
    main()
