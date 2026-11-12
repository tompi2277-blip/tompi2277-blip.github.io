---
name: GARCH 波動率分析 v1.1
description: '執行金融時間序列波動率分析。包含：

  ADF 平穩性檢定、AR(1)-GJR-GARCH(1,1,1) 模型擬合（Student''s t 分佈）、槓桿效應判斷。

  數據來源支援 Yahoo Finance 直接抓取，或串接 get_stock_price 工具的本地數據。

  '
version: '1.1'
tools_required:
- run_garch
- get_stock_price
changelog:
- 'v1.1: 補報酬口徑定義（原版未定義報酬算法的隱性漏洞）：明確本技能為 **log return ×100**（`r_t = ln(Close_t/Close_{t-1})×100`，唯一實作 skills/scripts/garch_engine.py），並新增口徑紅線——與評分線（simple×100 pct＋扣Rf，fetch_risk_metrics.py）嚴禁同一輪混用'
- 'v1.0: 初始版本，建立標準化技能結構'
license: MIT
compatibility:
- opencode>=1.0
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
---


# GARCH 波動率分析

## 🚨 最高原則
1. **開口第一句**：在執行任何分析前，必須先說明分析目標（例：「我來分析台股的波動率。」）。
2. **統計嚴謹性**：必須包含 ADF 平穩性檢定，未通過則禁止強行建模。
3. **結果誠實**：模型未收斂時必須明確標註，禁止隱瞞。

## 可用工具

| 工具 | 用途 | 必要參數 |
|------|------|----------|
| `run_garch` | 執行 GARCH 分析，回傳完整 JSON 報告 | `ticker`, `start_date` |
| `get_stock_price` | 抓取本地歷史收盤價 | `symbol`, `days` |

---

# 執行流程

## 模式 A：直接從 Yahoo Finance 抓取（預設）

直接呼叫 `run_garch`，不需要 `prices_json`：

```
run_garch(
  ticker = "2330.TW",       # Yahoo Finance 代碼
  start_date = "2022-01-01" # 起始日期，建議至少 2 年以上
)
```

## 模式 B：使用 get_stock_price 的本地數據

當用戶已有本地數據，或 Yahoo Finance 抓取失敗時使用。

**步驟 1**：呼叫 `get_stock_price` 取得歷史價格

```
get_stock_price(symbol="2330.TW", days=500)
```

**步驟 2**：從回傳結果的 `history` 陣列，將格式轉換如下：
- 原始格式：`[{"date": "2024-10-04", "adj_close": 954.5}, ...]`
- **必須轉換為**：`[{"date": "2024-10-04", "Close": 954.5}, ...]`
- 即：將欄位名 `adj_close` 改為 `Close`（大寫 C）

**步驟 3**：將轉換後的陣列序列化為 JSON 字串，傳入 `run_garch`：

```
run_garch(
  ticker = "2330.TW",
  start_date = "2022-01-01",
  prices_json = '[{"date":"2024-10-04","Close":954.5},...]'
)
```

> ⚠️ 注意：`prices_json` 必須是**陣列格式**（`[...]`），不是物件格式（`{...}`）。
> `get_stock_price` 回傳的最外層 `status`、`symbol` 等欄位不需要傳入，只取 `history` 陣列內容。

---

# 回傳結果解讀

`run_garch` 回傳 JSON，解讀順序如下：

## 1. 先檢查 `status`

| status | 意義 | 處理方式 |
|--------|------|----------|
| `success` | 分析完成 | 繼續解讀結果 |
| `stationarity_failed` | ADF 檢定未通過 | 停止建模，向用戶說明 |
| `error` | 執行錯誤 | 回報 `error_message` |

## 2. ADF 平穩性檢定（`tests`）

```
adf_pvalue <= 0.05 → 資料平穩，可建模
adf_pvalue >  0.05 → 資料非平穩，停止，告知用戶
```

向用戶呈現：
- ADF 統計量與 p-value
- 1%、5%、10% 臨界值
- 平穩性結論

## 3. 模型參數（`model_results`）

依序呈現以下參數的 `coef`（係數）與 `pvalue`（顯著性）：

| 參數 | 意義 |
|------|------|
| μ (均值常數) | 報酬率平均水準 |
| φ (AR(1)係數) | 前一期報酬率影響 |
| ω (波動常數) | 基礎波動水準 |
| α (ARCH效應) | 短期衝擊對波動的影響 |
| γ (GJR非對稱/槓桿效應) | 利空消息的額外波動放大 |
| β (GARCH效應) | 波動率的持久性 |
| ν (t分佈自由度) | 厚尾程度，越小越厚尾 |

## 4. 槓桿效應（`leverage_effect`）

若 `exists == true`：
→ 特別標註：「**存在顯著的利空消息槓桿效應**：壞消息引發的波動大於好消息。」

## 5. 波動率持久性（`volatility_persistence`）

`value` 越接近 1 代表波動衝擊消散越慢：
- `> 0.99`：高度持久
- `0.95 ~ 0.99`：中度持久
- `< 0.95`：低度持久

---

# 護欄機制

## 報酬口徑（v1.1 起明確定義）

- **報酬定義＝log return ×100**：`r_t = ln(Close_t / Close_{t-1}) × 100`，唯一實作 `skills/scripts/garch_engine.py`（模式 A/B 皆經此路徑，價格來源為 Adj Close）
- 輸出的 μ/φ/ω/α/γ/β/ν 皆在此尺度：σ_t 單位為 pct（%），ν/α/γ/β 為量綱自由
- **口徑紅線**：本線（log×100，波動結構分析）與**評分線**（simple×100 pct＋扣 Rf 2%，`skills/scripts/fetch_risk_metrics.py`，產 `output/risk_metrics.json` 的 Alpha/Beta/Vol）**同一輪嚴禁混用數值**——兩線的 beta/vol 數值不同（實測同視窗 vol 差約 1.9%）。要 Alpha/Beta 評分一律走評分線；本技能只用於波動結構（槓桿效應、持久性）解讀

- **最小觀察值**：需至少 50 筆報酬率資料，建議 `start_date` 設定 2 年以上
- **ADF 未通過**：直接回報用戶，禁止強行建模
- **模型未收斂**：`model_diagnostics.converged == false` 時，需在結果中標註「模型可能未完全收斂，結果僅供參考」

---

## 🚫 嚴禁行為
- ❌ ADF 檢定未通過就強行建模
- ❌ 隱瞞模型未收斂的事實
- ❌ 使用少於 50 筆資料進行分析
- ❌ 未驗證數據格式就直接呼叫工具

---

## 📌 版本資訊
- **更新日期**：2026 年 11 月 12 日
- **版本號**：v1.1
- **主要變更**：補報酬口徑定義（log return ×100）與跨線混用紅線

---
