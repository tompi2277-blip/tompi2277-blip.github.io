from config import TOPICS, SKILLS_DIR, CORE_RULE_FILE
from memory_manager import save_memory, load_memory, delete_memory

# 瀏覽器工具（Playwright）
try:
    from browser_tool import BROWSER_TOOLS_MAP, BROWSER_TOOLS_SCHEMA
    _browser_available = True
except Exception:
    BROWSER_TOOLS_MAP = {}
    BROWSER_TOOLS_SCHEMA = []
    _browser_available = False

# ── 從子模組匯入具體實作 ──
from .web_tools import web_search, fetch_webpage, read_rss
from .system_tools import run_python, run_python_file, install_package, bash_compat
from .file_tools import file_manager, excel_export
from .media_tools import screenshot, read_image
from .pptx_tools import pptx_manager
from .xlsx_tools import xlsx_manager
try:
    from .docx_tools import docx_manager
    _docx_available = True
except ImportError:
    docx_manager = None
    _docx_available = False

try:
    from .pdf_tools import pdf_manager
    _pdf_available = True
except ImportError:
    pdf_manager = None
    _pdf_available = False

try:
    from .blogger_tool import blogger_manager
    _blogger_available = True
except ImportError:
    blogger_manager = None
    _blogger_available = False

DOCX_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "docx_manager",
            "description": "Word 文件管理工具。支援建立 (create)、讀取內容 (read)、追加內容 (append) 以及編輯內容 (edit)。所有產出檔案將儲存於 output/ 目錄。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "read", "append", "edit"],
                        "description": "操作類型"
                    },
                    "path": {"type": "string", "description": "Word 檔案名稱或路徑 (如: report.docx)"},
                    "data": {
                        "type": "string", 
                        "description": "JSON 格式內容。create/append 時包含 title 與 content 列表；edit 時包含 edits 列表。"
                    }
                },
                "required": ["action", "path"]
            }
        }
    }
]

XLSX_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "xlsx_manager",
            "description": "Excel 文件進階管理工具。支援建立 (create)、讀取 (read)、結構資訊 (info)、編輯單元格 (edit)、套用公式 (formula)、樞紐分析 (pivot) 與數據清洗 (clean)。path 可為絕對路徑或相對路徑（如 uploads/ECODATA.xlsx、data/檔案.xlsx），裸檔名（如 report.xlsx）會存到 output/。⚠️ xlsx 為二進位格式，必須使用本工具讀取，禁止使用 file_manager 的 read。⚠️ 大型檔案讀取會爆 context：請先用 info 了解結構與統計，需要樣本資料再以 read 搭配 columns/start_row/max_rows 分頁讀取（預設只回傳前 20 列）；完整的統計分析與建模請改用 run_python 只輸出小結果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "read", "info", "edit", "formula", "pivot", "clean"],
                        "description": "操作類型"
                    },
                    "path": {"type": "string", "description": "Excel 檔案名稱或路徑 (如: report.xlsx、uploads/ECODATA.xlsx)"},
                    "data": {
                        "type": "string", 
                        "description": "JSON 格式內容。create 包含資料列表；read 可指定 sheet_name、columns（欄位陣列）、start_row（分頁起點，預設 0）、max_rows（筆數，預設 20、上限 200）；edit/formula/pivot/clean 包含各自動作所需的參數。"
                    }
                },
                "required": ["action", "path"]
            }
        }
    }
]

PDF_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "pdf_manager",
            "description": "PDF 文件管理工具。支援讀取文字 (read)、搜尋關鍵字 (search)、獲取頁數 (page_count)、提取表格 (extract_tables)、獲取元數據 (metadata)、提取頁面 (extract_pages)、合併 (merge)、分割 (split) 與旋轉 (rotate)。⚠️ 為節省 token，建議先用 page_count 確認頁數，再用 search 找關鍵字，最後才用 read 讀取特定頁面。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["read", "search", "page_count", "extract_tables", "metadata", "extract_pages", "merge", "split", "rotate"],
                        "description": "操作類型"
                    },
                    "path": {"type": "string", "description": "PDF 檔案名稱或路徑 (如: report.pdf)"},
                    "data": {
                        "type": "string", 
                        "description": "JSON 格式內容。read 可指定 pages/max_chars；search 需指定 keyword；extract_tables 可指定 page；merge 為 PDF 路徑陣列。"
                    }
                },
                "required": ["action"]
            }
        }
    }
]

BLOGGER_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "blogger_manager",
            "description": (
                "Google Blogger 網誌管理工具（Blogger API v3）。支援：status（查授權狀態）、"
                "authorize（首次 OAuth 授權，會開瀏覽器）、list_blogs（列出可管理網誌）、"
                "list_posts（文章列表）、get_post（讀取單篇文章）、create_post（新增文章）、"
                "update_post（修改文章）、delete_post（刪除文章）、upload_image（上傳本機圖片到 imgbb）。"
                "create_post / update_post 的 content 必須是 HTML；labels 可傳逗號分隔字串或陣列。"
                "首次使用請先 list_blogs；若未授權會提示先執行 authorize。"
                "blog_id 省略時會讀 .env 的 BLOGGER_BLOG_ID。"
                "create_post 可搭配 publish_at 排程未來發布（RFC3339），is_draft=true 則存草稿。"
                "⚠️ delete_post 無法復原，呼叫前請先向使用者確認。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "authorize", "list_blogs", "list_posts",
                                 "get_post", "create_post", "update_post", "delete_post",
                                 "upload_image"],
                        "description": "操作類型"
                    },
                    "blog_id": {"type": "string", "description": "Blogger 網誌 ID（list_blogs 可取得）"},
                    "post_id": {"type": "string", "description": "文章 ID"},
                    "title": {"type": "string", "description": "文章標題"},
                    "content": {"type": "string", "description": "文章內容（HTML）"},
                    "labels": {"type": "string", "description": "標籤，逗號分隔"},
                    "max_results": {"type": "integer", "description": "list_posts 回傳筆數（預設 10，上限 50）"},
                    "page_token": {"type": "string", "description": "list_posts 分頁 token"},
                    "status": {"type": "string", "description": "list_posts 狀態篩選：draft / live / scheduled"},
                    "order_by": {"type": "string", "enum": ["published", "updated"], "description": "list_posts 排序"},
                    "is_draft": {"type": "boolean", "description": "create_post 是否存為草稿（預設 false = 直接發布）"},
                    "max_chars": {"type": "integer", "description": "get_post 回傳內容上限（預設 12000 字元）"},
                    "view": {"type": "string", "enum": ["ADMIN", "AUTHOR", "READER"], "description": "讀取視角（預設 ADMIN，才看得到草稿）"},
                    "publish_at": {"type": "string", "description": "create_post 排程發布時間（RFC3339，如 2026-12-07T08:00:00+08:00）；is_draft=true 時忽略"},
                    "image_path": {"type": "string", "description": "upload_image 的圖片路徑（如 output/chart.png）"}
                },
                "required": ["action"]
            }
        }
    }
]

from .base_tools import load_skill, get_weather

# ── 工具地圖 (Implementation Map) ──
# 舊 skill 相容別名（不進 TOOLS_SCHEMA，避免教 LLM 用舊名；僅接住歷史呼叫）：
# - python_execution → run_python（conv_5d7bdbc59f34：skill 誤寫舊名，LLM 實際該呼叫 run_python）
# - bash → bash_compat 墊片（僅轉交 python -c / python *.py / pip install，其餘回明確指引）
TOOLS_MAP = {
    "web_search":      web_search,
    "run_python":      run_python,
    "python_execution": run_python,
    "bash":            bash_compat,
    "fetch_webpage":   fetch_webpage,
    "file_manager":    file_manager,
    "load_skill":      load_skill,
    "get_weather":     get_weather,
    "save_memory":     save_memory,
    "load_memory":     load_memory,
    "delete_memory":   delete_memory,
    "screenshot":      screenshot,
    "run_python_file": run_python_file,
    "install_package": install_package,
    "read_image":      read_image,
    "excel_export":    excel_export,
    "pptx_manager":    pptx_manager,
    "xlsx_manager":    xlsx_manager,
    "read_rss":        read_rss,
    **BROWSER_TOOLS_MAP,
}

if _docx_available:
    TOOLS_MAP["docx_manager"] = docx_manager

if _pdf_available:
    TOOLS_MAP["pdf_manager"] = pdf_manager

if _blogger_available:
    TOOLS_MAP["blogger_manager"] = blogger_manager

# ── 工具模式 (Definition Schema) ──
_topic_keys = "、".join(TOPICS.keys()) if TOPICS else "新聞、金融、科技"

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "搜尋網路取得即時資訊。⚠️ 查詢新聞／時事／財經資訊時，必須優先使用 read_rss，只有當 read_rss 結果不足時才改用此工具。搜尋結果將回傳網頁標題、連結與摘要。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜尋關鍵字"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": "執行 Python 代碼進行複雜運算、數據清理或繪製圖表。代碼中如涉及繪圖，必須使用 Microsoft JhengHei 支援中文。所有產出的檔案（如圖表、報表）必須儲存於 output/ 目錄中。",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "要執行的 Python 完整程式碼。⚠️ 程式碼中的引號（' \"）、反斜線（\\）和換行必須用 JSON escape（如 \\n, \\\", \\\\），否則 JSON 解析會失敗。"}
                },
                "required": ["code"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_manager",
            "description": "檔案系統操作工具。支援 read (讀取內容)、write (寫入內容)、list (列出目錄檔案)、delete (刪除檔案)。操作路徑需在允許範圍內。讀取超大檔案時支援分段讀取 (預設最大 65536 字元)。⚠️ read 僅適用於純文字檔；xlsx/pdf/pptx/docx/圖片等二進位檔請改用對應工具（xlsx_manager、pdf_manager、pptx_manager、docx_manager、read_image）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string", 
                        "enum": ["read", "write", "list", "delete"],
                        "description": "操作動作"
                    },
                    "path":    {"type": "string", "description": "目標檔案或資料夾路徑"},
                    "content": {"type": "string", "description": "寫入內容（僅限 write 動作）"},
                    "start_char": {"type": "integer", "description": "讀取起始字元位置 (預設 0，僅限 read)"},
                    "max_chars": {"type": "integer", "description": "最大讀取字元數 (預設 65536，僅限 read)"}
                },
                "required": ["action", "path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_rss",
            "description": f"讀取新聞 RSS Feed 或進行 Google News RSS 搜尋。這是獲取最新時事、財經、科技動態的首選工具。參數 topic 支援：{_topic_keys}。",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "主題名稱（對應 topics.json）"},
                    "query": {"type": "string", "description": "搜尋關鍵字（自動組合成 Google News RSS 搜尋 URL）"},
                    "url": {"type": "string", "description": "手動指定 RSS URL（選填）"},
                    "max_items": {"type": "integer", "default": 10, "description": "回傳條目數量"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "從系統技能庫載入特定的 .md 指引文件，包含子目錄技能。請提供相對於 skills/ 的完整路徑，例如：數據分析/GARCH波動率分析.md。呼叫後 Agent 行為將根據該技能規範優化。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {"type": "string", "description": "技能檔案名稱或相對路徑，例如：數據分析/資料分析.md"}
                },
                "required": ["skill_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "獲取特定城市的最新天氣預報與即時氣溫。⚠️ 根據核心規則，Agent 必須先透過 read_rss 檢查天氣概況，確保資訊一致性後始得使用此工具取得細部數值。",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "城市名稱（不含市字，例如：台北、台中、紐約）"}
                },
                "required": ["city"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_image",
            "description": "讀取圖片內容並轉交給視覺語言模型進行分析。常用於 read_python 產生圖表後的結果確認或分析用戶上傳的圖片。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "圖片檔案路徑，例如：output/chart.png"},
                    "question": {"type": "string", "description": "關於這張圖片要問模型的問題"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "excel_export",
            "description": "將 JSON 格式的列表資料匯出為專業的 Excel (.xlsx) 檔案。適合處理清單、比較表或數據匯總。",
            "parameters": {
                "type": "object",
                "properties": {
                    "data": {"type": "string", "description": "JSON 格式字符串，必須為 list of objects"},
                    "filename": {"type": "string", "description": "輸出檔名"},
                    "sheet_name": {"type": "string", "description": "工作表名稱"}
                },
                "required": ["data"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "pptx_manager",
            "description": "PowerPoint 簡報管理工具。支援建立 (create)、讀取結構 (read)、追加投影片 (append) 以及編輯內容 (edit)。所有產出檔案將儲存於 output/ 目錄。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "read", "append", "edit"],
                        "description": "操作類型"
                    },
                    "path": {"type": "string", "description": "PPT 檔案名稱或路徑 (如: report.pptx)"},
                    "data": {
                        "type": "string", 
                        "description": "JSON 格式內容。create/append 時包含 slides 陣列；edit 時包含 edits 陣列。"
                    }
                },
                "required": ["action", "path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "存儲用戶偏好、長期背景或對話中需要持久保留的資訊。long 代表長期，short 代表本會話短期記憶。",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "記憶內容"},
                    "memory_type": {"type": "string", "enum": ["long", "short", "auto"]}
                },
                "required": ["content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_memory",
            "description": "刪除指定的對話記憶。適用於移除過時或錯誤的長期記憶（例如：用戶已更改偏好、錯誤的日期等）。關鍵字匹配成功即刪除。",
            "parameters": {
                "type": "object",
                "properties": {
                    "content_keyword": {"type": "string", "description": "要刪除條目中包含的關鍵字，請確保足夠具體以免誤刪"},
                    "memory_type": {"type": "string", "enum": ["long", "short"], "default": "long"}
                },
                "required": ["content_keyword"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "load_memory",
            "description": "從資料庫中檢索已存儲的對話記憶或用戶背景。",
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_type": {"type": "string", "enum": ["long", "short"]}
                },
                "required": ["memory_type"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "截取當前桌面螢幕並存檔。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "檔名"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "深度抓取特定 URL 的純文字內容。適用於 web_search 之後對特定結果的詳細閱讀。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "網址"}
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_python_file",
            "description": "直接執行現存的 Python 指令碼文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filepath": {"type": "string", "description": "檔案路徑"}
                },
                "required": ["filepath"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "install_package",
            "description": "獲准後安裝必要的 Python 庫。僅限於預定義的白名單列表中。",
            "parameters": {
                "type": "object",
                "properties": {
                    "package_name": {"type": "string", "description": "如：pandas, requests, matplotlib"}
                },
                "required": ["package_name"]
            }
        }
    },
    *BROWSER_TOOLS_SCHEMA,
]

if _docx_available:
    TOOLS_SCHEMA.extend(DOCX_TOOLS_SCHEMA)

TOOLS_SCHEMA.extend(XLSX_TOOLS_SCHEMA)

if _pdf_available:
    TOOLS_SCHEMA.extend(PDF_TOOLS_SCHEMA)

if _blogger_available:
    TOOLS_SCHEMA.extend(BLOGGER_TOOLS_SCHEMA)
