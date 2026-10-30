"""
validate.py — 統計建模與預測分析技能檔案驗證
驗證項目：
  1. ADF 平穩性檢定提及
  2. train_test_split 強制要求
  3. Python 程式碼範本語法
  4. 視覺化標準（Microsoft JhengHei 字體）
"""

import ast
import sys
import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_FILE = SKILL_DIR / "統計建模與預測分析.md"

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

def ok(msg):
    safe_print(f"  [PASS] {msg}")

if not SKILL_FILE.exists():
    err(f"找不到 {SKILL_FILE}")
    sys.exit(1)

content = SKILL_FILE.read_text(encoding='utf-8')
safe_print(f"=== 統計建模與預測分析驗證 ({SKILL_FILE.name}) ===")

checks = {
    "ADF 平穩性檢定": r'adf|ADF|平穩',
    "train_test_split 強制": r'train_test_split',
    "Microsoft JhengHei 字體": r'Microsoft JhengHei',
    "p-value / 置信區間要求": r'p.value|p-value|置信區間|Confidence Interval',
    "四階段流程 (EDA/推論/建模/驗證)": r'探索性|EDA|統計推論|預測建模|結果驗證',
    "禁止 Data Leakage": r'Data Leakage|數據洩漏',
    "禁止 p-hacking": r'p.hacking|p-hacking',
}

for label, pattern in checks.items():
    if re.search(pattern, content):
        ok(f"{label}")
    else:
        err(f"缺少 {label}")

# Python 程式碼範本語法檢查
code_blocks = re.findall(r'```python\n(.*?)```', content, re.DOTALL)
if code_blocks:
    all_code = '\n\n'.join(code_blocks)
    try:
        ast.parse(all_code)
        ok("Python 程式碼範本語法正確")
    except SyntaxError as e:
        err(f"Python 程式碼範本語法錯誤：{e}")
else:
    warn("未找到 Python 程式碼區塊")

safe_print(f"\n{'='*40}")
if ERRORS:
    safe_print(f"結果：{len(ERRORS)} 個錯誤, {len(WARNINGS)} 個警告")
    for e in ERRORS:
        safe_print(f"  ERR: {e}")
    sys.exit(1)
else:
    safe_print(f"結果：通過！ 0 個錯誤, {len(WARNINGS)} 個警告")
    sys.exit(0)
