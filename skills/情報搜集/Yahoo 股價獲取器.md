---
name: Yahoo 股價獲取器 (Adj Close 版)
description: 專門抓取 Yahoo Finance 的調整後收盤價 (Adj Close)，提供純粹的日頻率價格數據。
version: '1.2'
changelog:
- 'v1.2: 與 get_adj_close.py 重寫版同步——移除全部圖形輸出（刪除 `output/adj_close_trend.png` 與 matplotlib 相依，install_package 清單不再含 matplotlib、刪除 read_image 驗圖步驟）；新增 status 誠實化條款（success/data_gaps/error）與缺口稽核揭露（TWSE 補洞、audit 欄、allow_nan=False）；檔案規範明確兩份 JSON 的 schema'
- 'v1.1: 執行路徑修正 - run_python為主路徑（run_python_file不吃CLI參數）；修正參數名--symbol→--ticker、輸出檔名→stock_report.json/stock_prices_for_garch.json；allowed-tools補真實工具名'
- 'v2.5: 更新版本格式，修正腳本路徑'
inputs:
  stock_symbol:
    type: string
    description: 股票代號 (例如：2330.TW, TSLA)
    required: true
  days:
    type: integer
    description: 查詢天數
    default: 30
constraints:
- 嚴禁自行構造 URL，必須透過 yfinance 獲取數據。
- 輸出路徑必須嚴格遵守 output/ 規範。
- 僅回傳調整後收盤價 (Adj Close)，不包含其他技術指標。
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
  version: '1.2'
---


# 🚀 執行流程 (Execution Flow)

1. **參數初始化**：確認使用者提供的 `stock_symbol` 與查詢天數。
2. **啟動運算**（主路徑，一律用 `run_python` 內嵌執行；`run_python_file` 只吃 `filepath`、不吃 CLI 參數，不可直跑需帶參數的腳本；參考邏輯見 `skills/scripts/get_adj_close.py` 的 `fetch_data(symbol, days)`，注意該腳本參數名為 `--ticker` 而非 `--symbol`）：
   - 缺套件時先呼叫 `install_package`（如 `yfinance`、`pandas`；**不含 matplotlib**——v1.2 起腳本已移除全部圖形輸出），裝好後重跑
   - 呼叫 `run_python(code='...')`，內嵌抓取並寫入 `output/stock_report.json`（完整報告）與 `output/stock_prices_for_garch.json`（純數據版）
3. **結果驗證**：
   - 檢查 `output/stock_report.json` 是否生成，並檢查其 `status` 與 `audit` 缺口稽核欄
   - **本技能不產生任何圖檔**（v1.2 起），無需 `read_image`
4. **回報決策**：
   - 成功：列出最新的 Adj Close 價格與日期。
   - 失敗：若工具回傳寫入驗證失敗，禁止謊稱完成。

# 📁 檔案規範
- 數據存檔：`output/stock_report.json`（完整報告，含 `status`＋`audit` 缺口稽核欄）、`output/stock_prices_for_garch.json`（純數據版 `[{Date, Close}, ...]`）
- **不產生圖檔**（v1.2 起：`adj_close_trend.png` 與 matplotlib 相依已全數移除）

# 狀態與缺口稽核（v1.2 起腳本誠實化）
| status | 意義 | 處理方式 |
|--------|------|----------|
| `success` | 抓取完成且無缺口 | 正常回報最新 Adj Close |
| `data_gaps` | 有未修補的資料缺口（如非台股標的停牌、日曆外缺口）| 如實揭露缺口明細（`audit` 欄），不得謊稱成功 |
| `error` | 抓取失敗 | 回報 error 原文 |

- 台股標的缺日會先以 TWSE OpenAPI 官方收盤價補洞（僅最新一個官方交易日），補回與丟棄逐日記錄於 `audit`
- `allow_nan=False`：JSON 內不會出現 NaN/Infinity