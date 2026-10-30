---
name: PPT 產生與編輯 v2.0
description: "製作專業簡報。支援建立、讀取、追加與編輯 PowerPoint 投影片。支援 .ppt/.pptx 雙格式，含 .ppt 轉換流程。觸發關鍵字: .pptx、.ppt、簡報、投影片、deck、slides、presentation、模板、.potx、頁碼、章節頁、演講者備註。"
changelog:
- 'v2.0: 新增 .ppt 轉換流程、視覺層級規範、圖表整合、頁碼與章節頁設計指引'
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


# PPT 產生與編輯技能 (PowerPoint Generation & Editing)

## 🚨 最高原則
1. **開口第一句**：在執行任何操作前，必須先說明目標（例：「我來幫你製作簡報。」）。
2. **大綱優先**：必須先產生與確認簡報大綱，確保邏輯層級正確後再進行製作。
3. **路徑規範**：所有 PPT 檔案必須存放在 `output/` 目錄。
4. **讀取優先**：若用戶提供現有 PPT 檔案，應先讀取分析，再據此優化或重建。

---

## 一、檔案格式處理

### 1.1 副檔名判斷
| 副檔名 | 格式類型 | 處理方式 |
|--------|---------|---------|
| `.pptx` | Office Open XML（ZIP 壓縮） | 直接使用 `pptx_manager` 處理 |
| `.ppt` | OLE2 格式（二進位） | 需先轉換為 .pptx 再處理 |

### 1.2 .ppt → .pptx 轉換流程
當遇到 `.ppt` 檔案時，依序執行以下步驟：

**Step 1**：嘗試用 PowerShell + PowerPoint COM 轉換
```python
subprocess.run([
    "powershell", "-Command",
    "Add-Type -AssemblyName Microsoft.Office.Interop.PowerPoint; "
    "$p = [Microsoft.Office.Interop.PowerPoint.PpSaveAsFileType]::ppSaveAsOpenXMLPresentation; "
    "$a = New-Object -ComObject PowerPoint.Application; "
    "$pr = $a.Presentations.Open('完整路徑'); "
    "$pr.SaveAs('output/轉換後檔名.pptx', $p); "
    "$pr.Close(); $a.Quit()"
], capture_output=True, text=True, timeout=120)
```

**Step 2**：轉換成功後，用 `pptx_manager` 的 `read` 讀取內容
**Step 3**：分析原始 PPT 的排版結構（見第二節），據此優化技能或重建

### 1.3 路徑與中文檔名處理
- 優先使用相對路徑（`uploads/檔名.pptx`）
- 若工具回傳「檔案不存在」，嘗試：
  1. `file_manager` 的 `list` 確認實際檔名
  2. 請用戶將檔名改為英文再上傳
  3. 確認副檔名是否正確（.ppt vs .pptx）

---

## 二、專業排版規範（從優秀 PPT 提取）

### 2.1 頁面結構類型
參考「雲南5天4夜夢幻之旅.pptx」，專業簡報應具備以下頁面類型：

| 頁面類型 | 用途 | 設計要點 |
|---------|------|---------|
| **封面頁** | 標題、副標題、日期/人數 | 大標題居中，副標題在下方，日期/人數小字置底 |
| **目錄頁** | 章節導覽 | 編號（01、02、03...）+ 章節名稱，視覺對稱排列 |
| **章節頁** | 分隔章節 | 大編號 + 章節標題 + 副標語（一句話描述） |
| **內容頁** | 每日行程/詳細說明 | 標題 + 正文內容 + 補充資訊（美食/小貼士） |
| **結尾頁** | 呼應主題、呼籲行動 | 引用金句 + 主題標語 + 基本資訊 |

### 2.2 視覺層級設計
```
第一層：大標題（章節名 / 日期標籤如「DAY 01」）
第二層：副標題（景點名稱）
第三層：正文內容（敘述性文字）
第四層：補充標籤（美食推薦、遊玩小貼士、預算參考）
```

### 2.3 頁碼設計
- 每頁右下角放置頁碼（01、02、03...）
- 章節頁使用大編號作為視覺焦點
- 內容頁使用小字灰色頁碼

### 2.4 配色與字體建議
- 主色調：根據主題選擇（如旅遊用自然色系：綠/藍/米白）
- 標題：粗體、深色
- 正文：常規、淺色或灰色
- 補充資訊：用不同背景色塊區分（如淺灰底、淺綠底）

---

## 三、大綱階層模式（Outline Mode）

### 3.1 階層定義
1. **Level 0**：核心論點、主要分類、日期/地點標題
2. **Level 1**：支持論點的具體內容
3. **Level 2**：進一步的補充說明（如美食推薦、小貼士）

### 3.2 操作流程
1. **先列大綱**：以 Markdown 格式列出完整大綱供用戶確認
2. **對應階層**：將大綱轉化為投影片 JSON 結構
3. **確認後製作**：用戶確認大綱後再呼叫工具

---

## 四、核心工具：`pptx_manager`

### 4.1 參數說明
| action | 用途 | 必要參數 |
|--------|------|---------|
| `create` | 建立新檔案 | `path`, `data`（JSON） |
| `read` | 讀取投影片結構 | `path` |
| `append` | 在檔案末尾追加投影片 | `path`, `data` |
| `edit` | 修改特定投影片的文字內容 | `path`, `data`（edits 陣列） |

### 4.2 Create 範例（v2.0 格式）
```json
{
  "slides": [
    {
      "type": "title",
      "title": "雲南 5 天 4 夜旅遊計劃",
      "subtitle": "4 位大人 · 自然與文化之旅",
      "footer": "2026.07"
    },
    {
      "type": "section",
      "title": "01",
      "subtitle": "行程總覽",
      "tagline": "5天4夜精華路線，從春城到雪山"
    },
    {
      "type": "content",
      "title": "DAY 01｜春城昆明",
      "content": [
        {"text": "上午：滇池風光", "level": 0},
        {"text": "抵達昆明後，前往滇池——中國第六大淡水湖。", "level": 1},
        {"text": "下午：翠湖公園 / 雲南大學", "level": 0},
        {"text": "傍晚：昆明老街逛吃", "level": 1}
      ],
      "meta": "美食推薦：過橋米線、汽鍋雞"
    },
    {
      "type": "blank",
      "title": "預算分析圖表",
      "image_path": "output/budget_chart.png"
    }
  ]
}
```

### 4.3 Edit 範例
```json
{
  "edits": [
    {
      "slide_index": 5,
      "old_text": "DAY 01",
      "new_text": "DAY 01｜抵達昆明"
    }
  ]
}
```

---

## 五、圖表整合流程

1. 使用 `run_python` + `matplotlib` 繪製圖表，存於 `output/`
2. 圖表路徑填入 `image_path` 欄位
3. 圖表頁使用 `type: "blank"` 並設定 `title`

```python
# 圖表範例：預算橫條圖
import matplotlib.pyplot as plt
matplotlib.rcParams['font.family'] = 'Microsoft JhengHei'
# ... 繪圖程式碼 ...
plt.savefig('output/budget_chart.png', dpi=150)
```

---

## 六、投影片佈局類型（Layout Types）

| type | 用途 | 必要欄位 |
|------|------|---------|
| `title` | 封面頁 | `title`, `subtitle`, `footer`（選填） |
| `section` | 章節分隔頁 | `title`（編號）, `subtitle`（章節名）, `tagline`（副標語） |
| `content` | 標題與內文 | `title`, `content`（陣列，含 level） |
| `blank` | 圖表/圖片頁 | `title`, `image_path` |

---

## 七、運作準則

1. **大綱優先**：確認大綱後再製作投影片
2. **讀取分析**：用戶提供現有 PPT 時，先讀取分析其排版結構
3. **層級縮排**：善用 `level` 屬性建立視覺層級
4. **圖表整合**：數據類內容優先用圖表呈現
5. **路徑一致**：所有檔案存於 `output/`
6. **格式轉換**：遇到 .ppt 檔案先轉換為 .pptx
7. **驗證結果**：建立完成後說明投影片數量與位置

---

## 八、嚴禁行為
- ❌ 未確認大綱就直接製作投影片
- ❌ 將檔案存放在非 `output/` 目錄
- ❌ 忘記驗證檔案是否正確建立
- ❌ 忽略投影片的邏輯層級
- ❌ 遇到 .ppt 檔案直接放棄，應先嘗試轉換流程

## 驗證腳本
執行 `python skills/文書處理/scripts/pptx/validate.py <path>` 檢查 PPTX 結構與 XML schema。
執行 `python skills/文書處理/scripts/pptx/thumbnail.py <path>` 產出投影片縮圖網格。
執行 `python skills/文書處理/scripts/pptx/add_slide.py <path> [layout]` 新增投影片。
執行 `python skills/文書處理/scripts/pptx/clean.py <path>` 清理未使用的版面配置。

## 常見陷阱 (Gotchas)
詳見 `skills/文書處理/references/pptx_gotchas.md`
包含座標 EMU 單位、色碼格式、陰影偏移、列表格式、版面配置名稱等 15 項陷阱。

---

## 📌 版本資訊
- **更新日期**：2026 年 07 月 02 日
- **版本號**：v2.0
- **主要變更**：新增 .ppt 轉換流程、視覺層級設計規範、圖表整合、頁碼與章節頁設計指引