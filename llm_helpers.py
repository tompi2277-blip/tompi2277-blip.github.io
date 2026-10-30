"""
llm_helpers.py
同步 LLM 客戶端工具函式：
  - 推理模型偵測 / think block 清理
  - 同步 OpenAI client 取得
  - API 參數組裝

llm_client.py 負責非同步串流；本模組負責同步呼叫（摘要、壓縮用途）。
"""
import re as _re_think
from config import (
    AGENT_TEMPERATURE, AGENT_TOP_P, AGENT_TOP_K,
    REASONING_EFFORT_MODELS, REASONING_EFFORT_DEFAULT,
)
from providers import get_sync_client as _get_sync, resolve_model, sess_provider

# ── 推理模型關鍵字 ──
_THINK_KEYWORDS = ("think", "heretic", "qwq", "deepseek-r", "r1-", "ifm/", "k2-horizon", "k2_horizon", "horizon")


def is_think_model(model_name: str) -> bool:
    """判斷是否為 always-on 推理模型（根據名稱關鍵字）"""
    return any(k in (model_name or "").lower() for k in _THINK_KEYWORDS)


def strip_think_blocks(text: str) -> str:
    """移除思考區塊（含 K2 的 <ifm|think[_fast|_faster]> 全系，標籤內容忍屬性／換行），回傳乾淨文字"""
    if not text:
        return ""
    s = str(text)
    clean = _re_think.sub(
        r'<(?:ifm\|)?think(?:_fast|_faster)?[^>]*>[\s\S]*?</(?:ifm\|)?think(?:_fast|_faster)?[^>]*>'
        r'|<thought[^>]*>[\s\S]*?</thought[^>]*>',
        '', s, flags=_re_think.IGNORECASE,
    ).strip()
    clean = _re_think.sub(
        r'</?(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|</?thought[^>]*>', '', clean,
    ).strip()
    if not clean:
        m = _re_think.search(
            r'</(?:ifm\|)?think(?:_fast|_faster)?[^>]*>|</thought[^>]*>\s*([\s\S]+)',
            s, flags=_re_think.IGNORECASE)
        clean = m.group(1).strip() if m and m.lastindex else s
    return clean


def get_sync_client(provider: str = "local"):
    """回傳對應的同步 OpenAI client（provider 名稱）"""
    return _get_sync(provider)


def resolve_model_name(provider: str = "local", model_name: str = None) -> str:
    """回傳實際要使用的模型名稱"""
    return resolve_model(provider, model_name)


def build_completion_kwargs(model: str, reasoning_effort: str = None, provider: str = "local") -> dict:
    """
    依模型名稱回傳對應的 API 參數字典。
    推理模型回傳 reasoning_effort；其餘回傳 temperature / top_p / top_k。
    """
    from providers import get_provider
    cfg = get_provider(provider)
    if model in REASONING_EFFORT_MODELS:
        return {"reasoning_effort": reasoning_effort or REASONING_EFFORT_DEFAULT}
    kwargs = {
        "temperature": AGENT_TEMPERATURE,
        "top_p": AGENT_TOP_P,
    }
    if cfg.get("supports_top_k"):
        kwargs["extra_body"] = {"top_k": AGENT_TOP_K}
    return kwargs


