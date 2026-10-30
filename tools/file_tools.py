import os
import json
import pandas as pd
from datetime import datetime
from security import SecurityGuard
from config import BASE_DIR

def file_manager(action: str, path: str, content: str = None, start_char: int = 0, max_chars: int = 65536):
    """檔案管理：read, write, list, delete"""
    try:
        SecurityGuard.validate_path(path, action)
        if action == "write":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f: f.write(content)
            if os.path.exists(path) and os.path.getsize(path) > 0:
                return f"✅ 檔案已確認寫入：{path} 大小：{os.path.getsize(path)} bytes"
            return f"❌ 寫入後驗證失敗"
        elif action == "read":
            if not os.path.exists(path): return "❌ 檔案不存在"
            file_size = os.path.getsize(path)
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    f.seek(start_char)
                    data = f.read(max_chars)
                    # 嘗試多讀一個字元判斷是否還有後續
                    has_more = len(f.read(1)) > 0
                    
                result = data
                if start_char > 0 or has_more:
                    header = f"⚠️ 檔案總大小: {file_size} bytes。目前讀取範圍: {start_char} ~ {start_char + len(data)} 字元。\n"
                    if has_more:
                        header += f"👉 還有後續內容！若要繼續讀取，請再次呼叫 read 並設定 start_char={start_char + len(data)}\n"
                    header += "─" * 40 + "\n"
                    result = header + result
                return result
            except UnicodeDecodeError:
                return "❌ 檔案非純文字格式，無法直接讀取。"
        elif action == "list":
            target_dir = path if os.path.isdir(path) else os.path.dirname(path)
            files = os.listdir(target_dir)
            return f"📂 目錄 {target_dir} 下的檔案：\n" + "\n".join(files)
        elif action == "delete":
            if os.path.exists(path): 
                os.remove(path)
                return f"✅ 已刪除：{path}"
            return "❌ 檔案不存在"
        return "❌ 未知操作"
    except Exception as e: return f"❌ 失敗: {str(e)}"

def excel_export(data: str, filename: str = None, sheet_name: str = "工作表1"):
    """將 JSON 資料匯出為 Excel"""
    try:
        records = json.loads(data)
        if not isinstance(records, list): return "❌ 資料必須是 list of dict"
        if not filename: filename = f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        filename = os.path.basename(filename)  # 避免 AI 手動加上 output/ 導致路徑疊加
        if not filename.endswith(".xlsx"): filename += ".xlsx"
        save_path = os.path.join(BASE_DIR, "output", filename)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        pd.DataFrame(records).to_excel(save_path, index=False, sheet_name=sheet_name)
        return f"✅ Excel 已儲存：{save_path}"
    except Exception as e: return f"❌ 匯出失敗: {str(e)}"
