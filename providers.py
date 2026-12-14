"""
providers.py
─────────────────────────────────────────────────────────────
萬用 Provider 插頭：所有 LLM 提供商的差異集中在這裡管理。
新增 Provider 只需在 PROVIDER_REGISTRY 加一筆，其他檔案零修改。

Session 內統一用 sess["provider"] = "local" / "groq" / "gemini" / ...
─────────────────────────────────────────────────────────────
"""
import os
import time
from openai import OpenAI, AsyncOpenAI
from config import LM_STUDIO_URL
from logger import log

# ══════════════════════════════════════════════════════════════
# Provider Registry
# 新增 Provider：在此加一筆 dict，其他地方完全不需要改。
# ══════════════════════════════════════════════════════════════
PROVIDER_REGISTRY: dict[str, dict] = {
    "local": {
        "label":          "本地 LM Studio",
        "api_key":        "lm-studio",
        "base_url":       f"{LM_STUDIO_URL}/v1",
        "default_model":  "local-model",
        "is_local":       True,           # 需要監控 LM Studio reload
        "max_output_tokens": 8192,        # 本地無 API 額度限制，可開較高
        "stream_options": True,           # 支援 include_usage
        "supports_top_k": True,           # 支援 extra_body top_k
        "context_size_from_lm": True,     # context size 從 LM Studio 查
        # ── 推理模式 ──────────────────────────────────────────────────
        # toggle：thinking_enabled bool 控制，透過 chat_template_kwargs 或 system prompt 前綴
        # 帶 think/qwq/r1/heretic 等關鍵字的模型名稱由 get_reasoning_mode() 自動偵測
        "reasoning_mode": "toggle",       # "none" | "toggle" | "effort"
    },
    #"groq": {
    #    "api_key":        lambda: os.getenv("GROQ_API_KEY", ""),
    #    "base_url":       "https://api.groq.com/openai/v1",
    #    "default_model":  "llama-3.3-70b-versatile",
    #    "is_local":       False,
    #    "stream_options": False,
    #    "supports_top_k": False,
    #    "context_size_from_lm": False,
    #    "context_size":   131072,
    #    "reasoning_mode": "none",
    #},
    "gemini": {
        "label":          "Google Gemini",
        "api_key":        lambda: os.getenv("GEMINI_API_KEY", ""),
        "base_url":       "https://generativelanguage.googleapis.com/v1beta/openai/",
        "default_model":  "gemini-4-hydrogen",
        "models": [
            "gemini-4-hydrogen",
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash"
        ],
        "allow_model_selection": True,
        "is_local":       False,
        "max_output_tokens": 65000,
        "stream_options": False,
        "supports_top_k": False,
        "supports_chat_template_thinking": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        # provider 層預設 toggle，由模型層覆蓋各別設定
        "reasoning_mode": "toggle",
        # 切到 Gemini 時預設推理強度（Hydrogen 思考無法關閉，low 為最低檔）
        "default_reasoning_effort": "low",
        # 關閉推理時注入 system prompt 指令（抑制 Gemini 輸出 <think> 區塊）
        "no_thinking_instruction": "/no_thinking",
        # 模型層推理模式（覆蓋 provider 層預設值）
        "model_reasoning_modes": {
            # Hydrogen 支援 thinking_level low/medium/high（預設 high），不可關閉；
            # reasoning_effort=none 會被忽略，故以 effort 模式讓 UI 可調低/中/高。
            "gemini-4-hydrogen":             "effort",
            "gemini-3.5-flash-lite":         "none",
            "gemini-3.8-flash":              "none",
        },
        "model_context_sizes": {
            "gemini-4-hydrogen":             1048576,
            "gemini-3.5-flash-lite":         1048576,
            "gemini-3.8-flash":              1048576,
        },
    },
    "nvidia": {
        "label":          "NVIDIA Build",
        "api_key":        lambda: os.getenv("NVIDIA_API_KEY", ""),
        "base_url":       "https://integrate.api.nvidia.com/v1",
        "default_model":  "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "models": [
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/nemotron-3-ultra-550b-a55b",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        ],
        "model_context_sizes": {
            "nvidia/nemotron-3.5-super-vl-120b-a12b":      524288,
            "nvidia/nemotron-3-ultra-550b-a55b":           524288,
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": 131072,
        },
        "is_local":       False,
        "max_output_tokens": 65000,
        "allow_model_selection": True,
        "stream_options": True,
        "supports_top_k": False,
        "supports_chat_template_thinking": True,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        "reasoning_mode": "none",         # provider 預設：大多數模型不支援推理
        "model_reasoning_modes": {
            "nvidia/nemotron-3.5-super-vl-120b-a12b":      "none",
            "nvidia/nemotron-3-ultra-550b-a55b":           "none",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": "none",
        },
    },
    # ── Agnes AI Models ──
    "agnes": {
        "label":          "Agnes AI",
        "api_key":        lambda: os.getenv("AGNES_API_KEY", ""),
        "base_url":       "https://apihub.agnes-ai.com/v1",
        "default_model":  "agnes-3.0-flash",
        "models": [
            "agnes-3.0-flash",
            "agnes-2.5-flash",
        ],
        "model_context_sizes": {
            "agnes-2.5-flash":  524288,
            "agnes-3.0-flash":  524288,
        },
        "is_local":       False,
        "max_output_tokens": 65000,
        "allow_model_selection": True,
        "stream_options": True,
        "supports_top_k": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        "reasoning_mode": "none",
        "model_reasoning_modes": {
            "agnes-2.5-flash":  "toggle",   # 支援 enable_thinking
            "agnes-3.0-flash":  "toggle",   # 支援 enable_thinking
        },
    },
    # ── OpenRouter Models ──
    "openrouter": {
        "label":          "OpenRouter",
        "api_key":        lambda: os.getenv("OPENROUTER_API_KEY", ""),
        "base_url":       "https://openrouter.ai/api/v1",
        "default_model":  "nvidia/nemotron-3-super-120b-a12b:free",
        "models": [
            "nvidia/nemotron-3-super-120b-a12b:free",
            "inclusionai/ling-3.0-flash-fin:free",
            "thinkingmachines/inkling:free",
        ],
        "model_context_sizes": {
            "nvidia/nemotron-3-super-120b-a12b:free":             262144,
            "inclusionai/ling-3.0-flash-fin:free":                256000,
            "thinkingmachines/inkling:free":                      256000,
        },
        "context_size":   128000,
        "is_local":       False,
        "max_output_tokens": 4096,
        "allow_model_selection": True,
        "stream_options": False,
        "supports_top_k": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        "reasoning_mode": "none",         # provider 預設：以模型層為主
        "model_reasoning_modes": {
            "nvidia/nemotron-3-super-120b-a12b:free":             "effort",
            "inclusionai/ling-3.0-flash-fin:free":                "none",
            "thinkingmachines/inkling:free":                      "none",
        },
    },
    # ── DeepSeek Models ──
    "deepseek": {
        "label":          "DeepSeek",
        "api_key":        lambda: os.getenv("DEEPSEEK_API_KEY", ""),
        "base_url":       "https://api.deepseek.com",
        "default_model":  "deepseek-v4-flash",
        "models": [
            "deepseek-v4-flash",
            "deepseek-v4-pro",
        ],
        "model_context_sizes": {
            "deepseek-v4-flash": 1048576,
            "deepseek-v4-pro":   1048576,
        },
        "is_local":       False,
        "max_output_tokens": 8192,
        "allow_model_selection": True,
        "stream_options": True,
        "supports_top_k": False,
        "supports_chat_template_thinking": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        "reasoning_mode": "none",
        "model_reasoning_modes": {
            "deepseek-v4-flash": "effort",
            "deepseek-v4-pro":   "effort",
        },
    },
    # ── IFM Models (https://docs.ifm.ai/#/quickstart) ──
    "ifm": {
        "label":          "IFM",
        "api_key":        lambda: os.getenv("IFM_API_KEY", ""),
        "base_url":       "https://api.ifm.ai/v1",
        "default_model":  "IFM/K2-Horizon-375B-A23B",
        "models": [
            "IFM/K2-Horizon-375B-A23B",
        ],
        "model_context_sizes": {
            "IFM/K2-Horizon-375B-A23B": 256000,
        },
        "is_local":       False,
        "max_output_tokens": 8192,
        "allow_model_selection": True,
        "stream_options": True,
        "supports_top_k": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        # K2 官方以 chat_template_kwargs.reasoning_effort 選強度（high/medium/low），
        # 不吃頂層 reasoning_effort 參數，故走 effort_via_chat_template 通道。
        "reasoning_mode": "effort",
        "effort_via_chat_template": True,
        "default_reasoning_effort": "medium",
        "model_reasoning_modes": {
            "IFM/K2-Horizon-375B-A23B": "effort",
        },
    },
    # ── SEA-LION (AI Singapore) ──
    # API Key 申請：https://playground.sea-lion.ai/key-manager
    # 規格參考：https://docs.sea-lion.ai/models/
    # 實際可用模型以 /v1/models 為準（需帶 API Key）：
    #   curl https://api.sea-lion.ai/v1/models -H "Authorization: Bearer $SEA_LION_API_KEY"
    # 免費試用額度有限，且每分鐘 10 次請求（2026-06 起）。
    "sealion": {
        "label":          "SEA-LION (AI Singapore)",
        "api_key":        lambda: os.getenv("SEA_LION_API_KEY", ""),
        "base_url":       "https://api.sea-lion.ai/v1",
        "default_model":  "aisingapore/Qwen-SEA-LION-v4.5-27B-IT",
        "models": [
            "aisingapore/Qwen-SEA-LION-v4.5-27B-IT",   # 262K，通用／工具呼叫主力
            "aisingapore/Qwen-SEA-LION-v4-32B-IT",     # 128K
            "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4",  # 262K，推理預設關閉
            "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B",       # 262K，推理預設關閉
        ],
        "model_context_sizes": {
            "aisingapore/Qwen-SEA-LION-v4.5-27B-IT":  262144,
            "aisingapore/Qwen-SEA-LION-v4-32B-IT":    131072,
            "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4": 262144,
            "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B": 262144,
        },
        "is_local":       False,
        "max_output_tokens": 16384,
        "allow_model_selection": True,
        "stream_options": True,
        "supports_top_k": False,
        "supports_chat_template_thinking": False,
        "context_size_from_lm": False,
        # ── 推理模式 ──────────────────────────────────────────────────
        "reasoning_mode": "none",
        "model_reasoning_modes": {
            "aisingapore/Qwen-SEA-LION-v4.5-27B-IT":  "none",
            "aisingapore/Qwen-SEA-LION-v4-32B-IT":    "none",
            "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4": "none",
            "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B":      "none",
        },
    },
}

def get_public_registry() -> dict:
    """回傳不含敏感資訊（如 API Key）的 registry，供前端 UI 使用"""
    public_registry = {}
    for name, cfg in PROVIDER_REGISTRY.items():
        public_registry[name] = {
            "label":                 cfg.get("label", name),
            "default_model":         cfg.get("default_model", ""),
            "is_local":              cfg.get("is_local", False),
            "context_size":          cfg.get("context_size", 0),
            "models":                cfg.get("models", []),
            "reasoning_mode":        cfg.get("reasoning_mode", "none"),
            "model_reasoning_modes": cfg.get("model_reasoning_modes", {}),
            "model_context_sizes":   cfg.get("model_context_sizes", {}),
            "default_reasoning_effort": cfg.get("default_reasoning_effort", ""),
        }
    return public_registry


# ══════════════════════════════════════════════════════════════
# 推理模式解析
# ══════════════════════════════════════════════════════════════

# 本地模型名稱關鍵字 → 自動識別為 toggle 類推理模型（不需手動維護清單）
_THINKING_KEYWORDS = ("think", "heretic", "qwq", "r1-")

def get_reasoning_mode(provider: str, model: str) -> str:
    """
    回傳指定 provider + model 的推理模式。
    優先順序：model_reasoning_modes（精確比對）> provider reasoning_mode > 關鍵字偵測。

    回傳值：
        "none"   — 不支援推理，UI 不顯示推理控制項
        "toggle" — 推理開關（thinking_enabled bool），API 送 chat_template_kwargs 或 system prompt 前綴
        "effort" — 推理強度（reasoning_effort: none/low/medium/high），API 送 reasoning_effort 參數
    """
    cfg = get_provider(provider)

    # 1. 模型層覆蓋（精確比對模型名稱）
    model_modes = cfg.get("model_reasoning_modes", {})
    if model in model_modes:
        return model_modes[model]

    # 2. provider 層預設值
    provider_mode = cfg.get("reasoning_mode", "none")

    # 3. 本地 provider 特例：依模型名稱關鍵字自動升級為 toggle
    if cfg.get("is_local") and provider_mode != "none":
        if any(k in model.lower() for k in _THINKING_KEYWORDS):
            return "toggle"

    return provider_mode


DEFAULT_PROVIDER = "agnes"

def set_system_provider(provider: str):
    """設定系統全域 provider，定時任務與新 session 都會使用此設定"""
    global DEFAULT_PROVIDER
    if provider in PROVIDER_REGISTRY:
        DEFAULT_PROVIDER = provider
        log.info(f"[Provider] 系統 provider 已切換為：{provider}")
    else:
        log.warning(f"[Provider] 未知 provider '{provider}'，忽略")

def get_system_provider() -> str:
    return DEFAULT_PROVIDER


def get_provider(provider: str) -> dict:
    """取得 provider 設定，不存在時 fallback 到 local 並警告"""
    cfg = PROVIDER_REGISTRY.get(provider)
    if cfg is None:
        log.warning(f"[Provider] 未知 provider '{provider}'，fallback 到 local")
        cfg = PROVIDER_REGISTRY["local"]
    return cfg


def resolve_api_key(cfg: dict) -> str:
    key = cfg.get("api_key", "")
    return key() if callable(key) else key


def resolve_model(provider: str, model_name: str | None = None) -> str:
    """
    回傳實際使用的模型名稱。
    - local / openrouter：用 sess 裡的 model_name
    - 其他：用 registry 的 default_model
    """
    cfg = get_provider(provider)

    # 🛡️ 防錯機制：如果不是本地模式，但傳入的是 "local-model"（這通常是 Session 的初始預設值），
    # 則導正為該 provider 的 default_model，避免雲端 API (如 OpenRouter) 報錯。
    if not cfg.get("is_local") and model_name == "local-model":
        return cfg["default_model"]

    if cfg.get("is_local") or cfg.get("allow_model_selection"):
        return model_name or cfg["default_model"]
    return cfg["default_model"]


# ══════════════════════════════════════════════════════════════
# Client 快取（避免重複建立）
# ══════════════════════════════════════════════════════════════
_async_clients: dict[str, AsyncOpenAI] = {}
_sync_clients:  dict[str, OpenAI]      = {}


def get_async_client(provider: str) -> AsyncOpenAI:
    if provider not in _async_clients:
        cfg = get_provider(provider)
        _async_clients[provider] = AsyncOpenAI(
            api_key=resolve_api_key(cfg) or "no-key",
            base_url=cfg["base_url"],
        )
    return _async_clients[provider]


def get_sync_client(provider: str) -> OpenAI:
    if provider not in _sync_clients:
        cfg = get_provider(provider)
        _sync_clients[provider] = OpenAI(
            api_key=resolve_api_key(cfg) or "no-key",
            base_url=cfg["base_url"],
        )
    return _sync_clients[provider]


# ══════════════════════════════════════════════════════════════
# 降級鏈（Fallback Chain）
# 當主要模型回傳暫時性錯誤（429/5xx/連線中斷）且重試耗盡時，
# 自動切換到下一組備援 (provider, model)，避免整體任務中斷。
#
# 結構：{ "provider/model": [(fallback_provider, fallback_model, 標籤), ...] }
# ══════════════════════════════════════════════════════════════
FAILOVER_CHAIN: dict[str, list[tuple[str, str, str]]] = {
    # ── Gemini 系列 ──
    # P0+P1: gemini 配額爆掉（FreeTier 20 RPD）時不再原地重試，
    # 4-hydrogen → 3.8 → 3.5-flash-lite（不同配額桶）→ agnes-3.0-flash（使用者指定備援）
    "gemini/gemini-4-hydrogen": [
        ("gemini",    "gemini-3.8-flash",                           "Gemini 3.8 Flash"),
        ("gemini",    "gemini-3.5-flash-lite",                      "Gemini 3.5 Flash-Lite"),
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    "gemini/gemini-3.5-flash-lite": [
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    "gemini/gemini-3.8-flash": [
        ("gemini",    "gemini-3.5-flash-lite",                      "Gemini 3.5 Flash-Lite"),
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    # ── NVIDIA 系列 ──
    # 第一順位改為 agnes-3.0-flash（避開已配額用盡的 gemini-3.8）
    "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b": [
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
        ("gemini",    "gemini-3.5-flash-lite",                      "Gemini 3.5 Flash-Lite"),
    ],
    "nvidia/nvidia/nemotron-3-ultra-550b-a55b": [
        ("nvidia",    "nvidia/nemotron-3.5-super-vl-120b-a12b",      "Nemotron 3.5 Super VL 120B"),
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    "nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": [
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    "nvidia/mistralai/mistral-small-4-119b-2603": [
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
    ],
    # NOTE: nvidia/openai/gpt-oss-120b 已於 2026-09-03 EOL（410 Gone），移除 chain entry
    # ── Agnes 系列（預設模型，降級採用 gemini-3.5-flash-lite）──
    "agnes/agnes-2.5-flash": [
        ("agnes",     "agnes-3.0-flash",                            "Agnes 3.0 Flash"),
        ("gemini",    "gemini-3.5-flash-lite",                      "Gemini 3.5 Flash-Lite"),
    ],
    "agnes/agnes-3.0-flash": [
        ("agnes",     "agnes-2.5-flash",                            "Agnes 2.5 Flash"),
        ("gemini",    "gemini-3.5-flash-lite",                      "Gemini 3.5 Flash-Lite"),
    ],
}


def get_fallback_chain(provider: str, model: str) -> list[tuple[str, str, str]]:
    """
    回傳指定 (provider, model) 的降級鏈。
    本地模型不降級（錯誤通常是模型本身掛了，非 API 問題）。
    回傳空 list 表示無備援方案。
    P1: 自動過濾配額斷路器擋住的目標（當日 RPD 用盡），避免降級到同樣會 429 的模型。
    """
    cfg = get_provider(provider)
    if cfg.get("is_local"):
        return []
    key = f"{provider}/{model}"
    chain = FAILOVER_CHAIN.get(key, [])
    # 過濾被斷路器擋住的備援目標
    filtered = [(p, m, label) for (p, m, label) in chain if not is_quota_blocked(p, m)]
    if len(filtered) != len(chain):
        log.warning(f"[Provider] 降級鏈已過濾配額用盡模型：{key} {len(chain)}→{len(filtered)}")
    return filtered


# ══════════════════════════════════════════════════════════════
# 配額斷路器（Quota Circuit Breaker）
# Gemini FreeTier 每日 20 RPD 用盡後，當日再打只會 429，
# 記錄 blocked_until，下次直接跳過該模型走備援（預設 agnes-3.0-flash）。
# ══════════════════════════════════════════════════════════════
_QUOTA_BLOCKED_UNTIL: dict[str, float] = {}


def _quota_key(provider: str, model: str) -> str:
    return f"{provider}/{model}"


def mark_quota_blocked(provider: str, model: str, retry_after: float | None = None):
    """標記某模型配額用盡，retry_after 秒內不再使用（None 則預設擋到明日太平洋午夜重置）。"""
    import datetime
    if retry_after is not None and retry_after < 86400:
        until = time.time() + retry_after
    else:
        # 預設擋到明日太平洋午夜（RPD 重置點）+ 5 分鐘緩衝
        try:
            from zoneinfo import ZoneInfo
            pt = ZoneInfo("America/Los_Angeles")
            now_pt = datetime.datetime.now(pt)
            midnight = (now_pt + datetime.timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
            until = midnight.timestamp()
        except Exception:
            until = time.time() + 86400
    _QUOTA_BLOCKED_UNTIL[_quota_key(provider, model)] = until
    log.warning(f"[Provider] ⛔ 配額斷路器：{_quota_key(provider, model)} 阻擋至 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(until))}")


def is_quota_blocked(provider: str, model: str) -> bool:
    """該模型是否仍在配額阻擋期內（過期自動清除）。"""
    key = _quota_key(provider, model)
    until = _QUOTA_BLOCKED_UNTIL.get(key)
    if until is None:
        return False
    if time.time() >= until:
        _QUOTA_BLOCKED_UNTIL.pop(key, None)
        log.info(f"[Provider] ✅ 配額斷路器解除：{key}")
        return False
    return True


# ══════════════════════════════════════════════════════════════
# Session helper：從 sess dict 取得 provider 字串
# 向後相容：舊的 use_groq / use_gemini bool 自動轉換
# ══════════════════════════════════════════════════════════════
def sess_provider(sess: dict) -> str:
    """
    統一從 session 取得 provider 名稱。
    優先讀 sess["provider"]；若沒有則相容舊的 use_groq / use_gemini。
    """
    if "provider" in sess:
        return sess["provider"]
    # 向後相容
    if sess.get("use_gemini"):
        return "gemini"
    if sess.get("use_groq"):
        return "groq"
    return DEFAULT_PROVIDER
