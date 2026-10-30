"""
analyze_logs.py — 系統日誌分析腳本 (v3.0)

改進要點：
1. 使用絕對路徑（基於 BASE_DIR），確保背景任務能正確找到日誌
2. 改善錯誤模式匹配，避免將 DEBUG 級別正常日誌標記為錯誤
3. 直接產出完整 Markdown 報告，不再依賴 AI 二次組裝
4. 分類統計各類錯誤，提供結構化摘要
"""

import os
import json
import re
import sys
import argparse

# 修復 Windows cp950 無法輸出 emoji 的問題
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from datetime import datetime, timedelta
from collections import Counter, defaultdict

# ── 路徑設定（使用絕對路徑，避免背景任務工作目錄問題）──
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))

LOG_DIR = os.path.join(BASE_DIR, "logs")
SESSION_DIR = os.path.join(BASE_DIR, "session_logs")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# 防止 Token 溢出的參數
MAX_ERROR_LINES = 200      # 每個檔案最多返回的錯誤行數
MAX_SAMPLE_ERRORS = 30     # 摘要報告中最多列出的錯誤範例

# ── 時間範圍 ──
parser = argparse.ArgumentParser()
parser.add_argument('--now', help='Reference time in ISO format (YYYY-MM-DDTHH:MM:SS)')
parser.add_argument('--hours', type=int, default=24, help='Hours to look back (default: 24)')
args, unknown = parser.parse_known_args()

if args.now:
    try:
        NOW = datetime.fromisoformat(args.now)
    except Exception as e:
        print(f"Error parsing --now: {e}, using datetime.now()")
        NOW = datetime.now()
else:
    NOW = datetime.now()

CUTOFF = NOW - timedelta(hours=args.hours)
print(f"[analyze_logs] Now: {NOW}")
print(f"[analyze_logs] Cutoff: {CUTOFF}")
print(f"[analyze_logs] BASE_DIR: {BASE_DIR}")

# ── 日誌時間戳解析 ──
LOG_TIMESTAMP_PATTERN = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})')

def parse_log_timestamp(line):
    m = LOG_TIMESTAMP_PATTERN.match(line)
    if m:
        try:
            return datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S')
        except:
            return None
    return None

# ── 錯誤分類系統 ──
ERROR_CATEGORIES = {
    "Token Overflow": [
        re.compile(r'(?:token|context)\s*(?:overflow|exceeded|too\s*long|limit)', re.IGNORECASE),
        re.compile(r'(?:400|413).*(?:max.*token|context.*length|too.*large)', re.IGNORECASE),
        re.compile(r'max_tokens|context_length_exceeded', re.IGNORECASE),
    ],
    "Connection/SSL": [
        re.compile(r'SSL(?:Error|CertVerificationError)', re.IGNORECASE),
        re.compile(r'Connection(?:Error|Reset|Refused|Timeout)', re.IGNORECASE),
        re.compile(r'(?:403|429|502|503|504)\s', re.IGNORECASE),
        re.compile(r'TimeoutError|ReadTimeout|ConnectTimeout', re.IGNORECASE),
    ],
    "Dependency/Code": [
        re.compile(r'(?:Import|Module|Attribute|Name|Syntax|Type|Value|Key|Index)Error', re.IGNORECASE),
        re.compile(r'Traceback \(most recent call last\)', re.IGNORECASE),
        re.compile(r'ModuleNotFoundError', re.IGNORECASE),
    ],
    "Logic/Tool": [
        re.compile(r'(?:工具|tool)\s*(?:呼叫|call|執行|execute)\s*(?:失敗|fail|error|異常)', re.IGNORECASE),
        re.compile(r'ABORT:', re.IGNORECASE),
        re.compile(r'幻想|hallucin', re.IGNORECASE),
    ],
}

# ── 排除模式（避免誤判的正常日誌）──
EXCLUDE_PATTERNS = [
    re.compile(r'\|\s*DEBUG\s*\|.*跳過重複工具', re.IGNORECASE),
    re.compile(r'\|\s*DEBUG\s*\|.*記錄技能使用', re.IGNORECASE),
    re.compile(r'\|\s*DEBUG\s*\|.*Token 監控器', re.IGNORECASE),
    re.compile(r'\|\s*DEBUG\s*\|.*串流解析工具', re.IGNORECASE),
    re.compile(r'\|\s*DEBUG\s*\|.*補發工具', re.IGNORECASE),
    re.compile(r'error.*replace|errors=.*replace', re.IGNORECASE),  # encoding errors='replace' 不是真的 error
    re.compile(r'if.*error|except.*error|catch.*error', re.IGNORECASE),  # 代碼中的 error 處理邏輯
    re.compile(r'^\s*#', re.IGNORECASE),  # 註解行
]

# ── 真正的錯誤匹配模式 ──
REAL_ERROR_PATTERNS = [
    re.compile(r'\|\s*ERROR\s*\|', re.IGNORECASE),          # 日誌級別 ERROR
    re.compile(r'\|\s*CRITICAL\s*\|', re.IGNORECASE),       # 日誌級別 CRITICAL
    re.compile(r'\|\s*WARNING\s*\|', re.IGNORECASE),        # 日誌級別 WARNING
    re.compile(r'Traceback \(most recent call last\)', re.IGNORECASE),
    re.compile(r'(?:Import|Module|Attribute|Name|Syntax|Type|Value|Key|Index)Error:', re.IGNORECASE),
    re.compile(r'(?:Connection|SSL|Timeout|Runtime|OS|IO|Permission|FileNotFound)Error:', re.IGNORECASE),
    re.compile(r'❌|🔴|ABORT:', re.IGNORECASE),
]

def should_exclude(line):
    """檢查是否為應排除的正常日誌"""
    for pattern in EXCLUDE_PATTERNS:
        if pattern.search(line):
            return True
    return False

def is_real_error(line):
    """判斷是否為真正的錯誤"""
    if should_exclude(line):
        return False
    for pattern in REAL_ERROR_PATTERNS:
        if pattern.search(line):
            return True
    return False

def categorize_error(line):
    """對錯誤進行分類"""
    for category, patterns in ERROR_CATEGORIES.items():
        for pattern in patterns:
            if pattern.search(line):
                return category
    # 根據日誌級別決定
    if re.search(r'\|\s*WARNING\s*\|', line):
        return "Warning"
    if re.search(r'\|\s*ERROR\s*\|', line):
        return "Runtime Error"
    if re.search(r'\|\s*CRITICAL\s*\|', line):
        return "Critical"
    return "Other"

def extract_severity(line):
    """提取嚴重程度"""
    if re.search(r'\|\s*CRITICAL\s*\||❌.*崩潰|ABORT:', line, re.IGNORECASE):
        return "CRITICAL"
    if re.search(r'\|\s*ERROR\s*\||Traceback|Error:', line, re.IGNORECASE):
        return "ERROR"
    if re.search(r'\|\s*WARNING\s*\|', line, re.IGNORECASE):
        return "WARNING"
    return "INFO"

# ── 掃描日誌檔案 ──
print(f"\n[analyze_logs] Scanning {LOG_DIR}...")
log_errors = []
log_total_lines = 0
num_logs_scanned = 0

if os.path.exists(LOG_DIR):
    for fname in sorted(os.listdir(LOG_DIR)):
        if not fname.endswith('.log'):
            continue
        num_logs_scanned += 1
        fpath = os.path.join(LOG_DIR, fname)
        try:
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fin:
                for line in fin:
                    ts = parse_log_timestamp(line)
                    if ts and ts >= CUTOFF:
                        log_total_lines += 1
                        if is_real_error(line):
                            category = categorize_error(line)
                            severity = extract_severity(line)
                            log_errors.append({
                                "file": fname,
                                "line": line.strip(),
                                "category": category,
                                "severity": severity,
                                "timestamp": ts,
                            })
                            if len(log_errors) >= MAX_ERROR_LINES:
                                break
        except Exception as e:
            print(f'  Error reading {fpath}: {e}')
else:
    print(f"  WARNING: {LOG_DIR} not found!")

print(f"  Scanned {num_logs_scanned} log files, {log_total_lines} lines in range, {len(log_errors)} errors")

# ── 掃描 Session Logs ──
print(f"\n[analyze_logs] Scanning {SESSION_DIR}...")
session_errors = []
session_total_lines = 0
num_sessions_scanned = 0

if os.path.exists(SESSION_DIR):
    for fname in sorted(os.listdir(SESSION_DIR)):
        if not fname.endswith('.jsonl'):
            continue
        num_sessions_scanned += 1
        # 從檔名解析時間
        try:
            # 格式: 任務_20260504070021.jsonl 或類似
            parts = fname.replace('.jsonl', '').split('_')
            dt_str = parts[-1]  # 最後一段是時間戳
            if len(dt_str) >= 14:
                file_dt = datetime.strptime(dt_str[:14], '%Y%m%d%H%M%S')
            else:
                continue
        except:
            continue
        if file_dt >= CUTOFF:
            fpath = os.path.join(SESSION_DIR, fname)
            try:
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as fin:
                    for line in fin:
                        session_total_lines += 1
                        try:
                            data = json.loads(line.strip())
                            content = data.get("content", "")
                            if is_real_error(content):
                                session_errors.append({
                                    "file": fname,
                                    "line": content[:200].strip(),
                                    "category": categorize_error(content),
                                    "severity": extract_severity(content),
                                    "timestamp": file_dt,
                                })
                        except json.JSONDecodeError:
                            pass
            except Exception as e:
                print(f'  Error reading {fpath}: {e}')
else:
    print(f"  WARNING: {SESSION_DIR} not found!")

print(f"  Scanned {num_sessions_scanned} session files, {session_total_lines} lines, {len(session_errors)} errors")

# ── 統計匯總 ──
all_errors = log_errors + session_errors
total_errors = len(all_errors)

# 分類計數
category_counts = Counter(e["category"] for e in all_errors)
severity_counts = Counter(e["severity"] for e in all_errors)

# 按檔案分組
file_error_counts = Counter(e["file"] for e in all_errors)

# 健康狀態判斷（使用嚴重錯誤數，不是包含 WARNING 的總數）
critical_count = severity_counts.get("CRITICAL", 0) + severity_counts.get("ERROR", 0)
if critical_count > 30:
    health_status = "🔴 危險"
    health_emoji = "🔴"
elif critical_count > 10:
    health_status = "🟡 警告"
    health_emoji = "🟡"
elif total_errors > 50:
    health_status = "🟡 警告"
    health_emoji = "🟡"
else:
    health_status = "🟢 良好"
    health_emoji = "🟢"

# ── 產出 analysis_summary.txt（相容舊格式）──
summary_path = os.path.join(OUTPUT_DIR, 'analysis_summary.txt')
with open(summary_path, 'w', encoding='utf-8') as f:
    f.write(f'Analysis performed at {NOW.isoformat()}\n')
    f.write(f'Cutoff: {CUTOFF.isoformat()} (last {args.hours} hours)\n')
    f.write(f'Files examined: {num_logs_scanned + num_sessions_scanned} ({num_logs_scanned} logs, {num_sessions_scanned} sessions)\n')
    f.write(f'Total errors found: {total_errors}\n')
    f.write(f'Health status: [{health_status}]\n\n')
    
    f.write(f'--- Severity Breakdown ---\n')
    for sev in ["CRITICAL", "ERROR", "WARNING", "INFO"]:
        cnt = severity_counts.get(sev, 0)
        if cnt > 0:
            f.write(f'  {sev}: {cnt}\n')
    
    f.write(f'\n--- Category Breakdown ---\n')
    for cat, cnt in category_counts.most_common():
        f.write(f'  {cat}: {cnt}\n')
    
    f.write(f'\n--- Top Error Files ---\n')
    for fname, cnt in file_error_counts.most_common(10):
        f.write(f'  {fname}: {cnt} errors\n')
    
    if all_errors:
        f.write(f'\n=== Sample errors (up to {MAX_SAMPLE_ERRORS}) ===\n')
        # 優先顯示嚴重的錯誤
        sorted_errors = sorted(all_errors, key=lambda e: {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3}.get(e["severity"], 4))
        for err in sorted_errors[:MAX_SAMPLE_ERRORS]:
            f.write(f'[{err["severity"]}][{err["category"]}] {err["file"]}: {err["line"][:200]}\n')

print(f'\n[analyze_logs] Summary written to {summary_path}')

# ── 產出完整 Markdown 報告 ──
report_path = os.path.join(OUTPUT_DIR, 'log_scan_report.md')
with open(report_path, 'w', encoding='utf-8') as f:
    f.write(f'# 🚨 系統日誌深度掃描報告\n\n')
    f.write(f'> 自動產出於 {NOW.strftime("%Y-%m-%d %H:%M:%S")}，分析範圍：過去 {args.hours} 小時\n\n')
    
    # 1. 掃描概況
    f.write(f'## 1. 掃描概況\n\n')
    f.write(f'| 項目 | 數值 |\n')
    f.write(f'| :--- | :--- |\n')
    f.write(f'| 掃描範圍 | {num_logs_scanned + num_sessions_scanned} 個檔案 ({num_logs_scanned} logs, {num_sessions_scanned} sessions) |\n')
    f.write(f'| 分析行數 | {log_total_lines + session_total_lines} 行 |\n')
    f.write(f'| 錯誤總數 | {total_errors} 處 |\n')
    f.write(f'| 健康狀態 | [{health_status}] |\n')
    f.write(f'| 分析時段 | {CUTOFF.strftime("%Y-%m-%d %H:%M")} ~ {NOW.strftime("%Y-%m-%d %H:%M")} |\n\n')
    
    # 2. 嚴重程度分布
    f.write(f'## 2. 嚴重程度分布\n\n')
    if severity_counts:
        f.write(f'| 級別 | 數量 |\n')
        f.write(f'| :--- | :--- |\n')
        for sev in ["CRITICAL", "ERROR", "WARNING", "INFO"]:
            cnt = severity_counts.get(sev, 0)
            if cnt > 0:
                emoji = {"CRITICAL": "🔴", "ERROR": "🟠", "WARNING": "🟡", "INFO": "🔵"}.get(sev, "⚪")
                f.write(f'| {emoji} {sev} | {cnt} |\n')
        f.write('\n')
    else:
        f.write('無錯誤紀錄。\n\n')
    
    # 3. 錯誤分類統計
    f.write(f'## 3. 錯誤分類統計\n\n')
    if category_counts:
        f.write(f'| 類別 | 數量 | 說明 |\n')
        f.write(f'| :--- | :--- | :--- |\n')
        category_desc = {
            "Token Overflow": "API Token 超限或上下文過長",
            "Connection/SSL": "連線逾時、SSL 憑證、HTTP 錯誤碼",
            "Dependency/Code": "套件缺失、語法錯誤、屬性錯誤",
            "Logic/Tool": "工具呼叫失敗、路徑幻想",
            "Warning": "一般警告級別日誌",
            "Runtime Error": "執行時錯誤",
            "Critical": "致命錯誤",
            "Other": "其他未分類錯誤",
        }
        for cat, cnt in category_counts.most_common():
            desc = category_desc.get(cat, "")
            f.write(f'| {cat} | {cnt} | {desc} |\n')
        f.write('\n')
    else:
        f.write('無錯誤紀錄。\n\n')
    
    # 4. 錯誤熱點檔案
    if file_error_counts:
        f.write(f'## 4. 錯誤熱點檔案\n\n')
        f.write(f'| 檔案 | 錯誤數 |\n')
        f.write(f'| :--- | :--- |\n')
        for fname, cnt in file_error_counts.most_common(10):
            f.write(f'| {fname} | {cnt} |\n')
        f.write('\n')
    
    # 5. 詳細錯誤清單
    f.write(f'## 5. 詳細錯誤清單（前 {MAX_SAMPLE_ERRORS} 筆）\n\n')
    if all_errors:
        f.write(f'| # | 嚴重度 | 類別 | 檔案 | 錯誤摘要 |\n')
        f.write(f'| :--- | :--- | :--- | :--- | :--- |\n')
        sorted_errors = sorted(all_errors, key=lambda e: {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3}.get(e["severity"], 4))
        for i, err in enumerate(sorted_errors[:MAX_SAMPLE_ERRORS], 1):
            # 截斷過長的錯誤訊息，並移除表格分隔符
            summary = err["line"][:120].replace("|", "\\|").replace("\n", " ")
            f.write(f'| {i} | {err["severity"]} | {err["category"]} | {err["file"]} | {summary} |\n')
        if total_errors > MAX_SAMPLE_ERRORS:
            f.write(f'\n> ⚠️ 僅顯示前 {MAX_SAMPLE_ERRORS} 筆，共 {total_errors} 筆錯誤。\n')
        f.write('\n')
    else:
        f.write('✅ 未發現任何錯誤，系統運行良好。\n\n')
    
    # 6. 系統進化建議
    f.write(f'## 6. 系統進化建議\n\n')
    suggestions = []
    if severity_counts.get("CRITICAL", 0) > 0:
        suggestions.append("🔴 存在 CRITICAL 級別錯誤，建議立即排查 Traceback 和崩潰原因。")
    if category_counts.get("Token Overflow", 0) > 3:
        suggestions.append("⚠️ Token Overflow 頻繁出現，建議檢查對話歷史壓縮機制是否正常運作。")
    if category_counts.get("Connection/SSL", 0) > 5:
        suggestions.append("⚠️ 連線/SSL 錯誤較多，建議檢查網路環境和 API 端點可用性。")
    if category_counts.get("Dependency/Code", 0) > 0:
        suggestions.append("🔧 存在代碼層錯誤，建議檢查相關套件是否正確安裝。")
    if total_errors == 0:
        suggestions.append("✅ 系統運行良好，無需特別處理。建議維持現有監控頻率。")
    if not suggestions:
        suggestions.append("📊 錯誤數量在可接受範圍內，建議持續監控趨勢。")
    
    for s in suggestions:
        f.write(f'- {s}\n')

print(f'[analyze_logs] Report written to {report_path}')
print(f'\n[analyze_logs] === DONE ===')
# 使用 ASCII 安全輸出，避免 cp950 編碼問題
_health_ascii = health_status.encode('ascii', 'replace').decode('ascii')
print(f'  Health: [{_health_ascii}]')
print(f'  Total errors: {total_errors} (CRITICAL: {severity_counts.get("CRITICAL", 0)}, ERROR: {severity_counts.get("ERROR", 0)}, WARNING: {severity_counts.get("WARNING", 0)})')