import ast
import os
import sys
from config import ALLOWED_PATHS, READONLY_PATHS, DANGEROUS_FUNCTIONS, ALLOWED_IMPORTS, BASE_DIR

# 危險屬性調用表：接收者模組 -> 該模組下具破壞性的方法名
DANGEROUS_ATTR_CALLS = {
    "os":     {"system", "remove", "rmdir", "popen", "unlink"},
    "shutil": {"rmtree", "move"},
}
# 方法名本身就代表破壞性操作，不論掛在哪個物件上都擋（避免放寬 recv 比對後
# 出現 `shutil.rmtree` 被當成一般物件方法而漏網）
ALWAYS_DANGEROUS_ATTRS = {"rmtree"}

class SecurityGuard:
    """
    AutoAgent 安全核心：負責代碼審查與路徑驗證
    """

    @staticmethod
    def validate_path(path: str, action: str = "read"):
        """
        強制路徑檢查：
        - 讀取：ALLOWED_PATHS + READONLY_PATHS 都可以
        - 寫入/刪除：只有 ALLOWED_PATHS 可以，READONLY_PATHS 禁止
        """
        try:
            # 裸檔名或相對路徑補全：若不含路徑分隔符，優先當作 BASE_DIR 下的檔案
            if not os.path.isabs(path) and os.sep not in path and "/" not in path:
                candidate = os.path.join(BASE_DIR, path)
                if os.path.exists(candidate):
                    path = candidate
            abs_path = os.path.abspath(path)
            all_readable = ALLOWED_PATHS + READONLY_PATHS

            # 先確認是否在可讀範圍
            abs_path_norm = os.path.normcase(abs_path)
            all_readable_norm = [os.path.normcase(os.path.abspath(p)) for p in all_readable]
            
            is_readable = any(abs_path_norm.startswith(p) for p in all_readable_norm)
            if not is_readable:
                base_dir_norm = os.path.normcase(os.path.abspath(BASE_DIR))
                base_dirname  = os.path.basename(os.path.abspath(BASE_DIR)).lower()
                path_lower    = os.path.normcase(path).replace("\\", "/")

                # 允許唯讀 .py，相容三種寫法：
                # 1. 絕對路徑：C:\...\ai_autoagent\app.py
                # 2. 裸檔名：app.py（工作目錄即 BASE_DIR）
                # 3. 含目錄前綴：ai_autoagent/app.py
                is_py_in_base   = abs_path_norm.endswith(".py") and abs_path_norm.startswith(base_dir_norm)
                is_py_prefixed  = abs_path_norm.endswith(".py") and (
                    path_lower.startswith(base_dirname + "/") or
                    path_lower.startswith(base_dirname + os.sep)
                )
                if action == "read" and (is_py_in_base or is_py_prefixed):
                    pass  # 允許唯讀 .py 檔案
                elif action == "list" and (abs_path_norm == base_dir_norm or abs_path_norm.startswith(base_dir_norm)):
                    pass  # 允許列出根目錄及子目錄
                else:
                    raise PermissionError(f"🚫 安全阻擋：路徑 {path} 不在授權範圍內。")

            # 寫入或刪除時，額外確認不在唯讀路徑
            if action in ("write", "delete"):
                allowed_paths_norm = [os.path.normcase(os.path.abspath(p)) for p in ALLOWED_PATHS]
                is_writable = any(abs_path_norm.startswith(p) for p in allowed_paths_norm)
                if not is_writable:
                    raise PermissionError(f"🚫 安全阻擋：路徑 {path} 為唯讀，禁止寫入或刪除。（skills/ 和 config/ 不可修改）")

            return True
        except PermissionError:
            raise
        except Exception as e:
            raise PermissionError(f"🚫 路徑解析失敗: {str(e)}")

    @staticmethod
    def resolve_agent_path(path: str, default_dir: str = "output") -> str:
        """
        統一路徑解析，供各 *_manager 工具使用：
        - 絕對路徑：原樣使用
        - 含目錄前綴的相對路徑（如 uploads/xxx.xlsx、data/xxx、output/xxx）：
          相對於 BASE_DIR 解析，保留原目錄
        - 裸檔名（不含任何目錄）：預設放入 default_dir
        """
        if not path:
            return path
        if os.path.isabs(path):
            return os.path.abspath(path)
        norm = path.replace("\\", "/")
        if "/" in norm:
            return os.path.abspath(os.path.join(BASE_DIR, norm))
        return os.path.abspath(os.path.join(BASE_DIR, default_dir, path))

    @staticmethod
    def check_code_safety(code: str):
        """
        使用 AST (Abstract Syntax Tree) 進行靜態代碼分析
        能有效防止使用字串拼接繞過檢查的惡意行為
        """
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"語法錯誤：{e.msg}"

        # 從 requirements_agent.txt 動態獲取額外允許的套件
        dynamic_allowed_pkgs = SecurityGuard.load_allowed_packages()
        # 標準庫一律視為允許。os/json/re/zipfile/ast… 本就存在於每個 Python 行程，
        # 白名單只擋「額外套件」才有意義；少了這段會誤擋 docx/pptx validate.py 的
        # zipfile 與數據分析 validate.py 的 ast。危險函式仍由下方 AST 檢查擋下。
        stdlib_modules = getattr(sys, "stdlib_module_names", ())
        all_allowed_modules = set(ALLOWED_IMPORTS + dynamic_allowed_pkgs) | set(stdlib_modules)

        for node in ast.walk(tree):
            # 1. 檢查 Import 語句
            if isinstance(node, ast.Import):
                # import numpy / import os.path
                for alias in node.names:
                    module_base = alias.name.split('.')[0]
                    if module_base not in all_allowed_modules:
                        help_msg = f"禁止匯入未授權模組：{module_base}"
                        if module_base in ["selenium", "playwright"]:
                            help_msg += "。建議改用系統內建工具：browser_action（基於 Playwright，無需自行匯入）。"
                        elif module_base in ["requests"] and "curl_cffi" in all_allowed_modules:
                            # 雖然 requests 在白名單，但這裡示範如何給建議
                            pass
                        else:
                            help_msg += "。若需使用請聯絡管理員於 config.py 或 requirements_agent.txt 中授權。"
                        return False, help_msg

            elif isinstance(node, ast.ImportFrom):
                # from matplotlib.gridspec import GridSpec
                # from os import path
                # node.module = 來源模組（matplotlib.gridspec）
                # node.names  = 被匯入的名稱（GridSpec），不用檢查
                if node.module:
                    module_base = node.module.split('.')[0]
                    if module_base not in all_allowed_modules:
                        help_msg = f"禁止匯入未授權模組：{module_base}"
                        if module_base in ["selenium", "playwright"]:
                            help_msg += "。建議改用系統內建工具：browser_action（基於 Playwright，無需自行匯入）。"
                        else:
                            help_msg += "。若需使用請聯絡管理員於 config.py 或 requirements_agent.txt 中授權。"
                        return False, help_msg

            # 2. 檢查函式調用 (例如 eval, exec)
            if isinstance(node, ast.Call):
                # 檢查直接調用：eval(...)
                if isinstance(node.func, ast.Name):
                    if node.func.id in DANGEROUS_FUNCTIONS:
                        return False, f"禁止使用危險函式：{node.func.id}"
                
                # 檢查屬性調用：os.system(...) / os.remove(...)
                # 必須「接收者 + 方法名」同時比對。舊實作只比對方法名，會誤擋
                # 大量無害呼叫：platform.system()、list.remove()、Path.rmdir()，
                # 以及 docx/merge_runs.py 的 para._element.remove()（python-docx
                # 內部 XML 節點移除，語義安全但整支腳本被判定為危險而無法執行）。
                if isinstance(node.func, ast.Attribute):
                    attr = node.func.attr
                    # 名稱本身即具破壞性者，不論接收者是誰都擋下
                    if attr in ALWAYS_DANGEROUS_ATTRS:
                        return False, f"禁止使用危險方法：{attr}"
                    # 其餘只擋明確的 os.* / shutil.* 破壞性呼叫
                    if isinstance(node.func.value, ast.Name):
                        recv = node.func.value.id
                        if attr in DANGEROUS_ATTR_CALLS.get(recv, ()):
                            return False, f"禁止使用危險方法：{recv}.{attr}"

                # 檢查動態獲取屬性：getattr(os, 'system')
                if isinstance(node.func, ast.Name) and node.func.id == "getattr":
                    return False, "偵測到嘗試繞過安全檢查的行為 (getattr)"

        return True, "Success"

    @staticmethod
    def load_allowed_packages():
        """
        ? requirements_agent.txt ?????????
        """
        allowed = []
        req_path = os.path.join(BASE_DIR, "requirements_agent.txt")
        if os.path.exists(req_path):
            with open(req_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        # ???????????
                        line = line.split("#", 1)[0].strip()
                        pkg = (
                            line.split("==")[0]
                            .split(">=")[0]
                            .split("<=")[0]
                            .split("~=")[0]
                            .split("!=")[0]
                            .split(">")[0]
                            .split("<")[0]
                            .strip()
                            .lower()
                        )
                        if pkg:
                            allowed.append(pkg)
        return allowed
