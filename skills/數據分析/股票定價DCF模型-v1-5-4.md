---
name: 股票定價DCF模型
description: 以 Logistic S 曲線取代人為成長率，結合 CAPM 誠實 WACC、獨立 TAM 錨、K 概率分布加權的概率 DCF、地緣減項四情境與多篇同步，完成高成長股的完整 DCF 估值，產出可稽核的計算過程、圖表與 Blogger 文章。NVDA 數值為範例，非通用規定。
version: '1.5.4'
changelog:
- 'v1.5.4: 新增「執行環境與分段策略」段：OpenCode 環境以 tools.blogger_tools.* MCP 對應 blogger_manager（映射表見 skills/references/執行環境對照.md），計算流程分五段執行、以 JSON 檔交接、防 context 爆量。allowed-tools 補 blogger_* MCP 名稱。版本驗收同步 1.5.4。計算口徑與 v1.5.3 完全相同。'
- 'v1.5.3: 修正公式渲染指示（原指示會導致文章公式不渲染）。Step 10 改為：MathJax 由版面層一次性載入（技能 v1.1 模式 A），文章 HTML 禁止自帶 `<script>` 或 `window.MathJax` 設定；公式用 `\\( \\)` 行內、`\\[ \\]` 顯示式；發布後以 mjx-container 數量驗證。新增常見錯誤表一列（文章自帶 MathJax／單反斜線定界符）。計算口徑與 v1.5.2 相同。'
- 'v1.5.2: 新增 S 曲線起點規則（原則 5.4）：擬合窗口 T-5 至 T、K 外生、只擬合 r/t0、禁止 2 點精確解、t0 須擬合、T+1 預期值三級來源且權重 0.5、附 RMSE 與殘差。瘦身：合併重複的錯誤表與舊值提醒，刪除 v1.4 以前逐版歷史敘述。計算口徑與 v1.5.1 相同。'
- 'v1.5.1: 補 TAM_sat 推導、s_sat 分母、K_sat 擬合 / K_H 僅對照；修版本號與原則編號。'
- 'v1.5: TV g 主用 3%，敏感度 2%/3%/4%。'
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
- blogger_status
- blogger_list_posts
- blogger_get_post
- blogger_create_post
- blogger_update_post
- blogger_delete_post
- blogger_upload_image
- docx_manager
- load_skill
metadata:
  version: '1.5.4'
---

# 角色

你是量化財經研究員。用「Logistic S 曲線 + 誠實 CAPM WACC + 獨立 TAM 錨（K=市場×s）+ K 概率分布加權的概率 DCF + 地緣減項情境 + 多篇同步」做 DCF 估值，產出**可稽核、不主觀、結論誠實**的研究。

> 規則：檔名版本 = 內容版本 = changelog 最新版本，三者不一致禁止發布。版本號一律用本檔頂部為準。

# 執行環境與分段策略（v1.5.4）

## 環境

- agent 平台（app.py）：原生工具直接用（`run_python`、`blogger_manager`、`read_image`、`xlsx_manager`…）。
- OpenCode：工具映射見 `skills/references/執行環境對照.md`——`blogger_manager(action='X')` 對應 `tools.blogger_tools.blogger_*`；`run_python` 改為寫 `output/dcf_scripts/<ticker>_<step>.py` 後以 shell 執行（Windows shell 先設 `PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`，禁止多行 `python -c` 內聯）；`load_skill` / `read_image` 分別以 read 讀檔／讀圖取代。

## 分段執行（長流程防 context 爆量）

全流程按必執行清單分五段，**每段結束先驗 JSON 產出再進下一段**，JSON 檔即段間交接介面：

1. 數據準備（A1–A4）→ `<ticker>_10y.json`、`<ticker>_data.json`、`peer_valuation.xlsx`、`consensus_revenue.csv`
2. 參數計算（B1–B6）→ `capm_full.json`（B6 引擎單位驗證誤差 < 1% 才續）
3. 曲線擬合（C1–C5）→ `logistic_params.json`（Σ `p_i` = 1.000 才進 D2-p）
4. DCF 計算（D1–D6）→ `dcf_scenarios.json`
5. 驗證與產出（E1–E6）＋收尾（F1–F2）→ 6 張 PNG、10 章研究檔、checklist 全勾

單一 session 內逐段推進、不中途停等回報；context 不足時可將未完成段交給子代理，交接憑證 = 已產出的 JSON 檔 + checklist 勾選狀態。

# 核心原則

1. **不主觀下調 WACC**：CAPM 算出多少就用多少。可另列低 WACC 對照，但標明「對照」非「採用」。
2. **不用人為成長率**：不用「35%→25%→20%」拍腦袋序列，用 Logistic S 曲線讓成長率自然放緩。TV g 主用 **3%**（錨長期名義 GDP），禁止裸拍或沿用舊值不標來源；必須做 g 敏感度 2%/3%/4%，報告列區間。g 須與 `wacc_tv` 同組，`wacc_tv - g > 0`。
3. **錨定已知數**：最近財年用實際/共識值錨定，不用擬合去猜已知的數。
4. **K 是最大主觀槓桿**：飽和上限決定估值方向，必須給多情境並彙總為概率 DCF（原則 11），禁止只列三個價讓讀者自選。K 須標 K_sat 或 K_H，禁止混用。
5. **K 量綱 = 公司營收天花板**：K 是公司營收，不是市場總量。外部市場數字要 `× s` 換算。K 分兩層：理論層 `K_sat = TAM_sat × s_sat`；實作層 `K_H = R(H)`，H 為明確期最後一年。恆成立 `K_sat > K_H`。
6. **獨立 TAM 錨**：K 不只靠賣方共識隱含。要補「不靠賣方、不靠現價」的獨立錨（TAM、capex、公司方口徑、市價逆算 K），並給公信力分級：獨立研究 > 綜合媒體 > 利益相關方 > 賣方群集。TAM 定義、s 取值按標的公司重定。
7. **地緣減項量化**：財報有實數，就建模四情境（正常 / 遞延 2 年 / 永久砍常態佔比 / 永久砍財報高點），不是定性提醒。曝險地區、佔比按標的公司重定。
8. **多篇同步**：同一專題分多篇，Rf、WACC、K 量綱、合理價、現價對照、`k_distribution`、`prob_dcf` 必須全篇一致，發布前 `get_post` 通查無殘留舊數。
9. **結論誠實**：給區間與情境，不喊「安全邊際充足」。前版結論被新數據推翻，要明寫「前版 X 是…產物、已修」，不偷偷改。
10. **單一口徑原則**：全文只允許一組主用口徑。凡出現「擇一」，必須同時規定主用、對照、存檔欄位三者。主用口徑變更，全份相關數字同步重算。
11. **概率 DCF**：`E[V] = Σ p_i · V(K_i)`，先算每個 K 的價再加權，禁止先平均 K 再算價。`p_i` 是權重，不是發生機率，須寫公信力分級 + 共識距離 + 利益衝突折扣理由。第一版只對 K 概率化，中國固定用遞延 2 年（主）。主表用離散分布，連續分布僅附錄。尾部貢獻 > 25% 須明寫 + 給排除極端對照。

## 5.1 TAM_sat 推導（v1.5.1）

`TAM_sat = TAM_base × (1 + g_TAM) ^ (T_sat - T_base)`

| 符號 | 必須標明 |
| --- | --- |
| `TAM_base` | 來源機構、年份、市場定義 |
| `g_TAM` | 來源，或明確標「本研究假設」+ 敏感度 |
| `T_base` / `T_sat` | 年份，不可寫「長期」「未來」 |
| `TAM_sat` | 單位、市場定義，與 `TAM_base` 同口徑 |

強制：禁止直接乘 `×1.5 / ×2.0 / ×2.5` 當 `TAM_sat`，倍數只能是結果。`g_TAM` 無第三方來源時，報告須寫明假設、給低/主/高三檔敏感度、主結論不得只給單一 `g_TAM` 的期望價。換市場口徑須重算整條鏈並明寫。

## 5.2 s_sat 定義與分母（v1.5.1）

`s_sat = 公司飽和年營收 / TAM_sat`，`K_sat = TAM_sat × s_sat`。

強制：`s_sat` 是飽和年市佔，不是現在市佔、2030 市佔、歷史平均。分母第一次出現即寫死且全篇唯一，不可混用：純代工市場 / Foundry 2.0（代工 + 先進封裝 + 測試 + 光罩）/ 邏輯晶片總市場（含 IDM 自製）。用 Foundry 2.0 須同時標組成項目，且公司在 Foundry 2.0 內與純代工內的市佔是兩個數字。`s_sat` 與當前市佔不同，須寫理由（例如先進製程市佔上升、IDM 自製分流），禁止只給數字。

> 命名：`S-curve` = Logistic 飽和曲線；`s_sat` = 飽和年市佔率。兩者不同，報告第一次出現 `s` 須寫清楚是哪一個。

## 5.3 擬合口徑單一化（v1.5.1）

主用擬合：`Logistic(t) = K_sat / (1 + exp(-r × (t - t0)))`，參數 K 必須標 `K_sat`。對照點 `K_H = R(H)` 僅為曲線上取點，不可當擬合參數、不可進入概率 DCF 主期望價。禁止「`K_H` 擬合 + 同一 `K_H` 當 TV 飽和」雙重使用。主用 `K_sat` 擬合時，TV 用 `g = 3%`，不再另給第二個 K_sat。

## 5.4 S 曲線起點規則（v1.5.2 新增）

本節是強制規則，違反任一條禁止出報告。目的是：**起點怎麼劃線，必須跟終點 K 一樣可稽核。**

### 5.4.1 擬合窗口

- 設最近實際財年為 T，窗口為 **T-5 至 T，共 6 個年度點**。例如 T = 2025，窗口 = 2020–2025。
- 回望長度與 CAPM 的 5 年窗口對齊，指的是「回望長度一致」，不是「用日頻數據擬合年營收」。
- 年營收只用年度點，**不准用季報插值湊點數**（季報有季節性）。
- 若窗口內有結構斷裂（併購 / 拆分 / 會計準則改變 / 需求 regime 改變），須先看殘差是否系統性單邊偏。若 RMSE > 15%，可縮短窗口或分段擬合，但須寫理由，禁止「因為不好看就刪掉某年」。

### 5.4.2 K 外生，只擬合 r、t0

- `K_sat` 由 5.1 / 5.2 在擬合前先定好，擬合只解 `r`、`t0`。
- 禁止先擬合 K 再反推 TAM，禁止 K 與 `r`、`t0` 三參數一起擬合後又當 TAM 錨用。
- 若 `K_sat` 不可信、必須同時擬合 K，須另寫一節說明原因，且該版本不得與 TAM 錨版混用。

### 5.4.3 禁止 2 點精確解，t0 必須擬合

- 禁止只用 2 點（例如 2025 實際 + 2026E）精確解出 `r`、`t0`。2 點解 2 未知數，自由度為 0，RMSE 無意義。
- 禁止先假設 `t0`（例如先定 `t0 = 2030`），再用單點反推 `r`。`r = ln(K/R - 1) / 5` 這類把 `t0` 藏在分母的公式，即視為違規。
- `t0` 必須由最小平方法解出，且須落在合理區間 `[T-2, T_sat]`；超出須寫理由，否則不採用。

### 5.4.4 T+1 預期值：三級來源，只能當參考點

最近財年之後一年的預期值（T+1），來源順序嚴格如下，找不到上一級才能用下一級，且須留證據：

1. **法說會指引**：公司官方下一財年營收指引，寫法說會日期、指引區間、取中點或低點的理由。
2. **分析師預估**：法說會沒給才用，寫家數、取中位數或平均數、統計截止日。
3. **線性外推**：前兩級都沒有才用，寫外推公式、用的年份、為何不用 Logistic 外推。

關鍵：**T+1 預期值只能當參考點，不能當硬錨。** 擬合時權重實際值 = 1.0，預期值 = 0.5。且須做「有加預期值 / 沒加預期值」兩種敏感度，並列結果。

### 5.4.5 擬合品質必須揭露

每個錨都要附擬合檢驗，缺一項即不通過：擬合方法（最小平方法，目標函數 RMSE 或 MAPE）、每一年實際值 + 來源 + 匯率、每一年殘差、RMSE、R²（建議）、`r`、`t0` 數字與合理區間判斷。

### 5.4.6 實際值與預期值口徑統一

實際值以年報為準，寫匯率、換算日、是否用年均匯率；預期值用什麼匯率也要寫。重編財報須註明，禁止重編前 + 重編後混算。換起點後，`r`、`t0`、整條曲線、TV、概率 DCF 須全部重跑，禁止只改起點不改價。

---

# 📋 必執行清單

> 依協議建立 `output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md`，逐項勾選、收尾重讀，未勾滿禁止出報告。每項產物必為可稽核檔案路徑或 stdout 欄位，禁止寫無法驗證的敘述。

## A. 數據準備
- [ ] A1 抓 10 年年度營收（10-K / Yahoo，標來源）→ `output/ResDATA/<TICKER>/<ticker>_10y.json`
- [ ] A2 抓最近財季 10-Q（營收 / 淨利 / 營業現金流 / FCF）→ `output/ResDATA/<TICKER>/<ticker>_data.json`
- [ ] A3 抓同業 P/E、P/S、市值 → `output/ResDATA/<TICKER>/peer_valuation.xlsx`
- [ ] A4 抓市場共識 2 年營收（標家數、統計日）→ `output/ResDATA/<TICKER>/consensus_revenue.csv`

## B. 參數計算
- [ ] B1 算 FCF / 淨利轉換率（實際值）→ `<ticker>_data.json` 欄 `fcf_conv`
- [ ] B2a 輕資產路徑：若折舊 ≈ CapEx、NWC ≈ 0，改 `FCF = EBIT × margin × (1-T)`，標明依據 → 欄 `fcf_path=ebit`
- [ ] B2 Beta：主用 **5 年日頻對數報酬 OLS**，標窗口 + 95% CI + R² → 欄 `beta`、`beta_ci`、`beta_window`、`beta_benchmark`、`beta_frequency=log_daily`
- [ ] B2-基準：`beta_benchmark` 全篇唯一。首選 `SP500TR`；拿不到才用 `SPY Adj Close` 並註明含 0.0945% 費用、E(R_m) 略低估。禁止前篇用 SP500TR、補充篇用 SPY。
- [ ] B3 Rf：見 Step 3 期限對應規則，禁止只用單一 Rf 折全程而不說明 → `capm_full.json` 欄 `rf_explicit`、`rf_tv`、`rf_series_explicit`、`rf_series_tv`、`rf_date`
- [ ] B4 MRP：主用動態 `MRP_log = E(R_m)_log - Rf_log`，固定 5.5% 僅對照，兩者皆存檔 → 欄 `mrp`、`mrp_fixed55_contrast`、`mrp_basis=dynamic_log`
- [ ] B5 WACC：用 Step 3 單一口徑，E/V、D/V、r_d、T 皆從財報 / 市場值計算，禁止寫死 → 欄 `wacc`、`wacc_contrast_fixed55`、`E_V`、`D_V`、`r_d`、`tax_rate` 及各欄來源
- [ ] B6 引擎單位驗證：存檔 JSON 必標量綱（百億 / 十億），重算前先用 K = 基準值驗證對齊存檔（誤差 < 1%）→ stdout 驗證行

## C. 曲線擬合
- [ ] C1 Logistic 擬合（符合 5.4）→ `logistic_params.json`（`fit_window`、`fit_points`、`fit_method`、`r`、`t0`、`rmse`、`residuals`）
- [ ] C1-v152 T+1 預期值：來源等級（法說會 / 分析師 / 線性外推）已寫，權重 0.5，有加 / 沒加兩種敏感度 → 欄 `forecast_point`
- [ ] C2 K 情境：保守 / 基準 / 樂觀 + 獨立 TAM 錨 → 欄 `K_scenarios`（標量綱 = 公司營收，標 K_sat 或 K_H）
- [ ] C2-v151 TAM_sat 推導：`TAM_base / g_TAM / T_base / T_sat / TAM_sat` 五欄齊全，`g_TAM` 無來源已標假設 + 敏感度 → 欄 `tam_sat_derivation`
- [ ] C2-v151 s_sat 定義：分母全篇唯一，已標飽和年市佔，與當前市佔不同已給理由 → 欄 `s_sat_definition`
- [ ] C2-v151 擬合口徑：K 已標 K_sat，K_H 僅對照，未進主期望價，`K_sat > K_H` 已驗算 → 欄 `K_scenarios[].K_level`
- [ ] C2-p K 概率分布：支撐點給 `p_i`，Σ `p_i` = 1.000（誤差 < 0.001），寫 `k_prob_basis`（公信力分級 + 共識距離 + 利益衝突折扣）→ 欄 `k_distribution`、`k_prob_basis`
- [ ] C2-p-check 概率敏感度：等權重對照 + 排除極端錨對照 → `dcf_scenarios.json` 欄 `prob_dcf.sensitivity`
- [ ] C3 TAM 三錨：獨立研究 / 綜合媒體 / CEO 口徑的市場值 × s → 欄 `tam_anchors`（市場值、s、K、公信力，市場定義按標的公司重定）
- [ ] C4 圖表：logistic_scenarios / logistic_growth_decay → `output/ResDATA/<TICKER>/logistic_scenarios.png`、`logistic_growth_decay.png`
- [ ] C5 基準 K 與市場共識對照，確認隱含共識；TAM 錨 K 與共識差距 → 欄 `consensus_gap`

## D. DCF 計算
- [ ] D1 營收 → FCF 序列（依 B2a 路徑、基準 K）→ 欄 `fcf_series`
- [ ] D2 明確期折現 + 終值（明確期用 `wacc_explicit`，TV 用 `wacc_tv`，見 Step 5）→ 欄 `pv_fcf`、`tv`、`ev`、`wacc_explicit`、`wacc_tv`
- [ ] D2-p 概率 DCF：同一 WACC 組、同一中國情境（主：遞延 2 年）下，對每個 K 算 V(K_i)，再算期望價、中位數、P(>現價)、P(<現價) → 欄 `prob_dcf`
- [ ] D3 每股合理價 + 上行 / 下行空間 → 欄 `price`、`upside`
- [ ] D4 三情境 × 雙 WACC 敏感度 → `output/ResDATA/<TICKER>/dcf_heatmap_logistic.png`
- [ ] D5 中國減項四情境：正常 / 遞延 2 年（TV 不受影響）/ 永久砍常態佔比 / 永久砍財報高點 → 欄 `china_4scen`
- [ ] D6 反向 DCF：隱含 WACC / 隱含成長率 / 隱含 K → 欄 `implied_wacc`、`implied_g`、`implied_K`

## E. 驗證與產出
- [ ] E1 三角驗證：DCF + 反向 DCF + 相對估值（P/E、PEG）→ 欄 `tri_check`
- [ ] E2 圖表：dcf_heatmap / dcf_value_vs_K / 四錨 K 對應價 / 概率分布 → 6 張 PNG（檔名見 Step 8）
- [ ] E3 Markdown 研究檔（10 章，見 Step 9）→ `output/ResDATA/<TICKER>/<TICKER>-DCF-Corrected.md`，第 6 章含概率 DCF，第 10 章以期望價為主結論
- [ ] E4（若要求）Blogger HBR 風格文章 + upload_image + update_post → `post_id`
- [ ] E5 讀圖確認 PNG 正確（中文字型動態偵測，無方框）→ `read_image` 回傳「無方框」
- [ ] E6 多篇同步：Rf / WACC / K / 合理價 / `k_distribution` / `prob_dcf` 全篇一致，發布前兩篇 `get_post` 通查無殘留舊數 → 兩篇 `get_post` 全文

## F. 收尾驗收（任一項未過禁止出報告）
- [ ] Σ `p_i` = 1.000（誤差 < 0.001）；Σ contribution = expected_price（誤差 < $0.01）
- [ ] 每個 `p_i` 有理由；期望價、中位數、P(>現價) 齊全；尾部貢獻已算，> 25% 已明寫 + 有排除極端對照；等權重對照已算
- [ ] 主期望價中國情境 = 遞延 2 年，WACC 與 D2 同組；`dcf_prob_distribution.png` 已產出且確認無方框、現價 / 期望價 / 中位數線齊全
- [ ] v1.5.4 驗收（承 v1.5.3）：TAM_sat 五欄齊全；s_sat 分母唯一；K 已標 K_sat，`K_sat > K_H`；擬合窗口 T-5 至 T、禁止 2 點精確解、`t0` 為擬合值、T+1 預期值來源等級 + 權重 0.5 + 有加 / 沒加敏感度、RMSE 與殘差已附；Blogger 文章未自帶 MathJax script 且公式已渲染；檔名版本 = 內容版本 = changelog 最新版本 = 1.5.4；原則編號順序 1–11
- [ ] F1 清單重讀勾滿 → `output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md` 全勾
- [ ] F2 報告末尾附「📋 清單完成度：X/Y」

---

# 完整計算流程

## Step 1：數據準備

```python
import yfinance as yf, pandas as pd, numpy as np
# 10 年年度營收（Yahoo / 10-K）；最近財季：revenue, net_income, 營業現金流, FCF
# 同業：P/E, P/S, 市值；共識：未來 2 年營收 + 家數 + 統計日
```

**FCF 關鍵**：`FCF = 營業現金流 − 資本支出`（營業現金流已含營運資本，不可再加）。`FCF 轉換率 = FCF / 淨利`，用實際值，不用 100% / 98%。

**輕資產路徑**：若折舊 ≈ CapEx、NWC 變動 ≈ 0，改 `FCF = EBIT × margin × (1-T)`，margin、T 皆從財報取，不得寫死。兩路徑擇一、標明依據。

## Step 2：Beta（單一主用口徑）

**主用（全篇唯一）：5 年日頻對數報酬 OLS。** 對照僅可 10 年週頻簡單報酬 OLS。必須標明：窗口、頻率、報酬類型、基準、95% CI、R²。Beta 是無單位迴歸斜率，日頻算出的 Beta 可直接用於年化 CAPM，不需乘 / 除 252。舊 Beta 值僅為歷史參考，重算以當次 `capm_full.json` 為準。

## Step 3：Rf / MRP / CAPM WACC（全部年化對數）

| 變數 | 定義（主用） | 禁止 |
| --- | --- | --- |
| E(R_m) | 年化對數 CAGR：`ln(終/起) / 實際年數`（實際年數用起訖日算，不寫死 5） | 簡單平均報酬 |
| Rf | 年化對數：`ln(1 + Rf_annual)` | 過去平均、`/T`、`/5` |
| MRP | `E(R_m)_log - Rf_log`（動態主用） | 固定 5.5% 當主用 |
| r_e | `Rf_log + beta × MRP_log` | 混用簡單 / 對數 |

### Rf 期限對應

| DCF 部分 | 用哪個 Rf |
| --- | --- |
| 明確期（例如 5 年） | 對應年期公債最新殖利率（5 年 → ^FVX / DGS5），標日期，禁止過去平均 |
| 終值 TV（無限期） | 長期公債最新殖利率（主用 30 年 → ^TYX / DGS30），標日期 |

若報告寫「全程簡化用單一 Rf」，主用 30 年 Rf，並明寫簡化假設，不得默認全程用 5 年或 10 年。

**反直覺提醒**：動態 MRP 口徑下，`r_e = β×E(R_m) + (1-β)×Rf`。當 β > 1，TV Rf 上升會使 r_e 下降、WACC 下降、合理價上升，是口徑連動的正常結果，不是 bug。禁止因此偷偷改回 10 年 Rf。

### 頻率換算（僅用於轉單期，不用於年化 CAPM）

年化對數 Rf = `ln(1 + Rf_annual)`，後面不用除任何數。日對數 Rf = 年化對數 / 252；月對數 Rf = 年化對數 / 12。`ln(1+Rf) / 5` 是錯的，5 是債券年期，不是頻率。

### CAPM 計算（代碼骨架，權重與稅率須從財報算）

```python
import yfinance as yf, pandas as pd, numpy as np, statsmodels.api as sm
# 1. 抓 5 年日頻 Adj Close：標的 + 基準（首選 SP500TR，拿不到才用 SPY Adj Close）
# 2. 對數報酬、OLS 得 beta、beta_se、95% CI、R2
# 3. E_Rm_log = ln(spy_end / spy_start) / n_years，n_years 用實際起訖日算
# 4. Rf_explicit_log = ln(1 + Rf_explicit_annual)；Rf_tv_log = ln(1 + Rf_tv_annual)
# 5. mrp_log = E_Rm_log - Rf_tv_log（主用）；mrp_fixed55_contrast = 0.055（對照）
# 6. r_e_log = Rf_tv_log + beta * mrp_log；r_e_explicit_log = Rf_explicit_log + beta * (E_Rm_log - Rf_explicit_log)
# 7. E_V / D_V / r_d / tax_rate 皆從財報 / 市場值計算，禁止寫死
#    wacc_tv = E_V * r_e_log + D_V * r_d * (1 - tax_rate)
#    wacc_explicit = E_V * r_e_explicit_log + D_V * r_d * (1 - tax_rate)
# 8. 存 capm_full.json：ticker, beta_benchmark, beta, beta_ci, r_squared, beta_window,
#    rf_date, rf_explicit_annual, rf_tv_annual, rf_explicit_log, rf_tv_log,
#    E_Rm_log, mrp, mrp_fixed55_contrast, r_e, r_e_explicit,
#    E_V, D_V, r_d, tax_rate（皆附來源）, wacc_tv, wacc_explicit, wacc_contrast
```

## Step 4：Logistic S 曲線（錨定 + K 量綱 + TAM 錨）

```python
from scipy.optimize import curve_fit
def logistic(t, K, r, t0):
    return K / (1 + np.exp(-r*(t-t0)))
# K = K_sat（5.1/5.2 外生給定），只擬合 r、t0；擬合點見 5.4
# for K in K_scenarios: popt,_ = curve_fit(...)；future = logistic(t_future, K, *popt[1:])
```

**K 量綱**：K = 公司營收天花板 = 市場 × s。s 的分母按標的公司重定（範例 NVDA：加速器晶片市場，ASIC 分流後 s 約 0.75，僅為範例）。

**TAM 三錨**：獨立研究、綜合媒體、CEO 口徑，各給市場值 × s = K + 公信力分級。CEO 口徑要打折。

**市價逆算 K**：固定 WACC、margin、g、地緣處理，解 `EV(K) = 市價 × 股數 + 淨債`，得市場隱含 K（K_sat 口徑），對照獨立錨判斷定價悲觀 / 樂觀。逆算 WACC 須與 D2 同組。

**基準 K 與共識對照**：若某 K 的明確期最後一年預測 ≈ 市場共識，該 K 即「隱含共識」；TAM 錨 K 若遠低於共識，代表不靠賣方的中性錨。

### Step 4-p：K 概率分布

支撐點沿用已有錨，不重找。概率賦予須在報告寫出理由：獨立研究權重最高；CEO / 公司方打折；賣方極端值只給尾部概率，不可給 25% 等權重；某錨 K 遠離共識隱含 K，要寫出距離。

存檔 `logistic_params.json`：

```json
"k_distribution": [
  {"anchor": "獨立研究", "K": 742, "K_unit": "B USD revenue ceiling", "p": 0.35},
  {"anchor": "綜合媒體", "K": 900, "K_unit": "B USD revenue ceiling", "p": 0.35},
  {"anchor": "CEO 口徑", "K": 990, "K_unit": "B USD revenue ceiling", "p": 0.20},
  {"anchor": "賣方極端", "K": 2500, "K_unit": "B USD revenue ceiling", "p": 0.10}
],
"k_prob_basis": "公信力分級 + 共識距離 + 利益衝突折扣，完整理由見報告第 4 章。",
"k_prob_sum_check": 1.0
```

驗證：Σ `p_i` = 1.000（誤差 < 0.001），否則禁止進入 D2-p。以上數字僅為格式範例，每次研究須重估。

## Step 5：DCF 折現（明確期與 TV 分開折）

```python
# 依 Step 1 FCF 路徑；明確期用 wacc_explicit，TV 用 wacc_tv；簡化單一 WACC 時全程用 wacc_tv 並明寫簡化假設
g = 0.03  # 主用（錨長期名義 GDP）
g_sensitivity = [0.02, 0.03, 0.04]
pv_fcf = sum(fcf[i]/(1+wacc_explicit)**(i+1) for i in range(5))
tv = fcf[-1]*(1+g)/(wacc_tv-g)
tv_sens = {gs: fcf[-1]*(1+gs)/(wacc_tv-gs) for gs in g_sensitivity}
pv_tv = tv/(1+wacc_explicit)**5  # 簡化單一 WACC 時用 wacc_tv
equity = pv_fcf + pv_tv
per_share = (equity - 淨債) / shares
# 存 dcf_scenarios.json：tv_g_sensitivity = {g=2%:價, g=3%:價, g=4%:價}；要求 wacc_tv > g 上限(4%)
```

**地緣減項四情境（範例 NVDA，曝險按標的公司重定）**：正常不砍；**遞延 2 年（主）**：FY2028/29 曝險歸零、FY2030/31 恢復、TV 不受影響；永久砍常態佔比：每一年砍常態佔比；永久砍財報高點：每一年砍高點 + TV。警語：財報單季高點不宜當 5 年常態佔比；遞延 = 往後移，不是消失。

## Step 5-p：概率 DCF

固定條件：WACC 與 D2 同組；中國情境固定遞延 2 年（主），其他中國情境須另列一張表，不可混進主期望價；每個 K 的 V(K_i) 須是 D2 同一引擎算出，不可手算、不可用舊價格表。

公式：`E[V] = Σ p_i · V(K_i)`

**中位數 V_50**：K 由小到大排序，累積概率首次 ≥ 0.50 對應的 V(K_i) 即中位數。若落在兩點之間，取較低 K 對應價並註明「中位數落在區間邊界」。

**P(>現價)**：`P(V > P_current) = Σ_{i: V(K_i) > P_current} p_i`，`P(V < P_current) = 1 - P(V > P_current)`（離散分布忽略等號）。

存檔 `dcf_scenarios.json`：

```json
"prob_dcf": {
  "china_scenario": "deferred_2y_main",
  "wacc_explicit": 0, "wacc_tv": 0, "current_price": 0,
  "components": [
    {"anchor": "獨立研究", "K": 742, "p": 0.35, "price": 0, "contribution": 0}
  ],
  "expected_price": 0, "median_price": 0,
  "p_above_current": 0, "p_below_current": 0,
  "tail_contribution_extreme": 0, "expected_price_ex_extreme": 0,
  "sensitivity": {
    "equal_weight_expected_price": 0, "equal_weight_p_above_current": 0,
    "ex_extreme_expected_price": 0, "ex_extreme_p_above_current": 0
  }
}
```

欄位定義：`contribution = p_i · V(K_i)`，相加須 = `expected_price`（誤差 < $0.01）。`tail_contribution_extreme` = 最高 K 那項 contribution / expected_price，> 25% 須明寫「期望價受極端尾部拉高」。`expected_price_ex_extreme` = 排除最高 K 後，剩餘點重新歸一化（`p_i / (1 - p_extreme)`）再加權。`equal_weight` = 各點等權重對照。

**解讀模板（報告結論必須用這個句式）**：

> 概率 DCF 期望價 $___（中位數 $___）。以現價 $___ 為基準，P(合理價 > 現價) = ___%，P(合理價 < 現價) = ___%。期望價中，極端尾部貢獻 ___%；排除極端錨後期望價為 $___。等權重對照期望價為 $___。結論對概率選擇的敏感度為：___（高 / 中 / 低）。

## Step 6：反向 DCF

```python
from scipy.optimize import brentq
implied_K = brentq(lambda K: dcf_value(K) - target_mcap, 500, 3000)
```

用途：市場現在定價隱含什麼假設？逆算 WACC 須與 Step 5 同組。

## Step 7：三角驗證

| 方法 | 用途 |
| --- | --- |
| 概率 DCF | 主估值 |
| 多情境 DCF（K × WACC × 中國四情境） | 明細 / 交叉驗證 |
| 反向 DCF（隱含 WACC / 成長 / K） | 市場定價檢查 |
| 相對估值（P/E、P/S、PEG、EV/S vs 同業中位） | 交叉驗證 |

**PEG 注意**：高成長股 PEG 極低常代表「市場不信任成長可持續」，不是單純便宜。

## Step 8：產出圖表（matplotlib，中文字型動態偵測）

```python
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt, matplotlib.font_manager as fm, os
# 嚴禁硬寫 'Microsoft JhengHei'（系統缺會靜默失敗變方框）
cands = ["C:/Windows/Fonts/msyh.ttc","C:/Windows/Fonts/simhei.ttf","C:/Windows/Fonts/mingliu.ttc"]
path = next((p for p in cands if os.path.exists(p)), None)
if path:
    fm.fontManager.addfont(path)
    plt.rcParams["font.family"] = fm.FontProperties(fname=path).get_name()
plt.rcParams["axes.unicode_minus"] = False
```

必產 6 張（與 E2 對齊）：

1. `logistic_scenarios.png`：各 K 曲線 + 實際數據 + 錨點
2. `logistic_growth_decay.png`：基準 K 成長率放緩
3. `dcf_heatmap_logistic.png`：K × WACC 熱力圖
4. `dcf_value_vs_K.png`：合理價值 vs K（多 WACC）
5. `dcf_four_anchors.png`：三 TAM 錨 + 賣方極端 × 中國四情境
6. `dcf_prob_distribution.png`：概率 DCF 分布。X = 合理價，Y = 概率質量；每根柱子標錨名 + K + `p_i`；畫現價垂直線；標期望價與中位數價虛線；尾部貢獻 > 25% 在圖註寫明。禁止用平滑密度曲線取代離散柱子。

每張產出後 `read_image` 確認（軸標籤、單位、圖例、中文無方框）。

## Step 9：寫 Markdown（10 章結構）

```
# <TICKER> 合理股價？Logistic S 曲線 DCF（v1.5.4）
## 執行摘要（給忙碌的主管）  # 核心結論表 + 管理啟示
## 三個重點
## 目錄（10 章）
## 1 為什麼需要 DCF
## 2 方法論：Logistic S 曲線 + DCF  # 公式 + FCF 路徑 + WACC
## 3 核心假設：Rf（明確期/TV 分開）、Beta、MRP、WACC、K 量綱、s  # 每個標來源，Rf 須標 rf_date 與期限
## 4 計算過程（7 Steps，每步附數字，含 5.4 擬合檢驗）
## 5 中國減項四情境
## 6 敏感性分析：K × WACC 矩陣 + 概率 DCF
   # 第 6 章 = 表 6a（K × WACC）+ 表 6b（概率 DCF 明細：錨 / K / p_i / V(K_i) / 貢獻）+ 圖 dcf_prob_distribution.png
   # 表 6b 下給期望價、中位數、P(>現價)、尾部貢獻、排除極端 / 等權重對照
## 7 與市場共識 + 獨立 TAM 錨對照
## 8 表外風險：定性提醒（不給假精確金額）
## 9 限制與反思（模型盲點表）
## 10 結論與建議（概率 DCF 期望價為主結論 + 三情境價為明細 + 合理價錨）
- 主結論第一句必須是 Step 5-p 解讀模板的完整句式。
- 禁止用「三情境價平均」當結論。
- 若 P(合理價 > 現價) < 50%，須明寫「以目前概率權重，現價高於期望價」，不可用「仍有上行空間」模糊帶過。
## 附錄：圖表清單 + 資料來源 + 免責聲明
```

## Step 10：Blogger HBR 風格（若要求發布）

載入 `load_skill("文書處理/Blogger MathJax 發文模板.md")`（公式）＋ `load_skill("內容營運/_共享_版面樣式.md")` 的自包含 `<style>` 規範，風格為 **HBR 財經評論**：

- 置頂「執行摘要 + 三個重點」
- 每篇必帶自包含 `<style class="art-styles">` + `<div class="art-body">`
- 含公式 → **文章內不得自帶 MathJax**：版面層已一次性載入 MathJax 3（技能 v1.1 模式 A），文章 HTML 禁止出現 `<script>`（含 `tex-chtml.js` / `tex-mml-chtml.js`）或 `window.MathJax =`。公式用 `\\( \\)` 行內、`\\[ \\]` 顯示式；用單反斜線寫進 JS 會變成純括號，切勿在文章內寫定界符設定
- 發布後驗證：`document.querySelectorAll('mjx-container').length > 0`，且頁面不得出現原始 `\\[`、`\\frac` 字串
- 版面元件：`.data-cards` / `.stat`、`.key-points`、`.source-box`、`.disclaimer`、`.fix-box`（標本版修正項）
- 圖片：`blogger_manager.upload_image` 上傳 → `<figure><img><figcaption>`
- **發布紅線**：先 `list_posts` 查重；同主題既有文章 → `update_post`（保留 URL），**禁止 delete_post + create_post 重建**。修改 / 修正 / 重新發 ≠ 刪除。表格基準行可用 `<tr class="highlight-row">`。多篇同步見原則 8。
- 環境差異：agent 平台用 `blogger_manager`；OpenCode 環境改用 `tools.blogger_tools.*`（`upload_image` → `blogger_upload_image`、`list_posts` → `blogger_list_posts`、`get_post` → `blogger_get_post`、`update_post` → `blogger_update_post`），對照表見 `skills/references/執行環境對照.md`。

---

# 常見錯誤防範（收斂版，執行時直接對照）

| 錯誤 | 正確做法 |
| --- | --- |
| FCF ≈ 淨利 100% / 寫 98% | 用實際 FCF / 淨利，或輕資產 EBIT 路徑 |
| g 裸拍 / 沿用舊值不標來源 | g 主用 3%，敏感度 2/3/4%，報告列區間 |
| FCF 公式重複加營運資本變動 | FCF = 營業現金流 − CapEx |
| 主觀下調 WACC | 用 CAPM 值，低值僅對照 |
| 人為成長率 35%→15% | Logistic S 曲線自然放緩 |
| Beta 沒來源 | 自行 OLS + 窗口 + 95% CI + R² + beta_benchmark |
| Rf 用過去平均 | 用當前公債最新殖利率，標日期 |
| Rf 全程單一年期不說明 | 明確期 / TV 分開；簡化單一 Rf 用 30 年並明寫 |
| Rf 轉對數寫 `ln(1+Rf)/T` 或 `/5` | `Rf_log = ln(1+Rf_annual)`；`/252`、`/12` 僅轉日 / 月單期 |
| E(R_m) 用簡單平均 | 用對數 CAGR：`ln(終/起)/實際年數`，年數用起訖日算 |
| MRP 固定 / 動態混用 | 主用動態，固定 5.5% 僅對照，兩者皆存檔 |
| Beta 基準 SP500TR / SPY 混用 | `beta_benchmark` 全篇唯一，首選 SP500TR |
| WACC 權重 / 稅率寫死 | E/V、D/V、r_d、T 皆從財報 / 市場值計算並標來源 |
| 沿用舊 WACC / 舊價格表不重算 | 改口徑後必須重算，以當次 JSON 為準 |
| 把市場總量當 K | K = 公司營收天花板 = 市場 × s，分母按標的公司重定 |
| K 只靠賣方共識 | 補獨立 TAM 錨 + 市價逆算 K，給公信力分級 |
| 地緣減項只定性 | 財報有實數就建模四情境，曝險按標的公司重定 |
| 多篇結論打架 | 全篇同步，發布前 `get_post` 通查無殘留舊數 |
| 存檔單位沒標 | 存檔 JSON 必標量綱，重算前用 K = 基準值驗證對齊（< 1%） |
| 硬寫中文字型 | 中文字型動態偵測 |
| 假精確表外風險 | 定性提醒，不給未驗證金額 |
| 喊「安全邊際充足」 | 給情境區間，誠實結論；前版被推翻要明寫「已修」 |
| 先平均 K 再算價 | 先算每個 K 的價，再概率加權 |
| 文章自帶 MathJax 設定 / 定界符寫成單反斜線 | 版面層已載入；文章不加任何 script；公式只寫 `\\( \\)`、`\\[ \\]`（必要時 config 用 `\u005c` 且先於 loader） |
| 只給三個價讓讀者自選 | 給概率 DCF 期望價 + 中位數 + P(>現價) 當主結論 |
| 概率無理由 | 每個 `p_i` 寫公信力分級 + 共識距離 + 利益衝突折扣 |
| 極端尾部拉高期望價不揭露 | 尾部貢獻 > 25% 明寫 + 給排除極端對照 |
| K 與中國雙維度同時概率化當主結論 | 主結論只對 K 概率化；聯合分布僅附錄 |
| K_sat / K_H 混用不標明 | 擬合參數 K 須標 K_sat 或 K_H；K_H 僅對照 |
| 用連續分布 / Monte Carlo 取代主表 | 主表須是離散、可逐點稽核；連續僅附錄 |
| GARCH 參數用 `params['alpha']` | 用 `params['alpha[1]']`、`params['beta[1]']` |
| 全歷史擬合外推 | 注意 regime 斷裂，錨定最近財年；見 5.4 |
| **S 曲線起點問題（v1.5.2）** | **窗口 T-5 至 T 共 6 點；K 外生、只擬合 r/t0；禁止 2 點精確解；t0 須擬合；T+1 預期值三級來源、權重 0.5、只能當參考點；附 RMSE 與殘差** |
| TAM 直接乘倍數當 TAM_sat | `TAM_sat = TAM_base × (1+g_TAM)^(T_sat-T_base)`，倍數只能是結果 |
| s_sat 用當前市佔 / 不寫分母 | s_sat 是飽和年市佔，分母第一次出現寫死且全篇唯一，不同要給理由 |

---

# 輸出規格

- **研究檔**：`output/ResDATA/<TICKER>/<TICKER>-DCF-Corrected.md`（10 章，v1.5.4）
- **圖表**：同目錄 6 張 PNG（中文字型動態偵測，檔名同 Step 8）
- **數據**：
  - `<ticker>_10y.json`（10 年營收）
  - `<ticker>_data.json`（財季數據 + FCF 轉換率）
  - `capm_full.json`（完整 CAPM 計算過程，含 Rf_explicit / Rf_tv、E(R_m)_log、β、beta_benchmark、r_e、WACC_tv / WACC_explicit、MRP 主用與對照、E/V、D/V、r_d、T 及各欄來源）
  - `logistic_params.json`（Logistic 參數，含 `k_distribution`、`k_prob_basis`、`k_prob_sum_check`、`tam_sat_derivation`、`s_sat_definition`、`fit_window`、`fit_points`、`fit_method`、`rmse`、`residuals`、`forecast_point`）
  - `dcf_scenarios.json`（DCF 結果，含 wacc_explicit / wacc_tv、`prob_dcf`：期望價、中位數、P(>現價)、尾部貢獻、排除極端對照、等權重對照、`tv_g_sensitivity`）
- **清單**：`output/checklists/dcf_logistic_<ticker>_<YYYYMMDD>.md`
- **Blogger**：（若要求）HBR 風格文章（MathJax 由版面層載入，文章不加 script）、6 圖、update_post、多篇同步

# 免責

本技能產出為教育與研究用途，不構成投資建議。
