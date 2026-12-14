#!/usr/bin/env python3
"""
US Recession ML Pipeline v35.2 (USECO_DATA 版) - 專案本地執行版
移除 Colab 依賴，改用相對路徑與環境變數，保留完整 ML 訓練、OOF、視覺化、歸因分析
新增：美觀的特徵貢獻橫條圖 (XGBoost SHAP + Lasso coef×z)
"""

import os
import sys
import glob
import datetime
import subprocess
import importlib

# ============================================================
# 0. 專案路徑與環境設定
# ============================================================
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RES_DIR = os.path.join(PROJECT_ROOT, "output", "ResDATA")
os.makedirs(RES_DIR, exist_ok=True)

print(f"📁 專案根目錄：{PROJECT_ROOT}")
print(f"📂 ResDATA 目錄：{RES_DIR}")

def ensure_pkg(pkg, import_name=None):
    name = import_name or pkg
    try:
        importlib.import_module(name)
        return True
    except ImportError:
        print(f"🔄 安裝 {pkg}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", pkg])
        return False

for pkg, imp in [
    ("pandas", "pandas"), ("requests", "requests"), ("numpy", "numpy"),
    ("scipy", "scipy"), ("scikit-learn", "sklearn"),
    ("xgboost", "xgboost"), ("matplotlib", "matplotlib"),
    ("openpyxl", "openpyxl"), ("python-dateutil", "dateutil")
]:
    ensure_pkg(pkg, imp)

# ============================================================
# 1. 找最新 USECO_DATA 檔 + 智慧 SKIP_FETCH
# ==========================================================
import numpy as np
import pandas as pd
from dateutil.relativedelta import relativedelta

candidates = sorted(
    glob.glob(os.path.join(RES_DIR, "USECO_DATA*.xlsx")),
    key=os.path.getmtime, reverse=True
)
print(f"\n📂 ResDATA 下的 USECO_DATA*.xlsx 候選:")
for c in candidates:
    print(f"   {os.path.basename(c)}  mtime={datetime.datetime.fromtimestamp(os.path.getmtime(c))}")
if not candidates:
    raise FileNotFoundError(f"❌ 找不到任何 USECO_DATA*.xlsx 在 {RES_DIR}")
useco_path = candidates[0]
print(f"✅ 使用: {os.path.basename(useco_path)}")

output_csv_ml_input    = os.path.join(RES_DIR, "useco_ml_input.csv")
output_csv_ml          = os.path.join(RES_DIR, "v35_2_ml_only_scores.csv")
output_csv_ml_weights  = os.path.join(RES_DIR, "v35_2_ml_only_weights.csv")
output_png_signal      = os.path.join(RES_DIR, "v35_2_ml_recession_signal.png")
output_png_roc         = os.path.join(RES_DIR, "v35_2_ml_roc_pr.png")
output_png_xgb_contrib = os.path.join(RES_DIR, "v35_2_xgb_contrib_latest.png")
output_png_lasso_contrib = os.path.join(RES_DIR, "v35_2_lasso_contrib_latest.png")

TICKERS = ["T10Y2Y","T10Y3M","Dbaa10Y","FEDFUNDS","UNRATE","SAHMREALTIME","CPIAUCSL",
           "PCEPILFE","ICSA","PAYEMS","INDPRO","DCOILWTICO","DTWEXBGS","USREC"]
REQUIRED_COLS = set(TICKERS)
START_DATE = "1970-01-01"

SKIP_FETCH = False
if os.path.exists(output_csv_ml_input):
    try:
        cols = set(pd.read_csv(output_csv_ml_input, nrows=0).columns)
        missing = REQUIRED_COLS - cols
    except Exception:
        missing = REQUIRED_COLS
    if missing:
        print(f"⚠ ML input 缺 {sorted(missing)} -> 強制重讀")
        SKIP_FETCH = False
    else:
        xlsx_mtime = os.path.getmtime(useco_path)
        csv_mtime  = os.path.getmtime(output_csv_ml_input)
        SKIP_FETCH = xlsx_mtime <= csv_mtime
        print(f"📅 USECO_DATA mtime={datetime.datetime.fromtimestamp(xlsx_mtime)}")
        print(f"📅 ML input   mtime={datetime.datetime.fromtimestamp(csv_mtime)}")
        print(f"   → {'USECO_DATA 較舊，跳過重讀' if SKIP_FETCH else 'USECO_DATA 較新，強制重讀'}")
print(f"✅ 最終 SKIP_FETCH = {SKIP_FETCH}")

# ============================================================
# 2. 從 USECO_DATA 讀取 + 計算衍生 + 輸出 ML input
# ==========================================================
if SKIP_FETCH:
    print("\nSkip USECO_DATA 讀取，載入 ML input")
    monthly = pd.read_csv(output_csv_ml_input, index_col=0, parse_dates=True)
    latest_date = monthly.index.max()
    print(f"✅ Loaded latest date: {latest_date.date()} rows {len(monthly)}")
else:
    print("\n--- 📥 從 USECO_DATA 讀取 ---")
    xls = pd.ExcelFile(useco_path)
    KNOWN_ANCHORS = {"UMCSENT", "DGS10"}
    target_sheet = None
    for sh in xls.sheet_names:
        try:
            row0 = pd.read_excel(useco_path, sheet_name=sh, header=None, nrows=1) \
                     .iloc[0].astype(str).str.strip().tolist()
            if KNOWN_ANCHORS.issubset(set(row0)):
                target_sheet = sh
                break
        except Exception:
            continue
    if target_sheet is None:
        target_sheet = xls.sheet_names[0]
        print(f"⚠ 找不到標準 sheet，fallback 到 {target_sheet}")
    else:
        print(f"✅ 使用 sheet: {target_sheet}")

    raw = pd.read_excel(useco_path, sheet_name=target_sheet, header=None)
    ticker_row = [str(t).strip() for t in raw.iloc[0].tolist()]
    ticker_col = {t: i for i, t in enumerate(ticker_row) if t and t.lower() != 'nan'}
    all_tickers = [t for t in ticker_row if t and t.lower() != 'nan']
    print(f"\n🔍 Row 0 共 {len(all_tickers)} 個 ticker")
    print(f"   前 5: {all_tickers[:5]}")
    print(f"   後 8: {all_tickers[-8:]}")

    data = raw.iloc[2:].copy()
    data[0] = pd.to_datetime(data[0], errors='coerce')
    data = data.dropna(subset=[0]).set_index(0)
    data.index.name = 'date'
    print(f"✅ Excel 原始 rows={len(data)} range={data.index.min().date()} ~ {data.index.max().date()}")

    if 'USREC' not in ticker_col:
        raise RuntimeError(f"❌ 找不到 'USREC' 欄位。\n   Row 0 最後 8 個 ticker: {all_tickers[-8:]}")
    usrec_src = 'USREC'
    print(f"✅ USREC 使用欄位: '{usrec_src}'")

    NEEDED_RAW = [
        'DGS10', 'DGS2', 'DGS3MO', 'BAA',
        'UNRATE', 'SAHMREALTIME',
        'CPIAUCSL', 'PCEPILFE',
        'ICSA', 'PAYEMS', 'INDPRO',
        'MCOILWTICO', 'DXY Index', usrec_src,
    ]
    out = pd.DataFrame(index=data.index)
    for src in NEEDED_RAW:
        if src in ticker_col:
            out[src] = pd.to_numeric(data[ticker_col[src]], errors='coerce')
        else:
            print(f"⚠ 缺少原始欄位 {src}，填 NaN")
            out[src] = np.nan

    out['T10Y2Y'] = out['DGS10'] - out['DGS2']
    out['T10Y3M'] = out['DGS10'] - out['DGS3MO']
    out['Dbaa10Y'] = out['BAA'] - out['DGS10']
    print("✅ 已計算 T10Y2Y, T10Y3M 與 Dbaa10Y")

    print("⚠ 注意：FEDFUNDS 欄位實質 = DGS3MO (3M T-Bill)，非 Fed Funds Rate，僅作短期利率代理")
    out = out.rename(columns={
        'DGS3MO':     'FEDFUNDS',
        'MCOILWTICO': 'DCOILWTICO',
        'DXY Index':  'DTWEXBGS',
        usrec_src:    'USREC',
    })
    monthly = out[[c for c in TICKERS if c in out.columns]].copy()
    missing_after = REQUIRED_COLS - set(monthly.columns)
    if missing_after:
        raise RuntimeError(f"❌ 缺欄位 {sorted(missing_after)}，請檢查 Excel Row 0")
    monthly = monthly.resample('ME').last()
    usrec_raw = monthly['USREC'].copy()
    monthly = monthly.ffill()
    monthly['USREC'] = usrec_raw
    monthly = monthly.loc[monthly.index >= START_DATE]
    valid = monthly.dropna(subset=['USREC'])
    if valid.empty:
        raise RuntimeError("❌ USREC 全為空，無法訓練")
    latest_date = valid.index.max()
    monthly = monthly.loc[:latest_date]
    print(f"✅ 截斷至 USREC 最新有值月: {latest_date.date()}")
    monthly.to_csv(output_csv_ml_input)
    print(f"✅ 已存 {output_csv_ml_input}  shape={monthly.shape}  "
          f"range={monthly.index.min().date()} ~ {monthly.index.max().date()}")
    print("\n最後 5 個月：")
    print(monthly.tail(5))

# ============================================================
# 3. ML 訓練 + OOF
# ==========================================================
print("\n--- 🤖 ML 訓練 ---")
from xgboost import XGBClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import precision_recall_curve

XGB_PARAMS = dict(n_estimators=150, max_depth=2, learning_rate=0.08,
                  subsample=0.8, colsample_bytree=0.8, reg_lambda=1.0,
                  min_child_weight=5, eval_metric='logloss', random_state=42)

df = pd.read_csv(output_csv_ml_input, index_col=0, parse_dates=True)
latest_date = df.index.max()
print(f"✅ Data latest date: {latest_date.date()} rows {len(df)}")
assert 'USREC' in df.columns

df['RealFed']    = df['FEDFUNDS'] - df['PCEPILFE'].pct_change(12, fill_method=None) * 100
df['CPI_YoY']    = df['CPIAUCSL'].pct_change(12, fill_method=None) * 100
df['PCE_YoY']    = df['PCEPILFE'].pct_change(12, fill_method=None) * 100
df['Oil_YoY']    = df['DCOILWTICO'].pct_change(12, fill_method=None) * 100
df['INDPRO_YoY'] = df['INDPRO'].pct_change(12, fill_method=None) * 100
df['PAYEMS_YoY'] = df['PAYEMS'].pct_change(12, fill_method=None) * 100

def rolling_z(s, window=60, min_periods=24):
    mean = s.rolling(window, min_periods=min_periods).mean().shift(1)
    std  = s.rolling(window, min_periods=min_periods).std().shift(1)
    return (s - mean) / std.replace(0, np.nan)

FEATURES = {
    'z_T10Y2Y': rolling_z(df['T10Y2Y']),
    'z_T10Y3M': rolling_z(df['T10Y3M']),
    'z_Dbaa10Y': rolling_z(df['Dbaa10Y']),
    'z_Sahm':   rolling_z(df['SAHMREALTIME']),
    'z_ICSA':   rolling_z(df['ICSA']),
    'z_RealFed':rolling_z(df['RealFed']),
    'z_INDPRO': rolling_z(df['INDPRO_YoY']),
    'z_PAYEMS': rolling_z(df['PAYEMS_YoY']),
    'z_Oil':    rolling_z(df['Oil_YoY']),
    'z_CPI':    rolling_z(df['CPI_YoY']),
    'z_PCE':    rolling_z(df['PCE_YoY']),
    'z_Dollar': rolling_z(df['DTWEXBGS']),
}
X = pd.DataFrame(FEATURES)
y_raw = df['USREC'].fillna(0).astype(int)
y_2m  = y_raw.shift(-2)
print(f"✅ USREC positives {int(y_raw.sum())} rate {y_raw.mean():.3f} "
      f"latest {int(y_raw.iloc[-1])} on {latest_date.date()}")
print(f"✅ y_2m positives {int(y_2m.sum())}  (末尾 {int(y_2m.isna().sum())} 個月為 NaN，不參與訓練/評估)")
X = X.ffill().fillna(0)
X = X.replace([np.inf, -np.inf], np.nan).fillna(0)

X_all = X.copy()
y_all = y_2m.reindex(X_all.index)
train_mask = y_all.notna()
zero_mask = (X_all.abs().sum(axis=1) == 0)
print(f"✅ ML data shape {X_all.shape} positives {int(y_all.sum())} "
      f"rate {y_all.mean():.3f} range {X_all.index.min().date()} ~ {X_all.index.max().date()}")
print(f"   （train_mask 可用 {int(train_mask.sum())} 個月，末尾 {int((~train_mask).sum())} 個月標籤 NaN）")
print(f"   （{int(zero_mask.sum())} 個月所有 z 皆為 0，屬暖機期）")

split_idx = len(X_all) - 24
X_train = X_all.iloc[:split_idx][train_mask.iloc[:split_idx]]
y_train = y_all.iloc[:split_idx][train_mask.iloc[:split_idx]]
X_test  = X_all.iloc[split_idx:][train_mask.iloc[split_idx:]]
y_test  = y_all.iloc[split_idx:][train_mask.iloc[split_idx:]]
print(f"Train {X_train.index.min().date()} ~ {X_train.index.max().date()} ({len(X_train)}, pos={int(y_train.sum())})")
print(f"Test  {X_test.index.min().date()} ~ {X_test.index.max().date()} ({len(X_test)}, pos={int(y_test.sum())})")

print("Training XGBoost...")
xgb_clf = XGBClassifier(**XGB_PARAMS)
xgb_clf.fit(X_train, y_train)
p_xgb_all = xgb_clf.predict_proba(X_all)[:, 1]
print("XGB importance:", {k: round(float(v), 4) for k, v in zip(X_all.columns, xgb_clf.feature_importances_)})

print("Training Lasso...")
lasso = LogisticRegression(penalty='l1', solver='saga', C=10.0,
                           max_iter=5000, random_state=42)
lasso.fit(X_train, y_train)
p_lasso_all = lasso.predict_proba(X_all)[:, 1]
print("Lasso coef:", {k: round(float(v), 4) for k, v in zip(X_all.columns, lasso.coef_[0])})
p_ensemble = (p_xgb_all + p_lasso_all) / 2

print("Walk-forward OOF...")
tscv = TimeSeriesSplit(n_splits=5)
oof_xgb   = np.full(len(X_all), np.nan)
oof_lasso = np.full(len(X_all), np.nan)
X_trainable = X_all[train_mask]
y_trainable = y_all[train_mask]
trainable_pos = np.where(train_mask.values)[0]
for train_idx, test_idx in tscv.split(X_trainable):
    Xtr, Xte = X_trainable.iloc[train_idx], X_trainable.iloc[test_idx]
    ytr = y_trainable.iloc[train_idx]
    mx = XGBClassifier(**XGB_PARAMS)
    mx.fit(Xtr, ytr)
    oof_xgb[trainable_pos[test_idx]] = mx.predict_proba(Xte)[:, 1]
    ml = LogisticRegression(penalty='l1', solver='saga', C=10.0,
                            max_iter=5000, random_state=42)
    ml.fit(Xtr, ytr)
    oof_lasso[trainable_pos[test_idx]] = ml.predict_proba(Xte)[:, 1]
oof_ens = np.where(np.isnan(oof_xgb) | np.isnan(oof_lasso),
                   np.nan, (oof_xgb + oof_lasso) / 2)

oof_valid = ~np.isnan(oof_ens)
with np.errstate(divide='ignore', invalid='ignore'):
    prec_c, rec_c, thr = precision_recall_curve(y_all.values[oof_valid], oof_ens[oof_valid])
    f1_c = np.where((prec_c + rec_c) > 0, 2 * prec_c * rec_c / (prec_c + rec_c + 1e-12), 0)
best_i = int(np.argmax(f1_c))
best_thr = float(thr[best_i]) if best_i < len(thr) else 0.5
best_thr = max(best_thr, 0.01)
print(f"✅ OOF 最佳 F1 門檻 = {best_thr:.4f}  (P={prec_c[best_i]:.3f}, R={rec_c[best_i]:.3f}, F1={f1_c[best_i]:.3f})")

try:
    recent_mask = np.array([d >= pd.Timestamp("2005-01-01") for d in X_all.index[oof_valid]])
    y_r = y_all.values[oof_valid][recent_mask]; p_r = oof_ens[oof_valid][recent_mask]
    pc2, rc2, th2 = precision_recall_curve(y_r, p_r)
    fc2 = np.where((pc2+rc2)>0, 2*pc2*rc2/(pc2+rc2+1e-12), 0)
    bi2 = int(np.argmax(fc2))
    thr2_val = float(th2[bi2]) if bi2 < len(th2) else 0.5
    print(f"ℹ️ 近 20 年 OOF 最佳 F1 門檻 = {thr2_val:.4f} (P={pc2[bi2]:.3f}, R={rc2[bi2]:.3f}, F1={fc2[bi2]:.3f}) — 僅供對照，分箱仍用 Full OOF 門檻")
except Exception as e:
    print(f"ℹ️ 近 20 年 OOF 門檻計算失敗: {e}")

sig_bins   = [-np.inf, best_thr*0.5, best_thr, min(best_thr*2.0, 0.85), np.inf]
sig_labels = ['NEUTRAL', 'BEAR', 'YELLOW', 'RED']
print("   訊號分箱（p_ensemble）：")
for i, lab in enumerate(sig_labels):
    lo = "-inf" if i == 0 else f"{sig_bins[i]:.3f}"
    hi = "inf"  if i == len(sig_labels)-1 else f"{sig_bins[i+1]:.3f}"
    print(f"     {lab:8s}  p ∈ [{lo}, {hi})")

df_ml = pd.DataFrame(index=X_all.index)
df_ml['p_xgb']          = p_xgb_all
df_ml['p_lasso']        = p_lasso_all
df_ml['p_ensemble']     = p_ensemble
df_ml['p_oof_xgb']      = oof_xgb
df_ml['p_oof_lasso']    = oof_lasso
df_ml['p_oof_ensemble'] = oof_ens
df_ml['tanh10_xgb']     = 10 * (1 - 2 * p_xgb_all)
df_ml['tanh10_lasso']   = 10 * (1 - 2 * p_lasso_all)
df_ml['tanh10_ml']      = 10 * (1 - 2 * p_ensemble)
df_ml['tanh10_oof']     = 10 * (1 - 2 * oof_ens)
df_ml['y_true_2m']      = y_all
df_ml['y_usrec_now']    = y_raw.reindex(X_all.index)
df_ml['signal_ml']      = pd.cut(df_ml['p_ensemble'], bins=sig_bins, labels=sig_labels)
df_ml['signal_oof']     = pd.cut(df_ml['p_oof_ensemble'], bins=sig_bins, labels=sig_labels)
df_ml['is_warmup']      = zero_mask
df_ml.to_csv(output_csv_ml)
weights_df = pd.DataFrame({'feature': X_all.columns,
                           'xgb_importance': xgb_clf.feature_importances_,
                           'lasso_coef': lasso.coef_[0]})
weights_df.to_csv(output_csv_ml_weights, index=False)
print(df_ml.tail(12))
print(f"✅ Saved ML scores  -> {output_csv_ml}")
print(f"✅ Saved ML weights -> {output_csv_ml_weights}")

# ============================================================
# 3.5 - 生成高階預測報告 (Dashboard Report)
# ============================================================
current_date = df_ml.index[-1]
target_date = current_date + relativedelta(months=2)
latest_p = df_ml['p_ensemble'].iloc[-1]
prev_p = df_ml['p_ensemble'].iloc[-2] if len(df_ml) > 1 else latest_p
p_delta = latest_p - prev_p
trend_icon = "📈 上升" if p_delta > 0.005 else ("📉 下降" if p_delta < -0.005 else "➖ 持平")
latest_signal = df_ml['signal_ml'].iloc[-1]
if latest_signal == 'NEUTRAL':
    summary = "✅ 經濟穩健，短期無衰退跡象。"
elif latest_signal == 'BEAR':
    summary = "⚠ 經濟出現放緩跡象，需留意下行風險。"
elif latest_signal == 'YELLOW':
    summary = "🚨 衰退風險顯著升高，請提高警覺並檢視曝險。"
else:
    summary = "🔴 極高機率陷入衰退，請立即啟動防禦機制！"

import xgboost as xgb
booster = xgb_clf.get_booster()
d_last = xgb.DMatrix(X_all.tail(1), feature_names=list(X_all.columns))
contrib_last = booster.predict(d_last, pred_contribs=True)[0]
cols = list(X_all.columns)
contrib_dict = {col: val for col, val in zip(cols, contrib_last[:-1])}
top_risk = sorted(contrib_dict.items(), key=lambda x: x[1], reverse=True)[:2]
top_safe = sorted(contrib_dict.items(), key=lambda x: x[1])[:2]
def format_feature(feature_name, contrib_val):
    clean_name = feature_name.replace('z_', '')
    return f"{clean_name} ({contrib_val:+.2f})"
risk_str = " 與 ".join([format_feature(k, v) for k, v in top_risk if v > 0])
safe_str = " 與 ".join([format_feature(k, v) for k, v in top_safe if v < 0])
print("\n" + "="*60)
print(f"📊 US Recession Dashboard - 衰退預測報告")
print(f"📅 資料基準月：{current_date.strftime('%Y-%m')}")
print(f"🎯 預測目標月：{target_date.strftime('%Y-%m')} (t+2)")
print("-" * 60)
print(f"📉 綜合衰退機率 (Ensemble)：{latest_p:.1%}")
print(f"🔮 當前訊號：{latest_signal}")
print(f"📈 趨勢變化：{trend_icon} (較上月 {p_delta:+.1%})")
print("-" * 60)
print(f"💡 結論：{summary}")
if risk_str:
    print(f"🔥 推高風險主因：{risk_str}")
if safe_str:
    print(f"🛡 壓低風險主因：{safe_str}")
print("="*60 + "\n")

# ============================================================
# 4. 評估 + 視覺化 (原有圖表)
# ============================================================
print("\n--- 📊 評估 + 視覺化 ---")
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sklearn.metrics import (roc_auc_score, precision_score, recall_score,
                             f1_score, confusion_matrix, roc_curve,
                             precision_recall_curve)

def eval_block(name, p, y, min_pos=5):
    p = np.asarray(p, dtype=float).ravel()
    y = np.asarray(y).astype(float).ravel()
    m = ~np.isnan(p) & ~np.isnan(y)
    p, y = p[m], y[m].astype(int)
    n_pos = int((y == 1).sum()); n_neg = int((y == 0).sum())
    if n_pos < min_pos or n_neg < min_pos:
        print(f"[{name}] 樣本不足 (pos={n_pos}, neg={n_neg})，跳過 AUC")
        return {}
    auc  = roc_auc_score(y, p)
    yhat = (p >= 0.5).astype(int)
    prec = precision_score(y, yhat, zero_division=0)
    rec  = recall_score(y, yhat, zero_division=0)
    f1   = f1_score(y, yhat, zero_division=0)
    cm   = confusion_matrix(y, yhat)
    with np.errstate(divide='ignore', invalid='ignore'):
        pc, rc, th = precision_recall_curve(y, p)
        fc = np.where((pc + rc) > 0, 2 * pc * rc / (pc + rc + 1e-12), 0)
    bi = int(np.argmax(fc)); bthr = float(th[bi]) if bi < len(th) else 0.5
    print(f"\n===== {name} =====")
    print(f"AUC              : {auc:.4f}")
    print(f"@0.5 Prec/Rec/F1 : {prec:.3f} / {rec:.3f} / {f1:.3f}")
    print(f"Confusion @0.5   :\n{cm}")
    print(f"Best F1          : {fc[bi]:.3f} @ thr={bthr:.3f} (P={pc[bi]:.3f}, R={rc[bi]:.3f})")
    return {"auc": auc, "best_thr": bthr, "best_f1": float(fc[bi]),
            "prec": prec, "rec": rec, "f1": f1}

print("\n########## Full OOF ##########")
res_xgb_oof = eval_block("XGBoost @OOF",   oof_xgb,   y_all.values)
res_las_oof = eval_block("Lasso   @OOF",   oof_lasso, y_all.values)
res_ens_oof = eval_block("Ensemble@OOF",   oof_ens,   y_all.values)

print("\n########## Last 24M（實時監控） ##########")
if y_test.nunique() > 1:
    eval_block("Ensemble@Last24M", p_ensemble[split_idx:], y_all.values[split_idx:])
else:
    print(f"最後 24M 全為 y={int(y_test.iloc[0]) if len(y_test)>0 else 'NaN'}，AUC 略過（正常）")
    print(f"  最後 24M p_ensemble 範圍: {p_ensemble[split_idx:].min():.3f} ~ {p_ensemble[split_idx:].max():.3f}")
    print(f"  最新 p_ensemble: {p_ensemble[-1]:.3f}  → 訊號 {df_ml['signal_ml'].iloc[-1]}")

roll_auc = pd.Series(np.nan, index=X_all.index)
y_arr = y_all.values
for i in range(12, len(X_all) + 1):
    lo = i - 12; ys = y_arr[lo:i]; ps = oof_ens[lo:i]
    m = ~np.isnan(ps) & ~np.isnan(ys)
    if m.sum() < 6: continue
    if len(np.unique(ys[m])) < 2: continue
    roll_auc.iloc[i - 1] = roc_auc_score(ys[m], ps[m])
print(f"\n滾動 12M AUC: 有值月份 {roll_auc.notna().sum()} / {len(roll_auc)}  "
      f"平均={roll_auc.mean():.3f}  中位數={roll_auc.median():.3f}")

def shade_recessions(ax, usrec):
    usrec = usrec.astype(int)
    in_rec, start = False, None
    for dt, v in usrec.items():
        if v == 1 and not in_rec: in_rec, start = True, dt
        elif v == 0 and in_rec:
            ax.axvspan(start, dt, color='gray', alpha=0.25, lw=0); in_rec = False
    if in_rec: ax.axvspan(start, usrec.index[-1], color='gray', alpha=0.25, lw=0)

# 圖 1：訊號圖
fig, axes = plt.subplots(2, 1, figsize=(14, 9), sharex=True)
ax = axes[0]
ax.plot(df_ml.index, df_ml['tanh10_ml'],  label='tanh10_ml (fit)', color='tab:blue', lw=1.4)
ax.plot(df_ml.index, df_ml['tanh10_oof'], label='tanh10_oof (OOF)', color='tab:orange', lw=1.2, alpha=0.9)
ax.axhline(0, color='k', lw=0.6)
shade_recessions(ax, df_ml['y_usrec_now'])
ax.set_ylabel('tanh10 score  (+=safe, -=risk)')
ax.set_title(f'US Recession Signal: tanh10 ML score  (grey=NBER, best F1 thr p={best_thr:.2f})')
ax.legend(loc='lower left'); ax.grid(alpha=0.3)

ax = axes[1]
ax.plot(df_ml.index, df_ml['p_ensemble'], label='p_ensemble (fit)', color='tab:green', lw=1.2, alpha=0.7)
ax.plot(df_ml.index, df_ml['p_oof_ensemble'], label='p_oof_ensemble (OOF)', color='tab:red', lw=1.2, alpha=0.9)
for v, lab, col in [(sig_bins[1], 'BEAR',   'goldenrod'),
                    (sig_bins[2], 'YELLOW', 'orange'),
                    (sig_bins[3], 'RED',    'darkred')]:
    ax.axhline(v, color=col, ls='--', lw=0.9, alpha=0.7, label=f'{lab} @ {v:.2f}')
ax.set_ylabel('P(recession in 2M)'); ax.set_xlabel('Date'); ax.set_ylim(0, 1)
shade_recessions(ax, df_ml['y_usrec_now'])
ax.set_title('Recession Probability (2-month ahead) + signal thresholds')
ax.legend(loc='upper left', fontsize=8); ax.grid(alpha=0.3)

plt.tight_layout()
plt.savefig(output_png_signal, dpi=130, bbox_inches='tight')
plt.close(fig)
print(f"✅ 圖已存 -> {output_png_signal}")

# 圖 2：ROC/PR + 滾動 AUC + 散點圖
fig2, axes2 = plt.subplots(2, 2, figsize=(13, 10))

def plot_roc_pr(ax_roc, ax_pr, title_suffix, p_dict, y_true):
    y_true = np.asarray(y_true).astype(float)
    has_any = False
    for name, p in p_dict.items():
        p = np.asarray(p, dtype=float); m = ~np.isnan(p) & ~np.isnan(y_true)
        if m.sum() == 0 or len(np.unique(y_true[m])) < 2: continue
        has_any = True
        fpr, tpr, _ = roc_curve(y_true[m], p[m])
        ax_roc.plot(fpr, tpr, label=f"{name} (AUC={roc_auc_score(y_true[m], p[m]):.3f})")
        pr, rc, _ = precision_recall_curve(y_true[m], p[m])
        ax_pr.plot(rc, pr, label=name)
    ax_roc.plot([0, 1], [0, 1], 'k--', lw=0.7)
    ax_roc.set_xlabel('FPR'); ax_roc.set_ylabel('TPR')
    ax_roc.set_title(f'ROC {title_suffix}'); ax_roc.grid(alpha=0.3)
    if has_any: ax_roc.legend(fontsize=8)
    ax_pr.set_xlabel('Recall'); ax_pr.set_ylabel('Precision')
    ax_pr.set_title(f'PR {title_suffix}'); ax_pr.grid(alpha=0.3)
    if has_any: ax_pr.legend(fontsize=8)

plot_roc_pr(axes2[0,0], axes2[0,1], '@ Full OOF',
            {"XGB": oof_xgb, "Lasso": oof_lasso, "Ens": oof_ens}, y_all.values)

ax = axes2[1, 0]
ax.plot(roll_auc.index, roll_auc.values, color='tab:purple', lw=1.3)
ax.axhline(0.5, color='k', ls='--', lw=0.6, alpha=0.6)
ax.axhline(0.8, color='green', ls='--', lw=0.8, alpha=0.5, label='AUC=0.8')
shade_recessions(ax, df_ml['y_usrec_now'])
ax.set_ylabel('Rolling 12M AUC'); ax.set_xlabel('Date'); ax.set_ylim(0, 1)
ax.set_title('Rolling 12M AUC (OOF Ensemble)')
ax.legend(loc='lower left', fontsize=8); ax.grid(alpha=0.3)

ax = axes2[1, 1]
yy = y_all.values; pp = oof_ens; m = ~np.isnan(pp) & ~np.isnan(yy)
for yv, color, lab in [(0, 'tab:blue', 'y=0'), (1, 'tab:red', 'y=1')]:
    mask = m & (yy == yv)
    ax.scatter(df_ml.index[mask], pp[mask], s=8, alpha=0.5, color=color, label=lab)
ax.axhline(best_thr, color='orange', ls='--', lw=1.0, label=f'thr={best_thr:.2f}')
shade_recessions(ax, df_ml['y_usrec_now'])
ax.set_ylabel('p_oof_ensemble'); ax.set_xlabel('Date')
ax.set_title('OOF Probability vs Actual y')
ax.legend(fontsize=8); ax.grid(alpha=0.3)

plt.tight_layout()
plt.savefig(output_png_roc, dpi=130, bbox_inches='tight')
plt.close(fig2)
print(f"✅ 圖已存 -> {output_png_roc}")

print("\n========== 評估摘要 ==========")
print(f"Full OOF   XGB    AUC={res_xgb_oof.get('auc', float('nan')):.3f}  bestF1={res_xgb_oof.get('best_f1', float('nan')):.3f}")
print(f"Full OOF   Lasso  AUC={res_las_oof.get('auc', float('nan')):.3f}  bestF1={res_las_oof.get('best_f1', float('nan')):.3f}")
print(f"Full OOF   Ensem  AUC={res_ens_oof.get('auc', float('nan')):.3f}  bestF1={res_ens_oof.get('best_f1', float('nan')):.3f}")

# ============================================================
# 5. 逐月歸因診斷 + 美觀橫條圖
# ============================================================
print("\n" + "=" * 70)
print(f"逐月歸因診斷 — 最新月份 {X_all.index[-1].date()}")
print("=" * 70)

if len(X_all) >= 2:
    cur_date  = X_all.index[-1]
    prev_date = X_all.index[-2]
    cols = list(X_all.columns)
    cur_z  = X_all.loc[cur_date, cols]
    prev_z = X_all.loc[prev_date, cols]
    delta  = (cur_z - prev_z).sort_values(ascending=False)
    print(f"\n【1】{prev_date.date()} → {cur_date.date()} 各特徵 z 值變化")
    print(f"    {'特徵':14s} {'z(前)':>8s} {'z(後)':>8s} {'Δz':>8s}  方向")
    for k in delta.index:
        dz = delta[k]
        flag = "🔴↑↑" if dz > 0.5 else ("🔴↑" if dz > 0.2 else
               ("🟡↑" if dz > 0.05 else ("🟢↓" if dz < -0.2 else "  ")))
        print(f"    {k:14s} {prev_z[k]:+8.3f} {cur_z[k]:+8.3f} {dz:+8.3f}  {flag}")

print(f"\n【2】{X_all.index[-1].date()} 各特徵 z 絕對值排名")
abs_z = cur_z.abs().sort_values(ascending=False)
for k in abs_z.index:
    print(f"    {k:14s} |z|={abs_z[k]:.3f}  z={cur_z[k]:+.3f}")

# ---------- 【3】XGBoost SHAP 貢獻橫條圖 ----------
print(f"\n【3】XGBoost {X_all.index[-1].date()} 逐特徵貢獻（+ 推高衰退機率，- 推低）")
contrib_df = pd.DataFrame({'feature': cols + ['bias'], 'contribution': contrib_last}).sort_values('contribution', ascending=True)
for _, r in contrib_df.iterrows():
    sign = "+" if r['contribution'] >= 0 else "-"
    print(f"    {r['feature']:14s} {sign}{abs(r['contribution']):.4f}")
print(f"    → bias={contrib_last[-1]:+.4f}  最終 p_xgb ≈ {1/(1+np.exp(-contrib_last.sum())):.4f}")

# 繪製 XGBoost 貢獻橫條圖（排除 bias）
xgb_plot_df = contrib_df[contrib_df['feature'] != 'bias'].copy()
xgb_plot_df['color'] = xgb_plot_df['contribution'].apply(lambda x: '#d62728' if x > 0 else '#1f77b4')
xgb_plot_df['feature_clean'] = xgb_plot_df['feature'].str.replace('z_', '')

fig, ax = plt.subplots(figsize=(10, 6))
bars = ax.barh(range(len(xgb_plot_df)), xgb_plot_df['contribution'], 
               color=xgb_plot_df['color'], edgecolor='white', height=0.7, alpha=0.85)
ax.set_yticks(range(len(xgb_plot_df)))
ax.set_yticklabels(xgb_plot_df['feature_clean'], fontsize=11)
ax.axvline(0, color='black', linewidth=0.8)
ax.set_xlabel('SHAP Contribution to log-odds', fontsize=12)
ax.set_title(f'XGBoost Feature Contributions (SHAP) — {cur_date.strftime("%Y-%m")}\n'
             f'Red = Increases Recession Risk  |  Blue = Decreases Risk', 
             fontsize=13, fontweight='bold', pad=15)
# 數值標籤
for i, (bar, val) in enumerate(zip(bars, xgb_plot_df['contribution'])):
    ax.text(val + (0.01 if val >= 0 else -0.01), bar.get_y() + bar.get_height()/2,
            f'{val:+.3f}', ha='left' if val >= 0 else 'right', va='center', fontsize=10, fontweight='bold')
ax.grid(axis='x', alpha=0.3)
ax.spines['top'].set_visible(False)
ax.spines['right'].set_visible(False)
plt.tight_layout()
plt.savefig(output_png_xgb_contrib, dpi=150, bbox_inches='tight', facecolor='white')
plt.close(fig)
print(f"✅ XGBoost 貢獻圖已存 -> {output_png_xgb_contrib}")

# ---------- 【4】Lasso 係數×z 貢獻橫條圖 ----------
print(f"\n【4】Lasso {X_all.index[-1].date()} 逐特徵貢獻（coef × z）")
z_last = X_all.tail(1).values[0]
lasso_contrib = lasso.coef_[0] * z_last
lasso_df = pd.DataFrame({'feature': cols, 'z': z_last, 'coef': lasso.coef_[0], 'contribution': lasso_contrib}).sort_values('contribution', ascending=True)
for _, r in lasso_df.iterrows():
    sign = "+" if r['contribution'] >= 0 else "-"
    print(f"    {r['feature']:14s} coef={r['coef']:+.3f} × z={r['z']:+.3f} = {sign}{abs(r['contribution']):.4f}")

# 繪製 Lasso 貢獻橫條圖
lasso_plot_df = lasso_df.copy()
lasso_plot_df['color'] = lasso_plot_df['contribution'].apply(lambda x: '#d62728' if x > 0 else '#1f77b4')
lasso_plot_df['feature_clean'] = lasso_plot_df['feature'].str.replace('z_', '')

fig, ax = plt.subplots(figsize=(10, 6))
bars = ax.barh(range(len(lasso_plot_df)), lasso_plot_df['contribution'],
               color=lasso_plot_df['color'], edgecolor='white', height=0.7, alpha=0.85)
ax.set_yticks(range(len(lasso_plot_df)))
ax.set_yticklabels(lasso_plot_df['feature_clean'], fontsize=11)
ax.axvline(0, color='black', linewidth=0.8)
ax.set_xlabel('Coefficient × z-score', fontsize=12)
ax.set_title(f'Lasso Feature Contributions (coef × z) — {cur_date.strftime("%Y-%m")}\n'
             f'Red = Increases Recession Risk  |  Blue = Decreases Risk',
             fontsize=13, fontweight='bold', pad=15)
for i, (bar, val) in enumerate(zip(bars, lasso_plot_df['contribution'])):
    ax.text(val + (0.01 if val >= 0 else -0.01), bar.get_y() + bar.get_height()/2,
            f'{val:+.3f}', ha='left' if val >= 0 else 'right', va='center', fontsize=10, fontweight='bold')
ax.grid(axis='x', alpha=0.3)
ax.spines['top'].set_visible(False)
ax.spines['right'].set_visible(False)
plt.tight_layout()
plt.savefig(output_png_lasso_contrib, dpi=150, bbox_inches='tight', facecolor='white')
plt.close(fig)
print(f"✅ Lasso 貢獻圖已存 -> {output_png_lasso_contrib}")

# ---------- 【5】XGBoost 貢獻差異 ----------
print(f"\n【5】XGBoost 貢獻差異（{prev_date.date()} → {cur_date.date()}，找主因）")
c_cur = contrib_last
d_prev = xgb.DMatrix(X_all.loc[[prev_date]], feature_names=list(X_all.columns))
c_prev = booster.predict(d_prev, pred_contribs=True)[0]
delta_contrib = pd.DataFrame({'feature': cols + ['bias'], 'Δcontribution': c_cur - c_prev}).sort_values('Δcontribution', ascending=False)
logit_cur = float(c_cur.sum()); logit_prev = float(c_prev.sum())
p_cur = 1/(1+np.exp(-logit_cur)); p_prev = 1/(1+np.exp(-logit_prev))
print(f"    p_xgb: {p_prev:.4f} → {p_cur:.4f}  (Δp={p_cur-p_prev:+.4f}, Δlogit={logit_cur-logit_prev:+.4f})")
for _, r in delta_contrib.iterrows():
    if abs(r['Δcontribution']) < 1e-6:
        continue
    sign = "+" if r['Δcontribution'] >= 0 else "-"
    print(f"    {r['feature']:14s} Δ={sign}{abs(r['Δcontribution']):.4f}")

print("\n" + "=" * 70)
print("解讀：")
print("  【3】紅條 = 推高衰退機率；藍條 = 壓低衰退機率（XGBoost SHAP 值）")
print("  【4】紅條 = 推高衰退機率；藍條 = 壓低衰退機率（Lasso 線性貢獻）")
print("  【5】Δ 最大者 = p_xgb 從上月到本月變化的主因")
print("=" * 70)

print("\n🎉 所有流程完成！")
print(f"📄 ML 分數: {output_csv_ml}")
print(f"📄 權重表: {output_csv_ml_weights}")
print(f"🖼️  訊號圖: {output_png_signal}")
print(f"🖼️  ROC/PR圖: {output_png_roc}")
print(f"🖼️  XGBoost貢獻圖: {output_png_xgb_contrib}")
print(f"🖼️  Lasso貢獻圖: {output_png_lasso_contrib}")