import os
import base64
from datetime import datetime
from security import SecurityGuard
from config import BASE_DIR

def screenshot(filename: str = None):
    """截取畫面"""
    try:
        import pyautogui
        if not filename: filename = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        if not filename.endswith(".png"): filename += ".png"
        save_path = os.path.join(BASE_DIR, "output", filename)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        pyautogui.screenshot().save(save_path)
        return f"✅ 截圖已儲存：{save_path}"
    except Exception as e: return f"❌ 截圖失敗: {str(e)}"

def read_image(path: str, question: str = "請描述這張圖片的內容") -> dict:
    """底層讀取圖片提供視覺模型"""
    try:
        SecurityGuard.validate_path(path)
        if not os.path.exists(path): return {"error": f"❌ 找不到圖片：{path}"}
        ext = os.path.splitext(path)[1].lower()
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(ext, "image/png")
        with open(path, "rb") as f: b64 = base64.b64encode(f.read()).decode("utf-8")
        return {"__type__": "image_analysis", "image_b64": b64, "mime": mime, "question": question, "path": path}
    except Exception as e: return {"error": f"❌ 讀取圖片失敗：{str(e)}"}
