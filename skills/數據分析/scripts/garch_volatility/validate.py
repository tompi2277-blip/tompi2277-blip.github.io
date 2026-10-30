"""
validate.py — GARCH 波動率分析技能檔案驗證
驗證項目：
  1. ADF 平穩性檢定提及
  2. GJR-GARCH 模型規格存在
  3. run_garch / get_stock_price 工具說明完整
  4. 護欄機制（最小觀察值、ADF、收斂檢查）
"""

import sys
import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_FILE = SKILL_DIR / "GARCH波動率分析.md"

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

if not SKILL_FILE.exists():
    err(f"找不到 {SKILL_FILE}")
    sys.exit(1)

content = SKILL_FILE.read_text(encoding='utf-8')
safe_print(f"=== GARCH 波動率分析驗證 ({SKILL_FILE.name}) ===")

checks = {
    "ADF 平穩性檢定": r'adf|ADF|平穩',
    "GJR-GARCH 模型": r'GJR|GJR-GARCH',
    "run_garch 工具": r'run_garch',
    "get_stock_price 工具": r'get_stock_price',
    "最小觀察值 50 筆": r'50',
    "模型收斂檢查": r'converge|收斂',
    "模式 A / B 流程": r'模式 A|Yahoo Finance',
    "Student's t 分佈": r'Student|t.*分[配布]',
    "槓桿效應": r'槓桿|leverage',
    "結果 JSON 解讀": r'status.*success|model_results',
}

for label, pattern in checks.items():
    if re.search(pattern, content):
        ok(f"{label}")
    else:
        err(f"缺少 {label}")

safe_print(f"\n{'='*40}")
if ERRORS:
    safe_print(f"結果：{len(ERRORS)} 個錯誤, {len(WARNINGS)} 個警告")
    for e in ERRORS:
        safe_print(f"  ERR: {e}")
    sys.exit(1)
else:
    safe_print(f"結果：通過！ 0 個錯誤, {len(WARNINGS)} 個警告")
    sys.exit(0)
