---
name: PDF 讀取與分析 v1.0
description: "讀取、分析與處理 PDF 文件。支援文字提取、表格數據、元數據、合併分割等操作。觸發關鍵字: .pdf、PDF、報表、掃描檔、OCR、合併 PDF、分割 PDF、浮水印、加密、表單填寫、提取圖片、提取表格。"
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


# PDF 讀取與分析技能

## 🚨 最高原則
1. **開口第一句**：在執行任何操作前，必須先說明目標（例：「我來幫你分析 PDF 文件。」）。
2. **節省 Token**：PDF 文件通常很大，必須遵循「先搜尋再讀取」的流程。
3. **路徑規範**：輸出檔案必須存放在 `output/` 目錄。

## 技能描述
本技能賦予 Agent 讀取、分析與處理 PDF 文件的能力。適用於提取文字內容、表格數據、元數據資訊，以及進行 PDF 文件的合併、分割等進階操作。

## 使用工具
1. **pdf_manager**: PDF 文件管理的核心工具。
2. **run_python**: 處理複雜 PDF 操作或自訂需求時的輔助工具。

## ⚠️ 節省 Token 最佳實踐
**重要**：PDF 文件通常很大，直接讀取會消耗大量 context。建議遵循以下流程：

### 推薦工作流程
```
1. page_count → 確認總頁數
2. search → 搜尋關鍵字，找到目標頁面
3. read (pages + max_chars) → 只讀取需要的頁面
```

### 常見錯誤 ❌
```json
{"action": "read", "path": "大檔案.pdf"}  // 讀取全部！爆掉！
```

### 正確做法 ✅
```json
// Step 1: 先確認頁數
{"action": "page_count", "path": "大檔案.pdf"}

// Step 2: 搜尋關鍵字
{"action": "search", "path": "大檔案.pdf", "data": "{\"keyword\": \"摘要\", \"max_results\": 5}"}

// Step 3: 只讀取特定頁面
{"action": "read", "path": "大檔案.pdf", "data": "{\"pages\": \"1-3\", \"max_chars\": 5000}"}
```

## 操作指南

### 1. 獲取頁數 (page_count) - 最省 Token
只回傳頁數，不讀取任何內容。
- **參數**: `action="page_count"`, `path="PDF 檔案路徑"`
- **回傳**: `{"total_pages": 73}`

### 2. 搜尋關鍵字 (search) - 精準定位
搜尋包含特定關鍵字的頁面，不讀取完整內容。
- **參數**: `action="search"`, `path="PDF 檔案路徑"`, `data` (必填: `{"keyword": "搜尋字"}`, 選填: `{"max_results": 10}`)
- **回傳**: 匹配的頁面和行號列表

### 3. 讀取 PDF 文字 (read) - 支援分頁與字數限制
提取 PDF 文件的純文字內容。
- **參數**: `action="read"`, `path="PDF 檔案路徑"`, `data` (選填)
  - `pages`: 頁面範圍，如 "1-3,5,7-9"
  - `max_chars`: 最大字元數限制，超過會截斷
- **回傳**: JSON 格式，包含 `text`、`pages`、`metadata`
- **適用場景**: 閱讀 PDF 內容、搜尋特定資訊、文字分析

### 4. 提取表格 (extract_tables)
從 PDF 中提取表格數據。
- **參數**: `action="extract_tables"`, `path="PDF 檔案路徑"`, `data` (選填: `{"page": 頁碼}`)
- **回傳**: JSON 格式的二維陣列列表
- **適用場景**: 數據分析、報表處理、資料匯入 Excel

### 5. 獲取元數據 (metadata)
取得 PDF 文件的基本資訊。
- **參數**: `action="metadata"`, `path="PDF 檔案路徑"`
- **回傳**: 標題、作者、頁數、建立日期、修改日期等
- **適用場景**: 文件管理、分類整理

### 6. 提取特定頁面 (extract_pages)
提取 PDF 中的特定頁面範圍。
- **參數**: `action="extract_pages"`, `path="PDF 檔案路徑"`, `data` (選填: `{"pages": "1-3,5,7-9"}`)
- **回傳**: 新 PDF 檔案路徑
- **適用場景**: 建立摘要、篩選重要頁面

### 7. 合併 PDF (merge)
將多個 PDF 文件合併為一個。
- **參數**: `action="merge"`, `data` (JSON 陣列: `["pdf1.pdf", "pdf2.pdf", "pdf3.pdf"]`)
- **回傳**: 合併後的 PDF 檔案路徑
- **適用場景**: 整合同一主題的多份文件

### 8. 分割 PDF (split)
將 PDF 按頁數或範圍分割成多個檔案。
- **參數**: `action="split"`, `path="PDF 檔案路徑"`, `data` (選填: `{"pages": "1-3,5,7-9"}`)
- **回傳**: 分割後的檔案路徑列表
- **適用場景**: 拆分大型文件、提取特定章節

### 9. 旋轉頁面 (rotate)
旋轉 PDF 中的特定頁面。
- **參數**: `action="rotate"`, `path="PDF 檔案路徑"`, `data` (選填: `{"pages": "1,3", "angle": 90}`)
- **回傳**: 旋轉後的 PDF 檔案路徑
- **適用場景**: 修正掃描方向

## Token 使用量對照表
| 操作 | 預估 Token 用量 |
|------|----------------|
| `page_count` | ~50 tokens |
| `search` | ~200-500 tokens |
| `read` (1頁) | ~1000-3000 tokens |
| `read` (全部) | ~50000+ tokens ⚠️ |
| `metadata` | ~100 tokens |
| `extract_tables` | ~500-2000 tokens |

## 最佳實踐
- **先搜尋再讀取**: 使用 `search` 定位關鍵字，再用 `read` 讀取特定頁面
- **設定字數限制**: 使用 `max_chars` 參數避免讀取過多內容
- **分批處理**: 大型 PDF 分多次讀取，每次限定頁面範圍
- **路徑規範**: 預設儲存於 `output/` 目錄
- **中文支援**: 系統已預設支援中文字元處理

## 範例

### 範例 1：節省 Token 的讀取流程
```json
// 1. 確認頁數
{"action": "page_count", "path": "uploads/報告.pdf"}
// 回傳: {"total_pages": 73}

// 2. 搜尋關鍵字
{"action": "search", "path": "uploads/報告.pdf", "data": "{\"keyword\": \"結論\"}"}
// 回傳: {"matches": [{"page": 45, "line_count": 3}]}

// 3. 讀取特定頁面
{"action": "read", "path": "uploads/報告.pdf", "data": "{\"pages\": \"45-47\", \"max_chars\": 5000}"}
```

### 範例 2：讀取前 3 頁摘要
```json
{
  "action": "read",
  "path": "uploads/報告.pdf",
  "data": "{\"pages\": \"1-3\", \"max_chars\": 3000}"
}
```

### 範例 3：提取特定頁面表格
```json
{
  "action": "extract_tables",
  "path": "uploads/財報.pdf",
  "data": "{\"page\": 5}"
}
```

## 注意事項
- **掃描版 PDF**: 若 PDF 為掃描圖片格式，純文字提取將無法正常運作
- **加密 PDF**: 加密或受密碼保護的 PDF 無法直接讀取
- **大型表格**: 超過 100 頁的大型 PDF 表格提取可能需要較長時間
- **檔案大小**: 建議單次處理不超過 50MB 的 PDF 檔案

## 驗證腳本
執行 `python skills/文書處理/scripts/pdf/validate.py <path>` 檢查 PDF 結構與內容完整性。
執行 `python skills/文書處理/scripts/pdf/recalc.py <path>` 驗證文字內容可正常提取。
執行 `python skills/文書處理/scripts/pdf/thumbnail.py <path>` 產出頁面縮圖網格。

## 常見陷阱 (Gotchas)
詳見 `skills/文書處理/references/pdf_gotchas.md`
包含 hex 色碼格式、列表符號、頁面尺寸單位、字型嵌入、掃描版 OCR 等 15 項陷阱。

---

## 🚫 嚴禁行為
- ❌ 直接讀取完整 PDF（會消耗大量 token）
- ❌ 未使用 `page_count` 確認頁數就直接讀取
- ❌ 將輸出檔案存放在非 `output/` 目錄
- ❌ 忽略加密或掃描版 PDF 的限制

---

## 📌 版本資訊
- **更新日期**：2026 年 04 月 28 日
- **版本號**：v1.0
- **主要變更**：初始版本，建立標準化技能結構

---
