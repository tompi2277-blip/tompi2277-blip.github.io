import sys
import os

def ensure_venv():
    """
    強制檢查當前運行環境是否為虛擬環境 (venv)。
    若偵測到在全域環境運行，將印出警告並退出程式。
    """
    # 1. 檢查 sys.prefix 與 sys.base_prefix 是否相同
    # 在 venv 中，這兩個值應該不同
    if sys.prefix == sys.base_prefix:
        print("\n" + "="*60)
        print("ERROR: Environment Error")
        print("="*60)
        print("Detected: Running in GLOBAL Python environment.")
        print("\n為避免環境污染與編碼衝突，請務必使用虛擬環境 (venv)：")
        print("1. 點擊 [Silent_Start.vbs] 啟動 (推薦)")
        print("2. 點擊 [Auto_Agent.bat] 啟動")
        print("3. 手動激活 venv 後執行: python app.py")
        print("="*60 + "\n")
        sys.exit(1)

    # 2. 針對 Windows 的額外編碼檢查 (與 VBS/BAT 同步)
    if os.name == 'nt':
        is_utf8 = os.environ.get("PYTHONUTF8") == "1"
        if not is_utf8:
            print("INFO: Windows environment detected without PYTHONUTF8=1.")
            print("Recommendation: Launch via Silent_Start.vbs for best compatibility.")

if __name__ == "__main__":
    # 直接執行此檔案可進行測試
    ensure_venv()
    print("OK: Environment check passed.")
