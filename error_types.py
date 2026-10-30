from __future__ import annotations

import json
from enum import Enum, auto
from dataclasses import dataclass, field, asdict
from typing import Optional, Any, Union


class ErrorCategory(Enum):
    """統一錯誤分類列舉。每個枚舉值標明錯誤的「根本類型」而非「發生位置」。
    
    分類原則：
    - 可重試 vs 不可重試（recoverable 欄位）
    - 是 provider 問題、工具問題、格式問題、還是權限問題
    """
    PROVIDER_TRANSIENT = auto()   # 429 RateLimit, 5xx, connection reset → 可重試
    PROVIDER_CONFIG    = auto()   # 400 BadRequest, 401, 403 → 設定錯誤，不重試
    PROVIDER_NOT_FOUND = auto()   # 404, model not found → 不重試
    PROVIDER_TIMEOUT   = auto()   # provider/API 呼叫逾時 → 可重試
    TOOL_TIMEOUT       = auto()   # 工具執行逾時 → 視情況重試
    TOOL_BAD_ARGS      = auto()   # 工具參數格式錯誤 → 不重試，應修復參數
    TOOL_EXECUTION     = auto()   # 工具執行拋異常（通用）→ 可重試或不重試視具體錯誤
    TOOL_EXEC_ERROR    = auto()   # 工具執行拋異常 → 可重試或不重試視具體錯誤
    TOOL_EMPTY_RESULT  = auto()   # 工具成功呼叫但回傳空結果 → 可切換策略
    TOOL_NOT_FOUND     = auto()   # 工具名稱不存在 → 不重試
    PERMISSION_DENIED  = auto()   # 檔案/目錄/API 權限不足 → 不重試
    FORMAT_ERROR       = auto()   # LLM 輸出格式無法解析（JSON/參數）→ 可降級重試
    CONTEXT_OVERFLOW   = auto()   # context window 超量 → 壓縮後重試
    AGENT_STALL        = auto()   # agent 空轉/無進展 → 催促或中斷
    MISSION_FAILED     = auto()   # 任務整體失敗（未產出報告）→ 不重試，需人工介入
    UNKNOWN            = auto()   # 無法分類，預設值

    def __str__(self) -> str:
        return self.name.lower()


# 可重試分類的白名單（快速查詢用）
_RECOVERABLE_CATEGORIES = {
    ErrorCategory.PROVIDER_TRANSIENT,
    ErrorCategory.TOOL_TIMEOUT,
    ErrorCategory.TOOL_EMPTY_RESULT,
    ErrorCategory.FORMAT_ERROR,
    ErrorCategory.CONTEXT_OVERFLOW,
    ErrorCategory.AGENT_STALL,
}


def is_recoverable(category: ErrorCategory) -> bool:
    """判斷該錯誤分類是否可重試。"""
    return category in _RECOVERABLE_CATEGORIES


@dataclass
class ErrorInfo:
    """結構化錯誤資訊。所有系統元件統一使用此物件來表示錯誤。
    
    Fields:
        category: 錯誤分類（ErrorCategory 枚舉）
        message: 人類可讀的錯誤說明（≤ 500 字）
        recoverable: 是否建議重試（自動從 category 推斷）
        source: 錯誤來源元件名稱（如 "llm_client", "mcp_tool_executor"）
        context: 附加上下文 dict（如工具名稱、參數、耗時等）
    """
    category: ErrorCategory
    message: str
    source: str = "unknown"
    recoverable: bool = False
    context: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.recoverable:
            self.recoverable = is_recoverable(self.category)
        if len(self.message) > 500:
            self.message = self.message[:497] + "..."

    def to_dict(self) -> dict:
        """轉為可序列化 dict（用於 JSONL 記錄）。"""
        return {
            "category": str(self.category),
            "message": self.message,
            "recoverable": self.recoverable,
            "source": self.source,
            "context": self.context,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ErrorInfo":
        """從 to_dict() 的 dict 重建 ErrorInfo。"""
        raw_cat = d.get("category", "unknown")
        if isinstance(raw_cat, ErrorCategory):
            cat = raw_cat
        else:
            try:
                cat = ErrorCategory[raw_cat.upper()]
            except (KeyError, AttributeError):
                cat = ErrorCategory.UNKNOWN
        return cls(
            category=cat,
            message=d.get("message", ""),
            source=d.get("source", "unknown"),
            recoverable=d.get("recoverable", False),
            context=d.get("context", {}),
        )

    @classmethod
    def from_exception(
        cls,
        exc: Exception,
        category: ErrorCategory = ErrorCategory.UNKNOWN,
        source: str = "unknown",
        **extra_context,
    ) -> "ErrorInfo":
        """從 Exception 物件快速建立 ErrorInfo。"""
        return cls(
            category=category,
            message=f"{type(exc).__name__}: {exc}",
            source=source,
            recoverable=is_recoverable(category),
            context=extra_context,
        )

    def __str__(self) -> str:
        return f"[{self.category}] {self.message}"


@dataclass
class ToolResult:
    """結構化工具執行結果。所有工具執行器統一使用此物件回傳。

    ok 欄位標示執行是否成功，data 為結構化資料，
    summary 為給 LLM 閱讀的文字摘要。
    """
    ok: bool
    tool: str
    data: Any = None
    summary: str = ""
    artifacts: list = field(default_factory=list)
    error: Optional[ErrorInfo] = None
    elapsed: float = 0.0

    def to_llm_text(self) -> str:
        """轉為給 LLM 看的文字（無 summary 時用 data 擷取）"""
        if self.summary:
            return self.summary
        if self.data and isinstance(self.data, str):
            return self.data
        if self.data:
            return json.dumps(self.data, ensure_ascii=False, indent=2)
        return f"❌ {self.error}" if self.error else "(empty)"

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.error:
            d["error"] = self.error.to_dict()
        else:
            d["error"] = None
        return d
