"""
MCP Session 管理層 - 協調器與 Prompt 構建
"""
import os
import re
from datetime import datetime
from logger import log
from config import (
    SKILLS_DIR, CORE_RULE_FILE, SKILL_INJECT_TAG, SKILL_DRAFTS_DIR,
    SKILL_SCAN_EXCLUDE_DIRS,
    SKILL_UNLOAD_KEEP_ROUNDS, SKILL_UNLOAD_ENABLED,
)
from memory_manager import load_short_memory
from mcp_session_state import SessionState
from mcp_context_engine import ContextEngine

class SessionManager:
    """對話 Session 管理 (Orchestrator)"""
    
    # --- 轉發至 SessionState ---
    @staticmethod
    def new_session_id() -> str:
        return SessionState.new_session_id()

    @staticmethod
    def session_log_path(session_id: str) -> str:
        return SessionState.session_log_path(session_id)

    @staticmethod
    def append_session_log(session_id: str, record: dict):
        SessionState.append_session_log(session_id, record)

    @staticmethod
    def read_session_log(session_id: str) -> list:
        return SessionState.read_session_log(session_id)

    @staticmethod
    def get_session(sid: str) -> dict:
        return SessionState.get_session(sid)

    @staticmethod
    def clear_session(sid: str):
        SessionState.clear_session(sid)

    @staticmethod
    def set_abort_flag(sid: str):
        SessionState.set_abort_flag(sid)

    @staticmethod
    def check_and_clear_abort_flag(sid: str) -> bool:
        return SessionState.check_and_clear_abort_flag(sid)

    # --- 轉發至 ContextEngine ---
    @staticmethod
    async def get_real_context_size(model_name: str = "local-model") -> int:
        return await ContextEngine.get_real_context_size(model_name)

    @staticmethod
    async def update_session_context_size(sess: dict):
        await ContextEngine.update_session_context_size(sess)

    @staticmethod
    def estimate_tokens(messages: list) -> int:
        return ContextEngine.estimate_tokens(messages)

    @staticmethod
    def should_compress(sess: dict) -> bool:
        return ContextEngine.should_compress(sess)

    @staticmethod
    def apply_compression(sess: dict, summary: str):
        # 將必要的回呼傳入 ContextEngine 以執行壓縮邏輯，避免直接引用 Manager 造成循環依賴。
        ContextEngine.apply_compression(
            sess, 
            summary, 
            SessionManager.build_system_prompt,
            SessionManager._get_skills_to_keep,
            SessionManager._extract_skill_name_from_system_msg
        )

    @staticmethod
    def prune_visual_context(messages: list, keep_count: int = 1) -> int:
        return ContextEngine.prune_visual_context(messages, keep_count)

    # --- 核心 Prompt 構建邏輯 ---
    @staticmethod
    def _extract_skill_name_from_system_msg(content: str) -> str:
        match = re.search(r'【自動路由技能：(.+?)】', content)
        return match.group(1) if match else None

    @staticmethod
    def _get_skills_to_keep(sess: dict, current_round: int) -> set:
        if not SKILL_UNLOAD_ENABLED:
            skills_to_keep = set()
            for m in sess.get("messages", []):
                if m.get("role") == "system" and SKILL_INJECT_TAG in m.get("content", ""):
                    skill_name = SessionManager._extract_skill_name_from_system_msg(m.get("content", ""))
                    if skill_name: skills_to_keep.add(skill_name)
            return skills_to_keep
        
        skill_last_used = sess.get("skill_last_used_round", {})
        skills_to_keep = set()
        for skill_name, last_round in skill_last_used.items():
            if current_round - last_round <= SKILL_UNLOAD_KEEP_ROUNDS:
                skills_to_keep.add(skill_name)
        
        if not skills_to_keep:
            for m in sess.get("messages", []):
                if m.get("role") == "system" and SKILL_INJECT_TAG in m.get("content", ""):
                    skill_name = SessionManager._extract_skill_name_from_system_msg(m.get("content", ""))
                    if skill_name: skills_to_keep.add(skill_name)
        return skills_to_keep

    @staticmethod
    def build_system_prompt(sess: dict) -> str:
        full_prompt = ""
        core_rule_path = os.path.join(SKILLS_DIR, CORE_RULE_FILE)
        if os.path.exists(core_rule_path):
            with open(core_rule_path, "r", encoding="utf-8") as f:
                full_prompt += f"【核心規則】\n{f.read()}\n\n"
        else:
            full_prompt += "你是一個專業的 AI 助手，具備呼叫工具的能力。\n\n"

        thinking_on = sess.get("thinking_enabled", False) or any(k in sess.get("model_name", "").lower() for k in ("think", "heretic", "qwq-", "r1-", "o1-"))

        if thinking_on:
            full_prompt += (
                "【⚖️ 思考指引】此問題具備深度，請在回答前進行結構化推理（Thinking Process）。\n"
                "1. 你「必須」將所有推理過程完整包裹在 <think> 與 </think> 標籤內。\n"
                "2. 思考應著重於邏輯拆解與邊界條件檢查，確保最終答案精準且直接。\n"
                "3. 搜尋工具預算限制（系統程式碼強制上限）：web_search 最多 12 次、read_rss 最多 6 次、fetch_webpage 最多 16 次。超過上限將被系統自動攔截，請精準搜尋並及時產出結論。\n\n"
            )
        else:
            full_prompt += (
                "【⚡ 執行指引】你是自主執行代理人，透過工具呼叫達成目標。\n"
                "⚠️ 呼叫工具前先輸出一句簡短說明（≤20 字），工具完成後可輸出過程摘要。\n"
                "【🚨 最高優先級例外】以下情境嚴禁呼叫任何工具，直接用自然語言回答：\n"
                "  - 使用者打招呼/問候（哈囉、你好、hi、hello）\n"
                "  - 使用者只是閒聊/短句確認\n"
                "  - 使用者的意圖尚不明確（不確定要執行什麼任務）\n"
                "【強制執行規則】\n"
                "1. 工具前文字：呼叫工具前，務必先輸出一句符合核心規則的說明（≤20 字）。\n"
                "   可供縮短上下文，但避免重複宣告。\n"
                "2. 連續執行：工具結果回來後，直接呼叫下一個工具或輸出進度摘要，保持流暢。\n"
                "   當已有足夠資訊能回答任務需求時，應立即停止工具呼叫，直接產出最終報告。\n"
                "3. 禁止思考標籤：嚴禁使用 <think> 或任何思考性前綴。\n"
                "4. 完工定義：所有工具執行完畢、資訊齊備後，產出詳盡的結構化最終報告（純文字）。\n"
                "   報告應包含完整分析、數據引用與結論，不得省略關鍵資訊。\n"
                "   已取得滿足任務需求的資料 → 直接輸出最終報告，不得繼續搜尋。\n"
                "5. 任務保護：若偵測到工具錯誤，立即換用備用工具繼續，不得向用戶請示。\n"
                "6. 搜尋工具預算限制（系統程式碼強制上限）：web_search 最多 12 次、read_rss 最多 6 次、fetch_webpage 最多 16 次。超過上限將被系統硬性攔截，請精準搜尋並善用已獲取的資訊，禁止無止盡連續搜尋。\n\n"
            )

        full_prompt += (
            "【🧮 數學公式格式】輸出數學式時一律使用 LaTeX：行內用 $...$、獨立區塊用 $$...$$。"
            "不要使用 \\(...\\) 或 \\[...\\]，也不要將公式包在 code block 或表格單元格內。\n"
            "**Blogger 例外**：產出要發布到 Blogger 的文章（blogger_manager／blogger_create_post）時，"
            "文章內公式一律用 \\(...\\) 行內、\\[...\\] 顯示式，禁止 $...$／$$...$$；"
            "部落格版面層 MathJax 只啟用這兩種定界符，且財經文本的 $ 多為貨幣符號，啟用單錢號會誤判"
            "（規範見技能「文書處理/Blogger MathJax 發文模板」）。\n\n"
        )
        
        if os.path.exists(SKILLS_DIR):
            all_skills = []
            for root, dirs, files in os.walk(SKILLS_DIR):
                dirs[:] = [
                    d for d in dirs
                    if os.path.join(root, d) != SKILL_DRAFTS_DIR
                    and d not in SKILL_SCAN_EXCLUDE_DIRS
                ]
                for file in files:
                    if not file.endswith(".md") or file == "README.md":
                        continue
                    rel_path = os.path.relpath(os.path.join(root, file), SKILLS_DIR).replace("\\", "/")
                    if rel_path == CORE_RULE_FILE.replace("\\", "/"):
                        continue
                    all_skills.append(rel_path)
            if all_skills:
                full_prompt += "【可用專業技能清單】\n以下是你可以按需載入的技能，使用 load_skill 工具呼叫：\n\n"
                for skill_file in all_skills:
                    path = os.path.join(SKILLS_DIR, skill_file)
                    try:
                        with open(path, "r", encoding="utf-8") as f:
                            # 技能首行是 YAML 的 ---，改讀 frontmatter 的 name:
                            first_line = next(
                                (ln.split(":", 1)[1].strip() for ln in f if ln.startswith("name:")),
                                "（無描述）",
                            )
                    except Exception:
                        first_line = "（無描述）"
                    full_prompt += f"- {skill_file}：{first_line}\n"
                full_prompt += "\n"

        short_mem = load_short_memory(context_label=f"session_build_{sess.get('session_id', 'unknown')}")
        if short_mem: full_prompt += f"{short_mem}\n\n"
        
        working_mem = sess.get("working_memory", [])
        if working_mem:
            full_prompt += "【🧩 目前任務狀態與關鍵記憶】\n"
            for i, item in enumerate(working_mem): full_prompt += f"── 階段 {i+1} ──\n{item}\n"
            full_prompt += "\n"

        if sess.get("excessive_thinking", False):
            full_prompt += "【⚠️ 系統警示】你上一輪的推理過於冗長，本輪請「限制在 500 字以內」或「跳過推理」，直接給出答案。\n\n"
            sess["excessive_thinking"] = False
        
        full_prompt += f"【本次對話編號】{sess.get('session_id', 'unknown')}\n"
        full_prompt += f"【目前時間】{datetime.now().strftime('%Y年%m月%d日 %H:%M')}\n\n"

        try:
            from evolution_engine import EvolutionEngine
            evo = EvolutionEngine()
            topic = sess.get("_mission_topic", "")
            reqs = sess.get("_mission_requirements", "")
            model_name = sess.get("model_name", "")
            evo_rules = evo.get_prompt_injections(topic=topic, requirements=reqs, model_name=model_name)
            if evo_rules.strip():
                full_prompt += evo_rules + "\n"
        except Exception:
            pass

        return full_prompt

    @staticmethod
    def inject_session_log(sess: dict) -> bool:
        session_id = sess.get("session_id", "unknown")
        records = SessionState.read_session_log(session_id)
        if not records: return False
        marker = f"【回想注入：{session_id}】"
        if any(marker in m.get("content", "") for m in sess["messages"] if m.get("role") == "system"): return False
        lines = [f"{marker}\n以下是本次對話被壓縮的歷史摘要，依時間順序排列：\n"]
        for r in records:
            lines.append(f"── seq {r.get('seq','')} │ {r.get('timestamp','')} ──\n{r.get('content', '')}\n")
        sess["messages"].append({"role": "system", "content": "\n".join(lines)})
        return True

    @staticmethod
    def track_tool_execution(sess: dict, tool_name: str, success: bool = True) -> bool:
        stats = sess.setdefault("tool_stats", {})
        item = stats.setdefault(tool_name, {"count": 0, "success": 0})
        item["count"] += 1
        counters = sess.setdefault("tool_failure_counters", {})
        if success:
            item["success"] += 1
            counters[tool_name] = 0
        else:
            counters[tool_name] = counters.get(tool_name, 0) + 1
            if counters[tool_name] >= 6: return True
        
        used = sess.setdefault("tools_used", [])
        if tool_name not in used: used.append(tool_name)
        return False

    @staticmethod
    def get_session_analysis(sess: dict) -> dict:
        tool_stats = sess.get("tool_stats", {})
        total_tools = sum(s["count"] for s in tool_stats.values())
        total_success = sum(s["success"] for s in tool_stats.values())
        user_msgs = [m for m in sess.get("messages", []) if m.get("role") == "user"]
        
        return {
            "session_id": sess.get("session_id", "unknown"),
            "start_time": sess.get("start_time"),
            "dialogue_rounds": len(user_msgs),
            "tools_used": sess.get("tools_used", []),
            "total_tools": total_tools,
            "success_rate": round(total_success / total_tools * 100, 1) if total_tools > 0 else 0,
            "tool_stats": tool_stats,
            "complexity_level": "⭐" * min(5, max(1, int((total_tools * 2 + len(user_msgs)) / 10))),
            "estimated_time_saved_minutes": total_tools * 5,
            "similar_sessions": []
        }