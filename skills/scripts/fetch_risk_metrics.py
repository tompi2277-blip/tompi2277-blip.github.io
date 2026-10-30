import argparse
import json
import os
import re
import time
import warnings
from datetime import datetime

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

LOOKBACK_DAYS = 120
RISK_FREE_ANNUAL = 0.02
MARKET_TICKER = "0050.TW"
FETCH_INTERVAL_SEC = 1


def safe_validate(symbol):
    if not re.match(r"^[A-Za-z0-9\.]+$", symbol):
        raise ValueError(f"非法股票代號格式: {symbol}")


MIN_ALIGNED_POINTS = 10  # 日期對齊後最少需要筆數，不足則 fallback

# v1.9.3：夾值邊界不再寫進「指標」，只在算權重時使用（見 portfolio.py 的
# BETA_CLAMP / VOL_CLAMP）。舊版在 calc_metrics 回傳前直接 max(0.5, min(2.0, beta))
# / max(0.1, min(1.0, vol))，造成：(1) 9/30 檔 beta 精確為 0.5，真實 beta 不可考；
# (2) alpha 是用夾前 beta 算的、輸出的卻是夾後 beta → CAPM 恆等式對不上；
# (3) 違反技能契約「Beta/Vol 未 clamp」即違規。
BETA_CLAMP = (0.5, 2.0)
VOL_CLAMP = (0.1, 1.0)


def fetch_closes(ticker, lookback=LOOKBACK_DAYS):
    """抓最近 lookback 個交易日的 (日期, 收盤價)，回傳 (dates, closes)。

    v1.6.6：改回傳日期，供 calc_metrics 做日期 inner join。
    個股停牌會導致雙方交易日曆不一致，不可只按位置截齊。
    """
    safe_validate(ticker)
    # 抓 6mo 確保交易日足夠，再 tail(lookback)
    df = yf.Ticker(ticker).history(period="6mo", interval="1d", auto_adjust=True)
    if df.empty:
        return None
    df = df.dropna(subset=["Close"]).tail(lookback)
    if len(df) < MIN_ALIGNED_POINTS:
        return None
    dates = [d.strftime("%Y-%m-%d") for d in df.index]
    closes = df["Close"].astype(float).tolist()
    return dates, closes


def align_by_date(stock_data, market_data):
    """按日期 inner join，回傳對齊後的 (s, m) 價格陣列。

    停牌/上市時間不同會造成雙方日期集合不一致，
    必須先取交集再算報酬，否則報酬序列錯位配對會污染 Beta。
    """
    if stock_data is None or market_data is None:
        return None, None
    s_dates, s_closes = stock_data
    m_dates, m_closes = market_data
    m_map = dict(zip(m_dates, m_closes))
    s_aligned, m_aligned = [], []
    for d, c in zip(s_dates, s_closes):
        if d in m_map:
            s_aligned.append(c)
            m_aligned.append(m_map[d])
    if len(s_aligned) < MIN_ALIGNED_POINTS:
        return None, None
    return np.array(s_aligned, dtype=float), np.array(m_aligned, dtype=float)


def calc_metrics(closes_stock, closes_market, lookback=LOOKBACK_DAYS, rf_annual=RISK_FREE_ANNUAL):
    """回傳 (Alpha_120D, Beta_120D_raw, Vol_120D_raw)。

    closes_* 為 fetch_closes() 回傳的 (dates, closes)；
    內部先做日期 inner join（防停牌錯位），join 後不足筆數則 fallback。
    為相容舊格式（純 closes 陣列），收到舊格式時退回位置截齊並標註。

    v1.9.3：**回傳真實值，不再夾**。舊版在此處 max(0.5,·)/max(0.1,·) 造成輸出
    失真（beta 9/30 檔被壓成 0.5、alpha 與輸出 beta 不同源）。夾值改由
    portfolio.py 在算權重時施加並揭露，alpha 與 beta 保持同源、恆等式可驗。
    Alpha 為 120 日累積超額報酬（非年化），對齊 CAPM 120D 報酬口徑。
    """
    if closes_stock is None or closes_market is None:
        return None, 1.0, 0.35
    if isinstance(closes_stock, tuple) and isinstance(closes_market, tuple):
        s, m = align_by_date(closes_stock, closes_market)
        if s is None or m is None:
            return None, 1.0, 0.35
        eff_lookback = len(s)
    else:  # 舊格式相容：純價格陣列（無日期，停牌可能錯位）
        s = np.array(closes_stock, dtype=float)
        m = np.array(closes_market, dtype=float)
        L = min(len(s), len(m))
        if L < MIN_ALIGNED_POINTS:
            return None, 1.0, 0.35
        s, m = s[-L:], m[-L:]
        eff_lookback = L
    r_s = np.diff(s) / s[:-1]
    r_m = np.diff(m) / m[:-1]

    var_m = np.var(r_m, ddof=1)
    beta = 1.0 if var_m <= 1e-12 else float(np.cov(r_s, r_m, ddof=1)[0, 1] / var_m)
    vol = float(np.std(r_s, ddof=1) * np.sqrt(252))

    r_stock = float(s[-1] / s[0] - 1)
    r_market = float(m[-1] / m[0] - 1)
    rf = rf_annual * eff_lookback / 252
    alpha = (r_stock - rf) - beta * (r_market - rf)  # beta 與輸出同源（皆為 raw）
    return alpha, beta, vol


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickers", type=str, default=None,
                        help="逗號分隔，例如 2330.TW,2454.TW,2317.TW。"
                             "未指定則自 output/state/thesis_current.json 讀全部股票代號")
    parser.add_argument("--output", type=str, default="output/risk_metrics.json")
    parser.add_argument("--lookback", type=int, default=LOOKBACK_DAYS)
    args = parser.parse_args()

    if args.tickers:
        tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
        source = "--tickers"
    else:
        # 母體以 ledger 熱檔為準：與評分母體不一致會讓投組只看到局部指標
        ledger_path = os.path.join("output", "state", "thesis_current.json")
        if not os.path.exists(ledger_path):
            raise SystemExit("未指定 --tickers，且找不到 " + ledger_path)
        with open(ledger_path, encoding="utf-8") as f:
            ledger_cards = json.load(f)
        tickers = [f"{c}.TW" for c in sorted(ledger_cards)]
        source = ledger_path
    if not tickers:
        raise SystemExit("沒有有效的 ticker")
    print(f"母體來源：{source}（{len(tickers)} 檔）")

    # 1. 抓市場基準 0050.TW
    print(f"[{datetime.now():%H:%M:%S}] 抓市場基準 {MARKET_TICKER}")
    closes_market = fetch_closes(MARKET_TICKER, args.lookback)
    if closes_market is None:
        raise SystemExit(f"無法取得 {MARKET_TICKER} 資料")
    time.sleep(FETCH_INTERVAL_SEC)

# 2. 逐檔抓個股
    results = {}
    for i, t in enumerate(tickers, 1):
        try:
            print(f"[{datetime.now():%H:%M:%S}] ({i}/{len(tickers)}) 抓 {t}")
            closes = fetch_closes(t, args.lookback)
            alpha, beta, vol = calc_metrics(closes, closes_market, args.lookback)
            n_points = len(closes[0]) if closes else 0
            # 夾值診斷（v1.9.3）：指標存真實值，但揭露若在權重階段夾會變多少，
            # 讓報告可標示「該檔權重用夾值」。beta/vol 皆已 raw。
            b_lo, b_hi = BETA_CLAMP
            v_lo, v_hi = VOL_CLAMP
            results[t] = {
                "alpha": alpha,
                "beta": beta,
                "vol": vol,
                "data_points": n_points,
                "beta_w_clamp": min(max(beta, b_lo), b_hi),
                "vol_w_clamp": min(max(vol, v_lo), v_hi),
                "beta_clamped": not (b_lo <= beta <= b_hi),
                "vol_clamped": not (v_lo <= vol <= v_hi),
            }
        except Exception as e:
            print(f"  → 失敗: {e}")
            results[t] = {"alpha": None, "beta": None, "vol": None, "data_points": 0,
                          "beta_w_clamp": 1.0, "vol_w_clamp": 0.35,
                          "beta_clamped": False, "vol_clamped": False,
                          "error": str(e)}
        if i < len(tickers):
            time.sleep(FETCH_INTERVAL_SEC)

    # 3. 輸出
    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    ok = sum(1 for v in results.values() if v["alpha"] is not None)
    n_bc = sum(1 for v in results.values() if v.get("beta_clamped"))
    n_vc = sum(1 for v in results.values() if v.get("vol_clamped"))
    no_alpha = [t for t, v in results.items() if v["alpha"] is None]
    print(f"\n完成：成功 {ok}/{len(tickers)} 檔，輸出至 {args.output}")
    print(f"alpha=None（無資料；v1.10 起不剔除該檔，alpha_rank 視為最低並套 RANK_FLOOR 得極低權重）: {no_alpha or '無'}")
    print(f"權重階段需夾值: beta {n_bc} 檔、vol {n_vc} 檔"
          f"（指標本身存真實值，未夾）")
    for t, v in results.items():
        if v.get("beta_clamped"):
            print(f"  - {t}: beta {v['beta']:.3f} → 權重用 {v['beta_w_clamp']:.3f}")


if __name__ == "__main__":
    main()