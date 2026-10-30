---
name: FRED 經濟數據抓取器 v1.1
description: 專門抓取美國聯準會經濟資料庫 (FRED) 的總體經濟指標，提供純粹的日/月/季頻率時間序列數據。
version: '1.1'
changelog:
- 'v1.1: 執行路徑修正 - run_python為主路徑（run_python_file不吃CLI參數，不可直跑需帶參數的腳本）；allowed-tools補真實工具名'
- 'v1.0: 初始版本，建立標準化技能結構'
inputs:
  series_id:
    type: string
    description: FRED 系列代號 (例如：DGS1, GDP, UNRATE, CPIAUCSL, SP500)
    required: true
  days:
    type: integer
    description: 查詢天數
    default: 365
constraints:
- 嚴禁自行構造 API URL，必須透過 fredapi 套件獲取數據。
- 輸出路徑必須嚴格遵守 output/ 規範。
- 數據來源為 FRED (Federal Reserve Economic Data)，請確保 series_id 正確。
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
---

# 執行流程 (Execution Flow)

1. **參數初始化**：確認使用者提供的 `series_id` 與查詢天數；確認 `.env` 已設 `FRED_API_KEY`（未設則直接回報，禁止硬抓）。
2. **啟動運算**（主路徑，一律用 `run_python` 內嵌執行；`run_python_file` 只吃 `filepath`、不吃 CLI 參數，不可直跑需帶 `--series/--days` 的腳本；參考邏輯見 `skills/scripts/fred_downloader.py` 的 `fetch_fred_data(series_id, days)`）：
   - 缺套件時先呼叫 `install_package`（如 `fredapi`、`pandas`、`matplotlib`、`python-dotenv`），裝好後重跑
   - 呼叫 `run_python(code='...')`，內嵌抓取並寫入 `output/fred_{{series_id}}.json` 與趨勢圖
3. **結果驗證**：
   - 檢查 `output/fred_{{series_id}}.json` 是否生成。
   - 檢查 `output/fred_{{series_id}}_trend.png` 是否生成。
   - 讀取 JSON 確認 `status` 為 `success` 且 `data_count` > 0。
4. **回報決策**：
   - 成功：列出最新的數值、日期與數據筆數。
   - 失敗：若工具回傳寫入驗證失敗，禁止謊稱完成。

# 常用 FRED 系列代號

| 代號 | 說明 | 頻率 |
|------|------|------|
| DGS1 | 1年期美國公債殖利率 | 日 |
| DGS10 | 10年期美國公債殖利率 | 日 |
| DGS2 | 2年期美國公債殖利率 | 日 |
| GDP | 國內生產毛額 | 季 |
| UNRATE | 失業率 | 月 |
| CPIAUCSL | 消費者物價指數 (CPI) | 月 |
| SP500 | S&P 500 指數 | 日 |
| FEDFUNDS | 聯邦基金利率 | 日 |
| T10Y2Y | 10年-2年公債利差 | 日 |

# 檔案規範
- 數據存檔：`output/fred_{{series_id}}.json`
- 趨勢圖檔：`output/fred_{{series_id}}_trend.png`
