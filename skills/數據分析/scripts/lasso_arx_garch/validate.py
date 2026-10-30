"""
validate.py — Lasso ARX-GARCH 建模技能檔案驗證
驗證項目：
  1. Python 程式碼語法
  2. 必要函數存在（lasso_feature_selection, recursive_variable_selection, arch_lm_test, run_lasso_arx_garch）
  3. 六種模型規格完整
  4. 輸入規格定義存在
"""

import ast
import sys
import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_FILE = SKILL_DIR / "Lasso_ARX_GARCH建模.md"

ERRORS = []
WARNINGS = []

def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())

def err(msg):
    safe_print(f"  [FAIL] {msg}")
    ERRORS.append(msg)

def warn(msg):
    safe_print(f"  [WARN] {msg}")
    WARNINGS.append(msg)

def ok(msg):
    safe_print(f"  [PASS] {msg}")

# --- 1. 讀取檔案 ---
if not SKILL_FILE.exists():
    err(f"找不到 {SKILL_FILE}")
    sys.exit(1)

content = SKILL_FILE.read_text(encoding='utf-8')

safe_print(f"=== Lasso ARX-GARCH 建模驗證 ({SKILL_FILE.name}) ===")

# --- 2. 檢查 frontmatter ---
if content.startswith('---'):
    parts = content.split('---', 2)
    if len(parts) >= 3:
        fm = parts[1]
        checks = ['name:', 'description:', 'license:', 'compatibility:', 'allowed-tools:', 'metadata:']
        for c in checks:
            if c in fm:
                ok(f"frontmatter 包含 {c}")
            else:
                warn(f"frontmatter 缺少 {c}")
    else:
        warn("frontmatter 解析失敗（少於 3 個 ---）")
else:
    warn("檔案不是以 --- 開頭")

# --- 3. 提取 Python 程式碼區塊 ---
code_blocks = re.findall(r'```python\n(.*?)```', content, re.DOTALL)
if not code_blocks:
    err("未找到任何 Python 程式碼區塊")
    sys.exit(1)

safe_print(f"\n找到 {len(code_blocks)} 個 Python 程式碼區塊")

# --- 4. 語法檢查 ---
all_code = '\n\n'.join(code_blocks)
try:
    ast.parse(all_code)
    ok("Python 語法檢查通過")
except SyntaxError as e:
    err(f"Python 語法錯誤：{e}")

# --- 5. 必要函數存在 ---
required_funcs = [
    'lasso_feature_selection',
    'recursive_variable_selection',
    'arch_lm_test',
    'run_lasso_arx_garch',
    'print_report',
]

for func in required_funcs:
    if func in all_code:
        ok(f"函數 {func} 已定義")
    else:
        err(f"缺少必要函數：{func}")

# --- 6. MODEL_SPECS 完整 ---
if 'MODEL_SPECS' in all_code:
    ok("MODEL_SPECS 已定義")
    for i in range(1, 7):
        if f'{i}:' in all_code.split('MODEL_SPECS')[1].split('}')[0]:
            ok(f"  Model {i} 規格存在")
        else:
            warn(f"  Model {i} 規格可能缺失")
else:
    err("缺少 MODEL_SPECS 定義")

# --- 7. 輸入規格檢查 ---
input_specs = ['y', 'X', 'max_lag', 'top_n', 'p_threshold', 'GARCH']
for spec in input_specs:
    if spec in content:
        ok(f"輸入規格 {spec} 存在")
    else:
        warn(f"輸入規格 {spec} 未在文件中直接提及")

# --- 8. EViews 風格輸出函數 ---
if 'build_equation_string' in all_code:
    ok("EViews 方程式輸出函數存在")
if 'to_eviews_name' in all_code:
    ok("EViews 變數名稱轉換函數存在")

# --- 總結 ---
safe_print(f"\n{'='*40}")
if ERRORS:
    safe_print(f"結果：{len(ERRORS)} 個錯誤, {len(WARNINGS)} 個警告")
    for e in ERRORS:
        safe_print(f"  ERR: {e}")
    sys.exit(1)
else:
    safe_print(f"結果：通過！ 0 個錯誤, {len(WARNINGS)} 個警告")
    sys.exit(0)
