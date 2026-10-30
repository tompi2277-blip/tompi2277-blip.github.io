#!/usr/bin/env python3
"""系統健康檢查腳本。
執行方式：python scripts/health_check.py
退出碼：0 = 全部通過，1 = 有失敗項目

檢查項目：
  1. Python 版本（≥ 3.10）
  2. 是否在虛擬環境中執行
  3. 必要目錄是否存在
  4. 核心套件是否可 import
  5. compileall（全專案語法正確性）
  6. Provider registry 是否可載入
  7. config.json 是否有效
"""

import importlib
import os
import sys
import traceback
from pathlib import Path


# ── 設定 ──────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_DIRS = ["skills", "config", "memory", "output", "tools", "routers"]
CORE_PACKAGES = ["openai", "fastapi", "uvicorn", "loguru", "httpx", "bs4"]
PYTHON_MIN_VERSION = (3, 10)
RESULT_SYMBOLS = {True: "[PASS]", False: "[FAIL]"}

# ── 檢查函式 ──────────────────────────────────────────────


def check_python_version() -> bool:
    v = sys.version_info
    ok = (v.major, v.minor) >= PYTHON_MIN_VERSION
    print(f"  {RESULT_SYMBOLS[ok]} Python {v.major}.{v.minor}.{v.micro} "
          f"(need >= {PYTHON_MIN_VERSION[0]}.{PYTHON_MIN_VERSION[1]})")
    return ok


def check_venv() -> bool:
    ok = sys.prefix != sys.base_prefix
    label = "venv activated" if ok else f"NOT in venv (prefix={sys.prefix})"
    print(f"  {RESULT_SYMBOLS[ok]} {label}")
    return ok


def check_required_dirs() -> bool:
    all_ok = True
    for d in REQUIRED_DIRS:
        path = PROJECT_ROOT / d
        ok = path.is_dir()
        if not ok:
            print(f"  {RESULT_SYMBOLS[ok]} 缺少目錄: {d}")
            all_ok = False
    if all_ok:
        print(f"  {RESULT_SYMBOLS[True]} 必要目錄 ({len(REQUIRED_DIRS)}/{len(REQUIRED_DIRS)}) 全部存在")
    return all_ok


def check_core_packages() -> bool:
    all_ok = True
    failed = []
    for pkg in CORE_PACKAGES:
        try:
            importlib.import_module(pkg)
        except ImportError:
            failed.append(pkg)
            all_ok = False
    if all_ok:
        print(f"  {RESULT_SYMBOLS[True]} 核心套件 ({len(CORE_PACKAGES)}/{len(CORE_PACKAGES)}) 全部可 import")
    else:
        print(f"  {RESULT_SYMBOLS[False]} 缺少核心套件: {', '.join(failed)}")
    return all_ok


def check_compileall() -> bool:
    import py_compile
    errors = []
    for root, _dirs, files in os.walk(PROJECT_ROOT):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, PROJECT_ROOT)
            # 跳過 venv 與 __pycache__
            if "venv" in rel.split(os.sep) or "__pycache__" in rel.split(os.sep):
                continue
            try:
                py_compile.compile(fpath, doraise=True)
            except py_compile.PyCompileError as e:
                errors.append((rel, str(e)))
    ok = len(errors) == 0
    if ok:
        print(f"  {RESULT_SYMBOLS[True]} compileall: 語法全部正確")
    else:
        for rel, err in errors[:5]:
            print(f"  {RESULT_SYMBOLS[False]} {rel}: {err}")
        if len(errors) > 5:
            print(f"    ... 還有 {len(errors) - 5} 個錯誤")
    return ok


def check_provider_registry() -> bool:
    try:
        # 先切換到專案根目錄，確保 import 正確
        sys.path.insert(0, str(PROJECT_ROOT))
        from providers import PROVIDER_REGISTRY
        count = len(PROVIDER_REGISTRY)
        providers = list(PROVIDER_REGISTRY.keys())
        print(f"  {RESULT_SYMBOLS[True]} PROVIDER_REGISTRY 載入成功 ({count} providers): {', '.join(providers)}")
        return True
    except Exception as e:
        print(f"  {RESULT_SYMBOLS[False]} PROVIDER_REGISTRY 載入失敗: {e}")
        traceback.print_exc(limit=1)
        return False


def check_config_json() -> bool:
    config_path = PROJECT_ROOT / "config" / "config.json"
    if not config_path.exists():
        print(f"  {RESULT_SYMBOLS[False]} config/config.json 不存在")
        return False
    try:
        import json
        with open(config_path, "r", encoding="utf-8") as f:
            json.load(f)
        print(f"  {RESULT_SYMBOLS[True]} config/config.json 為合法 JSON")
        return True
    except json.JSONDecodeError as e:
        print(f"  {RESULT_SYMBOLS[False]} config/config.json JSON 格式錯誤: {e}")
        return False


# ── 主流程 ────────────────────────────────────────────────


def main() -> int:
    checks = [
        ("Python 版本", check_python_version),
        ("虛擬環境", check_venv),
        ("必要目錄", check_required_dirs),
        ("核心套件", check_core_packages),
        ("compileall", check_compileall),
        ("Provider Registry", check_provider_registry),
        ("config.json", check_config_json),
    ]

    os.chdir(PROJECT_ROOT)
    print(f"\n{'='*50}")
    print(f"  AutoAgent Pro v2 - 系統健康檢查")
    print(f"  專案路徑: {PROJECT_ROOT}")
    print(f"{'='*50}\n")

    passed = 0
    failed = 0
    for name, func in checks:
        print(f">> {name}")
        try:
            ok = func()
        except Exception as e:
            print(f"  ⚠️ 檢查過程拋出異常: {e}")
            traceback.print_exc(limit=1)
            ok = False
        if ok:
            passed += 1
        else:
            failed += 1
        print()

    print(f"{'='*50}")
    print(f"  結果: {RESULT_SYMBOLS[failed == 0]} {passed}/{len(checks)} 通過, {failed} 失敗")
    print(f"{'='*50}\n")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
