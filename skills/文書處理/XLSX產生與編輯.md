---
name: XLSX 產生與編輯 v1.0
description: "處理 Excel 文件。支援建立、讀取、編輯、公式套用、樞紐分析與數據清洗。觸發關鍵字: .xlsx、.xlsm、.xltx、.csv、.tsv、Excel、試算表、公式、樞紐分析、pivot、數據清洗、重新計算。"
changelog:
- 'v1.0: 初始版本，建立標準化技能結構'
license: MIT
compatibility:
- opencode>=1.0
allowed-tools:
- read
- write
- bash
- pdf_manager
- docx_manager
- pptx_manager
- xlsx_manager
- run_python
- file_manager
- save_memory
- load_memory
metadata:
  version: '1.0'
version: '1.0'

---


# XLSX 產生與進階編輯技能

## 🚨 最高原則
1. **開口第一句**：在執行任何操作前，必須先說明目標（例：「我來幫你處理 Excel 文件。」）。
2. **路徑規範**：所有產出檔案必須存放在 `output/` 目錄。
3. **數據驗證**：處理大量數據前，必須先執行 `clean` 確保數據品質。

當你需要處理 Excel 文件、進行複雜公式運算、樞紐分析（Pivot Table）或大規模數據清洗時，請遵循以下規範。

## 1. 核心工具：`xlsx_manager`
這是處理 Excel 的專門工具，其功能優於傳統的 `excel_export`。

### 操作動作 (Action)：
- `create`: 建立新文件。`data` 應為 JSON 格式的物件列表（List of Objects）。
- `read`: 讀取內容。回傳 JSON 格式的資料。
- `edit`: 修改特定單元格。`data` 格式：`{"edits": [{"sheet": "Sheet1", "cell": "A1", "value": "New Value"}]}`。
- `formula`: 套用公式。`data` 格式：`{"formulas": [{"sheet": "Sheet1", "cell": "B10", "formula": "=SUM(B1:B9)"}]}`。
- `pivot`: 樞紐分析。`data` 格式：`{"index": ["類別"], "values": ["金額"], "aggfunc": "sum", "target_sheet": "摘要"}`。
- `clean`: 數據清洗。`data` 格式：`{"dropna": true, "fillna": 0, "drop_duplicates": true}`。

## 2. 使用情境與範例

### 情境 A：建立報表並計算總和
1. 先使用 `create` 建立基礎資料。
2. 使用 `formula` 在報表底部加入總計公式。

### 情境 B：大規模數據處理
1. 讀取用戶上傳或抓取的原始 Excel。
2. 使用 `clean` 去除重複項或缺失值。
3. 使用 `pivot` 產生分類彙總表。

## 3. 注意事項
- **檔案路徑**：預設儲存於 `output/` 目錄。若僅提供檔名（如 `report.xlsx`），系統會自動補全路徑。
- **公式語法**：確保公式符合標準 Excel 格式（以 `=` 開頭）。
- **工作表名稱**：若未指定 `sheet`，預設會操作當前活動工作表。
- **中文字型**：系統已預設支援中文字元處理，無需額外配置。

## 4. 流程建議
當面對龐大的數據集時，應先執行 `clean` 以確保分析準確性，再執行 `pivot` 進行彙總。若需要更複雜的統計分析，可結合 `run_python` (Pandas/NumPy) 處理後再寫入 Excel。

---

## 🚫 嚴禁行為
- ❌ 未執行 `clean` 就直接處理大量數據
- ❌ 將檔案存放在非 `output/` 目錄
- ❌ 使用錯誤的公式語法（未以 `=` 開頭）
- ❌ 忘記驗證檔案是否正確建立

## 驗證腳本
執行 `python skills/文書處理/scripts/xlsx/recalc.py <path>` 強制重算所有公式並回報錯誤。

## 常見陷阱 (Gotchas)
詳見 `skills/文書處理/references/xlsx_gotchas.md`
包含專業字型、公式 vs 硬編碼、來源標註、隱藏行列、合併儲存格等 15 項陷阱。

---

## 📌 版本資訊
- **更新日期**：2026 年 04 月 28 日
- **版本號**：v1.0
- **主要變更**：初始版本，建立標準化技能結構

---
