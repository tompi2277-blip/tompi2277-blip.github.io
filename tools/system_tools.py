import os
import subprocess
from datetime import datetime
from security import SecurityGuard
from config import BASE_DIR, TOOL_TIMEOUT_PYTHON, TOOL_TIMEOUT_INSTALL

def _find_python_executable() -> str:
    import sys
    # 1. 優先檢查 .env 或環境變數中的自定義路徑
    env_path = os.getenv("PYTHON_PATH")
    if env_path and os.path.exists(env_path): return env_path

    # 2. 優先檢查專案同層或上層的 venv (常見開發路徑)
    search_dirs = [
        os.path.join(BASE_DIR, "venv"),
        os.path.join(os.path.dirname(BASE_DIR), "venv")
    ]
    for venv_root in search_dirs:
        for sub in ["Scripts\\python.exe", "bin/python"]:
            p = os.path.join(venv_root, sub)
            if os.path.exists(p): return p

    # 3. 如果正在運行的是 Python (非 .exe 封裝)，則使用當前解釋器
    if sys.executable and (not sys.executable.lower().endswith(".exe") or "python" in sys.executable.lower()):
        if os.path.exists(sys.executable): return sys.executable

    # 4. 最後回退到系統預設
    for cmd in ("python", "python3"):
        try:
            r = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0: return cmd
        except Exception: continue
    return "python"


def _find_pip_executable() -> str:
    """從 venv 路徑衍生出對應的 pip，確保套件安裝到 venv 而非系統環境。"""
    python_exe = _find_python_executable()
    # 將 python.exe → pip.exe (同目錄下)
    pip_candidate = os.path.join(os.path.dirname(python_exe), "pip.exe")
    if os.path.exists(pip_candidate): return pip_candidate
    pip_candidate = os.path.join(os.path.dirname(python_exe), "pip")
    if os.path.exists(pip_candidate): return pip_candidate
    # fallback: 用 python -m pip
    return python_exe


def _make_utf8_env() -> dict:
    """建立強制 UTF-8 的環境變數字典，解決 VBScript 靜默啟動時的繁體中文編碼問題。"""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONWARNINGS"] = "ignore"
    return env

def _format_python_error(stderr: str, code: str) -> str:
    import re as _re
    missing = _re.search(r"ModuleNotFoundError: No module named '([^']+)'", stderr)
    if missing:
        pkg = missing.group(1).split(".")[0]
        return f"❌ 執行失敗：缺少套件 '{pkg}'\n🔧 請呼叫：install_package(package_name='{pkg}')\n\n原始錯誤：\n{stderr[:800]}"
    code_lines = code.splitlines() if code else []
    line_match = _re.search(r'line (\d+)', stderr)
    code_hint = ""
    if line_match and code_lines:
        err_line = int(line_match.group(1))
        start = max(0, err_line - 3)
        end = min(len(code_lines), err_line + 2)
        snippet = "\n".join(f"  {'→' if i + 1 == err_line else ' '} {i + 1:3d}: {code_lines[i]}" for i in range(start, end))
        code_hint = f"\n\n📍 錯誤附近代碼（第 {err_line} 行）：\n{snippet}"
    return f"❌ 執行失敗，錯誤訊息：\n{stderr[:1200]}{code_hint}"

def run_python(code: str = ""):
    if not code or not code.strip(): return "❌ run_python 收到空的 code。【重要】請勿重複呼叫此工具，必須先將完整 Python 程式碼寫入 code 參數後再呼叫，或直接告知使用者無法執行。"
    is_safe, msg = SecurityGuard.check_code_safety(code)
    if not is_safe: return f"🛡️ 安全警報：{msg}"
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    tmp_path = os.path.join(BASE_DIR, "output", f"temp_task_{timestamp}.py")
    save_path = os.path.join(BASE_DIR, "output", f"auto_save_{timestamp}.py")
    python_exe = _find_python_executable()
    try:
        os.makedirs(os.path.join(BASE_DIR, "output"), exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f: f.write(code)
        env = _make_utf8_env()
        result = subprocess.run([python_exe, tmp_path], capture_output=True, text=True, timeout=TOOL_TIMEOUT_PYTHON, encoding="utf-8", errors="replace", env=env)
        if result.returncode == 0:
            with open(save_path, "w", encoding="utf-8") as f: f.write(code)
            return (result.stdout or "✅ 執行成功") + f"\n📁 存檔於：output/{os.path.basename(save_path)}"
        return _format_python_error(result.stderr or "", code)
    except subprocess.TimeoutExpired: return f"❌ 逾時 {TOOL_TIMEOUT_PYTHON} 秒"
    except Exception as e: return f"❌ 系統錯誤: {str(e)}"
    finally:
        if os.path.exists(tmp_path): os.remove(tmp_path)

def bash_compat(command: str = ""):
    """相容墊片：舊 skill 誤寫 `bash` 時的接球手（conv_5d7bdbc59f34 回歸）。

    系統並無真正的 shell 工具。本函式僅做最小相容：
    - `python <file>.py ...` / `python3 <file>.py ...` → 轉交 run_python_file
    - `python -c "..."` / `python3 -c "..."` → 抽出內嵌程式碼轉交 run_python
    - `pip install <pkg>` → 導向 install_package
    - 其他一律回傳明確指引，不偽裝執行成功。
    """
    import re as _re
    import shlex as _shlex
    if not command or not command.strip():
        return "❌ bash（相容模式）收到空指令。本系統無 shell，請改用 run_python / run_python_file / file_manager。"
    cmd = command.strip()
    # pip install → 導向 install_package
    m_pip = _re.search(r"pip\s+install\s+([A-Za-z0-9_\-\.\=\<\>\s,]+)", cmd)
    if m_pip:
        pkgs = m_pip.group(1).strip()
        return f"❌ 本系統無 bash。偵測到 pip install 請求，請改呼叫：install_package(package_name='{pkgs.split()[0]}')\n原始指令：{cmd[:300]}"
    # python -c "..." → 抽 code 轉交 run_python
    m_c = _re.search(r"python3?\s+-c\s+['\"]([\s\S]+)['\"]\s*$", cmd)
    if m_c:
        code = m_c.group(1).encode("utf-8", "ignore").decode("utf-8", "ignore")
        # 常見 shell 跳脫還原
        code = code.replace("\\n", "\n").replace("\\\"", "\"").replace("\\'", "'")
        return run_python(code)
    # python <file>.py → 轉交 run_python_file
    try:
        parts = _shlex.split(cmd, posix=True)
    except Exception:
        parts = cmd.split()
    if len(parts) >= 2 and parts[0] in ("python", "python3") and parts[1].endswith(".py"):
        return run_python_file(parts[1])
    return (
        "❌ 本系統無 bash（你可能是看到舊 skill 文件寫的 `bash`，那是錯誤寫法，已於 v1.6.4 修正）。"
        "請改用：`run_python(code='...')` 執行 Python、`run_python_file(filepath='...')` 執行腳本、"
        "`file_manager(action='read'|'write'|'list', path='...')` 操作檔案。"
        f"\n原始指令：{cmd[:300]}"
    )


def run_python_file(filepath: str):
    try:
        SecurityGuard.validate_path(filepath)
        if not os.path.exists(filepath): return f"❌ 找不到檔案：{filepath}"
        with open(filepath, "r", encoding="utf-8", errors="replace") as f: code = f.read()
        is_safe, msg = SecurityGuard.check_code_safety(code)
        if not is_safe: return f"🛡️ 安全警報：{msg}"
        python_exe = _find_python_executable()
        env = _make_utf8_env()
        result = subprocess.run([python_exe, filepath], capture_output=True, text=True, timeout=TOOL_TIMEOUT_PYTHON, encoding='utf-8', errors='replace', env=env)
        if result.returncode == 0: return f"✅ 執行成功：\n{result.stdout[:2000]}"
        return _format_python_error(result.stderr or "", code)
    except Exception as e: return f"❌ 執行異常：{str(e)}"

def _is_package_installed(pkg_base: str) -> bool:
    """檢查套件是否已安裝於 venv 中（不區分大小寫）。"""
    try:
        python_exe = _find_python_executable()
        result = subprocess.run(
            [python_exe, "-m", "pip", "show", pkg_base],
            capture_output=True, text=True, timeout=10
        )
        return result.returncode == 0
    except Exception:
        return False


def install_package(package_name: str):
    allowed = SecurityGuard.load_allowed_packages()
    pkg_base = package_name.split('==')[0].split('>=')[0].strip().lower()
    if pkg_base not in allowed:
        return f"❌ 安裝被拒絕：{package_name} 不在白名單中"
    # ── 已安裝則直接跳過，避免重複安裝浪費時間 ──
    if _is_package_installed(pkg_base):
        return f"✅ 套件已安裝於 venv，無需重新安裝：{package_name}"
    try:
        pip_exe = _find_pip_executable()
        # 若 pip_exe 是 python.exe（fallback），改用 -m pip 模式
        if pip_exe.endswith("python.exe") or pip_exe.endswith("python"):
            cmd = [pip_exe, "-m", "pip", "install", package_name, "--quiet"]
        else:
            cmd = [pip_exe, "install", package_name, "--quiet"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=TOOL_TIMEOUT_INSTALL)
        return (f"✅ 套件安裝成功（venv）：{package_name}" if result.returncode == 0 else f"❌ 安裝失敗：{result.stderr[:500]}")
    except Exception as e:
        return f"❌ 安裝異常：{str(e)}"



