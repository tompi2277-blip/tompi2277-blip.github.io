import argparse
import json
import os
import re
import time
import warnings
from datetime import datetime

import numpy as np
import pandas as pd
import yfinance as yf
from arch import arch_model

warnings.filterwarnings("ignore")

LOOKBACK_DAYS = 120
RISK_FREE_ANNUAL = 0.02
MARKET_TICKER = "0050.TW"
FETCH_INTERVAL_SEC = 1
# v1.14：Alpha/Beta/Vol 口徑 = CAPM-GARCH(1,1)-t（arch 8.0.0）。
# OLS（Cov/Var 斜率＋CAPM 累積報酬分解）與 GARCH 結果不同，同一輪嚴禁混用；
# 舊版 OLS 產出的 risk_metrics.json 視同與本口徑不相容，重抓前不得讀用。
# v1.14.2：修正退化保護（variance targeting）的量綱錯配——標靶改用
# 「mean 方程殘差」的樣本波動（舊版誤用 std(y)＝股票總波動，含 β·σ_m 系統性
# 部分；守衛觸發時 headline vol 被放大約 2.2 倍，實測 2330.TW
# asof=2026-10-27：0.3096 → 正確 0.1402）。
# v1.14.3：治本——多起點掃描挑最佳 LLF（單一起始值會決定爬到哪個局部最優；
# ν 方向 LLF 極度平坦，ν 起始 {8~800} → beta 0.88~5.19），退化山頭在候選層
# 即剔除。版本升號使舊快照過期重抓。
RISK_VERSION = "v1.14.3-garch-t"

MIN_ALIGNED_POINTS = 10  # 日期對齊後最少需要筆數，不足則 fallback

# v1.14.2 缺口修補來源：TWSE OpenAPI 當日全市場行情。
# 注意：此端點只提供「最新一個官方交易日」（實測 Date=1151111 → 2026-11-11），
# 歷史缺口補不到；TWSE TradeVolume 與 Yahoo 口徑不同，但此處只用收盤價。
TWSE_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
_TWSE_CACHE = {"loaded": False, "map": {}, "error": None}

# 尺度固定（v1.9.3 起夾值只在權重階段施加，指標存真實值；見 portfolio.py）
BETA_CLAMP = (0.5, 2.0)
VOL_CLAMP = (0.1, 1.0)

# GARCH 回傳參數的保留名（解析 slope 欄名時排除用）；
# exog 欄名（DataFrame 列名）不在其中，故以名取值不依賴參數順序。
_GARCH_RESERVED = {"Const", "mu", "omega", "alpha[1]", "beta[1]", "gamma[1]",
                   "phi[1]", "nu", "sigma2.1"}

# v1.14.3 多起點候選 (alpha0, beta0, nu0)。LLF 在 ν 方向極度平坦（ν 起始
# {8~800} → 估出 beta 0.88~5.19、LLF 差達 -44024；證據
# output/beta_garch_compare/eviews_repro.py），且同一視窗單一起點重跑可跳動
# （2330 實測 ν 138↔212↔350）。舊版硬寫 nu0=8.0 會決定爬到哪個局部最優，
# 改為多起點各自擬合後挑最佳 LLF；退化山頭（ω→0）在候選層即剔除。
_GARCH_STARTS = [
    (0.10, 0.85,   8.0),   # v1.14.1 起的唯一起點，保留為候選之一
    (0.10, 0.85,  30.0),
    (0.10, 0.85, 100.0),
    (0.10, 0.85, 400.0),
    (0.05, 0.90, 100.0),
    (0.20, 0.70,   8.0),
]


def safe_validate(symbol):
    if not re.match(r"^[A-Za-z0-9\.]+$", symbol):
        raise ValueError(f"非法股票代號格式: {symbol}")


def _roc_to_ad(v):
    """民國日期 '1151111' / '115/11/11' → '2026-11-11'；格式不符回 None。"""
    t = str(v).replace("/", "").replace("-", "").strip()
    if len(t) != 7 or not t.isdigit():
        return None
    y, mth, d = int(t[:3]), int(t[3:5]), int(t[5:7])
    if not (1 <= mth <= 12 and 1 <= d <= 31):
        return None
    return f"{y + 1911:04d}-{mth:02d}-{d:02d}"


def _twse_day_closes():
    """TWSE OpenAPI 當日全市場收盤 → {(code, 'YYYY-MM-DD'): close}。

    只提供「最新一個官方交易日」的行情；結果以進程內快取，
    同一輪 30 檔只打一次 API。失敗時回 {} 並快取錯誤訊息（不反覆重試）。
    """
    if _TWSE_CACHE["loaded"]:
        return _TWSE_CACHE["map"]
    try:
        import requests
        r = requests.get(TWSE_OPENAPI, headers={"User-Agent": "Mozilla/5.0"},
                         timeout=60)
        r.raise_for_status()
        for row in r.json():
            code, d = row.get("Code"), _roc_to_ad(row.get("Date"))
            if code and d:
                try:
                    _TWSE_CACHE["map"][(code, d)] = float(row["ClosingPrice"])
                except (TypeError, ValueError):
                    continue  # '--' 等非數值行情列跳過
    except Exception as e:
        _TWSE_CACHE["error"] = f"{type(e).__name__}: {e}"
    _TWSE_CACHE["loaded"] = True
    return _TWSE_CACHE["map"]


def fetch_closes(ticker, lookback=LOOKBACK_DAYS):
    """抓最近 lookback 個交易日的 (日期, 收盤價)，回傳 (dates, closes)。

    v1.6.6：改回傳日期，供 calc_metrics 做日期對齊（v1.14.2 起缺口感知）。
    個股停牌會導致雙方交易日曆不一致，不可只按位置截齊。
    v1.14：回傳期與擬合窗不變（period="6mo" + tail(120)），只換估計模型。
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


def align_by_date(stock_data, market_data, patch_missing=True, codes=None,
                  return_audit=False):
    """按日期對齊，回傳對齊後的 (s, m) 價格陣列。

    停牌/上市時間不同會造成雙方日期集合不一致，
    必須先取交集再算報酬，否則報酬序列錯位配對會污染 Beta。

    v1.14.2 缺口修補與揭露：對「任一方有、另一方沒有」的日期（以個股
    視窗為基準），先嘗試以 TWSE OpenAPI 官方收盤價補回缺的那一方
    （只補缺列、絕不覆蓋既有資料；端點僅提供最新官方交易日，歷史缺口
    補不到）。補不到者（停牌本就無報酬）仍丟棄，但逐日記錄於
    audit.dropped——絕不靜默消失。return_audit=True 時回
    (s, m, audit)，audit 含 patched／dropped／patch_error／n_aligned。
    """
    audit = {"patched": [], "dropped": [], "patch_error": None,
             "n_aligned": 0}
    if stock_data is None or market_data is None:
        return (None, None, audit) if return_audit else (None, None)
    s_dates, s_closes = stock_data
    m_dates, m_closes = market_data
    s_map = dict(zip(s_dates, s_closes))
    m_map = dict(zip(m_dates, m_closes))
    all_dates = sorted(set(s_dates) | set(m_dates))

    # 以個股視窗為基準（個股 fetch_closes 已 tail(lookback)）；
    # 視窗外的對方日期不參與，記錄於 dropped 以便揭露。
    if s_dates:
        lo, hi = min(s_dates), max(s_dates)
        outside = [d for d in all_dates if not (lo <= d <= hi)]
        window_dates = [d for d in all_dates if lo <= d <= hi]
    else:
        outside, window_dates = [], list(all_dates)
    for d in outside:
        dropped_side = "market" if d in m_map else "stock"
        audit["dropped"].append({
            "date": d, "missing_side": dropped_side,
            "reason": "個股視窗外（以個股 tail(lookback) 視窗為基準）"})

    codes = codes or {}
    twse_map = _twse_day_closes() if patch_missing else {}
    for d in window_dates:
        miss_s, miss_m = d not in s_map, d not in m_map
        if not (miss_s or miss_m):
            continue
        side = "stock" if miss_s else "market"
        code = codes.get(side)
        if code and (code, d) in twse_map:
            target = s_map if miss_s else m_map
            cp = twse_map[(code, d)]
            target[d] = cp
            audit["patched"].append({
                "date": d, "side": side, "code": code, "close": cp,
                "source": "TWSE OpenAPI STOCK_DAY_ALL（官方收盤價）"})
        else:
            if not patch_missing:
                reason = "缺口修補未啟用"
            elif _TWSE_CACHE["error"]:
                reason = f"TWSE OpenAPI 連線失敗（{_TWSE_CACHE['error']}）"
            elif not code:
                reason = "無代碼可查（未提供 stock_code/market_code 或非台股）"
            else:
                reason = ("TWSE OpenAPI 無此（代碼,日期）行情——可能停牌，"
                          "或非最新官方交易日（此端點僅提供當日）")
            audit["dropped"].append(
                {"date": d, "missing_side": side, "reason": reason})

    s_aligned = [s_map[d] for d in window_dates if d in s_map and d in m_map]
    m_aligned = [m_map[d] for d in window_dates if d in s_map and d in m_map]
    audit["n_aligned"] = len(s_aligned)
    if len(s_aligned) < MIN_ALIGNED_POINTS:
        return (None, None, audit) if return_audit else (None, None)
    s_arr = np.array(s_aligned, dtype=float)
    m_arr = np.array(m_aligned, dtype=float)
    return (s_arr, m_arr, audit) if return_audit else (s_arr, m_arr)


def _fallback_metrics(error):
    """v1.14 fallback 標準向前相容（Beta=1.0、Vol=0.35、Alpha=None）。"""
    return {"alpha": None, "alpha_daily": None, "beta": 1.0, "vol": 0.35,
            "data_points": 0, "returns_obs": 0,
            "garch": None, "fallback": True, "error": error,
            "alignment": None, "risk_version": RISK_VERSION}


def _attach_clamps(result):
    """補上權重階段夾值診斷欄（fallback 與成功路徑都套用，欄位形狀一致）。"""
    b = result.get("beta")
    v = result.get("vol")
    b = 1.0 if b is None else float(b)
    v = 0.35 if v is None else float(v)
    b_lo, b_hi = BETA_CLAMP
    v_lo, v_hi = VOL_CLAMP
    result["beta_w_clamp"] = min(max(b, b_lo), b_hi)
    result["vol_w_clamp"] = min(max(v, v_lo), v_hi)
    result["beta_clamped"] = not (b_lo <= b <= b_hi)
    result["vol_clamped"] = not (v_lo <= v <= v_hi)
    return result


def _fit_capm_garch(r_stock, r_market, rf_daily):
    """CAPM-GARCH(1,1)-t 擬合（×100 pct 前處理）→ 還原尺度後回傳。

    模型：
      mean 方程：R_s,t − rf = Const + β·(R_m,t − rf) + ε_t
      條件變異：σ²_t = ω + α_g·ε²_{t−1} + β_g·σ²_{t−1}（GARCH(1,1)）
      ε_t 分佈：Student's t（ν 為自由度，肥尾修正）

    ×100 還原規則（arch 官方建議以 pct 尺度估計，估完須還原）：
      - beta：y、x 同乘 100 → 斜率不受尺度影響，直接取用
      - alpha（Const）：÷100 還原成小數日報酬
      - σ / ω：σ 在 pct 尺度（÷100 成小數；pct² 變異數須 ÷100² 才是小數）
      - ν、α_g、β_g、t-stat：量綱自由，直接取用
    v1.14.3 起為多起點擬合（_GARCH_STARTS 各起點獨立擬合，退化山頭先剔除、
    再取最佳 LLF），garch 稽核欄另含 n_starts/n_converged/degenerate_excluded/
    all_degenerate/start_used/best_llf。
    回傳：{"beta", "alpha_daily", "vol_annualized", "garch"{稽核欄}}；
    所有起點皆未收斂或條件波動率非有限值 → None（上層走 fallback）。
    """
    y = (np.asarray(r_stock, dtype=float) - rf_daily) * 100.0
    x = (np.asarray(r_market, dtype=float) - rf_daily) * 100.0
    if not np.all(np.isfinite(y)) or not np.all(np.isfinite(x)):
        return None
    df = pd.DataFrame({"y_ret": y, "mkt_excess": x})
    model = arch_model(df["y_ret"], x=df[["mkt_excess"]], mean="ARX", lags=0,
                       vol="GARCH", p=1, o=0, q=1, dist="t", rescale=False)
    retried = False
    # v1.14.1：明確起始值，避免 omega→0 / α_g→0 / β_g→0.99 的退化局部最優
    # （實測 2303/2885/2327/2344 穩態年化 vol 掉到 0.06%，條件波動率卻正常）。
    # 以樣本變異數做近似 variance targeting：omega0 = var(y)·(1−α0−β0)。
    # v1.14.3：單一起始值不可靠——LLF 在 ν 方向極度平坦，起點決定爬到哪個
    # 局部最優（ν 起始 {8~800} → beta 0.88~5.19）。改多起點（_GARCH_STARTS）
    # 各自擬合：收斂失敗先重試一次（maxiter=5000），仍敗換下一個起點；
    # 退化山頭（穩態殘差波動 < 樣本殘差的 25%，與既有守衛同門檻）在候選層
    # 即剔除，只從健康候選挑最佳 LLF——實測退化解的 in-sample LLF 反而
    # 略高（-149.67 vs -150.02），故「先剔除、再選優」不可顛倒。僅當全部
    # 候選皆退化時才取最佳 LLF 並交由下游 variance targeting 標靶。
    var_y = float(np.var(y, ddof=0))
    cands = []
    for a0, b0, nu0 in _GARCH_STARTS:
        start = [0.0, 1.0, var_y * (1.0 - a0 - b0), a0, b0, nu0]
        try:
            res_i = model.fit(disp="off", show_warning=False,
                              starting_values=start)
            flag = int(res_i.convergence_flag)
            if flag != 0:
                # 收斂失敗先重試一次（放寬 maxiter），仍失敗則換下一個起點
                retried = True
                res_i = model.fit(disp="off", show_warning=False,
                                  starting_values=start,
                                  options={"maxiter": 5000})
                flag = int(res_i.convergence_flag)
        except Exception:
            continue
        if flag != 0:
            continue
        p_i = res_i.params
        names_i = list(p_i.index)
        const_i = "Const" if "Const" in names_i else "mu"
        slope_i = ("mkt_excess" if "mkt_excess" in names_i else next(
            (n for n in names_i if n not in _GARCH_RESERVED and n != const_i),
            None))
        if (const_i not in names_i or slope_i is None
                or "alpha[1]" not in names_i or "beta[1]" not in names_i
                or "omega" not in names_i):
            continue
        om_i = float(p_i["omega"])
        pers_i = float(p_i["alpha[1]"]) + float(p_i["beta[1]"])
        last_sigma_i = float(res_i.conditional_volatility.iloc[-1])
        llf_i = float(res_i.loglikelihood)
        if not (np.isfinite(last_sigma_i) and np.isfinite(llf_i)):
            continue
        degenerate_i = False
        if pers_i < 1.0:
            vol_ss_i = float(np.sqrt(om_i / (1.0 - pers_i)))
            resid_i = y - (float(p_i[const_i]) + float(p_i[slope_i]) * x)
            sd_i = float(np.std(resid_i, ddof=1))
            degenerate_i = vol_ss_i < 0.25 * sd_i
        cands.append({"res": res_i, "start": (a0, b0, nu0), "llf": llf_i,
                      "degenerate": degenerate_i})
    if not cands:
        return None
    healthy = [c for c in cands if not c["degenerate"]]
    pool = healthy if healthy else cands
    # 平手時取候選順序第一（max 為穩定選擇），同輸入必得同輸出
    best = max(pool, key=lambda c: c["llf"])
    res = best["res"]
    start_used = best["start"]

    params = res.params
    names = list(params.index)
    const_name = "Const" if "Const" in names else "mu"
    if const_name not in names:
        return None
    slope_name = "mkt_excess" if "mkt_excess" in names else next(
        (n for n in names if n not in _GARCH_RESERVED and n != const_name), None)
    if slope_name is None or "alpha[1]" not in names or "beta[1]" not in names \
            or "omega" not in names:
        return None

    alpha_g = float(params["alpha[1]"])
    beta_g = float(params["beta[1]"])
    omega = float(params["omega"])
    persistence = alpha_g + beta_g
    last_sigma_pct = float(res.conditional_volatility.iloc[-1])
    if not np.isfinite(last_sigma_pct):
        return None
    if persistence < 1.0:
        # 無條件穩態波動率（headline）：√(ω/(1−α−β)) 在 pct 尺度 → ÷100 年化
        var_uncond_pct2 = omega / (1.0 - persistence)
        vol_ann = float(np.sqrt(var_uncond_pct2) / 100.0 * np.sqrt(252.0))
        steady_state = True
        variance_targeted = False
        # 退化保護：MLE 偶爾落入 ω→0、α_g→0、β_g→0.99 的平坦局部最優，
        # 樣本內條件波動率正常但穩態 vol 會塌到 0.0x%。此時改用變異數標靶
        # （無條件變異數=樣本變異數）作為 headline vol，並明確標記。
        # v1.14.2 量綱修正：headline 是「mean 方程殘差 ε 的波動」，因此標靶
        # 必須取「殘差樣本標準差」std(y − Const − β·x)，與被替代的量同尺度。
        # 舊版誤用 std(y)＝股票總波動（含 β·σ_m 系統性部分），守衛觸發時
        # headline vol 被放大約 2.2 倍（2330.TW asof=2026-10-27：
        # 0.3096 vs 正確 0.1402；分解式 √((β·σ_m)²+σ_ε²)=0.3096 即總波動）。
        # 門檻 0.25 亦隨之同尺度比較（殘差 vs 殘差），消除跨量綱假觸發。
        resid_pct = y - (float(params[const_name])
                         + float(params[slope_name]) * x)
        vol_sample = float(np.std(resid_pct, ddof=1) / 100.0 * np.sqrt(252.0))
        if vol_ann < 0.25 * vol_sample:
            vol_ann = vol_sample
            variance_targeted = True
    else:
        # IGARCH（持久性≥1）：穩態不存在，退用最後一日條件波動率並標示
        vol_ann = float(last_sigma_pct / 100.0 * np.sqrt(252.0))
        steady_state = False
        variance_targeted = False

    se = res.std_err
    t_alpha = None
    if const_name in se.index:
        t_raw = float(params[const_name] / se[const_name])
        if np.isfinite(t_raw):
            t_alpha = t_raw

    return {
        "beta": float(params[slope_name]),
        "alpha_daily": float(params[const_name]) / 100.0,
        "vol_annualized": vol_ann,
        "garch": {
            "scale": "pct(x100)",
            "model": "ARX(0)+GARCH(1,1), dist=t",
            "alpha_daily_pct": round(float(params[const_name]), 8),
            "omega_pct2": round(omega, 8),
            "alpha_g": round(alpha_g, 6),
            "beta_g": round(beta_g, 6),
            "nu": (round(float(params["nu"]), 4) if "nu" in names else None),
            "persistence": round(persistence, 6),
            "t_stat_alpha": (round(t_alpha, 4) if t_alpha is not None else None),
            "last_sigma_pct": round(last_sigma_pct, 6),
            "steady_state_vol": steady_state,
            "variance_targeted": variance_targeted,
            "converged": True,
            "retried": retried,
            # v1.14.3 多起點診斷：起點數／收斂候選數／被剔除的退化山頭數／
            # 是否全部候選皆退化（此時 variance_targeted 必為 true）／
            # 勝出起點與其 LLF（LLF 平坦，僅作稽核；ν 為弱識別方向，
            # 勝出候選的 ν 仍隨起點停駐值而異，比較時勿過度解讀）
            "n_starts": len(_GARCH_STARTS),
            "n_converged": len(cands),
            "degenerate_excluded": len(cands) - len(healthy),
            "all_degenerate": not healthy,
            "start_used": "alpha0=%.2f, beta0=%.2f, nu0=%.0f" % start_used,
            "best_llf": round(best["llf"], 4),
        },
    }


def calc_metrics(closes_stock, closes_market, lookback=LOOKBACK_DAYS,
                 rf_annual=RISK_FREE_ANNUAL, stock_code=None,
                 market_code=None):
    """CAPM-GARCH(1,1)-t 口徑（v1.14.2，取代 OLS）。

    closes_* 為 fetch_closes() 回傳的 (dates, closes)；內部先做缺口感知的
    日期對齊（v1.14.2：缺日先以 TWSE OpenAPI 官方收盤價補回，補不到的
    丟棄並揭露於 alignment.dropped；防停牌錯位），對齊後不足筆數則
    fallback。GARCH 擬合以日超額報酬（×100 pct 尺度）進行：

      - alpha（headline）：GARCH-t mean 方程日截距 ÷100 後按 (1+α_d)^n−1
        複利累積（n=報酬觀測數，約 119～120），維持「非年化 120D 累積」口徑
        與榜表欄名 Alpha_120D 可比；
      - beta：GARCH-t mean 方程斜率（y、x 同乘 100，量綱不變）；
      - vol：無條件穩態條件波動率年化（持久性≥1 時改用末條件 σ 並標示
        `garch.steady_state_vol=false`）；日頻 alpha 另記 `alpha_daily`。

    stock_code/market_code：台股 4 位代碼（如 '2330'/'0050'），供 TWSE
    缺口修補查詢；market_code 未給時取 MARKET_TICKER 的代碼。

    回傳 dict（頂層 alpha/beta/vol 為 portfolio.py 直接食用的相容欄位），
    內含 `garch` 稽核欄、`alignment` 缺口稽核欄、`fallback`、`error`、
    `risk_version`；夾值診斷（beta_w_clamp 等）由 `_attach_clamps` 統一補上。
    """
    alignment = None
    if closes_stock is None or closes_market is None:
        return _attach_clamps(
            _fallback_metrics("資料無效（fetch_closes 回傳 None）"))
    if isinstance(closes_stock, tuple) and isinstance(closes_market, tuple):
        if market_code is None:
            market_code = MARKET_TICKER.split(".")[0]
        s, m, alignment = align_by_date(
            closes_stock, closes_market,
            codes={"stock": stock_code, "market": market_code},
            return_audit=True)
        if s is None or m is None:
            fb = _fallback_metrics(
                "日期對齊後不足 MIN_ALIGNED_POINTS（詳 alignment.dropped）")
            fb["alignment"] = alignment
            return _attach_clamps(fb)
        n_points = len(s)
    else:  # 舊格式相容：純價格陣列（無日期，停牌可能錯位，無法補洞）
        s = np.array(closes_stock, dtype=float)
        m = np.array(closes_market, dtype=float)
        L = min(len(s), len(m))
        if L < MIN_ALIGNED_POINTS:
            return _attach_clamps(
                _fallback_metrics("舊格式位置截齊後不足 MIN_ALIGNED_POINTS"))
        s, m = s[-L:], m[-L:]
        n_points = L

    r_s = np.diff(s) / s[:-1]
    r_m = np.diff(m) / m[:-1]
    rf_daily = rf_annual / 252.0

    est = _fit_capm_garch(r_s, r_m, rf_daily)
    if est is None:
        fb = _fallback_metrics("CAPM-GARCH(1,1)-t 兩次擬合皆未收斂")
        fb["alignment"] = alignment
        return _attach_clamps(fb)

    n_obs = len(r_s)
    alpha_120 = ((1.0 + est["alpha_daily"]) ** n_obs) - 1.0
    return _attach_clamps({
        "alpha": round(float(alpha_120), 6),
        "alpha_daily": round(float(est["alpha_daily"]), 8),
        "beta": round(float(est["beta"]), 6),
        "vol": round(float(est["vol_annualized"]), 6),
        "data_points": int(n_points),
        "returns_obs": int(n_obs),
        "fallback": False,
        "risk_version": RISK_VERSION,
        "garch": est["garch"],
        "alignment": alignment,
    })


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
    print(f"母體來源：{source}（{len(tickers)} 檔）| 口徑：{RISK_VERSION}")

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
            metrics = calc_metrics(closes, closes_market, args.lookback,
                                   stock_code=t.split(".")[0])
            results[t] = metrics
            # v1.14.2 缺口修補/丟棄逐檔揭露（市場缺口會在每檔重複出現，
            # 這是刻意設計：每檔的對齊獨立可稽核）
            al = metrics.get("alignment") or {}
            if al.get("patched"):
                print("  → 補洞(TWSE): " + ", ".join(
                    f"{p['side']} {p['date']}={p['close']}"
                    for p in al["patched"]))
            if al.get("dropped"):
                print("  → ⚠ 丟棄日期: " + "; ".join(
                    f"{x['date']}({x['missing_side']}：{x['reason'][:48]})"
                    for x in al["dropped"]))
            if metrics.get("fallback"):
                print(f"  → fallback：{metrics.get('error')}")
            else:
                g = metrics["garch"]
                print(f"  → alpha={metrics['alpha']:+.4f} beta={metrics['beta']:.3f} "
                      f"vol={metrics['vol']:.1%} ν={g['nu']} |t(α)|={g['t_stat_alpha']} "
                      f"持久性={g['persistence']:.3f}"
                      + ("（重試後收斂）" if g.get("retried") else ""))
        except Exception as e:
            print(f"  → 失敗: {e}")
            results[t] = _attach_clamps(_fallback_metrics(str(e)))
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
    fallback = sorted(t for t, v in results.items() if v.get("fallback"))
    retried = sorted(t for t, v in results.items()
                     if (v.get("garch") or {}).get("retried"))
    not_sig = sorted(t for t, v in results.items()
                     if ((v.get("garch") or {}).get("t_stat_alpha") is not None
                         and abs(v["garch"]["t_stat_alpha"]) < 2.0))
    steady_off = sorted(t for t, v in results.items()
                        if v.get("garch") and not v["garch"].get("steady_state_vol"))
    print(f"\n完成：成功 {ok}/{len(tickers)} 檔，輸出至 {args.output}（口徑 {RISK_VERSION}）")
    print(f"fallback（v1.10 起不剔除該檔，alpha_rank 視為最低並套 RANK_FLOOR 得極低權重）: {fallback or '無'}")
    print(f"重試後才收斂: {retried or '無'}")
    print(f"alpha 不顯著（|t|<2，報告揭露用）: {not_sig or '無'}")
    print(f"IGARCH（穩態不存在，vol 用末條件狀態）: {steady_off or '無'}")
    print(f"無 alpha 資料: {no_alpha or '無'}")
    print(f"權重階段需夾值: beta {n_bc} 檔、vol {n_vc} 檔"
          f"（指標本身存真實值，未夾）")
    for t, v in results.items():
        if v.get("beta_clamped"):
            print(f"  - {t}: beta {v['beta']:.3f} → 權重用 {v['beta_w_clamp']:.3f}")


if __name__ == "__main__":
    main()
