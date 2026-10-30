import os
import re
import json
import asyncio
from datetime import datetime
from logger import log
from config import BASE_DIR

EVALS_FILE = os.path.join(BASE_DIR, "data", "evaluations.jsonl")

SCORE_WEIGHTS = {
    "report_quality": 0.25,
    "tool_efficiency": 0.20,
    "error_rate_score": 0.20,
    "speed_score": 0.10,
    "goal_achievement": 0.25,
}


class AutoEvaluator:
    def __init__(self):
        os.makedirs(os.path.dirname(EVALS_FILE), exist_ok=True)

    async def evaluate_mission(self, mission, session, final_report, elapsed_seconds, mission_type="general") -> dict:
        scores = {}

        scores["report_quality"] = self._score_report_quality(final_report)
        scores["tool_efficiency"] = self._score_tool_efficiency(session)
        scores["error_rate_score"] = self._score_error_rate(session)
        scores["speed_score"] = self._score_speed(elapsed_seconds, mission_type)

        try:
            scores["goal_achievement"] = await self._score_goal_achievement(mission, final_report, session)
        except Exception as e:
            log.warning(f"[Evaluator] goal_achievement LLM 評分失敗，使用啟發式替代: {e}")
            scores["goal_achievement"] = self._heuristic_goal_score(mission, final_report)

        composite = sum(scores[k] * SCORE_WEIGHTS[k] for k in SCORE_WEIGHTS)
        composite = max(0, min(100, round(composite, 1)))

        stats = session.get("tool_stats", {})
        total_calls = sum(s["count"] for s in stats.values())
        total_success = sum(s["success"] for s in stats.values())

        record = {
            "mission_id": mission["id"],
            "topic": mission["topic"],
            "mission_type": mission.get("template") or mission_type or "general",
            "model_name": session.get("model_name", ""),
            "provider": session.get("provider", ""),
            "timestamp": datetime.now().isoformat(),
            "composite_score": composite,
            "scores": {k: round(v, 1) for k, v in scores.items()},
            "metrics": {
                "elapsed_seconds": round(elapsed_seconds, 1),
                "total_tool_calls": total_calls,
                "successful_tool_calls": total_success,
                "failed_tool_calls": total_calls - total_success,
                "tools_used": session.get("tools_used", []),
                "dialogue_rounds": len([m for m in session.get("messages", []) if m.get("role") == "user"]),
                "report_length": len(final_report),
            }
        }

        self._append_evaluation(record)
        log.info(f"[Evaluator] 任務 {mission['id'][:8]} 評分完成: composite={composite} | 細項={scores}")
        return record

    def _append_evaluation(self, record: dict):
        try:
            with open(EVALS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            log.error(f"[Evaluator] 寫入評估記錄失敗: {e}")

    def _score_report_quality(self, report: str) -> float:
        if not report:
            return 0
        score = 0.0
        if len(report) >= 500:
            score += 30
        elif len(report) >= 200:
            score += 15
        elif len(report) >= 80:
            score += 5
        if re.search(r'^#{1,3}\s', report, re.MULTILINE):
            score += 20
        numbers = re.findall(r'\d+[.,]?\d*', report)
        if len(numbers) >= 5:
            score += 15
        elif len(numbers) >= 2:
            score += 8
        if re.search(r'結論|總結|建議|Conclusion|Summary', report):
            score += 15
        if re.search(r'[|┃]', report):
            score += 10
        if re.search(r'https?://\S+', report):
            score += 5
        if re.search(r'[%％]', report):
            score += 5
        return min(100, round(score, 1))

    def _score_tool_efficiency(self, session: dict) -> float:
        stats = session.get("tool_stats", {})
        total = sum(s["count"] for s in stats.values())
        used = session.get("tools_used", [])
        if total == 0:
            return 0
        diversity_bonus = min(15, len(used) * 3)
        redundancy_penalty = 0
        for s in stats.values():
            if s["count"] > 3:
                redundancy_penalty += (s["count"] - 3) * 5
        base = 85 - redundancy_penalty
        if total <= 2:
            base = 60
        score = base + diversity_bonus
        return max(0, min(100, round(score, 1)))

    def _score_error_rate(self, session: dict) -> float:
        stats = session.get("tool_stats", {})
        total = sum(s["count"] for s in stats.values())
        success = sum(s["success"] for s in stats.values())
        if total == 0:
            return 0
        rate = success / total
        base = rate * 85
        fail_counters = session.get("tool_failure_counters", {})
        burnout_penalty = sum(c for c in fail_counters.values() if c >= 3) * 5
        score = base - burnout_penalty
        return max(0, min(100, round(score, 1)))

    def _score_speed(self, elapsed: float, mission_type: str) -> float:
        return _speed_score(elapsed, mission_type)

    async def _score_goal_achievement(self, mission, report: str, session: dict) -> float:
        reqs = mission.get("requirements", "")
        topic = mission.get("topic", "")
        if not reqs and not topic:
            return self._heuristic_goal_score(mission, report)
        prompt = (
            "你是一個任務評分助手。請根據「任務要求」與「最終報告」，評分目標達成度 (0-100)。\n"
            "評分標準：\n"
            "- 90-100：完整涵蓋所有要求，有結構化分析與結論\n"
            "- 70-89：涵蓋主要要求，但深度或完整性稍有不足\n"
            "- 50-69：部分達成，有明顯遺漏\n"
            "- 0-49：幾乎未達成要求\n\n"
            f"任務主題：{topic}\n"
            f"任務要求：{reqs}\n\n"
            f"最終報告 ({len(report)} 字)：\n{report[:2000]}\n\n"
            "請僅輸出一個數字（0-100），不要有任何其他文字。"
        )
        try:
            from providers import get_sync_client, resolve_model, get_system_provider
            provider = get_system_provider()
            client = get_sync_client(provider)
            model = resolve_model(provider)
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=16,
                temperature=0.1,
                timeout=15,
            )
            raw = response.choices[0].message.content or ""
            num = re.search(r'(\d+)', raw)
            if num:
                return max(0, min(100, int(num.group(1))))
        except Exception as e:
            log.debug(f"[Evaluator] LLM goal_achievement 呼叫失敗: {e}")
        return self._heuristic_goal_score(mission, report)

    def _heuristic_goal_score(self, mission, report: str) -> float:
        score = 50.0
        reqs = (mission.get("requirements", "") + " " + mission.get("topic", "")).lower()
        if not reqs.strip():
            return min(100, max(0, len(report) / 10))
        keywords = set(re.split(r'[\s,，。、；;：:]+', reqs))
        keywords = {k for k in keywords if len(k) >= 2}
        if not keywords:
            return 50
        hits = sum(1 for k in keywords if k in report)
        ratio = hits / len(keywords)
        score = 30 + ratio * 60
        if len(report) < 100:
            score -= 20
        if re.search(r'結論|總結|Summary|Conclusion', report):
            score += 10
        if re.search(r'資料不足|無法完成|資訊有限', report):
            score -= 15
        return max(0, min(100, round(score, 1)))


def load_evaluations(limit: int = None) -> list:
    records = []
    if not os.path.exists(EVALS_FILE):
        return records
    try:
        with open(EVALS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except Exception as e:
        log.error(f"[Evaluator] 讀取評估記錄失敗: {e}")
    if limit:
        records = records[-limit:]
    return records


def get_mission_evaluations(mission_id: str) -> list:
    all_evals = load_evaluations()
    return [e for e in all_evals if e.get("mission_id") == mission_id]


async def evaluate_chat(session, prompt, elapsed_seconds) -> dict:
    """同步評估單次聊天互動（純啟發式，不呼叫 LLM）"""
    stats = session.get("tool_stats", {})
    total_calls = sum(s["count"] for s in stats.values())
    total_success = sum(s["success"] for s in stats.values())

    tool_eff = 50
    if total_calls > 0:
        diversity = min(15, len(session.get("tools_used", [])) * 3)
        redundancy = sum(max(0, (s["count"] - 3) * 5) for s in stats.values())
        tool_eff = max(0, min(100, 85 - redundancy + diversity))

    err_score = 50
    if total_calls > 0:
        rate = total_success / total_calls
        err_score = rate * 85
        burnout = sum(c for c in session.get("tool_failure_counters", {}).values() if c >= 3) * 5
        err_score = max(0, min(100, err_score - burnout))

    messages = session.get("messages", [])
    last_assistant = ""
    for m in reversed(messages):
        if m.get("role") == "assistant" and m.get("content"):
            last_assistant = m["content"]
            break

    resp_quality = 0
    if last_assistant:
        if len(last_assistant) >= 300:
            resp_quality += 40
        elif len(last_assistant) >= 100:
            resp_quality += 20
        elif len(last_assistant) >= 30:
            resp_quality += 10
        if re.search(r'^#{1,3}\s', last_assistant, re.MULTILINE):
            resp_quality += 25
        if re.search(r'\d+[.,]?\d*', last_assistant) and len(re.findall(r'\d+', last_assistant)) >= 3:
            resp_quality += 20
        if re.search(r'[|┃]', last_assistant):
            resp_quality += 15

    spd = _speed_score(elapsed_seconds, "chat")

    weights = {"tool_efficiency": 0.25, "error_rate_score": 0.25, "response_quality": 0.35, "speed_score": 0.15}
    composite = tool_eff * weights["tool_efficiency"] + err_score * weights["error_rate_score"] + resp_quality * weights["response_quality"] + spd * weights["speed_score"]
    composite = max(0, min(100, round(composite, 1)))

    try:
        evals_file = os.path.join(BASE_DIR, "data", "evaluations.jsonl")
        os.makedirs(os.path.dirname(evals_file), exist_ok=True)
        record = {
            "source": "chat",
            "session_id": session.get("session_id", "unknown"),
            "model_name": session.get("model_name", ""),
            "prompt_preview": prompt[:100] if prompt else "",
            "timestamp": datetime.now().isoformat(),
            "composite_score": composite,
            "scores": {
                "tool_efficiency": round(tool_eff, 1),
                "error_rate_score": round(err_score, 1),
                "response_quality": round(resp_quality, 1),
                "speed_score": round(spd, 1),
            },
            "metrics": {
                "elapsed_seconds": round(elapsed_seconds, 1),
                "total_tool_calls": total_calls,
                "successful_tool_calls": total_success,
                "failed_tool_calls": total_calls - total_success,
                "tools_used": session.get("tools_used", []),
                "response_length": len(last_assistant),
            }
        }
        with open(evals_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.info(f"[Evaluator] 聊天評估完成: composite={composite}")
    except Exception as e:
        log.warning(f"[Evaluator] 聊天評估寫入失敗: {e}")

    return {"composite_score": composite, "scores": {
        "tool_efficiency": round(tool_eff, 1),
        "error_rate_score": round(err_score, 1),
        "response_quality": round(resp_quality, 1),
        "speed_score": round(spd, 1),
    }}


def _speed_score(elapsed, source_type):
    if source_type == "chat":
        if elapsed <= 15:
            return 100
        elif elapsed <= 30:
            return 80
        elif elapsed <= 60:
            return 60
        elif elapsed <= 120:
            return 40
        else:
            return max(5, 120 / elapsed * 30)
    thresholds = {"news": (60, 180, 600), "research": (90, 300, 900), "analysis": (120, 360, 1200), "log_scan": (30, 120, 600)}
    fast_t, medium_t, slow_t = thresholds.get(source_type, (60, 240, 900))
    if elapsed <= fast_t:
        return 100
    elif elapsed <= medium_t:
        return 70 + 30 * (medium_t - elapsed) / (medium_t - fast_t)
    elif elapsed <= slow_t:
        return 40 + 30 * (slow_t - elapsed) / (slow_t - medium_t)
    else:
        return max(5, 40 * slow_t / elapsed)
