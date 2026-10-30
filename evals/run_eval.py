#!/usr/bin/env python3
"""Eval 評估套件執行器。

用法：
    python evals/run_eval.py                          # 執行全部任務
    python evals/run_eval.py --tasks 001,003           # 只跑指定任務
    python evals/run_eval.py --api-url http://localhost:8000

退出碼：
    0 = 全部通過
    1 = 有任務失敗

輸出：
    evals/results/latest.json          # 本次結果
    evals/results/history.jsonl        # 歷史累積
"""

import json
import os
import re
import sys
import time
import glob
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Iterator

import urllib.request
import urllib.error


PROJECT_ROOT = Path(__file__).resolve().parent.parent
TASKS_DIR = PROJECT_ROOT / "evals" / "tasks"
RESULTS_DIR = PROJECT_ROOT / "evals" / "results"
DEFAULT_API_URL = "http://localhost:8000"


# ── SSE 解析（零外部依賴） ──────────────────────────────

def _parse_sse_lines(resp) -> Iterator[dict]:
    """Parse Server-Sent Events from urllib response.
    標準 SSE 格式：event:{type}\ndata:{json}\n\n
    """
    buf = b""
    for chunk in iter(lambda: resp.read(4096), b""):
        buf += chunk
        while b"\n\n" in buf:
            raw, buf = buf.split(b"\n\n", 1)
            event_data = {}
            for line in raw.split(b"\n"):
                line = line.decode("utf-8", errors="replace").strip()
                if line.startswith("event:"):
                    event_data["event"] = line[6:].strip()
                elif line.startswith("data:"):
                    event_data["data"] = line[5:].strip()
            if "data" in event_data and event_data["data"]:
                yield event_data


def _sse_events(url: str, body: dict, timeout: int = 120):
    """發送 POST 請求並 parse SSE 事件串流。"""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )
    resp = urllib.request.urlopen(req, timeout=timeout)
    for sse_event in _parse_sse_lines(resp):
        if sse_event.get("data"):
            event = json.loads(sse_event["data"])
            # SSE adapter 把 event_type 轉成 type；這裡 remap 回來
            if "type" in event and "event_type" not in event:
                event["event_type"] = event.pop("type")
            yield event


def _call_chat_api(api_url: str, prompt: str, sid: str = "eval", timeout: int = 120) -> dict:
    """呼叫 /api/chat 並回傳最終結果。"""
    url = f"{api_url}/api/chat"
    body = {"sid": sid, "message": prompt}
    final_text = ""
    tool_calls_made: list[dict] = []
    error_occurred = False

    for event in _sse_events(url, body, timeout):
        etype = event.get("event_type", "")
        if etype == "text_delta":
            final_text += event.get("content", "")
        elif etype == "tool_call":
            tool_calls_made.append({
                "tool": event.get("tool_name", "?"),
                "args": event.get("arguments", {}),
            })
        elif etype == "tool_done":
            # chat_router 送出 tool_done，不帶 args 但可從 name 判斷
            tool_calls_made.append({
                "tool": event.get("name", "?"),
                "args": event.get("arguments", {}),
            })
        elif etype == "assistant_tool_calls":
            for tc in event.get("tool_calls", []):
                tool_calls_made.append({
                    "tool": tc.get("function", {}).get("name", "?"),
                    "args": tc.get("function", {}).get("arguments", {}),
                })
        elif etype == "error":
            error_occurred = True
        elif etype == "done":
            final_text = event.get("content", "")
            # 不 break — 繼續讀取串流後續事件（safety net 可能跟在後面）

    return {
        "final_text": final_text.strip(),
        "tool_calls": tool_calls_made,
        "error": error_occurred,
        "char_count": len(final_text.strip()),
        "tool_count": len(tool_calls_made),
    }


# ── 條件檢查器 ────────────────────────────────────────────


def _check_condition(cond: dict, result: dict, task_dir: Path) -> bool:
    ctype = cond["type"]
    value = cond.get("value", "")

    if ctype == "keyword_contains":
        return value.lower() in result["final_text"].lower()

    elif ctype == "keyword_contains_any":
        values = value if isinstance(value, list) else [value]
        return any(v.lower() in result["final_text"].lower() for v in values)

    elif ctype == "no_tool_call":
        return result["tool_count"] == 0

    elif ctype == "must_call_tool":
        return result["tool_count"] > 0

    elif ctype == "response_length_min":
        return result["char_count"] >= int(value)

    elif ctype == "file_exists":
        abs_path = PROJECT_ROOT / value
        return abs_path.exists()

    return True  # 未知條件視為通過


# ── 任務載入 ──────────────────────────────────────────────


def load_tasks(task_filter: Optional[list[str]] = None) -> list[dict]:
    """從 evals/tasks/*.json 載入任務清單。"""
    tasks = []
    for fpath in sorted(glob.glob(str(TASKS_DIR / "*.json"))):
        with open(fpath, "r", encoding="utf-8") as f:
            task = json.load(f)
        if task_filter and task["id"] not in task_filter:
            continue
        tasks.append(task)
    return tasks


# ── 結果儲存 ──────────────────────────────────────────────


def save_results(results: list[dict]):
    os.makedirs(RESULTS_DIR, exist_ok=True)

    # latest.json
    latest = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total": len(results),
        "passed": sum(1 for r in results if r["pass"]),
        "failed": sum(1 for r in results if not r["pass"]),
        "results": results,
    }
    with open(RESULTS_DIR / "latest.json", "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, indent=2)

    # history.jsonl（追加）
    summary = {k: latest[k] for k in ("timestamp", "total", "passed", "failed")}
    with open(RESULTS_DIR / "history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(summary, ensure_ascii=False) + "\n")

    return latest


# ── 主流程 ────────────────────────────────────────────────


def main():
    import argparse

    parser = argparse.ArgumentParser(description="AutoAgent Pro Eval Runner")
    parser.add_argument("--tasks", help="只跑指定任務 ID（逗號分隔）")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="FastAPI 伺服器 URL")
    parser.add_argument("--timeout", type=int, default=120, help="單任務超時秒數")
    args = parser.parse_args()

    task_filter = args.tasks.split(",") if args.tasks else None
    api_url = args.api_url.rstrip("/")
    timeout = args.timeout

    tasks = load_tasks(task_filter)
    if not tasks:
        print("[FAIL] 沒有找到任何 eval 任務")
        sys.exit(1)

    print(f"\n{'='*55}")
    print(f"  AutoAgent Pro v2 - Eval Runner")
    print(f"  任務數: {len(tasks)}  |  API: {api_url}")
    print(f"{'='*55}\n")

    results = []
    passed_total = 0
    failed_total = 0

    for i, task in enumerate(tasks, 1):
        tid = task["id"]
        desc = task.get("description", "")
        print(f"[{i}/{len(tasks)}] {tid}: {desc}")
        print(f"  Prompt: {task['prompt'][:80]}...")

        try:
            start = time.monotonic()
            result = _call_chat_api(api_url, task["prompt"], sid=f"eval_{tid}", timeout=timeout)
            elapsed = time.monotonic() - start
        except Exception as e:
            elapsed = time.monotonic() - start if 'start' in dir() else 0
            result = {
                "final_text": f"[Eval Runner Error] {e}",
                "tool_calls": [],
                "error": True,
                "char_count": 0,
                "tool_count": 0,
            }
            print(f"  [WARN] 執行異常: {e}")

        # 檢查條件
        failures = []
        for cond in task.get("conditions", []):
            ok = _check_condition(cond, result, TASKS_DIR)
            if not ok:
                failures.append(f"  [FAIL] 條件失敗: {cond['type']} = {cond.get('value', '')}")

        passed = len(failures) == 0
        if passed:
            passed_total += 1
            print(f"  [PASS] ({elapsed:.1f}s, {result['tool_count']} tools, {result['char_count']} chars)")
        else:
            failed_total += 1
            print(f"  [FAIL] ({elapsed:.1f}s, {result['tool_count']} tools, {result['char_count']} chars)")
            for f in failures:
                print(f)

        results.append({
            "id": tid,
            "pass": passed,
            "elapsed_seconds": round(elapsed, 2),
            "tool_count": result["tool_count"],
            "char_count": result["char_count"],
            "error": result["error"],
            "conditions": task.get("conditions", []),
            "final_text_preview": result["final_text"][:200],
        })
        print()

    # 儲存與報表
    latest = save_results(results)

    print(f"{'='*55}")
    print(f"  結果: {passed_total}/{len(results)} 通過, {failed_total} 失敗")
    if failed_total > 0:
        failed_ids = [r["id"] for r in results if not r["pass"]]
        print(f"  失敗任務: {', '.join(failed_ids)}")
    print(f"  報告: evals/results/latest.json")
    print(f"{'='*55}\n")

    return 0 if failed_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
