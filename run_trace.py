import json
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional, Any
from uuid import uuid4


RUN_TRACE_DIR = "output/runs"


@dataclass
class TraceEvent:
    """單一任務事件。每次 LLM 呼叫、工具執行、決策、錯誤都會產生一條。"""
    event_type: str       # run_started | model_called | tool_called | tool_result | agent_decision | retry | context_compressed | run_finished | run_failed
    step: int             # 當前 LLM 輪次（從 0 開始）
    source: str           # planner | executor | critic | llm_client | mission_runner
    data: dict = field(default_factory=dict)
    error: Optional[dict] = None
    timestamp: str = ""

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None and v != {}}


class RunTracer:
    """結構化任務執行追蹤器。每支 mission 建立一個實例。
    
    Usage:
        tracer = RunTracer(run_id="abc123")
        tracer.record("tool_called", step=1, source="executor",
                       data={"tool": "web_search", "args": {"query": "..."}})
        tracer.record("run_finished", step=5, source="planner",
                       data={"total_tools": 3, "errors": 0})
        print(tracer.summary())
    """

    def __init__(self, run_id: Optional[str] = None, log_dir: str = RUN_TRACE_DIR,
                 session_id: Optional[str] = None, mission_id: Optional[str] = None):
        self.run_id = run_id or uuid4().hex[:12]
        self.log_dir = log_dir
        self.session_id = session_id
        self.mission_id = mission_id
        self.events: list[TraceEvent] = []
        self._start_time: Optional[datetime] = None
        self._step_count: int = 0

    def record(
        self,
        event_type: str,
        step: int = 0,
        source: str = "unknown",
        data: Optional[dict] = None,
        error: Optional[dict] = None,
    ) -> "RunTracer":
        event = TraceEvent(
            event_type=event_type,
            step=step,
            source=source,
            data=data or {},
            error=error,
        )
        self.events.append(event)

        if event_type == "run_started":
            self._start_time = datetime.fromisoformat(event.timestamp)
        if event_type in ("model_called", "tool_called"):
            self._step_count = max(self._step_count, step)

        return self

    def add_event(
        self,
        event_type: str,
        tool_name: str = "",
        data: Optional[Any] = None,
        elapsed: float = 0.0,
        summary: str = "",
        **extra,
    ) -> "RunTracer":
        env_data = {"elapsed": elapsed}
        if tool_name:
            env_data["tool_name"] = tool_name
        if summary:
            env_data["summary"] = summary
        if isinstance(data, dict):
            env_data.update(data)
        elif data is not None:
            env_data["_raw"] = str(data)
        env_data.update(extra)
        return self.record(event_type=event_type, source="mission_runner", data=env_data)

    def save(self) -> str:
        """便利別名：寫入 JSONL。"""
        return self.persist()

    def summary(self) -> dict:
        """回傳本次執行的統計摘要。"""
        total_steps = 0
        total_tool_calls = 0
        total_errors = 0
        error_types: dict[str, int] = {}

        for ev in self.events:
            if ev.event_type == "model_called":
                total_steps += 1
            elif ev.event_type == "tool_called":
                total_tool_calls += 1
            elif ev.event_type in ("run_failed",):
                total_errors += 1
            if ev.error:
                total_errors += 1
                cat = ev.error.get("category", "unknown")
                error_types[cat] = error_types.get(cat, 0) + 1

        elapsed = None
        if self._start_time:
            now = datetime.now(timezone.utc)
            elapsed = (now - self._start_time).total_seconds()

        return {
            "run_id": self.run_id,
            "total_steps": total_steps or self._step_count,
            "total_tool_calls": total_tool_calls,
            "total_errors": total_errors,
            "error_types": error_types,
            "total_events": len(self.events),
            "elapsed_seconds": round(elapsed, 2) if elapsed else None,
        }

    def persist(self) -> str:
        """將事件序列寫入 JSONL 檔案。"""
        os.makedirs(self.log_dir, exist_ok=True)
        fname = f"{self.mission_id}_{self.run_id}.jsonl" if self.mission_id else f"{self.run_id}.jsonl"
        filepath = os.path.join(self.log_dir, fname)
        with open(filepath, "w", encoding="utf-8") as f:
            for event in self.events:
                f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        return filepath

    @classmethod
    def load(cls, run_id: str, log_dir: str = RUN_TRACE_DIR) -> "RunTracer":
        """從 JSONL 回放任務事件。"""
        filepath = os.path.join(log_dir, f"{run_id}.jsonl")
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Run trace not found: {filepath}")

        tracer = cls(run_id=run_id, log_dir=log_dir)
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                tracer.events.append(TraceEvent(**d))
        return tracer

    @classmethod
    def load_by_mission(cls, mission_id: str, log_dir: str = RUN_TRACE_DIR) -> list["RunTracer"]:
        """依 mission_id 載入所有相關 trace。"""
        import glob as _glob
        pattern = os.path.join(log_dir, f"{mission_id}_*.jsonl")
        tracers = []
        for fp in sorted(_glob.glob(pattern), reverse=True):
            fname = os.path.basename(fp).replace(".jsonl", "")
            run_id = fname[len(mission_id) + 1:]
            try:
                tracer = cls(run_id=run_id, mission_id=mission_id, log_dir=log_dir)
                with open(fp, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            tracer.events.append(TraceEvent(**json.loads(line)))
                tracers.append(tracer)
            except Exception:
                continue
        return tracers

    def replay(self) -> list[TraceEvent]:
        """讀回事件序列。等同 load() 後的 .events。"""
        return self.events
