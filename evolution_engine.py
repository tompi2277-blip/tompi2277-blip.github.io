import os
import json
import re
from datetime import datetime
from collections import defaultdict
from logger import log
from config import BASE_DIR

RULES_FILE = os.path.join(BASE_DIR, "data", "evolution_rules.json")
MIN_CONFIDENCE = 0.6
MIN_SAMPLES = 3


def _default_rules():
    return {
        "version": 2,
        "last_updated": None,
        "tool_preferences": [],
        "prompt_tuning": [],
        "model_recommendations": {},
        "manual_rules": [],
    }


class EvolutionEngine:
    def __init__(self):
        self.rules = self._load_rules()

    def _load_rules(self) -> dict:
        if os.path.exists(RULES_FILE):
            try:
                with open(RULES_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                log.warning(f"[Evolution] 讀取規則檔失敗，使用預設: {e}")
        return _default_rules()

    def _save_rules(self):
        try:
            os.makedirs(os.path.dirname(RULES_FILE), exist_ok=True)
            self.rules["last_updated"] = datetime.now().isoformat()
            with open(RULES_FILE, "w", encoding="utf-8") as f:
                json.dump(self.rules, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log.error(f"[Evolution] 儲存規則檔失敗: {e}")

    def extract_lessons(self, evaluations: list):
        if len(evaluations) < MIN_SAMPLES:
            log.info(f"[Evolution] 樣本不足 ({len(evaluations)} < {MIN_SAMPLES})，跳過規則萃取")
            return

        tool_usage_by_type = defaultdict(lambda: defaultdict(list))
        model_scores_by_type = defaultdict(list)
        keyword_hit_rates = defaultdict(list)

        for ev in evaluations:
            mtype = ev.get("mission_type", "general")
            score = ev.get("composite_score", 0)
            model = ev.get("model_name", "")
            metrics = ev.get("metrics", {})
            tools = metrics.get("tools_used", [])

            if model:
                model_scores_by_type[mtype].append((model, score))

            for tool in tools:
                tool_usage_by_type[mtype][tool].append(score)

        new_tool_prefs = []
        for mtype, tool_scores in tool_usage_by_type.items():
            for tool, scores in tool_scores.items():
                if len(scores) < MIN_SAMPLES:
                    continue
                avg = sum(scores) / len(scores)
                if avg >= 80:
                    new_tool_prefs.append({
                        "tool": tool,
                        "task_type": mtype,
                        "preference": "recommend",
                        "avg_score": round(avg, 1),
                        "samples": len(scores),
                        "confidence": round(min(1.0, len(scores) / 10 + avg / 200), 2),
                    })
                elif avg <= 40:
                    new_tool_prefs.append({
                        "tool": tool,
                        "task_type": mtype,
                        "preference": "avoid",
                        "avg_score": round(avg, 1),
                        "samples": len(scores),
                        "confidence": round(min(1.0, len(scores) / 10 + (100 - avg) / 200), 2),
                    })

        new_model_recs = {}
        for mtype, entries in model_scores_by_type.items():
            if len(entries) < MIN_SAMPLES:
                continue
            by_model = defaultdict(list)
            for model, score in entries:
                by_model[model].append(score)
            best_model = None
            best_avg = 0
            for model, scores in by_model.items():
                if len(scores) < MIN_SAMPLES // 2:
                    continue
                avg = sum(scores) / len(scores)
                if avg > best_avg:
                    best_avg = avg
                    best_model = model
            if best_model:
                new_model_recs[mtype] = {
                    "best_model": best_model,
                    "avg_score": round(best_avg, 1),
                    "samples": len(entries),
                }

        tool_names = {t["tool"] for t in self.rules.get("tool_preferences", [])}
        old_by_key = {(t["task_type"], t["tool"]): t for t in self.rules.get("tool_preferences", [])}
        merged_tool_prefs = list(old_by_key.values())

        for np in new_tool_prefs:
            key = (np["task_type"], np["tool"])
            if key in old_by_key:
                existing = old_by_key[key]
                if np["confidence"] > existing["confidence"]:
                    existing.update(np)
            else:
                if np["tool"] not in tool_names or np["confidence"] > 0.7:
                    merged_tool_prefs.append(np)

        merged_tool_prefs = [t for t in merged_tool_prefs if t["confidence"] >= MIN_CONFIDENCE]

        merged_model_recs = dict(self.rules.get("model_recommendations", {}))
        merged_model_recs.update(new_model_recs)

        self.rules["tool_preferences"] = merged_tool_prefs
        self.rules["model_recommendations"] = merged_model_recs
        self._save_rules()
        log.info(f"[Evolution] 規則萃取完成: {len(merged_tool_prefs)} 工具偏好, {len(merged_model_recs)} 模型建議")

    def get_prompt_injections(self, topic: str = "", requirements: str = "", model_name: str = "") -> str:
        lines = []
        combined = (topic + " " + requirements).lower()
        matched_prefs = []
        for tp in self.rules.get("tool_preferences", []):
            task_type = tp.get("task_type", "")
            if task_type == "general" or task_type in combined:
                matched_prefs.append(tp)
        if matched_prefs:
            lines.append("【經驗規則：工具選擇】")
            for tp in matched_prefs:
                action = "✅ 建議優先使用" if tp["preference"] == "recommend" else "🚫 請避免使用"
                lines.append(f"  {action}「{tp['tool']}」（歷史平均分 {tp['avg_score']}，信心 {tp['confidence']:.0%}）")
            lines.append("")
        recs = self.rules.get("model_recommendations", {})
        matched_recs = []
        for mtype, info in recs.items():
            if mtype == "general" or mtype in combined:
                matched_recs.append((mtype, info))
        if matched_recs and model_name:
            lines.append("【經驗規則：模型配置】")
            for mtype, info in matched_recs:
                if model_name == info.get("best_model", ""):
                    lines.append(f"  ✅ 當前模型「{model_name}」在此類型任務歷史表現最佳（平均分 {info['avg_score']}）")
                else:
                    lines.append(f"  💡 此類任務歷史最佳模型為「{info['best_model']}」（平均分 {info['avg_score']}，{info['samples']} 次樣本）")
            lines.append("")
        manual = self.rules.get("manual_rules", [])
        if manual:
            lines.append("【經驗規則：手動設定】")
            for r in manual:
                trigger = r.get("trigger", "")
                if not trigger or trigger in combined:
                    lines.append(f"  {r.get('instruction', '')}")
            lines.append("")
        return "\n".join(lines)

    def add_manual_rule(self, trigger: str, instruction: str):
        manual = self.rules.setdefault("manual_rules", [])
        for r in manual:
            if r.get("instruction") == instruction:
                r["trigger"] = trigger
                self._save_rules()
                return
        manual.append({"trigger": trigger, "instruction": instruction})
        self._save_rules()
        log.info(f"[Evolution] 新增手動規則: trigger={trigger}")
