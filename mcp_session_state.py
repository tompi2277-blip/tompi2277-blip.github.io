import os
import json
from datetime import datetime
from logger import log
from config import SESSION_LOG_DIR, SESSION_ID_PREFIX

# ── Session 全域狀態 ──
_sessions: dict = {}
_abort_flags: dict = {}

class SessionState:
    @staticmethod
    def new_session_id() -> str:
        """產生對話編號：任務_yyyymmddhhmmss"""
        return f"{SESSION_ID_PREFIX}_{datetime.now().strftime('%Y%m%d%H%M%S')}"

    @staticmethod
    def session_log_path(session_id: str) -> str:
        """回傳該 session 的 JSONL 檔案路徑"""
        os.makedirs(SESSION_LOG_DIR, exist_ok=True)
        return os.path.join(SESSION_LOG_DIR, f"{session_id}.jsonl")

    @staticmethod
    def append_session_log(session_id: str, record: dict):
        """append 摘要記錄到 JSONL"""
        path = SessionState.session_log_path(session_id)
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning(f"寫入 session log 失敗 [{session_id}]：{e}")

    @staticmethod
    def read_session_log(session_id: str) -> list:
        """讀取 session JSONL，回傳所有摘要記錄"""
        path = SessionState.session_log_path(session_id)
        records = []
        if not os.path.exists(path):
            return records
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        records.append(json.loads(line))
        except Exception as e:
            log.warning(f"讀取 session log 失敗 [{session_id}]：{e}")
        return records

    @staticmethod
    def get_session(sid: str) -> dict:
        """取得或建立 session"""
        if sid not in _sessions:
            new_session_id = SessionState.new_session_id()
            # provider / model_name 不在這裡寫死；
            # 一般 session 由前端 set_config 設定，
            # mission session 由 mission_task_runner 依 get_system_provider() 設定。
            from providers import get_system_provider, PROVIDER_REGISTRY
            _default_provider = get_system_provider()
            _default_model    = PROVIDER_REGISTRY[_default_provider].get("default_model", "local-model")
            _default_cfg      = PROVIDER_REGISTRY[_default_provider]
            _default_ctx      = (_default_cfg.get("model_context_sizes") or {}).get(_default_model) or _default_cfg.get("context_size", 32768)

            _sessions[sid] = {
                "messages":                    [],
                "provider":                    _default_provider,
                "model_name":                  _default_model,
                "thinking_enabled":            False,
                "reasoning_effort":            "medium",
                "session_id":                  new_session_id,
                "context_size":                _default_ctx,
                "real_prompt_tokens":          0,
                "cumulative_prompt_tokens":    0,
                "cumulative_completion_tokens": 0,
                "tool_stats":                  {},
                "tool_failure_counters":       {},
                "tools_used":                  [],
                "start_time":                  datetime.now().isoformat(),
                "skill_last_used_round":       {},
                "current_round":               0,
                "skill_tool_map_runtime":      {},
                "saved_conv_id":               None,
                "_urge_count":                 0,
            }
            log.info(f"新 session 建立：{new_session_id}（前端 sid={sid}）")
        return _sessions[sid]

    @staticmethod
    def clear_session(sid: str):
        """清除 session"""
        if sid in _sessions:
            old_session_id = _sessions[sid].get("session_id", "unknown")
            new_session_id = SessionState.new_session_id()
            _sessions[sid]["messages"] = []
            _sessions[sid]["session_id"] = new_session_id
            _sessions[sid]["real_prompt_tokens"] = 0
            _sessions[sid]["cumulative_prompt_tokens"] = 0
            _sessions[sid]["cumulative_completion_tokens"] = 0
            _sessions[sid]["skill_last_used_round"] = {}
            _sessions[sid]["current_round"] = 0
            _sessions[sid]["_urge_count"] = 0
            _sessions[sid]["saved_conv_id"] = None
            log.info(f"Session 清除：{old_session_id} → 新 {new_session_id}（前端 sid={sid}）")
            _abort_flags.pop(sid, None)

    @staticmethod
    def set_abort_flag(sid: str):
        """設定強制終止旗標"""
        _abort_flags[sid] = True
        log.warning(f"使用者強制停止 Agent（sid={sid}）")

    @staticmethod
    def check_and_clear_abort_flag(sid: str) -> bool:
        """檢查並清除 abort 旗標，回傳是否有設定"""
        return _abort_flags.pop(sid, False)

    @staticmethod
    def get_all_sessions():
        return _sessions
