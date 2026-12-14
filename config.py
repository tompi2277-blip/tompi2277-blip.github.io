import os
import json as _json

# ============================================================
# --- 1. 基礎目錄設定 ---
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(BASE_DIR, "skills")
AUTONOMOUS_SKILLS_DIR = os.path.join(SKILLS_DIR, "autonomous")
SKILL_DRAFTS_DIR = os.path.join(SKILLS_DIR, "autonomous", "drafts")  # 草稿目錄：不掃描、不注入
# 不參與技能掃描／自動注入／技能清單的子目錄名稱（只放文件資源與歷史紀錄，不是可執行技能）
#   references → 技能附帶參考文件；templates → 任務模板；changelog → 版本變更紀錄
SKILL_SCAN_EXCLUDE_DIRS = {"references", "templates", "changelog"}
AUTONOMOUS_TOOLS_DIR  = os.path.join(BASE_DIR, "tools", "autonomous")
CONVERSATIONS_DIR    = os.path.join(BASE_DIR, "conversations")  # 對話歷史儲存目錄

# ============================================================
# --- 2. 路徑白名單 ---
# ============================================================
# 可讀寫路徑（AI 可以讀取與寫入）
ALLOWED_PATHS = [
    os.path.join(BASE_DIR, "data"),
    os.path.join(BASE_DIR, "output"),
    os.path.join(BASE_DIR, "uploads"),
    os.path.join(BASE_DIR, "memory"),
    os.path.join(BASE_DIR, "config"),
    os.path.join(BASE_DIR, "session_logs"),  # 對話壓縮日誌（AI 回想時可讀）
    CONVERSATIONS_DIR,                    # 對話歷史儲存
    AUTONOMOUS_SKILLS_DIR,                 # 允許 AI 在此子目錄新增技能
    AUTONOMOUS_TOOLS_DIR,                  # 允許 AI 在此子目錄新增代碼工具
    SKILLS_DIR,                           # skills 目錄允許 AI 讀寫
]

# 唯讀路徑（AI 只能讀取，禁止寫入與刪除）
READONLY_PATHS = [
    BASE_DIR,                       # 新增：允許 AI 讀取整個根目錄下的檔案（如 .py, .md 等）
    os.path.join(BASE_DIR, "logs"),  # 系統 log，AI 可讀但不可寫
    os.path.join(BASE_DIR, "requirements_agent.txt"),  # 套件白名單禁止 AI 修改
]

# ============================================================
# --- 3. 安全過濾設定 ---
# ============================================================
DANGEROUS_FUNCTIONS = [
    "eval", "exec", "compile", "__import__", "globals", "locals",
    "breakpoint", "input"
]

ALLOWED_IMPORTS = [
    # 標準庫 (核心與診斷)
    "math", "json", "re", "datetime", "collections", "itertools",
    "time", "os", "sys", "random", "string", "pathlib", "io", "subprocess",
    "traceback", "asyncio", "typing", "enum", "shutil", "glob", "warnings",
    "importlib",      # 動態匯入（importlib.import_module）
    # 標準庫 (數據與網路)
    "csv", "hashlib", "uuid", "copy", "functools", "operator",
    "base64", "tempfile", "urllib", "xml",
    "ssl",          # TLS context（自訂 CA bundle；技能 v1.9.3 OpenAPI 憑證修復必用）
    # 標準庫 (文本與參數，skill 實用：新聞去重/CLI 邏輯內嵌)
    "difflib",      # 新聞標題相似度去重（股票池批量評分 2-B 必用）
    "argparse",     # 腳本邏輯內嵌至 run_python 時常用
    "statistics",   # 均值/標準差等統計
    "textwrap",     # 文本格式化
    "unicodedata",  # 中文/全半形正規化
    "html",         # HTML 轉義處理
    "dotenv",       # python-dotenv 的實際匯入名（仿 pillow/PIL 雙寫）
    # 數據處理
    "numpy",          # 數值計算
    "pandas",         # 資料分析
    "scipy",          # 科學計算
    # 視覺化
    "matplotlib",     # 圖表繪製
    "seaborn",        # 統計圖表
    "plotly",         # 互動圖表
    "altair",         # 宣告式圖表
    # 金融
    "yfinance",       # 金融數據
    "fredapi",        # FRED 宏觀資料（USECO_DATA 維護）
    "tvDatafeed",     # TradingView 資料（BCOM 第一層；套件名 tvdatafeed-enhanced）
    "arch",           # GARCH 模型
    "statsmodels",    # 統計模型
    "patsy",          # 統計公式
    # 機器學習
    "sklearn",        # 機器學習
    "scikit-learn",   # sklearn 套件名稱
    "xgboost",        # US Recession ML Pipeline 核心模型
    "tensorflow",     # 深度學習
    "torch",          # PyTorch
    # 檔案與資料處理
    "openpyxl",       # Excel 讀寫（.xlsx / .xlsm）
    "xlrd",           # 舊版 Excel 讀取（.xls / BIFF；openpyxl 不支援 .xls）
    "pyarrow",        # 高效能資料格式
    "PIL",            # 圖片處理（Pillow）
    "pillow",         # Pillow 別名
    "pymupdf",        # PDF 處理
    "pypdf",          # PDF 處理
    "fitz",           # pymupdf 的實際匯入名稱
    "lxml",           # XML/HTML 解析
    "jsonschema",     # JSON 格式驗證
    "yaml",           # PyYAML 的實際匯入名（套件名 PyYAML；仿 dotenv/fitz 雙寫，
                       # 缺它會使 validate_skills 等 5 支腳本被 run_python_file 擋下）
    "pptx",           # PowerPoint 簡報
    "docx",           # Word 文件
    # 網路與爬蟲
    "requests",       # HTTP 請求
    "certifi",        # CA 憑證包（requests 的傳遞依賴；Windows 上 ssl 預設
                       # context 因 cafile=None 走憑證存放區、組出的鏈缺 SKI
                       # 會被 OpenSSL 3.x 拒收，須顯式指定 certifi.where()）
    "httpx",          # 非同步 HTTP
    "bs4",            # BeautifulSoup HTML 解析（beautifulsoup4）
    "beautifulsoup4", # BeautifulSoup 別名
    "feedparser",     # RSS/Atom Feed 解析
    "ddgs",           # DuckDuckGo 搜尋
    "curl_cffi",      # 高相容性 HTTP（繞過反爬蟲）
    "googleapiclient", # google-api-python-client 的實際匯入名
    "google",          # google-auth / google-api-* 命名空間（google.oauth2 等）
    "google_auth_oauthlib", # google-auth-oauthlib ??????
    "google_auth_httplib2", # google-auth-httplib2 ??????
    "httplib2",        # google-api-python-client dependency
    "uritemplate",     # google-api-python-client dependency
    # 工具
    "tqdm",           # 進度條
    "pytz",           # 時區處理
    "dateutil",       # 日期處理
    "psutil",         # 系統資源監控
    "pyautogui",      # 螢幕自動化操作
    "pyperclip",      # 剪貼簿操作
    "mss",            # 截圖工具
    "multitasking",   # 多執行緒工具
    "six",            # Python 2/3 相容層
    "pydantic",       # 資料驗證
    "tools",          # 系統本地工具模組
    "numba",          # 高效能計算 (JIT)
    "ledger",         # 本地論述帳本模組 (skills/scripts/ledger.py)
]

# ============================================================
# --- 4. 模型連線設定 ---
# ============================================================
from dotenv import load_dotenv
load_dotenv()

LM_STUDIO_URL = "http://127.0.0.1:1234"  # 明確 IPv4，避免 localhost DNS 解析走 IPv6

# Tavily 設定
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")

# Exa 設定
EXA_API_KEY = os.getenv("EXA_API_KEY", "")

# 搜尋引擎順序
# 支援清單循環：例如 ["exa", "tavily"] -> 先試 Exa，失敗則試 Tavily
SEARCH_ENGINE_ORDER = ["exa", "tavily", "ddg"]

# ============================================================
# --- 5. 主題搜尋設定（從 topics.json 讀取，單一來源）---
# ============================================================
_topics_path = os.path.join(BASE_DIR, "config", "topics.json")
if os.path.exists(_topics_path):
    with open(_topics_path, "r", encoding="utf-8") as _f:
        TOPICS = _json.load(_f)
else:
    print(f"⚠️  找不到 {_topics_path}，TOPICS 設為空dict")
    TOPICS = {}

# ============================================================
# --- 6. 日誌設定 ---
# ============================================================
LOG_DIR            = os.path.join(BASE_DIR, "logs")
LOG_LEVEL_CONSOLE  = "INFO"       # 控制台日誌等級
LOG_LEVEL_FILE     = "DEBUG"      # 檔案日誌等級
LOG_ROTATION       = "100 MB"     # 單一日誌檔上限
LOG_RETENTION      = "10 days"    # 日誌保留天數

# 日誌雜訊過濾選項
LOG_SKIP_DUPLICATE_TOOLS = False         # 是否記錄「跳過重複工具」的 DEBUG 訊息
LOG_TOKEN_MONITOR_TRANSITIONS = False    # 是否記錄 Token 監控器的暫停/恢復切換訊息
LOG_TOOL_CALL_PARAMETERS = False         # 是否在一般日誌中完整輸出工具呼叫參數 (False時僅保留工具名稱)


# ============================================================
# --- 7. 記憶與快取設定 ---
# ============================================================
MEMORY_DIR             = os.path.join(BASE_DIR, "memory")          # 短期記憶（當日）
CACHE_DIR              = os.path.join(BASE_DIR, "data", "cache")    # 搜尋快取

# ============================================================
# --- 8. Agent 執行參數 ---
# ============================================================
AGENT_MAX_STEPS    = 20    # 軟預算：每輪對話的工具執行步驟數。用盡後自動續做（見下）
AGENT_MAX_STEPS_HARD = 60  # 硬上限：軟預算續做後的總輪數天花板，防止無限迴圈
AGENT_TEMPERATURE  = 0.2
AGENT_TOP_P        = 0.95   # 累積機率採樣
AGENT_TOP_K        = 65    # 前 K 個熱門詞彙採樣

AGENT_MAX_WORKERS  = 3     # 工具並發執行執行緒數

# 任務結尾安全網判定門檻。
# 注意語意已變（conv_10b6f8fed6f9 檢討）：chat_router 的安全網**不再**用
# 「最後一則 assistant < 此值」當觸發條件——58 字的過場句會被誤判成收尾，
# 導致任務在步數用盡時被腰斬成半成品報告。該路徑改由 stall_detector 的
# 「安全網殺傷帶」接管（催促續做，工具維持開啟）。
# 此值現今只用於：安全網重試時的過短判定、mission_task_runner 的保底報告判定。
# 單一來源：chat_router / mission_task_runner / stall_detector 共用，避免門檻漂移。
SAFETY_SUMMARY_MIN = 150

# ============================================================
# --- 9. 工具執行逾時（秒）---
# ============================================================
TOOL_TIMEOUT_PYTHON   = 120    # run_python / run_python_file 執行逾時
TOOL_TIMEOUT_FETCH    = 15    # fetch_webpage / read_rss / get_weather 逾時
TOOL_TIMEOUT_INSTALL  = 60    # install_package 逾時
TOOL_TIMEOUT_AGENT    = 120   # execute_tool_calls 單一工具最長等待

# ============================================================
# --- 10. 工具行為參數 ---
# ============================================================
TOOL_SEARCH_MAX_RESULTS   = 5     # web_search 最終回傳結果上限
TOOL_SEARCH_STRATEGY1_MAX = 3     # 搜尋策略一：原始查詢結果數
TOOL_SEARCH_STRATEGY2_MAX = 2     # 搜尋策略二：網站強化結果數
TOOL_SEARCH_DELAY_MIN     = 2.0   # 搜尋前的最小隨機延遲 (秒)
TOOL_SEARCH_DELAY_MAX     = 5.0   # 搜尋前的最大隨機延遲 (秒)
TOOL_WEBPAGE_MAX_LEN      = 4000  # fetch_webpage 截斷字元上限
TOOL_SUMMARIZE_TRIGGER    = 500   # fetch_webpage 觸發摘要的最小長度
TOOL_SEARCH_SUMMARIZE_TRIGGER = 300  # web_search 觸發摘要的最小長度
TOOL_OUTPUT_MAX_CHARS        = 80000  # 單筆工具輸出回傳 LLM 的字元上限（防止 context 爆量，超過截斷）
SEARCH_CACHE_ENABLED         = True   # 每日搜尋快取：當天內相同 web_search/read_rss 查詢直接命中，節省開銷

# ── 搜尋工具呼叫預算（整任務總次數硬上限，由程式碼強制執行）──
# 超過上限後，工具呼叫將被系統攔截並回傳警告，AI 必須用已有資料撰寫報告
SEARCH_BUDGET_WEB_SEARCH    = 12   # web_search 整任務上限次數（2026-09-30：log 顯示 10 經常撞牆 75 次/35 天，放寬至 12；rss/fetch 不動）
SEARCH_BUDGET_READ_RSS      = 6    # read_rss 整任務上限次數
SEARCH_BUDGET_FETCH_WEBPAGE = 16   # fetch_webpage 整任務上限次數

# ============================================================
# --- 11. Token / 對話壓縮參數 ---
# ============================================================
TOKEN_CHARS_PER_TOKEN        = 1.5     # token 估算係數（中文環境約 1.5-2.0，設為 1.5 保留適度緩衝）
COMPRESS_RATIO               = 0.8     # 壓縮觸發門檻固定值（不再由 UI 調整，0-1）
COMPRESS_KEEP_ROUNDS         = 5       # 壓縮後保留最近幾輪對話（user+assistant各1），10 輪約可提供 20 次發言的上下文
COMPRESS_FALLBACK_MSGS       = 5       # 摘要失敗時 fallback 截斷保留訊息數
WORKING_MEMORY_KEEP_HISTORY  = 3       # 壓縮後，在 system prompt 中保留的歷史摘要筆數

# ============================================================
# --- 12. 摘要 / 壓縮參數 ---
# ============================================================
SUMMARY_WEBPAGE_INPUT_LIMIT  = 2000  # 網頁摘要：送入 LLM 的最大字元數
SUMMARY_WEBPAGE_MAX_TOKENS   = 1024  # 網頁摘要：LLM 最大輸出 token（調高以容納完整 URL）
SUMMARY_WEBPAGE_FALLBACK_LEN = 300   # 網頁摘要失敗時保留字元數

SUMMARY_CONV_TRUNCATE_LEN    = 500   # 對話壓縮：單則 assistant 訊息截短長度（原200太短，結論常在後半段）
SUMMARY_CONV_MAX_TOKENS      = 2048  # 對話壓縮：LLM 最大輸出 token

# ============================================================
# --- 13. UI 設定 ---
# ============================================================
APP_TITLE    = "AutoAgent Pro v2"
APP_ICON     = "⚡"
APP_SUBTITLE = "基於模組化架構的資深 Agent 系統"

# ============================================================
# --- 14. 技能 / 核心規則設定 ---
# ============================================================
SKILLS_DIR         = os.path.join(BASE_DIR, "skills")
CORE_RULE_FILE     = "核心規範/核心規則.md"                      # 核心規則檔名
SKILL_INJECT_TAG   = "【動態載入技能】"                   # 技能注入標記
SKILL_FINGERPRINT_LEN = 80                              # 技能去重用指紋長度（字元）

# ============================================================
# --- 15. 推理模型設定 ---
# ============================================================

# REASONING_EFFORT_MODELS 由 providers.py 的 model_reasoning_modes 自動推算，
# 不需手動維護兩份清單。session_router 的 is_effort_model 判斷已改用 get_reasoning_mode()。
# 此處保留一份快取供需要 import 的舊程式碼使用（向後相容），啟動時由 providers 填充。
def _build_effort_models_list() -> list[str]:
    """從 PROVIDER_REGISTRY 蒐集所有 reasoning_mode == 'effort' 的模型名稱"""
    try:
        from providers import PROVIDER_REGISTRY
        result = []
        for cfg in PROVIDER_REGISTRY.values():
            for m, mode in cfg.get("model_reasoning_modes", {}).items():
                if mode == "effort":
                    result.append(m)
                    # 也加入不帶 provider prefix 的短名稱（向後相容）
                    short = m.split("/")[-1]
                    if short != m:
                        result.append(short)
        return result
    except Exception:
        return []

REASONING_EFFORT_MODELS: list[str] = _build_effort_models_list()
REASONING_EFFORT_DEFAULT = "low"   # effort 模型預設強度

# ============================================================
# --- 16. 對話日誌設定 ---
# ============================================================
SESSION_LOG_DIR      = os.path.join(BASE_DIR, "session_logs")  # JSONL 對話日誌目錄
SESSION_ID_PREFIX    = "任務"                                    # 對話編號前綴

# ============================================================
# --- 17. 技能自動卸載設定（新增）---
# ============================================================
SKILL_UNLOAD_KEEP_ROUNDS = 3        # 保留最近幾輪有使用的技能（超過則卸載）
SKILL_UNLOAD_ENABLED = True          # 是否啟用技能自動卸載

# ============================================================
# --- 18. 技能與工具對應映射（新增）---
# ============================================================
# 用於從工具名稱反推是哪個技能被使用
# 可手動維護，也可讓系統自動學習擴充
SKILL_TOOL_MAP = {
    "新聞搜尋": ["read_rss", "web_search", "fetch_webpage"],
    "GARCH波動率分析": ["run_python", "run_python_file"],
    "Yahoo股價獲取器": ["run_python", "run_python_file"],
    "PPT產生與編輯": ["pptx_manager"],
    "DOCX產生與編輯": ["docx_manager"],
    "XLSX產生與編輯": ["xlsx_manager"],
}

# ============================================================
# --- 自動建立必要目錄 ---
# ============================================================
def init_directories():
    """啟動時自動檢查並建立所有必要目錄"""
    # 建立所有可讀寫目錄與系統必要目錄
    target_dirs = ALLOWED_PATHS + [LOG_DIR, MEMORY_DIR, CACHE_DIR, SESSION_LOG_DIR]
    for path in target_dirs:
        if not os.path.exists(path):
            try:
                os.makedirs(path, exist_ok=True)
            except Exception as e:
                print(f"⚠️  建立目錄失敗：{path} ({e})")

init_directories()