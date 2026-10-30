---
name: TAIFEX 期貨資料下載 v1.1
description: 期交所期貨每筆成交資料下載。自動解析網頁，下載前 30 個交易日 PM 時段資料。
changelog:
- 'v1.1: 執行路徑修正 - 改呼叫run_python_file（該腳本無參數可直跑）；bash範例改text僅供本機除錯；allowed-tools補真實工具名'
- 'v1.0: 初始版本，建立標準化技能結構'
license: MIT
compatibility:
- opencode>=1.0
allowed-tools:
- read
- write
- run_python
- run_python_file
- install_package
- web_search
- fetch_webpage
- read_rss
- file_manager
- save_memory
- load_memory
metadata:
  version: '1.1'
version: '1.1'
---


# TAIFEX 期貨每筆成交資料下載技能

## 🎯 核心原則
**優先使用現成腳本 `skills/scripts/download_taifex_pm_v2.py`，不要從頭刻程式。**

---

## 📜 現成腳本

### 腳本位置
```
skills/scripts/download_taifex_pm_v2.py
```

### 功能說明
- 自動解析期交所網頁，取得前 30 個交易日的 PM 時段日期清單
- 僅下載「下午 (PM)」成交資料（AM 時段不納入）
- 自動跳過已存在的檔案
- 輸出至 `output/` 目錄

### 執行方式
呼叫 `run_python_file(filepath='skills/scripts/download_taifex_pm_v2.py')`（該腳本無參數，可直跑；缺套件時先呼叫 `install_package` 再重跑）。
```text
【以下僅供本機終端除錯，agent 禁止執行、禁止轉交任何工具】
python skills/scripts/download_taifex_pm_v2.py
```

### 輸出格式
```
output/Daily_YYYY_MM_DD.zip
```

---

## 🔗 URL Pattern（僅供參考，腳本已自動處理）

### 主站
```
https://www.taifex.com.tw/file/taifex/Dailydownload/Dailydownload/Daily_{YYYY}_{MM}_{DD}.zip
```

### 備用站
```
https://www.bq888.taifex.com.tw/file/taifex/Dailydownload/Dailydownload/Daily_{YYYY}_{MM}_{DD}.zip
```

### 資料頁面
```
https://www.taifex.com.tw/cht/3/futPrevious30DaysSalesData
```

---

## ⚠️ 重要注意事項

### AM vs PM 時段
- 期交所每日成交資料分 **AM**（上午）與 **PM**（下午）兩種
- 本腳本**僅下載 PM 時段**（一般日常交易日的完整成交資料）
- AM 時段通常為特定日期或測試資料，**不建議下載**

### 資料時間範圍
- 動態抓取「前 30 個交易日」的 PM 資料
- 起始日期自動設為網頁查詢到的最舊日期
- 2026/06/13 為 AM 時段，不在 PM 清單中

### 檔案大小
- 每個 ZIP 檔案約 1.8MB ~ 4.4MB
- 29 個檔案總計約 77MB

---

## ❌ 失效路徑（已廢棄）
```
https://www.taifex.com.tw/Download/text/futPrevious30DaysSalesData/{Date}{AM/PM}.rpt
→ 404 Not Found，請勿使用
```

---

## 📋 執行流程

1. **直接執行腳本**（推薦）
   呼叫 `run_python_file(filepath='skills/scripts/download_taifex_pm_v2.py')`

2. **手動下載**（僅當腳本失效時）
   - 造訪 `https://www.taifex.com.tw/cht/3/futPrevious30DaysSalesData`
   - 手動點選下載連結

---

## 📁 輸出範例
```
output/
├── Daily_2026_06_12.zip
├── Daily_2026_06_11.zip
├── Daily_2026_06_10.zip
└── ...
```

---

## 🔧 依賴套件
- `requests`
- `beautifulsoup4`

如需安裝：呼叫 `install_package(package_name='requests')`、`install_package(package_name='beautifulsoup4')`（禁止用 bash 跑 pip）。
```text
【以下僅供本機終端除錯，agent 禁止執行】
pip install requests beautifulsoup4
```