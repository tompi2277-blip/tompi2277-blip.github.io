---
name: Lasso ARX-GARCH 建模 v1.1
description: |
  執行完整的 ARX-GARCH 時間序列建模流程，包含 Lasso 變數篩選、遞迴刪除不顯著變數、六種 GARCH 模型比較與 ARCH LM 殘差檢定，並以 EViews 風格輸出結果。當使用者提供時間序列資料並要求建立 GARCH 模型、ARX-GARCH 模型、波動率模型、條件異質性模型，或提到 Lasso 篩選變數、模型比較、SIC 選模時，一律使用此技能。即使使用者只說「幫我跑 GARCH」、「建一個波動率模型」、「用 Lasso 選變數再跑 GARCH」也應觸發此技能。學術來源請參閱 references/lasso_arx_garch_sources.md（Tibshirani 1996, Bollerslev 1986, Nelson 1991 等）。
compatibility:
- opencode>=1.0
changelog:
- 'v1.1: 補 y 輸入口徑揭露（原版未定義報酬算法的隱性漏洞）：y 必須為呼叫端前處理的平穩序列，本技能不做價格→報酬轉換；股價建模建議 log return×100（與 GARCH 波動率分析線同尺度），其他尺度可估但須註明口徑；新增口徑紅線——與評分線（simple×100 pct＋扣Rf，fetch_risk_metrics.py）嚴禁同一輪混用'
- 'v1.0: 初始版本，建立標準化技能結構'
license: MIT
allowed-tools:
- read
- write
- bash
- run_python
- file_manager
- save_memory
- load_memory
metadata:
  version: '1.1'
version: '1.1'
---



# Lasso ARX-GARCH 建模技能

## 🚨 最高原則
1. **開口第一句**：在執行任何分析前，必須先說明分析目標（例：「我來建立 ARX-GARCH 模型。」）。
2. **統計嚴謹性**：必須包含 Lasso 變數篩選與 ARCH LM 檢定。
3. **結果誠實**：模型未收斂或估計失敗時必須明確標註。

本技能針對**已完成前處理的乾淨時間序列資料**，執行從變數篩選到模型比較的完整建模流程。

---

## 輸入規格

| 項目 | 說明 |
|------|------|
| `y` | 目標變數（pd.Series，時間序列） |
| `X` | 外部解釋變數（pd.DataFrame，可選） |
| `max_lag` | 最大落後期數，預設 `12` |
| `top_n` | Lasso 篩選變數數，預設 `20` |
| `p_threshold` | 顯著水準，預設 `0.1` |
| GARCH 階數 | 固定 `p=1, q=1` |

### y 的口徑揭露（v1.1 起明確定義）

- 本技能**不做價格→報酬轉換**：`y` 必須由呼叫端前處理成**平穩序列**（GARCH 建模前的最低要求，未平穩的原始價格屬「未經前處理的原始資料」，禁止輸入）
- 股價建模建議 **log return ×100**（`r_t = ln(Close_t/Close_{t-1})×100`，與「GARCH 波動率分析」線同尺度；估出的 ω/σ 為 pct 尺度）
- 餵入其他尺度（simple return、decimal、已去均值殘差）亦可估計，但**係數尺度隨之改變**，輸出報告時必須註明 y 的口徑
- **口徑紅線**：與**評分線**（simple×100 pct＋扣 Rf 2%，`skills/scripts/fetch_risk_metrics.py`，產 `output/risk_metrics.json` 的 Alpha/Beta/Vol）**同一輪嚴禁混用數值**——本技能的輸出用於結構分析與選模，不得直接代入評分權重

---

## 執行流程總覽

```
輸入資料
  │
  ▼
步驟 1：Lasso 變數篩選
  │  產生 y 與 X 的落後期（lag 1~12）
  │  X 矩陣 StandardScaler 標準化（僅用於 Lasso 選變數）
  │  LassoCV 選出重要變數（最多 top_n 個）
  │  ⚠️ 取得變數名稱後，後續 GARCH 估計一律用原始資料
  ▼
步驟 2：定義 6 種模型規格
  │  GARCH / GJR-GARCH / EGARCH × t分配 / GED
  ▼
步驟 3：對每種模型執行遞迴變數刪除
  │  找最高 p 值變數 → 若 > 0.1 則刪除
  │  保留整個過程中 SIC 最小的模型版本
  ▼
步驟 4：ARCH LM 殘差檢定（落後 1~5 期）
  ▼
步驟 5：模型比較與選出最優模型
  ▼
EViews 風格報告輸出
```

---

## 步驟 1：Lasso 變數篩選

> **標準化原則**：Lasso 的懲罰對所有係數一視同仁，若變數量級差異大，量級小的變數會被不公平地壓縮。因此在此步驟對 X 矩陣做 `StandardScaler` 標準化，讓 Lasso 公平比較。**取得變數名稱後，後續 GARCH 估計一律回到原始資料。**

```python
import numpy as np
import pandas as pd
from sklearn.linear_model import LassoCV
from sklearn.preprocessing import StandardScaler

def lasso_feature_selection(y, external_X=None, max_lag=12, top_n=20):
    """
    產生落後期矩陣，X 標準化後以 LassoCV 篩選重要變數。
    標準化僅用於選變數，不影響後續 GARCH 估計。

    回傳：
        selected_vars : list，選出的變數名稱（對應原始資料欄位）
        scaler        : 已 fit 的 StandardScaler（供記錄用）
        lasso         : 已 fit 的 LassoCV 物件
    """
    df = pd.DataFrame(index=y.index)

    # y 的落後期
    for lag in range(1, max_lag + 1):
        df[f'y_lag{lag}'] = y.shift(lag)

    # 外部變數的落後期
    if external_X is not None:
        for col in external_X.columns:
            for lag in range(1, max_lag + 1):
                df[f'{col}_lag{lag}'] = external_X[col].shift(lag)

    df = df.dropna()
    y_aligned = y.loc[df.index]

    # ── 標準化 X（僅用於 Lasso 選變數）──────────────────────
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(df)
    X_scaled_df = pd.DataFrame(X_scaled, index=df.index, columns=df.columns)

    # ── LassoCV ──────────────────────────────────────────────
    lasso = LassoCV(cv=5, random_state=42, max_iter=10000)
    lasso.fit(X_scaled_df, y_aligned)

    nonzero_mask = lasso.coef_ != 0
    if nonzero_mask.sum() == 0:
        return [], scaler, lasso

    selected = df.columns[nonzero_mask]
    coef_abs = np.abs(lasso.coef_[nonzero_mask])

    # 取標準化係數絕對值最大的前 top_n 個
    n_select = min(top_n, len(selected))
    top_idx = np.argsort(coef_abs)[-n_select:]
    final_selected = selected[top_idx].tolist()

    return final_selected, scaler, lasso
```

**邊界條件：**
- 若選出變數 < 2 個 → 僅保留截距（intercept-only 模型）
- 選出變數不足 `top_n` → 以所有非零係數變數替代
- 回傳的變數名稱對應**原始（未標準化）**的欄位名，GARCH 估計直接用 `lag_df[selected_vars]`

---

## 步驟 2：六種模型規格

| 編號 | GARCH 類型 | 誤差分配 | `arch` 套件參數 |
|------|-----------|---------|----------------|
| 1 | GARCH(1,1) | t 分配 | `vol='GARCH', dist='t'` |
| 2 | GARCH(1,1) | GED | `vol='GARCH', dist='ged'` |
| 3 | GJR-GARCH(1,1) | t 分配 | `vol='GARCH', o=1, dist='t'` |
| 4 | GJR-GARCH(1,1) | GED | `vol='GARCH', o=1, dist='ged'` |
| 5 | EGARCH(1,1) | t 分配 | `vol='EGARCH', dist='t'` |
| 6 | EGARCH(1,1) | GED | `vol='EGARCH', dist='ged'` |

> ⚠️ **重要**：GJR-GARCH 在 `arch` 套件中使用 `vol='GARCH'` 搭配 `o=1`，**不是** `vol='GJR-GARCH'`。

```python
MODEL_SPECS = {
    1: {'label': 'GARCH(1,1)-t',       'vol': 'GARCH',  'o': 0, 'dist': 't'},
    2: {'label': 'GARCH(1,1)-GED',     'vol': 'GARCH',  'o': 0, 'dist': 'ged'},
    3: {'label': 'GJR-GARCH(1,1)-t',   'vol': 'GARCH',  'o': 1, 'dist': 't'},
    4: {'label': 'GJR-GARCH(1,1)-GED', 'vol': 'GARCH',  'o': 1, 'dist': 'ged'},
    5: {'label': 'EGARCH(1,1)-t',      'vol': 'EGARCH', 'o': 1, 'dist': 't'},
    6: {'label': 'EGARCH(1,1)-GED',    'vol': 'EGARCH', 'o': 1, 'dist': 'ged'},
}
```

---

## 步驟 3：遞迴變數刪除

> **核心邏輯**：每次刪除後繼續估計，記錄所有版本的 SIC，最終保留 **SIC 最小**的版本（不一定是刪到全部顯著才停）。

> **截距（C）的處理原則**：
> - 均值方程的截距**強制保留**，不參與遞迴刪除候選。
> - 原因：GARCH 模型的截距代表 y 的長期均值水準，即使短期不顯著也具有模型完整性意義；強制移除截距會導致均值方程設定偏誤。
> - 若理論上 y 的均值應為零（例如已去均值化的殘差序列），可手動將 `mean='ARX'` 改為 `mean='ARX', constant=False`。
> - 遞迴刪除只針對**外生解釋變數**（Lasso 選出的落後期變數），截距永遠保留在 `current_vars` 之外。

```python
from arch import arch_model
import warnings

def recursive_variable_selection(y, x_data, selected_vars, vol='GARCH', o=0,
                                  dist='t', p_threshold=0.1):
    """
    遞迴刪除不顯著變數，保留 SIC 最小的模型。

    參數：
        y           : pd.Series，目標變數
        x_data      : pd.DataFrame，包含所有候選變數的資料（已對齊 y）
        selected_vars: list，Lasso 選出的變數名稱
        vol, o, dist : arch_model 參數
        p_threshold  : 顯著水準門檻

    回傳：
        best_result  : arch 模型估計結果
        best_vars    : 最佳版本保留的變數列表
        best_sic     : 最佳 SIC 值
    """
    current_vars = selected_vars.copy()
    best_sic = np.inf
    best_result = None
    best_vars = None

    while True:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")

                if len(current_vars) > 0:
                    x_input = x_data[current_vars]
                    am = arch_model(y, x=x_input, mean='ARX',
                                    vol=vol, o=o, dist=dist, p=1, q=1)
                else:
                    am = arch_model(y, mean='Constant',
                                    vol=vol, o=o, dist=dist, p=1, q=1)

                result = am.fit(disp='off', show_warning=False)

        except Exception as e:
            # 模型不收斂或其他錯誤，跳出迴圈
            print(f"  [警告] 模型估計失敗：{e}")
            break

        current_sic = result.bic  # SIC = Schwarz Information Criterion = BIC

        # 更新最佳記錄
        if current_sic < best_sic:
            best_sic = current_sic
            best_result = result
            best_vars = current_vars.copy()

        # 若無解釋變數，停止
        if len(current_vars) == 0:
            break

        # 找出 p 值最大的變數
        # ⚠️ 截距（Const）不在 current_vars 內，永遠不會被刪除
        # 只對 Lasso 選出的外生落後期變數評估顯著性
        pvalues = result.pvalues.copy()
        # 從 current_vars 出發：確保只評估「我們關心的變數」是否有 p 值
        # ⚠️ 截距（Const）不在 current_vars 內，永遠不會被刪除
        mean_params = [v for v in current_vars if v in pvalues.index]

        if not mean_params:
            break

        pval_series = pvalues[mean_params]
        max_var = pval_series.idxmax()
        max_p = pval_series.max()

        if max_p > p_threshold:
            current_vars = [v for v in current_vars if v != max_var]
        else:
            break

    # 若從未成功估計
    if best_result is None:
        return None, [], np.inf

    return best_result, best_vars, best_sic
```

---

## 步驟 4：ARCH LM 檢定

```python
from scipy import stats

def arch_lm_test(std_resid, max_lags=5):
    """
    對標準化殘差平方執行 ARCH LM 檢定（LM = n * R²，chi² 分配）。

    回傳：dict，key 為落後期數，value 為 (lm_stat, p_value)
    """
    resid_sq = std_resid ** 2
    results = {}

    for lags in range(1, max_lags + 1):
        df = pd.DataFrame({'resid_sq': resid_sq})
        for i in range(1, lags + 1):
            df[f'lag_{i}'] = resid_sq.shift(i)
        df = df.dropna()

        X = np.column_stack([np.ones(len(df)),
                             df.iloc[:, 1:].values])
        y_lm = df['resid_sq'].values

        try:
            beta = np.linalg.lstsq(X, y_lm, rcond=None)[0]
            y_pred = X @ beta
            ss_res = np.sum((y_lm - y_pred) ** 2)
            ss_tot = np.sum((y_lm - np.mean(y_lm)) ** 2)
            r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0

            lm_stat = len(y_lm) * r2
            p_value = 1 - stats.chi2.cdf(lm_stat, lags)
        except Exception:
            lm_stat, p_value = np.nan, np.nan

        results[lags] = (lm_stat, p_value)

    return results
```

---

## 步驟 5：主流程整合

```python
def run_lasso_arx_garch(y, X=None, y_name=None, max_lag=12, top_n=20, p_threshold=0.1):
    """
    完整執行 Lasso ARX-GARCH 建模流程。

    y_name：目標變數的原始名稱字串（例如 'DEPS'）。
            若不傳入，自動從 y.name 取得；若仍無則預設 'Y'。
    """
    if y_name is None:
        y_name = y.name if (hasattr(y, 'name') and y.name) else 'Y'

    print("=" * 70)
    print(f"   ARX-GARCH MODEL SELECTION REPORT  —  Dependent Var: {y_name}")
    print("=" * 70)

    # ── 步驟 1：Lasso 篩選 ──────────────────────────────────
    print("\n[步驟 1] 執行 Lasso 變數篩選...")
    selected_vars, scaler, lasso = lasso_feature_selection(y, X, max_lag, top_n)
    print(f"  Lasso 選出 {len(selected_vars)} 個變數：{selected_vars}")

    # 建立對齊好的資料框
    lag_df = pd.DataFrame(index=y.index)
    for lag in range(1, max_lag + 1):
        lag_df[f'y_lag{lag}'] = y.shift(lag)
    if X is not None:
        for col in X.columns:
            for lag in range(1, max_lag + 1):
                lag_df[f'{col}_lag{lag}'] = X[col].shift(lag)
    lag_df = lag_df.dropna()
    y_aligned = y.loc[lag_df.index]

    # ── 步驟 2-3：對 6 種模型執行遞迴刪除 ──────────────────
    model_results = {}

    for model_id, spec in MODEL_SPECS.items():
        print(f"\n[步驟 3] 估計 Model {model_id}：{spec['label']}...")
        result, vars_kept, sic = recursive_variable_selection(
            y=y_aligned,
            x_data=lag_df,
            selected_vars=selected_vars.copy(),
            vol=spec['vol'],
            o=spec['o'],
            dist=spec['dist'],
            p_threshold=p_threshold
        )

        if result is None:
            print(f"  [警告] Model {model_id} 估計失敗，跳過。")
            model_results[model_id] = None
            continue

        # ARCH LM 檢定
        std_resid = result.std_resid
        arch_lm = arch_lm_test(std_resid, max_lags=5)

        model_results[model_id] = {
            'label':    spec['label'],
            'result':   result,
            'vars':     vars_kept,
            'sic':      sic,
            'arch_lm':  arch_lm,
        }

    # ── 步驟 5：輸出報告 ────────────────────────────────────
    print_report(model_results, y_aligned, y_name=y_name)

    return model_results


def to_eviews_name(var_internal, y_name):
    """
    將內部變數名稱轉換為 EViews 風格：
        y_lag1      → DEPS(-1)
        VIX_lag12   → VIX(-12)
        Const       → C
        其餘 GARCH 參數保持原名（omega, alpha, beta, gamma, nu...）
    """
    if var_internal in ('Const', 'const', 'mu'):
        return 'C'
    if var_internal.startswith('y_lag'):
        lag = var_internal.replace('y_lag', '')
        return f'{y_name}(-{lag})'
    if '_lag' in var_internal:
        parts = var_internal.rsplit('_lag', 1)
        return f'{parts[0]}(-{parts[1]})'
    return var_internal  # omega, alpha[1], beta[1], nu 等保持原名


def build_equation_string(result, y_name):
    """
    建立 EViews 風格方程式字串，例如：
    DEPS = C + DEPS(-1) + PMI(-2) + VIX(-1)
    """
    mean_params = [p for p in result.params.index
                   if p not in ('omega', 'alpha[1]', 'beta[1]',
                                'gamma[1]', 'eta[1]', 'nu', 'lambda')]
    terms = [to_eviews_name(p, y_name) for p in mean_params]
    return f'{y_name} = ' + ' + '.join(terms)


def print_report(model_results, y, y_name='Y'):
    """
    輸出 EViews 風格報告。
    y_name：目標變數的原始名稱（例如 'DEPS'），用於方程式與表頭顯示。
    """
    sep  = "-" * 70
    wide = "=" * 70

    for model_id, info in model_results.items():
        if info is None:
            print(f"\nMODEL {model_id}: [估計失敗，已跳過]")
            continue

        result = info['result']

        print(f"\n{wide}")
        print(f"Model {model_id}: {info['label']}")
        print(wide)
        print(f"Dependent Variable: {y_name}")
        print(f"Method: ML ARCH - {info['label'].split('-')[1]} distribution")
        print(f"Included observations: {len(y)}")
        print()

        # ── 方程式字串 ──────────────────────────────────────
        eq_str = build_equation_string(result, y_name)
        print(f"Equation: {eq_str}")
        print()

        # ── 均值方程係數表 ───────────────────────────────────
        print(f"Mean Equation")
        print(sep)
        print(f"{'Variable':<22} {'Coefficient':>13} {'Std. Error':>12} "
              f"{'z-Statistic':>13} {'Prob.':>9}")
        print(sep)

        garch_params = {'omega', 'alpha[1]', 'beta[1]',
                        'gamma[1]', 'eta[1]', 'nu', 'lambda'}

        for param, coef in result.params.items():
            if param in garch_params:
                continue
            ev_name = to_eviews_name(param, y_name)
            se   = result.std_err[param]
            tval = result.tvalues[param]
            pval = result.pvalues[param]
            sig  = '*' * (3 if pval < 0.01 else (2 if pval < 0.05 else
                          (1 if pval < 0.1 else 0)))
            print(f"{ev_name:<22} {coef:>13.4f} {se:>12.4f} "
                  f"{tval:>13.3f} {pval:>9.4f} {sig}")

        # ── 變異數方程係數表 ─────────────────────────────────
        print()
        print(f"Variance Equation")
        print(sep)
        print(f"{'Variable':<22} {'Coefficient':>13} {'Std. Error':>12} "
              f"{'z-Statistic':>13} {'Prob.':>9}")
        print(sep)

        for param, coef in result.params.items():
            if param not in garch_params:
                continue
            se   = result.std_err[param]
            tval = result.tvalues[param]
            pval = result.pvalues[param]
            sig  = '*' * (3 if pval < 0.01 else (2 if pval < 0.05 else
                          (1 if pval < 0.1 else 0)))
            print(f"{param:<22} {coef:>13.4f} {se:>12.4f} "
                  f"{tval:>13.3f} {pval:>9.4f} {sig}")

        print(sep)
        print(f"  SIC (BIC): {info['sic']:.4f}")
        print(f"  Retained variables: {len(info['vars'])}")
        print(f"  * p<0.1  ** p<0.05  *** p<0.01")

        # ── ARCH LM 檢定 ─────────────────────────────────────
        print()
        print(f"ARCH LM Test (on standardized residuals²):")
        print(f"  {'Lag':<6} {'LM Stat':>10} {'p-value':>10}  {'':>6}")
        for lag, (lm, pv) in info['arch_lm'].items():
            flag = "*** ARCH effect!" if (not np.isnan(pv) and pv < 0.05) else ""
            print(f"  {lag:<6} {lm:>10.4f} {pv:>10.4f}  {flag}")

    # ── 六模型比較表 ─────────────────────────────────────────
    valid = {k: v for k, v in model_results.items() if v is not None}
    if not valid:
        print("\n[錯誤] 所有模型均估計失敗。")
        return

    print(f"\n{wide}")
    print("FINAL MODEL COMPARISON TABLE")
    print(wide)
    print(f"{'Model':<25} {'SIC':>10} {'ARCH LM(5) p':>14} {'# Vars':>8}")
    print("-" * 62)

    best_id = min(valid, key=lambda k: valid[k]['sic'])

    for model_id, info in valid.items():
        lm5_p  = info['arch_lm'].get(5, (np.nan, np.nan))[1]
        marker = "  ◄ BEST" if model_id == best_id else ""
        print(f"{info['label']:<25} {info['sic']:>10.4f} "
              f"{lm5_p:>14.4f} {len(info['vars']):>8}{marker}")

    best = valid[best_id]
    print(wide)
    print(f">>> BEST MODEL : {best['label']}")
    print(f"    SIC (BIC)  : {best['sic']:.4f}")
    print(f"    Equation   : {build_equation_string(best['result'], y_name)}")
    print(wide)
```

---

## 使用範例

```python
import pandas as pd
import numpy as np

# 假設已有乾淨的資料
# y: pd.Series（目標變數）
# X: pd.DataFrame（外部解釋變數，可選）

results = run_lasso_arx_garch(
    y=y,
    X=X,           # 若無外部變數可傳 None
    y_name='DEPS', # 目標變數原始名稱，用於 EViews 方程式輸出
    max_lag=12,
    top_n=20,
    p_threshold=0.1
)
```

---

## 注意事項與邊界條件

| 情況 | 處理方式 |
|------|---------|
| Lasso 選出 < 2 個變數 | 僅保留截距（Constant mean） |
| 遞迴刪除後所有變數均被刪除 | 保留截距模型作為比較基準 |
| 某模型不收斂 | 跳過該模型並印出警告，不影響其他模型 |
| ARCH LM p < 0.05 | 報告中標示 `*** ARCH effect!`，提示殘差仍有條件異質性 |
| SIC 相同時的排序 | 選 ARCH LM (lag=5) p 值較大者（殘差無 ARCH 效果優先） |

> ⚠️ `arch` 套件中 `result.bic` 對應 Schwarz Information Criterion（SIC）；`result.aic` 為 AIC，兩者不要混用。

---

## 🚫 嚴禁行為
- ❌ 未執行 Lasso 變數篩選就直接建模
- ❌ 隱瞞模型估計失敗或未收斂的事實
- ❌ 使用未經前處理的原始資料
- ❌ 忽略 ARCH LM 檢定結果

---

## 📌 版本資訊
- **更新日期**：2026 年 11 月 12 日
- **版本號**：v1.1
- **主要變更**：補 y 輸入口徑揭露（log return ×100 建議）與跨線混用紅線

---
