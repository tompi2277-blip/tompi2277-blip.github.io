---
name: DOCX 產生與編輯 v1.0
description: "建立、讀取、追加與編輯 Microsoft Word (.docx) 文件。適用於報告、公文、會議記錄等辦公場景。觸發關鍵字: .docx、Word、文件、公文、報告、會議記錄、合約、模板、樣式、目錄、TOC、追蹤修訂。"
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


# DOCX 產生與編輯技能

## 🚨 最高原則
1. **開口第一句**：在執行任何操作前，必須先說明目標（例：「我來幫你建立 Word 文件。」）。
2. **路徑規範**：所有產出檔案必須存放在 `output/` 目錄。
3. **格式確認**：建立文件前必須確認使用者需求的格式與內容。

## 技能描述
本技能賦予 Agent 建立、讀取、追加與編輯 Microsoft Word (.docx) 文件的能力。適用於撰寫報告、公文、會議記錄或合約草案等辦公場景。

## 使用工具
1. **docx_manager**: 結構化操作 Word 文件的核心工具。
2. **run_python**: 處理複雜排版、插入動態圖表或執行大規模文字處理時的輔助工具。

## 🌳 操作流程

### 步驟一：需求確認
- 確認文件類型（報告/公文/會議記錄等）
- 確認內容結構（章節、表格、圖片等）
- 確認輸出路徑

### 步驟二：選擇操作方式
```
需求評估 → 
  ├─ 簡單文件 → 使用 docx_manager
  └─ 複雜排版 → 使用 run_python
```

### 步驟三：執行操作

#### 1. 建立文件 (create)
當需要從零開始產生文件時使用。
- **參數**: `action="create"`, `path="output/檔名.docx"`, `data` (包含 `title` 與 `content` 列表)。
- **內容類型**:
    - `heading`: 標題（支援 level 0-9）。
    - `paragraph`: 段落（支援 bold, italic, align）。
    - `image`: 圖片（需提供 path）。
    - `table`: 表格（需提供 rows 二維陣列）。

#### 2. 讀取內容 (read)
當需要了解現有文件結構或提取文字時使用。
- **參數**: `action="read"`, `path="目標檔案路徑"`。
- **回傳**: 段落列表與表格數據的 JSON 結構。

#### 3. 追加內容 (append)
在文件末尾添加新的章節、段落或表格。
- **參數**: `action="append"`, `path="目標檔案路徑"`, `data` (包含 `content` 列表)。

#### 4. 編輯內容 (edit)
基於關鍵字取代現有文件中的文字。
- **參數**: `action="edit"`, `path="目標檔案路徑"`, `data` (包含 `edits` 列表，每個 edit 含 `old_text` 與 `new_text`)。

### 步驟四：驗證結果
- 使用 `file_manager read` 確認檔案已正確建立
- 檢查檔案大小與格式

## 🚫 嚴禁行為
- ❌ 未確認需求就直接建立文件
- ❌ 將檔案存放在非 `output/` 目錄
- ❌ 忘記驗證檔案是否正確建立
- ❌ 使用錯誤的檔案格式

## 驗證腳本
執行 `python skills/文書處理/scripts/docx/validate.py <path>` 檢查 DOCX 結構與 XML 完整性。
執行 `python skills/文書處理/scripts/docx/merge_runs.py <path>` 合併碎片化 XML text runs。

## 常見陷阱 (Gotchas)
詳見 `skills/文書處理/references/docx_gotchas.md`
包含表格雙寬度、列表符號、頁面尺寸 twip 單位、TOC 結構、碎片化 XML runs 等 15 項陷阱。

## 💡 使用範例
### 建立簡單報告
```json
{
  "action": "create",
  "path": "output/市場分析報告.docx",
  "data": "{\"title\": \"市場趨勢分析\", \"content\": [{\"type\": \"heading\", \"text\": \"1. 前言\", \"level\": 1}, \"本報告旨在分析當前市場的主要競爭力...\", {\"type\": \"table\", \"rows\": [[\"項目\", \"數值\"], [\"市佔率\", \"25%\"], [\"增長率\", \"10%\"]]}]}"
}
```

---

## 📌 版本資訊
- **更新日期**：2026 年 04 月 28 日
- **版本號**：v1.0
- **主要變更**：初始版本，建立標準化技能結構

---
