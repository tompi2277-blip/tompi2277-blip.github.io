import os
import sys
from env_check import ensure_venv
ensure_venv()

import subprocess
import threading
import webbrowser
import time
import signal
import psutil
from PIL import Image
import pystray
from pystray import MenuItem as item

# --- 設定 ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(BASE_DIR, "tray_icon.png")
APP_URL = "http://localhost:8000/static/index.html"
DOCS_URL = "http://localhost:8000/docs"
PID_FILE = os.path.join(BASE_DIR, "logs", "uvicorn.pid")

# 重新導向 stdout 與 stderr 到日誌檔案，避免 pythonw.exe 無主控台導致的 print 錯誤，並方便排錯
log_dir = os.path.join(BASE_DIR, "logs")
if not os.path.exists(log_dir):
    os.makedirs(log_dir)
try:
    launcher_log = open(os.path.join(log_dir, "launcher.log"), "a", encoding="utf-8", buffering=1)
    sys.stdout = launcher_log
    sys.stderr = launcher_log
except Exception:
    pass

class AutoAgentTray:
    def __init__(self):
        self.process = None
        self.icon = None
        self.is_running = False
        self.lock = threading.RLock()
        self._syncing = False
        self._sync_proc = None

    @staticmethod
    def _join_cmdline(cmdline) -> str:
        if not cmdline:
            return ""
        if isinstance(cmdline, str):
            return cmdline
        return " ".join(str(part) for part in cmdline if part)

    @staticmethod
    def _kill_processes(processes, timeout: float = 5.0) -> int:
        """盡量以純 Python 終止一組 psutil process。"""
        targets = []
        seen = set()
        current_pid = os.getpid()
        for proc in processes:
            if not proc:
                continue
            pid = getattr(proc, "pid", None)
            if not pid or pid == current_pid or pid in seen:
                continue
            seen.add(pid)
            targets.append(proc)

        if not targets:
            return 0

        for proc in targets:
            try:
                proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
            except Exception:
                pass

        gone, _alive = psutil.wait_procs(targets, timeout=timeout)
        return len(gone)

    def _kill_process_tree_by_pid(self, pid: int, timeout: float = 5.0) -> int:
        """遞迴終止指定 PID 及其所有子進程。"""
        try:
            root = psutil.Process(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return 0
        except Exception:
            return 0

        try:
            descendants = root.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            descendants = []
        except Exception:
            descendants = []

        return self._kill_processes(descendants + [root], timeout=timeout)

    def _find_headless_browser_processes(self) -> list:
        """找出 Playwright 常見的無頭瀏覽器殘留進程。"""
        targets = []
        browser_names = {"chrome.exe", "chromium.exe", "chrome-headless-shell.exe"}
        headless_markers = (
            "--headless",
            "--remote-debugging-pipe",
            "--remote-debugging-port",
            "playwright",
            "chrome-headless-shell",
        )
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name not in browser_names:
                    continue
                if name == "chrome-headless-shell.exe":
                    targets.append(proc)
                    continue
                cmdline = self._join_cmdline(proc.info.get("cmdline")).lower()
                if any(marker in cmdline for marker in headless_markers):
                    targets.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue
        return targets

    def _sync_pid(self):
        """回傳套件同步子進程的 PID（不在同步時回傳 None）。"""
        proc = self._sync_proc
        return getattr(proc, "pid", None) if proc else None

    def _find_project_python_processes(self) -> list:
        """找出命令列仍指向本專案的 Python 殘留進程。"""
        targets = []
        base_dir = BASE_DIR.lower()
        current_pid = os.getpid()
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if proc.pid == current_pid or proc.pid == self._sync_pid():
                    continue
                name = (proc.info.get("name") or "").lower()
                if not name.startswith("python"):
                    continue
                cmdline = self._join_cmdline(proc.info.get("cmdline")).lower()
                # pip 的命令列含 `-r <專案>/requirements_agent.txt`，會誤觸
                # base_dir 條件而被當成孤兒殺掉，導致同步停在半途。
                if "-m pip" in cmdline or "pip install" in cmdline:
                    continue
                if base_dir in cmdline:
                    targets.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue
        return targets

    def find_python_executable(self):
        """尋找適合的 Python 解釋器 (優先使用 venv)"""
        search_dirs = [
            os.path.join(BASE_DIR, "venv"),
            os.path.join(os.path.dirname(BASE_DIR), "venv")
        ]
        for venv_root in search_dirs:
            # 優先使用 pythonw.exe (無視窗版本)
            for sub in ["Scripts\\pythonw.exe", "Scripts\\python.exe", "bin/python"]:
                p = os.path.join(venv_root, sub)
                if os.path.exists(p): return p
        return sys.executable

    def _kill_orphan_process(self):
        """啟動前清理：讀取 PID 檔並殺掉遺留的孤兒進程"""
        if not os.path.exists(PID_FILE):
            return
        try:
            with open(PID_FILE, "r") as f:
                old_pid = int(f.read().strip())
            if os.name == 'nt':
                killed_count = self._kill_process_tree_by_pid(old_pid, timeout=10.0)
                if killed_count > 0:
                    print(f"[*] 已清除孤兒進程 (PID: {old_pid})")
                else:
                    print(f"[*] 孤兒進程 {old_pid} 已不存在或無法終止（正常）")
            else:
                os.kill(old_pid, signal.SIGTERM)
                print(f"[*] 已清除孤兒進程 (PID: {old_pid})")
        except (ValueError, ProcessLookupError, FileNotFoundError):
            pass
        except Exception as e:
            print(f"[!] 清除孤兒進程時發生異常：{e}")
        finally:
            try:
                os.remove(PID_FILE)
            except FileNotFoundError:
                pass

    def _write_pid_file(self, pid: int):
        """將 uvicorn PID 寫入檔案，供下次啟動時清理用"""
        try:
            os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
            with open(PID_FILE, "w") as f:
                f.write(str(pid))
        except Exception as e:
            print(f"[!] 寫入 PID 檔失敗：{e}")

    def _remove_pid_file(self):
        """正常退出時刪除 PID 檔"""
        try:
            if os.path.exists(PID_FILE):
                os.remove(PID_FILE)
        except Exception:
            pass

    def start_server(self):
        """啟動 FastAPI 伺服器"""
        with self.lock:
            if self.is_running: return

            # 先清理上次異常退出遺留的孤兒進程
            self._kill_orphan_process()

            py_exe = self.find_python_executable()
            venv_bin = os.path.dirname(py_exe)
            uvicorn_exe = os.path.join(venv_bin, "uvicorn.exe")

            if os.path.exists(uvicorn_exe):
                cmd = [uvicorn_exe, "app:app", "--host", "0.0.0.0", "--port", "8000"]
            else:
                cmd = [py_exe, "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]

            log_dir = os.path.join(BASE_DIR, "logs")
            if not os.path.exists(log_dir): os.makedirs(log_dir)
            error_log = open(os.path.join(log_dir, "uvicorn_error.log"), "w", encoding="utf-8")

            # CREATE_NO_WINDOW = 0x08000000 (Windows 專用，隱藏黑視窗)
            self.process = subprocess.Popen(
                cmd,
                cwd=BASE_DIR,
                stdout=error_log,
                stderr=error_log,
                creationflags=0x08000000 if os.name == 'nt' else 0
            )
            self.is_running = True
            print(f"[*] Server process spawned (PID: {self.process.pid})")

            # 記錄 PID，以便下次啟動時清理孤兒進程
            self._write_pid_file(self.process.pid)

    def _kill_process_tree(self):
        """
        實際執行進程樹終止（不加鎖，供外層調用者管理鎖定）。
        正常情況下 taskkill < 3 秒完成；最多等 15 秒後放棄。
        """
        if not self.process:
            return False
        pid = self.process.pid
        self.process = None   # 先清掉，防止重複操作
        self.is_running = False

        if os.name == 'nt':
            killed = False
            # Phase 1: 純 Python 遞迴終止主進程樹 (uvicorn + MCP servers)
            try:
                killed_count = self._kill_process_tree_by_pid(pid, timeout=15.0)
                if killed_count > 0:
                    print(f"[*] 進程樹清理完成 (PID: {pid}, terminated={killed_count})")
                    killed = True
                else:
                    print(f"[*] 主進程 {pid} 已不存在或無法終止（正常）")
            except Exception as e:
                print(f"[!] 進程樹清理失敗：{e}")

            # Phase 2: 補殺可能殘留的 headless Chrome (Playwright 可能用獨立 process group)
            try:
                browser_count = self._kill_processes(self._find_headless_browser_processes(), timeout=5.0)
                if browser_count > 0:
                    print(f"[*] Headless 瀏覽器清理完成：終止 {browser_count} 個殘留進程")
            except Exception:
                pass

            return killed
        else:
            try:
                os.kill(pid, signal.SIGKILL)
                print(f"[*] SIGKILL 已送出 (PID: {pid})")
                return True
            except Exception as e:
                print(f"[!] kill 失敗：{e}")
                return False

    def _kill_all_orphans(self):
        """
        強力掃蕩：不依賴 self.process，直接用已知專案路徑掃蕩殘留進程。
        作為 _kill_process_tree 的加強補充，確保不留孤兒。
        """
        if os.name != 'nt':
            return
        try:
            count = self._kill_processes(self._find_project_python_processes(), timeout=10.0)
            if count > 0:
                print(f"[*] 孤兒清理完成：終止 {count} 個殘留進程")
        except Exception as e:
            print(f"[!] 孤兒清理異常：{e}")

    def stop_server(self):
        """
        同步停止伺服器（供 restart_server 使用）
        """
        with self.lock:
            self._kill_process_tree()
            self._remove_pid_file()
            print("[*] Server stopped")

    def restart_server(self):
        with self.lock:
            self.stop_server()
            time.sleep(1)
            self.start_server()

    def find_console_python(self):
        """取得可執行 pip 的主控台版 python。

        不能沿用 find_python_executable()：它優先挑 pythonw.exe，而 pythonw.exe
        沒有主控台，跑 pip 會吞掉輸出、甚至看錯誤訊息。
        """
        search_dirs = [
            os.path.join(BASE_DIR, "venv"),
            os.path.join(os.path.dirname(BASE_DIR), "venv")
        ]
        for venv_root in search_dirs:
            for sub in ["Scripts\\python.exe", "bin/python"]:
                p = os.path.join(venv_root, sub)
                if os.path.exists(p): return p
        return sys.executable

    def _notify(self, title, message):
        """寫入 launcher.log 並嘗試送出系統通知（通知失敗不影響流程）。"""
        print(f"[*] {title}：{message}")
        try:
            if self.icon:
                self.icon.notify(message, title)
        except Exception as e:
            print(f"[!] 系統通知失敗：{e}")

    def sync_packages(self):
        """同步 venv 套件至 requirements_agent.txt（背景 thread 執行）。

        刻意不使用 MessageBoxW 先跳確認：在 pystray 選單回呼執行緒上呼叫
        會建立巢狀訊息迴圈，出現「按了是但視窗不消失」且卡死的情形。
        使用者已明確點選選單項，此處再確認的價值低於其造成的風險。
        """
        if self._syncing:
            self._notify("同步環境套件", "已在同步中，請稍候。")
            return
        req_path = os.path.join(BASE_DIR, "requirements_agent.txt")
        if not os.path.exists(req_path):
            self._notify("同步環境套件", f"找不到 requirements_agent.txt：{req_path}")
            return
        self._syncing = True
        self._notify("同步環境套件", "開始同步，可能需要數十秒…")
        threading.Thread(target=self._run_sync, args=(req_path,), daemon=True).start()

    def _run_sync(self, req_path):
        try:
            py_exe = self.find_console_python()
            cmd = [py_exe, "-m", "pip", "install", "-r", req_path, "--no-input"]
            print(f"[*] 執行套件同步：{subprocess.list2cmdline(cmd)}")
            started = time.time()
            result = subprocess.Popen(
                cmd, cwd=BASE_DIR, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", creationflags=0x08000000 if os.name == 'nt' else 0
            )
            self._sync_proc = result
            try:
                stdout, stderr = result.communicate(timeout=1800)
            except subprocess.TimeoutExpired:
                result.kill()
                stdout, stderr = result.communicate()
                raise
            returncode = result.returncode
            elapsed = time.time() - started
            if returncode == 0:
                print(f"[+] 套件同步完成（{elapsed:.1f}s）")
                self._notify(
                    "同步環境套件",
                    f"同步完成（{elapsed:.1f} 秒）。\n若要讓伺服器用到新套件，請重新啟動服務。")
            else:
                lines = (stderr or stdout or "").strip().splitlines()
                detail = "\n".join(lines[-6:])
                print(f"[!] 套件同步失敗（exit {returncode}）：\n{detail}")
                self._notify(
                    "同步環境套件",
                    f"同步失敗（exit {returncode}）。\n{detail[-400:]}")
        except subprocess.TimeoutExpired:
            print("[!] 套件同步逾時（1800s）")
            self._notify("同步環境套件", "同步逾時（30 分鐘），已中止。")
        except Exception as e:
            print(f"[!] 套件同步異常：{e}")
            self._notify("同步環境套件", f"同步異常：{e}")
        finally:
            self._syncing = False
            self._sync_proc = None

    def open_browser(self):
        webbrowser.open(APP_URL)

    def open_docs(self):
        webbrowser.open(DOCS_URL)

    def on_exit(self, icon, item):
        """
        退出流程：
        1. 立即隱藏托盤圖示（UI 響應）
        2. 在背景 thread 中依序：kill 進程樹 → 刪 PID 檔 → 強力掃蕩孤兒 → os._exit(0)
        """

        # ✅ 同步關閉 tray，讓圖標立即消失，避免使用者覺得卡頓
        try:
            icon.visible = False
            icon.stop()
        except Exception:
            pass

        # ✅ 在背景 thread 中執行清理（非 daemon，確保清理完成才結束程式）
        def cleanup_and_exit():
            try:
                # 1. 殺主進程樹 (uvicorn → MCP servers → Chrome)
                self._kill_process_tree()

                # 2. 刪 PID 檔（移到 kill 之後：若 kill 失敗，下次啟動還能清孤兒）
                self._remove_pid_file()

                # 3. 獨立掃蕩殘留孤兒進程（防 Playwright 在獨立 process group 啟動 Chrome）
                self._kill_all_orphans()

            except Exception as e:
                print(f"[!] 清理過程發生未預期錯誤: {e}")
            finally:
                # 4. 確保程式一定會結束，不留殭屍 tray process
                print("[*] Exiting.")
                os._exit(0)

        if self._syncing:
                print("[!] 套件同步進行中即將結束：venv 可能停在半同步狀態，"
                      "請稍候再重新同步一次。")

        cleanup_thread = threading.Thread(target=cleanup_and_exit, daemon=False)
        cleanup_thread.start()

    def _wait_for_missions_to_complete(self, timeout: float = 90.0):
        """
        重啟前等待舊進程的任務完成。
        檢查 output/checkpoints/ 目錄：若有 checkpoint 檔案存在，代表有任務仍在執行中，
        等其消失（任務完成時 CheckpointManager 會刪除它）後再繼續，最多等 timeout 秒。
        """
        checkpoint_dir = os.path.join(BASE_DIR, "output", "checkpoints")
        if not os.path.exists(checkpoint_dir):
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                ckpts = [f for f in os.listdir(checkpoint_dir) if f.endswith("_mission.json")]
                if not ckpts:
                    print("[*] 無進行中任務，可安全重啟")
                    return
                print(f"[*] 偵測到 {len(ckpts)} 個執行中任務 checkpoint，等待完成後再重啟...")
            except Exception:
                return
            time.sleep(5)
        print(f"[*] 等待任務完成逾時 ({timeout}s)，強制繼續重啟")

    def _monitor_sleep_wake(self):
        """偵測系統休眠喚醒的背景執行緒"""
        print("[*] Sleep/wake monitor thread started.")
        last_check = time.time()
        while True:
            time.sleep(10)
            with self.lock:
                is_running = self.is_running

            if not is_running:
                last_check = time.time()
                continue

            now = time.time()
            # 如果時間差大於 120 秒（預期為 10 秒左右），代表系統曾進入休眠/睡眠
            if now - last_check > 120:
                sleep_secs = now - last_check
                print(f"[*] 偵測到系統剛從休眠喚醒 (休眠時間: {sleep_secs:.1f} 秒)。")
                # [Fix A] 等待 30 秒讓網路卡與 API 服務恢復（與 scheduler 的冷卻時間對齊）
                print("[*] 等待 30 秒讓網路與 API 服務恢復...")
                time.sleep(30)
                # [Fix A] 再等舊進程的任務完成（最多 90 秒），避免重啟後新進程重複執行
                self._wait_for_missions_to_complete(timeout=90.0)
                print("[*] 準備重啟伺服器...")
                try:
                    self.restart_server()
                except Exception as e:
                    print(f"[!] 重啟伺服器時發生錯誤: {e}")
                last_check = time.time()
            else:
                last_check = now

    def run(self):
        self.start_server()

        # 啟動系統休眠喚醒偵測執行緒
        monitor_thread = threading.Thread(target=self._monitor_sleep_wake, daemon=True)
        monitor_thread.start()

        if os.path.exists(ICON_PATH):
            image = Image.open(ICON_PATH)
        else:
            image = Image.new('RGB', (64, 64), color=(0, 120, 215))

        menu = pystray.Menu(
            item('開啟 AI 助手', self.open_browser, default=True),
            item('API 文件', self.open_docs),
            pystray.Menu.SEPARATOR,
            item('重新啟動服務', self.restart_server),
            item('同步環境套件', self.sync_packages),
            item('完全退出', self.on_exit)
        )

        self.icon = pystray.Icon("AutoAgent", image, "AutoAgent Pro v2", menu)
        self.icon.run()


if __name__ == "__main__":
    import ctypes
    import sys

    # 建立具名互斥量 (Named Mutex)，確保 Windows 下只有單一 tray 進程運行
    mutex = None
    if os.name == 'nt':
        mutex_name = "AutoAgentTrayMutex_Unique_12345"
        try:
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            mutex = kernel32.CreateMutexW(None, True, mutex_name)
            last_error = ctypes.get_last_error()
            if last_error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(mutex)
                sys.exit(0)
        except Exception:
            pass

    tray = AutoAgentTray()
    try:
        tray.run()
    finally:
        if mutex and os.name == 'nt':
            try:
                ctypes.windll.kernel32.CloseHandle(mutex)
            except Exception:
                pass
