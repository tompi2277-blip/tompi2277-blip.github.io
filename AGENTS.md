# AGENTS.md — ai_autoagent 專案執行環境

本專案是財經 Agent 平台，**同一套技能在兩個環境執行**：

| 環境 | 進入點 | 工具供應 |
|---|---|---|
| agent 平台 | `app.py`（uvicorn） | 本地工具（`run_python`、`file_manager`、`blogger_manager`…）+ MCP（`finance_tools`、`web_tools`、`browser_tools`、`blogger_tools`） |
| OpenCode | 本目錄開啟 session | OpenCode 內建工具 + MCP（`blogger_tools`、`web_tools`，見 `opencode.jsonc`） |

## 在 OpenCode 執行技能前必讀

**完整工具映射表：[`skills/references/執行環境對照.md`](skills/references/執行環境對照.md)**

快速規則：

1. **MCP 直接呼叫**（已註冊，存檔即時生效）：
   - `tools.blogger_tools.blogger_status({})` / `blogger_list_posts` / `blogger_create_post` / `blogger_update_post` / `blogger_delete_post` / `blogger_upload_image` / `blogger_get_post` / `blogger_authorize`
   - `tools.web_tools.web_search(...)` / `fetch_webpage` / `read_rss`
2. **技能檔寫 `blogger_manager(action='X', ...)` 時**：對照映射表轉成對應 MCP tool（例：`action='create_post'` → `blogger_create_post`）
3. **技能檔寫 `run_python(code)` 時**：把程式寫成 `output/<名稱>.py` 檔再用 shell 執行，禁止多行 `python -c` 內聯
4. **Windows shell 必設**：`$env:PYTHONIOENCODING="utf-8"; $env:PYTHONUTF8="1"`（否則中文全亂）
5. **`load_skill("路徑")`**：直接用 read 讀 `skills/` 下該路徑檔案
6. **`xlsx/docx/pptx/pdf_manager`**：用 python 套件（openpyxl / python-docx / python-pptx / pypdf）寫腳本執行；缺套件先 `pip install`
7. **技能檔位置**：`skills/<分類>/<技能>.md`，直接 read 即可，無需 load_skill 機制

## 平台相容性

- `skills/references/` 目錄**不會**被平台的 `auto_inject_skill()` 掃描（config.py `SKILL_SCAN_EXCLUDE_DIRS`），本對照檔僅 OpenCode 讀取，對平台零影響
- 平台端技能檔維持原樣（`blogger_manager(...)` 寫法在平台原生可用）
- 修改技能檔時遵守檔案自身的版本規則（如 DCF：檔名版本 = 內容版本 = changelog 最新版本）
