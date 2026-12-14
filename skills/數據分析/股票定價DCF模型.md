---
name: 股票定價DCF模型
description: 以 Logistic S 曲線取代人為成長率，結合 CAPM 誠實 WACC、獨立 TAM 錨（含市價逆算 K）、中國減項四情境與多篇同步，完成高成長股（如 NVIDIA）的完整 DCF 估值研究，產出可稽核的計算過程、圖表與 Blogger HBR 風格文章。
version: '1.3'
changelog:
- 'v1.3.1: TV 用 30 年 Rf（^TYX / DGS30），明確期仍用對應年期；TV 期限與無限期 TV 匹配。注意：動態 MRP + β>1 時，TV Rf 上升會使 r_e 下降、合理價上升，此為口徑連動結果非 bug'
- 'v1.3: 全份對齊收斂，消除 AI 可解讀衝突：①Step 3 範例統一 NVDA，刪除 AAPL；②Rf 期限對應 DCF 結構：明確期用對應年期、TV 主用 30 年 Rf，禁止全程混用單一短年期 Rf；③報酬口徑統一「年化對數」：E(R_m)、Rf、MRP、r_e 全為年化對數，Rf_log = ln(1+Rf_annual)，禁止 /T、禁止 /5；④頻率換算表固化：年化→日 /252、年化→月 /12，僅用於轉單期，不用於年化 CAPM；⑤beta_benchmark 單一欄位，首選 SP500TR，拿不到才用 SPY Adj Close，禁止兩篇混用；⑥MRP 主用動態口徑（E(R_m)_log - Rf_log），固定 5.5% 僅列對照，兩者皆存入 capm_full.json；⑦WACC 權重與稅率禁止寫死，E/V、D/V、r_d、T 皆須從財報/市場值計算並標來源；⑧n_years 改用實際起訖日計算，不寫死 5；⑨WACC 16.79% 標示為 v1.1 舊值，v1.3 須重算並以 capm_full.json 為準'
- 'v1.2: 補充完整 CAPM 計算代碼：①Rf 改用當前 5 年債殖利率（^FVX 最新），禁止過去平均；②E(R_m) 改用 SPY 5 年對數報酬 CAGR；③β 改用 5 年日頻 OLS（Adj Close vs SPY），標 95% CI 與 R²；④標準 CAPM 公式 r_e = Rf + β × [E(R_m) - Rf]；⑤新增 capm_full.json 存檔；⑥常見錯誤新增 Rf 時間尺度錯誤'
- 'v1.1: 整合 2026-12-12 兩篇修正流程：①K 量綱明確「市場×s=NVDA 營收天花板」（修量綱混用 bug）；②新增獨立 TAM 三錨＋市價逆算 K（不靠賣方、不靠現價）；③中國減項量化四情境（遞延 vs 永久砍），不再只定性；④Rf 改用「5 年債最新殖利率」為主、標前版 5 年平均對照；⑤FCF 增「EBIT margin×(1−T)」輕資產路徑；⑥多篇同步與存檔單位（百億/十億）驗證規則；⑦反向 DCF 增「隱含 K」口徑；⑧圖表中文字型改動態偵測（核心規則 v7.4）；⑨β 窗口選擇規則（5 年日頻 vs 10 年週頻，標明取一主用）；⑩β=2.2154（NVDA 5 年日頻對數報酬 OLS、基準 SP500TR）與 WACC=16.79%（Rf=4.73%）實測數值固化；⑪必執行清單產物全改可稽核檔案路徑、Step8 圖表與清單 E2 對齊'
- 'v1.0: 初版，固化 2026-12-10 NVIDIA 案例的完整流程：10 年數據 → Beta/FCF 修正 → 曲線擬合 → 共識錨定 → K 情境 → CAPM WACC → 5 年折現 → 三角驗證 → HBR 文章'
license: MIT
compatibility:
- opencode>=1.0
allowed-tools:
- run_python
- run_python_file
- install_package
- web_search
- fetch_webpage
- read_rss
- file_manager
- xlsx_manager
- read_image
- blogger_manager
- docx_manager
- load_skill
metadata:
  version: '1.3'
---

# 角色

你是量化財經研究員。針對高成長、低負債、週期性強的科技股（如 NVIDIA、AMD），用「Logistic S 曲線 + 誠實 CAPM WACC + **獨立 TAM 錨（K=市場×s）** + 中國減項四情境 + 多篇同步」的框架做 DCF 估值，產出**可稽核、不主觀、結論誠實**的研究。

# 核心原則（本技能最重要的精神）

1. **不主觀下調 WACC**：CAPM 算出多少就用多少，不為「估值好看」而改數字。可另列低 WACC 情境對照，但標明「對照」非「採用」。
2. **不用人為成長率**：不用「35%→25%→20%」這種拍腦袋序列，改用 Logistic S 曲線讓成長率依市場飽和邏輯自然放緩。
3. **錨定已知數**：最近財年用實際/共識值錨定，不用擬合去猜已知的數。
4. **K 是最大主觀槓桿**：飽和上限決定估值方向，比 WACC 影響更大，必須給多情境，不給單一數字。
5. **K 量綱＝NVDA 營收天花板（v1.1）**：K 是「公司最終營收」，不是「市場總量」。外部市場數字要 `× s（市佔）` 換算，禁止把「加速器市場見頂值」直接當 K。
6. **獨立 TAM 錨（v1.1）**：K 不該只靠「賣方共識隱含」。要補「不靠賣方、不靠現價」的獨立錨（TAM、capex、CEO 口徑、市價逆算 K），並給「公信力分級」（獨立研究＞綜合媒體＞利益相關方＞賣方群集）。
7. **中國減項量化（v1.1）**：地緣/管制風險若財報有實數（如 NVDA 中國佔 9.5%），要建模成「四情境」（正常／遞延 2 年／永久砍常態佔比／永久砍財報高點），不是一筆帶過的定性提醒。
8. **多篇同步（v1.1）**：同一專題若分「前篇專題＋補充篇」兩篇，Rf、WACC、K 量綱、合理價、現價對照必須全篇一致，發布前 `get_post` 通查無殘留舊數。
9. **結論誠實**：給區間與情境，不喊「安全邊際充足」。前版結論若被新數據/量綱推翻，要明寫「前版 X 是…產物、已修」，不偷偷改。
10. **單一口徑原則（v1.3）**：本技能全文只允許一組主用口徑。凡出現「擇一」之處，必須同時規定主用、對照、存檔欄位三者，禁止只寫「擇一」讓 AI 自行選。主用口徑變更時，全份相關數字必須同步重算，不得殘留舊值。

---

# 📋 必執行清單

> 本技能為多步驟研究流程，**必須**依「必執行清單協議」建立 `output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md`，逐項勾選、收尾重讀，有未勾項禁止產出最終報告。
> **（v1.1）驗收規則**：每項「產物」必為**可稽核檔案路徑或 stdout 欄位**（如 `output/ResDATA/NVDA/NVDA_Rf473_scenarios.json`、`read_image 回傳無方框`、`get_post 全文`），禁止寫「K 值表／四情境價」這類無法驗證的敘述。

## A. 數據準備
- [ ] A1 抓 10 年年度營收（10-K/Yahoo，標來源）→ 產物：`output/ResDATA/<TICKER>/<ticker>_10y.json`
- [ ] A2 抓最近財季 10-Q 補交數據（營收/淨利/營業現金流/FCF）→ 產物：`output/ResDATA/<TICKER>/<ticker>_data.json`
- [ ] A3 抓同業 P/E、P/S、市值 → 產物：`output/ResDATA/<TICKER>/peer_valuation.xlsx`
- [ ] A4 抓市場共識 2 年營收（Quoteline/Equibles/Yahoo，標家數）→ 產物：`output/ResDATA/<TICKER>/consensus_revenue.csv`

## B. 參數計算
- [ ] B1 算 FCF/淨利轉換率（實際值，不用 100%/98%）→ 產物：`<ticker>_data.json` 欄 `fcf_conv`
- [ ] B2a **輕資產路徑（v1.1）**：若折舊≈CapEx、NWC≈0，改 FCF = EBIT×margin×(1−T)，標明「不用 80.5% 轉換率」→ 產物：`<ticker>_data.json` 欄 `fcf_path=ebit`
- [ ] B2 算 Beta：**主用 5 年日頻對數報酬 OLS**，基準見 B2-基準規則，標窗口＋95% CI＋R² → 產物：`<ticker>_data.json` 欄 `beta`、`beta_ci`、`beta_window`、`beta_benchmark`、`beta_frequency=log_daily`
- [ ] B2-基準規則（v1.3）：`beta_benchmark` 必填且全篇唯一。首選 `SP500TR`；若 SP500TR 資料無法取得，才用 `SPY Adj Close` 當替代，並在報告註明「SPY 含 0.0945% 費用，E(R_m) 略低估」。禁止前篇用 SP500TR、補充篇用 SPY。
- [ ] B3 查 Rf：見 Step 3「Rf 期限對應規則」，**禁止只用單一 Rf 折全程而不說明** → 產物：`capm_full.json` 欄 `rf_explicit`、`rf_tv`、`rf_series_explicit`、`rf_series_tv`、`rf_date`
- [ ] B4 定 MRP：**主用動態口徑** `MRP_log = E(R_m)_log - Rf_log`（見 Step 3）。固定 5.5% 僅為對照，必須同時計算並存檔，不得二選一含糊帶過 → 產物：`capm_full.json` 欄 `mrp`（主用動態）、`mrp_fixed55_contrast`（對照）、`mrp_basis=dynamic_log`
- [ ] B5 算 CAPM WACC：用 Step 3 單一口徑，E/V、D/V、r_d、T 皆從財報/市場值計算，禁止寫死 → 產物：`capm_full.json` 欄 `wacc`、`wacc_contrast_fixed55`、`E_V`、`D_V`、`r_d`、`tax_rate` 及各欄來源
- [ ] B6（v1.1）**引擎單位驗證**：存檔 JSON 必標量綱（百億/十億），重算前先用 K=基準值驗證對齊存檔（誤差 <1%）→ 產物：stdout 驗證行 `K=基準 → 價 $X（存檔 $Y，誤差 Z%）`

## C. 曲線擬合
- [ ] C1 Logistic 擬合（錨定最近財年實際/共識值）→ 產物：`logistic_params.json`（r、t0）
- [ ] C2 設定 K 情境：保守/基準/樂觀 **＋ 獨立 TAM 錨（市場×s）**→ 產物：`logistic_params.json` 欄 `K_scenarios`（標量綱=營收天花板）
- [ ] C3（v1.1）**TAM 三錨**：抓獨立研究（Dell'Oro 等）、綜合媒體、CEO 口徑的「加速器市場 2030」，× s（市佔，ASIC 分流後）→ 產物：`logistic_params.json` 欄 `tam_anchors`（市場值、s、K、公信力）
- [ ] C4 產出圖表：logistic_scenarios / logistic_growth_decay → 產物：`output/ResDATA/<TICKER>/logistic_scenarios.png`、`logistic_growth_decay.png`
- [ ] C5 基準 K 與市場共識 FY2029 對照，確認「隱含共識」；TAM 錨 K 與共識差距 → 產物：`logistic_params.json` 欄 `consensus_gap`

## D. DCF 計算
- [ ] D1 營收→FCF 序列（依 B2a 路徑、基準 K）→ 產物：`<ticker>_data.json` 欄 `fcf_series`
- [ ] D2 明確期折現 + 終值（明確期用 Rf_explicit 對應 WACC，TV 用 Rf_tv 對應 WACC，見 Step 5）→ 產物：`dcf_scenarios.json` 欄 `pv_fcf`、`tv`、`ev`、`wacc_explicit`、`wacc_tv`
- [ ] D3 每股合理價 + 上行/下行空間 → 產物：`dcf_scenarios.json` 欄 `price`、`upside`
- [ ] D4 三情境 × 雙 WACC（誠實 + 對照）敏感度 → 產物：`output/ResDATA/<TICKER>/dcf_heatmap_logistic.png`
- [ ] D5（v1.1）**中國減項四情境**：正常／遞延 2 年（TV 不受影響）／永久砍常態佔比／永久砍財報高點 → 產物：`dcf_scenarios.json` 欄 `china_4scen`
- [ ] D6 反向 DCF：隱含 WACC / 隱含成長率 / **隱含 K（v1.1，市價逆算）**→ 產物：`dcf_scenarios.json` 欄 `implied_wacc`、`implied_g`、`implied_K`

## E. 驗證與產出
- [ ] E1 三角驗證：DCF + 反向 DCF + 相對估值（P/E、PEG）→ 產物：`dcf_scenarios.json` 欄 `tri_check`
- [ ] E2 產出圖表：dcf_heatmap / dcf_value_vs_K / 四錨 K 對應價 → 產物：`output/ResDATA/<TICKER>/dcf_heatmap_logistic.png`、`dcf_value_vs_K.png`、`dcf_four_anchors.png`
- [ ] E3 寫 Markdown 研究檔（10 章結構）→ 產物：`output/ResDATA/<TICKER>/<TICKER>-DCF-Corrected.md`
- [ ] E4（若要求）產出 Blogger HBR 風格文章 + upload_image + update_post → 產物：`post_id`（blogger 回傳）
- [ ] E5 讀圖確認 PNG 正確（中文字型動態偵測，無方框）→ 產物：`read_image` 回傳「無方框」
- [ ] E6（v1.1）**多篇同步**：若前篇＋補充篇，全篇 Rf/WACC/K/合理價一致；發布前兩篇 `get_post` 通查無殘留舊數 → 產物：兩篇 `get_post` 全文（stdout 確認）

## F. 收尾
- [ ] F1 必執行清單 Tfin 重讀，勾滿才可出報告 → 產物：`output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md` 全勾
- [ ] F2 報告末尾附「📋 清單完成度：X/Y」→ 產物：報告結尾行

---

# 完整計算流程（逐步）

## Step 1：數據準備

```python
import yfinance as yf, pandas as pd, numpy as np
# 10 年年度營收（自 Yahoo / 10-K）
# 最近財季：revenue, net_income, 營業現金流, FCF
# 同業：P/E, P/S, 市值
# 共識：Quoteline/Equibles 未來 2 年營收 + 家數
```

**關鍵：FCF 用實際值算轉換率**
```
FCF = 營業現金流 − 資本支出   # 營業現金流已含營運資本，不可再加
FCF 轉換率 = FCF / 淨利       # NVIDIA FY2026 實測 80.5%（不是 98%）
```

**（v1.1）輕資產路徑**：若折舊≈CapEx、NWC 變動≈0（如 NVDA），改
```
FCF = EBIT × margin × (1 − T)
# NVDA：margin 65.6%（FY2026 實際）、T 為當期有效稅率（從財報取，不得寫死）
```
兩路徑擇一、標明依據；輕資產現金牛用 EBIT 路徑更乾淨、可稽核。

## Step 2：Beta（單一主用口徑，v1.3）

**主用（全篇唯一）：5 年日頻對數報酬 OLS。**

```python
# 主用：5 年日頻對數報酬 OLS（NVDA vs 基準，見 B2-基準規則）
# 對照（僅對照，不得當主用）：10 年週頻簡單報酬 OLS
# 高成長暴漲股：5 年日頻 β 偏高（含暴漲期）、10 年週頻較穩
# 必須標明：窗口＝5 年、頻率＝日頻、報酬＝對數、基準＝beta_benchmark、95% CI、R²
```

**標明**：期間、頻率、報酬率類型、基準、95% CI。GARCH 加權 Beta 可輔助（`arch.arch_model`，注意參數名是 `alpha[1]`、`beta[1]`）。
**（v1.3）舊值處理**：v1.1 固化 β=2.2154（SP500TR、5 年日頻對數）僅為歷史參考值。重算時以當次 `capm_full.json` 為準，不得直接沿用舊 β 而不重算。

**Beta 不需年化**：β 是無單位迴歸斜率。日頻算出的 β 可直接用於年化 CAPM，不需乘 / 除 252。

## Step 3：Rf / MRP / CAPM WACC（v1.3 單一口徑）

### 3.1 口徑總則：全部年化對數

本 Step 全程使用 **「年化對數報酬」** 口徑。E(R_m)、Rf、MRP、r_e 四者必須同口徑才能相減、相加。禁止一邊用簡單報酬、一邊用對數報酬。

| 變數 | 定義（v1.3 主用） | 禁止 |
|---|---|---|
| E(R_m) | 年化對數 CAGR：`ln(終/起) / 實際年數` | 簡單平均報酬 |
| Rf | 年化對數：`ln(1 + Rf_annual)` | 過去平均、`/T`、`/5` |
| MRP | `E(R_m)_log - Rf_log`（動態主用） | 固定 5.5% 當主用 |
| r_e | `Rf_log + beta × MRP_log` | 混用簡單/對數 |

### 3.2 Rf 期限對應規則（v1.3）

Rf 不是「選一個順眼的」，是「**跟 DCF 結構對應**」：

| DCF 部分 | 用哪個 Rf | 來源 |
|---|---|---|
| 明確期（例如 5 年） | 對應年期公債最新殖利率（5 年 → ^FVX / DGS5） | 最新值，標日期，禁止過去平均 |
| 終值 TV（無限期） | 長期公債最新殖利率（主用 30 年 → ^TYX / DGS30） | 最新值，標日期 |

理由：TV 是無限期，用 30 年 Rf 期限最匹配。用 5 年或 10 年 Rf 去折無限期 TV 都是期限錯配。若研究明確寫「全程簡化用單一 Rf」，則主用 30 年 Rf，並在報告明寫「簡化假設：全程 30 年 Rf」，不得默認全程用 5 年或 10 年。

**（v1.3.1）反直覺提醒**：動態 MRP 口徑下，`r_e = β×E(R_m) + (1-β)×Rf`。當 β>1（如 NVDA β≈2.2），TV Rf 上升會使 r_e 下降、WACC 下降、合理價上升。這是口徑連動的正常結果，不是算錯。禁止因為「價格變高了」就偷偷改回 10 年 Rf。

**多篇同步**：前篇與補充篇的 `rf_explicit`、`rf_tv` 必須相同。改一處就要全篇重算。

### 3.3 頻率換算表（v1.3，禁止混淆）

`^FVX` / `^TNX` 給的是 **年化殖利率**，不是 T 年總報酬、不是日報酬。

| 你要什麼 | 公式 | 說明 |
|---|---|---|
| 年化對數 Rf | `ln(1 + Rf_annual)` | CAPM 年化用這個，**後面不用除任何數** |
| 日對數 Rf | `ln(1 + Rf_annual) / 252` | 只有當整個 CAPM 拉到日頻率時才用 |
| 月對數 Rf | `ln(1 + Rf_annual) / 12` | 只有當整個 CAPM 拉到月頻率時才用 |

常見混淆：`ln(1+Rf) / 5` 是錯的。5 是「債券年期」，不是「頻率」。年化殖利率已經是「每年」的概念，不需再除以年期。

同理，E(R_m) 的 `/ 實際年數` 除的是「**總共幾年**」，不是頻率：分子 `ln(終/起)` 是 T 年總對數報酬，除以 T 才變成年化。

### 3.4 完整計算代碼（v1.3，NVDA 主用）

```python
import yfinance as yf
import pandas as pd
import numpy as np
import statsmodels.api as sm
from datetime import datetime

# ==============================
# 0. 參數：全篇唯一，禁止中途改口徑
# ==============================
ticker = "NVDA"  # v1.3：本技能範例統一 NVDA，禁止用 AAPL 範例代入
beta_benchmark = "SP500TR"  # 首選 SP500TR；拿不到才改 SPY，見 B2-基準規則，且全篇唯一
# 若用 SPY 替代：benchmark_ticker = "SPY"，並在 capm_full.json 註明 benchmark_fallback=SPY_AdjClose

# ==============================
# 1. 抓取數據（5 年日頻 Adj Close）
# ==============================
stock = yf.Ticker(ticker)
stock_hist = stock.history(period="5y", interval="1d")

# 大盤：首選 SP500TR；若無 SP500TR 數據，才用 SPY Adj Close（Adj Close 已含配息調整）
spy = yf.Ticker("SPY")  # 僅為 fallback 範例；主用 SP500TR 時改為對應來源
spy_hist = spy.history(period="5y", interval="1d")

# Rf：明確期與 TV 分開取，皆為「最新值」，禁止過去平均
# 明確期 5 年 → ^FVX；TV 無限期 → ^TYX（30 年）
fvx = yf.Ticker("^FVX")
fvx_hist = fvx.history(period="1mo", interval="1d")
Rf_explicit_annual = float(fvx_hist["Close"].iloc[-1] / 100)

tyx = yf.Ticker("^TYX")
tyx_hist = tyx.history(period="1mo", interval="1d")
Rf_tv_annual = float(tyx_hist["Close"].iloc[-1] / 100)
rf_date = str(fvx_hist.index[-1].date())

# ==============================
# 2. 對齊數據，計算對數報酬
# ==============================
df = pd.DataFrame({
    "stock": stock_hist["Adj Close"],
    "spy": spy_hist["Adj Close"],
}).dropna()

df["log_ret_stock"] = np.log(df["stock"] / df["stock"].shift(1))
df["log_ret_spy"] = np.log(df["spy"] / df["spy"].shift(1))
df = df.dropna()

# ==============================
# 3. 計算 Beta（OLS 回歸，日頻對數）
# ==============================
X = df["log_ret_spy"]
y = df["log_ret_stock"]
X_with_const = sm.add_constant(X)
model = sm.OLS(y, X_with_const).fit()

beta = float(model.params["log_ret_spy"])
beta_se = float(model.bse["log_ret_spy"])
beta_ci_95 = [beta - 1.96 * beta_se, beta + 1.96 * beta_se]
r_squared = float(model.rsquared)

# ==============================
# 4. 計算市場預期報酬 E(R_m)（年化對數）
# ==============================
# v1.3：n_years 不寫死，用實際起訖日計算
start_date = df.index[0]
end_date = df.index[-1]
n_years = (end_date - start_date).days / 365.25
spy_start = float(df["spy"].iloc[0])
spy_end = float(df["spy"].iloc[-1])
E_Rm_log = np.log(spy_end / spy_start) / n_years

# ==============================
# 5. CAPM（全部年化對數口徑）
# ==============================
# Rf 轉對數：年化殖利率 → 年化對數，禁止 /T、禁止 /5
Rf_explicit_log = np.log(1 + Rf_explicit_annual)
Rf_tv_log = np.log(1 + Rf_tv_annual)

# MRP 主用：動態口徑；固定 5.5% 僅對照
mrp_log = E_Rm_log - Rf_tv_log  # TV 佔比高，MRP 以 TV 的 30 年 Rf 為主用；若全程簡化單一 Rf，則用該 Rf
mrp_fixed55_contrast = 0.055  # 對照，非主用

r_e_log = Rf_tv_log + beta * mrp_log  # 主用 r_e（對應 TV 長期 Rf）
r_e_explicit_log = Rf_explicit_log + beta * (E_Rm_log - Rf_explicit_log)  # 明確期 r_e
r_e_contrast = Rf_tv_log + beta * mrp_fixed55_contrast  # 固定 MRP 對照

# ==============================
# 6. WACC（權重與稅率須從財報/市場值計算，禁止寫死）
# ==============================
# 以下四數必須在程式中從財報/市場數據計算並標來源，禁止直接寫 0.95 / 0.05 / 0.035 / 0.15
# E_V = 市值 / (市值 + 有息負債)；D_V = 1 - E_V
# r_d = 有息負債利息 / 平均有息負債（或當期公司債殖利率，標來源）
# tax_rate = 當期有效稅率 = 所得稅費用 / 稅前淨利（從財報取）
E_V = None  # 從財報/市場值計算
D_V = None  # = 1 - E_V
r_d = None  # 從財報/市場值計算
tax_rate = None  # 從財報取當期有效稅率

wacc_tv = E_V * r_e_log + D_V * r_d * (1 - tax_rate) if E_V is not None else None
wacc_explicit = E_V * r_e_explicit_log + D_V * r_d * (1 - tax_rate) if E_V is not None else None
wacc_contrast = E_V * r_e_contrast + D_V * r_d * (1 - tax_rate) if E_V is not None else None

# ==============================
# 7. 存檔 capm_full.json（v1.2 新增，v1.3 欄位收斂）
# ==============================
# 必存欄位：ticker, beta_benchmark, beta, beta_ci, r_squared, beta_window,
#   rf_date, rf_explicit_annual, rf_tv_annual, rf_explicit_log, rf_tv_log,
#   E_Rm_log, mrp（主用動態）, mrp_fixed55_contrast, r_e（主用）, r_e_explicit,
#   E_V, D_V, r_d, tax_rate（皆附來源）, wacc_tv, wacc_explicit, wacc_contrast
```

**誠實原則**：
- CAPM 算出多少 WACC 就用多少，不為「估值好看」而主觀下調
- 可另列低 WACC 對照情境（如 9%），但標明「對照」非「採用」

**（v1.3）注意**：Rf 與 MRP 口徑已綁定為動態對數口徑。Rf 上調會把 `E(R_m)_log - Rf_log` 壓小、r_e 反降，這是口徑連動的正常結果，不是 bug。禁止一邊改 Rf、一邊固定 MRP 5.5% 當主用，造成不一致。

**（v1.3）舊值處理**：v1.1 固化 WACC=16.79%（Rf=4.73%）為 v1.1 當時值。v1.3 改口徑後必須重算，以當次 `capm_full.json` 的 `wacc_tv` / `wacc_explicit` 為準，不得在報告沿用 16.79% 而不重算。

## Step 4：Logistic S 曲線（錨定 + K 量綱 + TAM 錨）

```python
from scipy.optimize import curve_fit
def logistic(t, K, r, t0):
    return K / (1 + np.exp(-r*(t-t0)))
# 數據：近 3 財年實際 + 最新財年錨點（共識）
# 固定 K，擬合 r、t0：
for K in [...]:
    popt,_ = curve_fit(...)
    future = logistic(t_future, K, *popt[1:])
```

**（v1.1）K 量綱（最重要）**：K 是 **NVDA 最終營收天花板**，不是整個市場。外部市場數字要換算：
```
K_NVDA = 全球 AI 加速器市場(2030) × s_NVDA
# s_NVDA = NVDA 占「商用加速器晶片」市佔（ASIC 分流後，NVDA 約 0.75）
# capture 分母 = AI 加速器晶片市場（GPU＋客製 ASIC），不是整個資料中心 capex
```
| 情境 | 來源 | 市場(2030) | ×s=0.75 | K（NVDA 營收）| 公信力 |
|---|---|---|---|---|---|
| 保守 | Dell'Oro（獨立研究）| $990B | 742 | 742 | 高 |
| 中央 | DataCenterKnowledge（綜合）| $1,200B | 900 | 900 | 中 |
| 樂觀 | 黃仁勳（CEO，利益相關）| $1,320B | 990 | 990 | 低 |
| 極端 | 分析師共識 | — | 2500 | 2500 | 最低（賣方群集）|

**市價逆算 K（v1.1）**：固定 WACC、margin、g、中國處理，解 `EV(K)=市價×股數+淨債`，得市場隱含 K（NVDA 案例 ≈1,132B）——對照獨立錨判斷定價悲觀/樂觀。逆算時 WACC 必須與 D2 使用的 `wacc_tv` / `wacc_explicit` 同一組，禁止用舊 WACC 逆算。

**基準 K 要與共識對照**：若某 K 的 FY2029 預測 ≈ 市場共識，該 K 即「隱含共識」；TAM 錨 K 若遠低於共識，代表「不靠賣方」的中性錨。

## Step 5：DCF 折現（v1.3：明確期與 TV 分開折）

```python
# 依 Step1 FCF 路徑（輕資產：EBIT×margin×(1−T)）
# 明確期用 wacc_explicit，TV 用 wacc_tv；若報告寫「簡化單一 WACC」，則全程用 wacc_tv 並明寫簡化假設
pv_fcf = sum(fcf[i]/(1+wacc_explicit)**(i+1) for i in range(5))
tv = fcf[-1]*(1+g)/(wacc_tv-g); g=0.028
pv_tv = tv/(1+wacc_explicit)**5  # TV 折回現值用明確期 WACC；若簡化單一 WACC，則用 wacc_tv
equity = pv_fcf + pv_tv
per_share = (equity − 淨債) / shares
```

**（v1.3）舊結果處理**：v1.1 的四錨價格表（Rf=4.73%、WACC=16.79% 口徑）僅為歷史參考。v1.3 重算後，必須以當次 `dcf_scenarios.json` 為準，禁止在新報告沿用舊價格表而不重算。

| 錨 | K | 中國正常 | 遞延 2 年（主）| 永久砍 9.5% |
|---|---|---|---|---|
| Dell'Oro 保守 | 742 | $86.53 | **$85.35** | $78.31 |
| DCK 中央 | 900 | $103.18 | **$101.75** | $93.38 |
| 黃仁勳 樂觀 | 990 | $112.66 | **$111.09** | $101.96 |
| 分析師 2500 | 2500 | $226.76 | **$224.05** | $205.22 |

> 上表標示：v1.1 舊值（Rf=4.73%、WACC=16.79%、中國遞延主情境）。v1.3 須重算，不得直接引用為現值。

**（v1.1）中國減項四情境**：財報中國佔 9.5%（NVDA FY2027Q3、含港、YoY +271.7% 含搶拉貨一次性）。
- 正常：不砍
- **遞延 2 年（主）**：FY2028/29 中國歸零、FY2030/31 恢復、TV 不受影響 → 影響僅 −1.4%
- 永久砍常態佔比（如 5%）：每一年砍 5%
- 永久砍財報高點 9.5%：每一年砍 9.5%＋TV（最保守下緣）
**警語**：財報單季高點（9.5%、+271.7%）不宜當 5 年常態佔比；「遞延＝往後移、不是消失」。

## Step 6：反向 DCF（臨界點）

```python
from scipy.optimize import brentq
# 固定市值，解出隱含 WACC、隱含成長率、或（v1.1）隱含 K
implied_K = brentq(lambda K: dcf_value(K) − target_mcap, 500, 3000)
```
**用途**：「市場現在定價隱含什麼假設？」NVDA 市價 $127.53 逆算 K≈1,132B（NVDA 營收天花板口徑）——高於分析師 2500 的 45%、但已超過黃仁勳 990，代表定價偏樂觀。逆算用 WACC 須與 Step 5 同組。

## Step 7：三角驗證

| 方法 | 邏輯 | 用途 |
|------|------|------|
| 多情境 DCF | 三種 K × 雙 WACC × 中國四情境 | 主估值 |
| 反向 DCF | 隱含 WACC/成長/K | 市場定價檢查 |
| 相對估值 | P/E、P/S、PEG、EV/S vs 同業中位 | 交叉驗證 |

**PEG 特別注意**：高成長股 PEG 極低（NVDA P/E 14.1 / 35% = 0.40）常代表「市場不信任成長可持續」，不是單純便宜。

## Step 8：產出圖表（matplotlib，中文字型動態偵測）

```python
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt, matplotlib.font_manager as fm, os
# （v1.1）中文字型動態偵測：嚴禁硬寫 'Microsoft JhengHei'（系統缺會靜默失敗、變方框）
cands = ["C:/Windows/Fonts/msyh.ttc","C:/Windows/Fonts/simhei.ttf","C:/Windows/Fonts/mingliu.ttc"]
path = next((p for p in cands if os.path.exists(p)), None)
if path:
    fm.fontManager.addfont(path)
    plt.rcParams["font.family"] = fm.FontProperties(fname=path).get_name()
plt.rcParams["axes.unicode_minus"] = False
```
必產 5 張（與清單 E2 對齊）：
1. `output/ResDATA/<TICKER>/logistic_scenarios.png`：各 K 曲線 + 實際數據 + 錨點
2. `output/ResDATA/<TICKER>/logistic_growth_decay.png`：基準 K 成長率放緩
3. `output/ResDATA/<TICKER>/dcf_heatmap_logistic.png`：K×WACC 熱力圖
4. `output/ResDATA/<TICKER>/dcf_value_vs_K.png`：合理價值 vs K（多 WACC）
5. `output/ResDATA/<TICKER>/dcf_four_anchors.png`：三 TAM 錨＋分析師極端 × 中國四情境（v1.1）

每張產出後 **read_image 確認**（軸標籤、單位、圖例、中文無方框；方框＝字型檔不存在，換一個存在的重產）。

## Step 9：寫 Markdown（10 章結構）

```
# <TICKER> 合理股價？Logistic S 曲線 DCF（v1.3）
## 執行摘要（給忙碌的主管）  # 核心結論表 + 管理啟示
## 三個重點
## 目錄（10 章）
## 1 為什麼需要 DCF
## 2 方法論：Logistic S 曲線 + DCF  # 公式 + FCF 路徑 + WACC
## 3 核心假設：Rf（明確期/TV 分開）、Beta、MRP、WACC、K 量綱、s  # 每個標來源，Rf 須標 rf_date 與期限
## 4 計算過程（7 Steps，每步附數字）
## 5 中國減項四情境（v1.1）
## 6 敏感性分析：K × WACC 矩陣
## 7 與市場共識 + 獨立 TAM 錨對照（v1.1）
## 8 表外風險：定性提醒（不給假精確金額）
## 9 限制與反思（模型盲點表）
## 10 結論與建議（三情境目標價表 + 合理價錨）
## 附錄：圖表清單 + 資料來源 + 免責聲明
```

## Step 10：Blogger HBR 風格（若要求發布）

載入 `load_skill("文書處理/Blogger MathJax 發文模板.md")`（公式）＋ `load_skill("內容營運/_共享_版面樣式.md")` 的自包含 `<style>` 規範，風格改為 **HBR 財經評論**：

- 置頂「執行摘要 + 三個重點」
- 每篇必帶自包含 `<style class="art-styles">` + `<div class="art-body">`
- 含公式 → 加 MathJax 開頭；公式用 `\( \)` 行內、`\[ \]` 顯示式
- 版面元件：`.data-cards`/`.stat`、`.key-points`、`.source-box`、`.disclaimer`、（v1.1）`.fix-box`（標本版修正項）
- 圖片：`blogger_manager.upload_image` 上傳 imgbb → `<figure><img><figcaption>`
- **發布規則（紅線）**：
  - 先 `list_posts` 查重；同主題既有文章 → `update_post`（保留 URL），**禁止 delete_post + create_post 重建**
  - 修改/修正/重新發 ≠ 刪除
  - 表格「基準行」可用 `<tr class="highlight-row">` 突顯
  - **（v1.1）多篇同步**：前篇＋補充篇兩篇，Rf/WACC/K 量綱/合理價/現價對照全篇一致；發布前兩篇 `get_post` 通查無殘留舊數（舊合理價、舊 WACC、舊 K 量綱）

---

# 常見錯誤防範（NVDA 案例學到，v1.3 收斂）

| 錯誤 | 正確做法（v1.3 單一口徑） |
|------|------|
| FCF ≈ 淨利（100%）或寫 98% | 用實際 FCF/淨利（80.5%）或輕資產 EBIT 路徑 |
| FCF 公式重複加營運資本變動 | FCF = 營業現金流 − CapEx |
| 主觀下調 WACC 到 9% | 用 CAPM 值，低值僅對照 |
| 人為成長率 35%→15% | Logistic S 曲線自然放緩 |
| Beta 沒來源 | 自行 OLS + 標窗口（5 年日頻對數）+ 95% CI + R² + beta_benchmark |
| **Rf 用過去 5 年平均（如 3.845%）** | **必須用當前公債最新殖利率，標日期** |
| Rf 亂寫 4.2%（說成中位數） | 主用對應年期最新殖利率，標日期與期限 |
| **Rf 全程用單一年期而不說明** | **明確期與 TV 分開：明確期對應年期、TV 主用 30 年；簡化單一 Rf 時主用 30 年並明寫簡化假設** |
| **Rf 轉對數寫 `ln(1+Rf)/T` 或 `/5`** | **`Rf_log = ln(1+Rf_annual)`，年化不用除；`/252`、`/12` 僅用於轉日/月單期** |
| **E(R_m) 用簡單平均** | **用對數 CAGR：`ln(終/起)/實際年數`，實際年數用起訖日計算，不寫死 5** |
| **MRP 一下固定 5.5%、一下動態，兩邊混用** | **主用動態 `E(R_m)_log - Rf_log`，固定 5.5% 僅對照，兩者皆存 capm_full.json** |
| **Beta 基準一下 SP500TR、一下 SPY** | **`beta_benchmark` 全篇唯一，首選 SP500TR，拿不到才用 SPY Adj Close 並註明** |
| **WACC 權重/稅率寫死 0.95/0.05/0.035/0.15** | **E/V、D/V、r_d、T 皆從財報/市場值計算並標來源** |
| **範例 ticker 寫 AAPL 卻套 NVDA** | **範例統一 NVDA** |
| **沿用 v1.1 舊 WACC 16.79% / 舊價格表而不重算** | **v1.3 改口徑後必須重算，以當次 capm_full.json / dcf_scenarios.json 為準** |
| **把「市場總量」當 K（量綱混用）** | **K＝NVDA 營收天花板＝市場×s（0.75）**，capture 分母＝加速器晶片市場 |
| K 只靠賣方共識 | 補獨立 TAM 錨（Dell'Oro/DCK/CEO）＋市價逆算 K，給公信力分級 |
| 中國減項只定性 | 財報有實數就建模四情境（正常/遞延 2 年/永久砍常態/永久砍高點）|
| 多篇結論打架 | 前篇＋補充篇全篇同步、發布前 get_post 通查無殘留舊數 |
| 存檔單位沒標（百億 vs 十億）| 存檔 JSON 必標量綱、重算前先用 K=基準值驗證對齊（<1%）|
| 硬寫 Microsoft JhengHei | 中文字型動態偵測（addfont 存在的字型檔＋get_name）|
| 假精確表外風險 $24.8B | 定性提醒，不給未驗證金額 |
| 喊「安全邊際充足 +42%」 | 給情境區間，誠實結論；前版結論被推翻要明寫「已修」 |
| GARCH 參數用 `params['alpha']` | 用 `params['alpha[1]']`、`params['beta[1]']` |
| 全歷史擬合外推 | 注意 regime 斷裂，錨定最近財年 |

---

# 輸出規格

- **研究檔**：`output/ResDATA/<TICKER>/<TICKER>-DCF-Corrected.md`（10 章，v1.3 加 Rf 期限分離、單一對數口徑）
- **圖表**：同目錄 5 張 PNG（中文字型動態偵測，檔名同 Step 8）
- **數據**：
  - `<ticker>_10y.json`（10 年營收）
  - `<ticker>_data.json`（財季數據 + FCF 轉換率）
  - `capm_full.json`（**v1.2 新增，v1.3 欄位收斂**：完整 CAPM 計算過程，含 Rf_explicit / Rf_tv、E(R_m)_log、β、beta_benchmark、r_e、WACC_tv / WACC_explicit、MRP 主用與對照、E/V、D/V、r_d、T 及各欄來源）
  - `logistic_params.json`（Logistic 參數）
  - `dcf_scenarios.json`（DCF 結果，含 wacc_explicit / wacc_tv）
- **清單**：`output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md`
- **Blogger**：（若要求）HBR 風格文章，含 MathJax、5 圖、update_post、多篇同步

# 免責

本技能產出為教育與研究用途，不構成投資建議。
