import os
import re
import requests
from logger import log

def remove_urls(text: str) -> str:
    return re.sub(r'https?://\S+', '', text).strip()

def clean_thinking_pollution(text: str) -> str:
    if not text:
        return text
    from llm_helpers import strip_think_blocks
    text = strip_think_blocks(text)
    lines = text.splitlines()
    if not lines:
        return text
    thinking_lines = [l for l in lines if l.strip().startswith("//")]
    if len(thinking_lines) / len(lines) > 0.3:
        clean_lines = [l for l in lines if not l.strip().startswith("//")]
        text = "\n".join(clean_lines).strip()
        log.debug(f"[Mission] 清理推理汙染：移除 {len(thinking_lines)} 行獨白")
    return text.strip()

def send_discord(message: str):
    url = os.getenv("DISCORD_WEBHOOK_URL", "")
    if not url:
        log.warning("DISCORD_WEBHOOK_URL 未設定，略過通知")
        return
    try:
        message = remove_urls(message)
        content = message[:1900] + "..." if len(message) > 1900 else message
        resp = requests.post(url, json={"content": content}, timeout=10)
        if resp.status_code in (200, 204):
            log.info("Discord 通知發送成功")
        else:
            log.warning(f"Discord 通知失敗，狀態碼：{resp.status_code}")
    except Exception as e:
        log.warning(f"Discord 通知發送異常：{e}")

def format_markdown_table(text: str) -> str:
    """
    格式化 Markdown 表格，使欄寬對齊。
    自動偵測表格並格式化每個欄位的寬度。
    Step 1: 將偽表格 (`| 1. xxx | 2. yyy |`) 解包為標準條列
    Step 2: 將缺少分隔行的「隱性表格」補上分隔行，再進行欄寬對齊
    """
    if not text or "\n" not in text:
        return text

    lines = text.split("\n")
    lines = _unwrap_pseudo_tables(lines)
    lines = _inject_missing_table_separators(lines)
    lines = _align_table_blocks(lines)
    return "\n".join(lines)


def _unwrap_pseudo_tables(lines: list) -> list:
    """
    解包 `| 1. xxx | 2. yyy |` 這類偽表格為標準條列項目。
    判斷標準：開頭結尾都有 `|`，但沒有標準表格分隔行 `|---|`。
    """
    result = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            # 如果整行包含多個編號條列 (| 1. ... | 2. ... |)
            inner_items = re.findall(r'\|\s*(\d+[\.\)]\s*[^|]+)', stripped)
            if len(inner_items) >= 2:
                for item in inner_items:
                    result.append(f"{item.strip()}")
                continue
            # 單一值的偽表格 (| 某個項目 |) → 視為一般文字，保留
        result.append(line)
    return result


def _inject_missing_table_separators(lines: list) -> list:
    """
    掃描連續的表格候選行（每行包含 | 且看起來像多欄位資料），
    若整組缺少分隔行，只在第一行（表頭）後補上。
    """
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if ("|" in stripped and
            not re.match(r'^\|[-| :]+\|$', stripped)):
            # 收集連續的表格候選行
            block = []
            j = i
            while j < len(lines):
                s = lines[j].strip()
                if "|" in s:
                    block.append(s)
                    j += 1
                else:
                    break
            if len(block) >= 2:
                # 檢查 block 內是否已包含分隔行
                has_separator = any(re.match(r'^\|[-| :]+\|$', s) for s in block)
                if has_separator:
                    # 已有分隔行，保留原樣
                    for bline in block:
                        result.append(bline)
                    i = j
                    continue
                # 無分隔行 → 檢查每一行是否都有多個欄位
                col_counts = [s.count("|") for s in block]
                if all(c >= 2 for c in col_counts):
                    cells = [c.strip() for c in block[0].split("|") if c.strip()]
                    if len(cells) >= 2:
                        sep = "| " + " | ".join(["-" * max(_get_display_width(c), 3) for c in cells]) + " |"
                        result.append("")  # 表格前氣空
                        result.append(block[0])
                        result.append(sep)
                        for bline in block[1:]:
                            result.append(bline)
                        result.append("")  # 表格後氣空
                        i = j
                        continue
        result.append(line)
        i += 1
    return result


def _align_table_blocks(lines: list) -> list:
    """將已具有分隔行的標準表格進行欄寬對齊"""
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if ("|" in stripped and
            i + 1 < len(lines) and
            re.match(r'^\|[-| :]+\|$', lines[i + 1].strip())):
            table_lines = []
            while i < len(lines) and "|" in lines[i]:
                table_lines.append(lines[i])
                i += 1
            result.append("")  # 表格前空行便於視覺呼吸
            result.extend(_format_table_block(table_lines))
            result.append("")  # 表格後空行
        else:
            result.append(line)
            i += 1
    return result


def _format_table_block(table_lines: list) -> list:
    """格式化單個表格區塊"""
    if len(table_lines) < 2:
        return table_lines

    # 解析表格內容
    rows = []
    separator_idx = -1
    for idx, line in enumerate(table_lines):
        # 跳过分隔行
        if re.match(r'^\|[-| :]+\|$', line.strip()):
            separator_idx = idx
            continue
        # 分割單元格
        cells = [cell.strip() for cell in line.split("|")]
        # 移除首尾空元素
        if cells and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        rows.append(cells)

    if not rows:
        return table_lines

    # 計算每個欄位的最大寬度
    num_cols = max(len(row) for row in rows)
    col_widths = [0] * num_cols
    for row in rows:
        for j, cell in enumerate(row):
            if j < num_cols:
                # 計算顯示寬度（考慮中文字符）
                cell_width = _get_display_width(cell)
                col_widths[j] = max(col_widths[j], cell_width)

    # 格式化表格
    formatted_rows = []
    for row in rows:
        formatted_cells = []
        for j in range(num_cols):
            cell = row[j] if j < len(row) else ""
            cell_width = _get_display_width(cell)
            # 左對齊，補空格
            padding = col_widths[j] - cell_width
            formatted_cells.append(cell + " " * padding)
        formatted_rows.append("| " + " | ".join(formatted_cells) + " |")

    # 重建表格
    result = []
    row_idx = 0
    for idx, line in enumerate(table_lines):
        if re.match(r'^\|[-| :]+\|$', line.strip()):
            # 重建分隔行
            separator = "| " + " | ".join(["-" * w for w in col_widths]) + " |"
            result.append(separator)
        else:
            if row_idx < len(formatted_rows):
                result.append(formatted_rows[row_idx])
                row_idx += 1

    return result


def _get_display_width(text: str) -> int:
    """計算字串的顯示寬度（考慮中文字符占2個寬度）"""
    width = 0
    for char in text:
        # 檢查是否為中文字符（占2個寬度）
        if '\u4e00' <= char <= '\u9fff' or '\u3000' <= char <= '\u303f' or '\uff00' <= char <= '\uffef':
            width += 2
        else:
            width += 1
    return width


def _heal_table_separators(lines: list) -> list:
    """
    縫合被模型拆碎的 Markdown 表格分隔行（保守版）。

    背景：部分模型（實測 IFM/K2）偶爾把分隔行吐成十幾段碎行
    （如 `|------|...|-`、`---`、`--:| -`、` :|`，常被步驟 1 的 `---` 處理再用空行隔開），
    前端只認完整的 `|---|---|`，碎片會外洩成滿版虛線。
    本函式只在「`|` 表頭行緊鄰碎片」時縫合，獨立的 `---` 水平線與 code block 內容一律不碰。

    觸發條件（缺一不可）：
      1. 某行是表格表頭（含 `|` 且 ≥2 個非空儲存格，且本身不是分隔行）；
      2. 其後 12 行內出現 ≥1 行「分隔行碎片」
         （僅由 `-` `:` `|` 空白組成，不含任何文字／數字／CJK）；
      3. 表頭與碎片之間沒有完整分隔行，也沒有資料列（資料列含 `|`＋其他字元會立刻停止掃描）。
    縫合結果：表頭行＋一條標準分隔行（欄數以表頭為準，全用 `---`），碎片區間的空行一併吃掉。
    """
    _SEP_CHARS = set("-:| \t")
    _FULL_SEP_RE = re.compile(r'^\|[\s:|-]+\|$')

    def _is_fragment(line: str) -> bool:
        s = line.strip()
        return bool(s) and all(ch in _SEP_CHARS for ch in s)

    def _is_header(line: str) -> int:
        """是表頭回傳欄數，否則回傳 0。"""
        s = line.strip()
        if "|" not in s or _FULL_SEP_RE.match(s) or _is_fragment(s):
            return 0
        if s.startswith("```"):
            return 0
        cells = [c for c in s.split("|")]
        if cells and cells[0].strip() == "":
            cells = cells[1:]
        if cells and cells[-1].strip() == "":
            cells = cells[:-1]
        cells = [c for c in cells if c.strip()]
        return len(cells) if len(cells) >= 2 else 0

    def _is_data_row(line: str) -> bool:
        """含 | 且含分隔符以外字元的列（資料列或已完成的分隔行）。"""
        s = line.strip()
        if "|" not in s or s.startswith("```"):
            return False
        if _FULL_SEP_RE.match(s):
            return True
        return any(ch not in _SEP_CHARS and ch != "|" for ch in s)

    result = []
    i, n = 0, len(lines)
    in_fence = False
    while i < n:
        line = lines[i]
        if line.strip().startswith("```"):
            in_fence = not in_fence
            result.append(line)
            i += 1
            continue
        ncols = 0 if in_fence else _is_header(line)
        if not ncols:
            result.append(line)
            i += 1
            continue
        # 向前掃描碎片（最多 20 行「非空行」；空行不計預算、也不終止掃描，
        # 因為步驟 1 會在 `---` 碎片旁塞入空行把行數撐大）。
        # 只有「見到碎片」才縫合；碎片後的資料列／完整分隔行／圍欄只負責終止掃描（不吃掉它們）。
        # 完全沒碎片時（表頭直連資料列或完整分隔行）一律不動，交給其他流程處理。
        frag_end = -1
        saw_frag = False
        blanks = 0
        budget = 0
        j = i + 1
        while j < n and budget < 20:
            s = lines[j]
            if not s.strip():
                blanks += 1
                j += 1
                continue
            budget += 1
            if _FULL_SEP_RE.match(s.strip()):
                # 完整分隔行：沒碎片→保留原樣（含對齊冒號）；有碎片→只縫合碎片、保留此行
                frag_end = j if saw_frag else -1
                break
            if _is_fragment(s):
                saw_frag = True
                frag_end = j + 1
                j += 1
                continue
            # 資料列、圍欄、一般文字：終止掃描（有碎片則縫合到此為止，不吃掉本行）
            if saw_frag:
                frag_end = j
            break
        if saw_frag and frag_end != -1:
            result.append(line)
            result.append("| " + " | ".join(["---"] * ncols) + " |")
            log.debug(f"[Markdown] 縫合碎裂分隔行：表頭 {ncols} 欄，吃掉 {frag_end - (i + 1)} 行（含 {blanks} 空行）")
            i = frag_end
        else:
            result.append(line)
            i += 1
    return result


def _strip_duplicate_separators(lines: list) -> list:
    """
    刪除表格區塊內第 2 條以後的多餘分隔行，並在表格尾緊貼標題時補空行。

    背景：部分模型偶發在表格尾重複輸出 `| --- | --- |`，且 `## 標題`
    緊貼表格無空行（實測 conv_9f46189edf92：整段總結被前端吸進表格）。
    本函式只動「完整分隔行」與「表格→標題」的黏連，code fence 內容一律不碰。
    """
    _FULL_SEP_RE = re.compile(r'^\|[\s:|-]+\|$')
    _HEADING_RE = re.compile(r'^#{1,6}\s')
    result = []
    in_fence = False
    in_table = False   # 上一行是否為表格行
    seen_sep = False   # 目前表格區塊是否已見過分隔行
    dropped = 0
    for line in lines:
        s = line.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            result.append(line)
            in_table = False
            seen_sep = False
            continue
        if in_fence:
            result.append(line)
            continue
        if not s:
            result.append(line)
            in_table = False
            seen_sep = False
            continue
        if s.startswith("|"):
            if not in_table:
                in_table = True
                seen_sep = False
            if _FULL_SEP_RE.match(s):
                if seen_sep:
                    dropped += 1
                    continue  # 多餘分隔行直接丟棄
                seen_sep = True
            result.append(line)
            continue
        # 非表格行：表格區塊結束；若緊貼標題則補空行
        if in_table and _HEADING_RE.match(s) and result and result[-1].strip():
            result.append("")
        result.append(line)
        in_table = False
        seen_sep = False
    if dropped:
        log.debug(f"[Markdown] 移除多餘表格分隔行：{dropped} 行")
    return result


def fix_broken_markdown(text: str) -> str:
    """
    偵測並修復「全擠成一行」或局部缺失換行的 Markdown（常見於大模型或串流傳輸）。
    同時整理重複的引號、混亂的資料來源連結清單等問題。
    4c 會縫合被模型拆碎的表格分隔行（保守版，見 _heal_table_separators）。
    """
    if not text:
        return text

    # 1. 處理分隔線 `---` (排除表格內部 |---| 的情況)
    text = re.sub(r'(?<![\n|])---(?![-\s]*\|)', '\n\n---\n\n', text)

    # 2. 處理 Markdown 標頭 `#` ~ `######` (確保前面有空行)
    text = re.sub(r'(?<![\n#])(#{1,6}\s+)', r'\n\n\1', text)

    # 3. 處理被擠在一行的「資料來源」/「參考連結」網址串
    # 例如：📎 資料來源 - [A](url) - [B](url2) - [C](url3)
    def _format_source_links(match):
        prefix = match.group(1)
        links_str = match.group(2)
        links = re.findall(r'(\[[^\]]+\]\([^)]+\))', links_str)
        if len(links) >= 2:
            items = "\n".join([f"  - {link}" for link in links])
            return f"\n\n{prefix}\n{items}\n\n"
        return match.group(0)

    text = re.sub(r'([📎🔗]\s*(?:資料來源|參考資料|參考文獻|來源|References?)[：:]?)\s*(-?\s*\[[^\]]+\]\([^)]+\).*)', _format_source_links, text, flags=re.IGNORECASE)

    # 4. 處理 Markdown 表格：
    # 4a. 雙連豎線 `||` 分割為多行
    text = re.sub(r'\|[ \t]*\|', '|\n|', text)
    # 4b. 表格首行與前面文字黏連
    text = re.sub(r'(?m)^([^\n|]+)(\|[ \t]*[^|\n]+\|)', r'\1\n\2', text)
    # 4c. 縫合被模型拆碎的表格分隔行（保守版：僅表頭緊鄰碎片時）
    text = "\n".join(_heal_table_separators(text.split("\n")))
    # 4d. 刪除表格內多餘分隔行＋表格尾標題前補空行（見 _strip_duplicate_separators）
    text = "\n".join(_strip_duplicate_separators(text.split("\n")))

    # 5. 處理區塊引用 `>` 前補換行
    text = re.sub(r'(?<!\n)>\s*', '\n> ', text)

    # 6. 清理多餘的連續空行
    text = re.sub(r'\n{3,}', '\n\n', text)

    return text.strip()


def show_os_popup(title: str, message: str):
    try:
        import threading
        def run():
            try:
                from winotify import Notification
                toast = Notification(
                    app_id="Silent_Start AutoAgent",
                    title=title,
                    msg=message,
                    duration="short"
                )
                toast.show()
                log.info(f"🔔 Toast 已送出: {title}")
            except Exception as e:
                log.warning(f"Toast 通知失敗：{e}")
        t = threading.Thread(target=run, daemon=True)
        t.start()
    except Exception as e:
        log.warning(f"無法顯示彈出視窗：{e}")
