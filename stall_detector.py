"""
stall_detector.py
共用停滯偵測模組：偵測 LLM 只說不做（空轉），回傳催促策略。
chat_router 與 mission_task_runner 共用此邏輯。
"""
import re
from dataclasses import dataclass
from typing import Optional

from config import SAFETY_SUMMARY_MIN

PLANNING_KEYWORDS = [
    "接下來我(將|會)", "我會先", "我(計畫|計劃)", "步驟如下", "執行步驟",
    "Plan:", "Strategy:", "I will first", "I'll start by",
    "讓我先", "讓我來", "我(將|需要)先", "【協作規劃】",
    "預計工具呼叫", "資料需求合併", "規劃如下",
]

DECLARATION_KEYWORDS = [
    "我來幫(你|您)", "我幫(你|您)", "我將為(你|您)", "我為(你|您)", "好的，我",
    "現在我來", "讓我(查|去查|搜尋|去搜尋|獲取|幫您查|幫您搜尋|更新)",
    "我去(搜尋|獲取|下載|查詢)", "我(將|會)(搜尋|獲取|下載|查詢|分析)",
    "I'll look", "I'll search", "I'll find", "Let me search",
]

# 宣告型停滿：長篇無行動(>200)才算停滿，短宣言(開鸾第一句)是正常工作流，不應視為停滞。
QUESTION_KEYWORDS = [
    "請告訴我", "請問你", "你覺得", "請選擇", "請提供",
    "你想要", "你希望", "你想用哪種", "請回覆", "請回答",
    "請輸入", "請告知",
]

DECLARATION_LENGTH_LIMIT = 200
PLANNING_LENGTH_LIMIT = 300
COLLAB_LENGTH_LIMIT = 800

# ── 安全網殺傷帶 ──────────────────────────────────────────────
# 上界對齊 config.SAFETY_SUMMARY_MIN（安全網判定門檻），下界對齊
# chat_router 的 _consecutive_short_rounds 門檻（<50 字）。
# 此帶 [50, 150) 原本是兩套機制的縫隙：短到不算「空轉」、又短到會被安全網接管。
SAFETY_KILL_BAND = (50, SAFETY_SUMMARY_MIN)


@dataclass
class StallResult:
    is_stalled: bool
    stall_type: str          # "協作規劃型" | "規劃型" | "宣告型" | ""
    urge_msg: str
    finish_reason: Optional[str] = None


def _has_heavy_data(text: str) -> bool:
    all_digits = re.findall(r'\d+', text)
    return (
        len(all_digits) > 10
        or any(len(d) > 4 for d in all_digits)
        or "." in "".join(all_digits)
    )


def _has_symbols(text: str) -> bool:
    return any(c in text for c in ("|", "%", "$", "元", "【最終報告】"))


def detect_stall(
    final_text: str,
    had_tool_calls: bool,
    finish_reason: Optional[str] = None,
) -> StallResult:
    """
    偵測 LLM 是否陷入停滯（只說不做）。

    判斷邏輯（優先級從高到低）：
    1. finish_reason == "tool_calls" → 不是停滯（有工具呼叫）
    2. 有工具呼叫 → 不是停滯
    3. finish_reason == "stop" + 無工具 + 含關鍵字 → 高機率空轉
    4. 無工具 + 含關鍵字 + 短回覆 → 停滯

    Returns:
        StallResult: 包含是否停滯、類型、催促訊息
    """
    if had_tool_calls:
        return StallResult(is_stalled=False, stall_type="", urge_msg="")

    if not final_text:
        return StallResult(is_stalled=False, stall_type="", urge_msg="")

    GREETING_KEYWORDS = [
        r"你好", r"哈囉", r"嗨", r"^hi\b", r"hello", r"有什麼.*幫",
        r"請問.*需要", r"我可以幫", r"我能幫", r"需要幫忙",
    ]
    if any(re.search(kw, final_text, re.IGNORECASE) for kw in GREETING_KEYWORDS):
        return StallResult(is_stalled=False, stall_type="", urge_msg="")

    # finish_reason == "stop" 且無工具：強烈空轉信號
    force_stall = (finish_reason == "stop")

    has_plan_kw = any(re.search(kw, final_text, re.IGNORECASE) for kw in PLANNING_KEYWORDS)
    has_decl_kw = any(re.search(kw, final_text, re.IGNORECASE) for kw in DECLARATION_KEYWORDS)

    # 問問題 → 不是停滯（AI 在等待使用者輸入）
    if any(kw in final_text for kw in QUESTION_KEYWORDS):
        return StallResult(is_stalled=False, stall_type="", urge_msg="")

    if not (has_plan_kw or has_decl_kw):
        if not force_stall:
            return StallResult(is_stalled=False, stall_type="", urge_msg="")

    # 有大量數據或符號 → 不是停滯
    if _has_heavy_data(final_text) or _has_symbols(final_text):
        return StallResult(is_stalled=False, stall_type="", urge_msg="")

    # 判斷類型與門檻
    is_collab = "【協作規劃】" in final_text
    if is_collab:
        limit = COLLAB_LENGTH_LIMIT
        stall_type = "協作規劃型"
    elif has_plan_kw:
        limit = PLANNING_LENGTH_LIMIT
        stall_type = "規劃型"
    else:
        limit = DECLARATION_LENGTH_LIMIT
        stall_type = "宣告型"

    # ── 安全網殺傷帶攔截（conv_a0c9405e73c5 教訓）──────────────
    # finish_reason=stop + 無工具呼叫 + 回覆長度落在 [50, SAFETY_SUMMARY_MIN)：
    # 典型症狀是模型在多步驟任務中途只丟一句簡短確認句就收尾。
    # 舊流程走到這裡會因 stall_type="宣告型" 被判為「非停滯」而放行，接著
    # chat_router 的任務結尾安全網（len<SAFETY_SUMMARY_MIN）接管，且安全網以
    # tools_schema=[] 呼叫 —— 工具全關，模型即使想接續也無從執行，任務被腰斬。
    # 此處改判為停滯，讓呼叫端走既有催促路徑（工具維持開啟），
    # 使任務有機會繼續。來源的圍堵已在下列各處保留：
    #   - 問句（QUESTION_KEYWORDS）、問候語（GREETING_KEYWORDS）已於上方排除
    #   - 含數字/符號的實質回答已於上方排除
    #   - 催促次數上限 _urge_count<5、步驟上限 AGENT_MAX_STEPS-1 由呼叫端把關
    # 連續觸發時仍會在上限後退回原本的安全網行為，與修改前一致。
    if (force_stall
            and SAFETY_KILL_BAND[0] <= len(final_text) < SAFETY_KILL_BAND[1]):
        return StallResult(
            is_stalled=True,
            stall_type="中途收尾型",
            urge_msg="【繼續執行指令】你剛才的回覆過短且未呼叫任何工具，"
                     "任務視為尚未完成。請立即以工具呼叫繼續下一步，"
                     "禁止只輸出簡短確認句就結束對話。",
            finish_reason=finish_reason,
        )

    # 短回覆且無工具呼叫 → 停滯
    if len(final_text) < limit:
        if stall_type == "宣告型":
            return StallResult(is_stalled=False, stall_type="", urge_msg="")
        else:
            urge_msg = "【強制執行指令】你剛才已完成規劃，請立即依照規劃呼叫工具執行任務。直接以工具呼叫開始，禁止再輸出重複的計畫或文字說明。"
        return StallResult(
            is_stalled=True,
            stall_type=stall_type,
            urge_msg=urge_msg,
            finish_reason=finish_reason,
        )

    return StallResult(is_stalled=False, stall_type="", urge_msg="")
