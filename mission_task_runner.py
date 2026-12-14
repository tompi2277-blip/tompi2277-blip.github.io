import os
import re
import json
import html
import asyncio
import markdown2
from datetime import datetime
from logger import log
from config import (
    BASE_DIR, AGENT_MAX_STEPS, AGENT_TEMPERATURE, AGENT_TOP_P, AGENT_TOP_K,
    SEARCH_BUDGET_WEB_SEARCH, SEARCH_BUDGET_READ_RSS, SEARCH_BUDGET_FETCH_WEBPAGE,
    SAFETY_SUMMARY_MIN,
)
from core_engine import AgentCore
from stall_detector import detect_stall
from prompt_builder import auto_inject_skill
from tool_registry import get_schema as get_tools_schema
from llm_client import stream_mcp_response, _is_quota_exhausted, _extract_retry_after
from mcp_session_manager import SessionManager
from mcp_tool_executor import ToolExecutor
from providers import sess_provider, get_provider, get_fallback_chain, mark_quota_blocked
from mission_utils import remove_urls, clean_thinking_pollution, fix_broken_markdown, format_markdown_table, show_os_popup
from error_types import ErrorCategory, ErrorInfo
from run_trace import RunTracer
from checkpoint import CheckpointManager
MISSIONS_OUTPUT_DIR = os.path.join(BASE_DIR, "output", "missions")

# ── 報告頁數學式保護 ──
# markdown2 會把公式裡的 * _ | 當成 Markdown 語法，先把數學段落抽成佔位符，
# 轉成 HTML 後再換成 <span class="math-tex">，由報告頁的 KaTeX 負責渲染。
_MATH_RE = re.compile(
    r'(\$\$[\s\S]+?\$\$)'
    r'|(\\\[[\s\S]+?\\\])'
    r'|(\\\([\s\S]+?\\\))'
    r'|((?<![\\$])\$(?!\s)[^\n$]+?(?<!\s)\$(?!\d))'
)
_FENCE_RE = re.compile(r'(```[\s\S]*?```|`[^`\n]+`)')
_MATH_PLACEHOLDER = 'KATEXMATHPLACEHOLDER{}END'


def _protect_math(content):
    """抽出數學段落 → 回傳 (佔位符內容, [{tex, display}, ...])。"""
    store = []

    def repl(m):
        raw = m.group(0)
        display = raw.startswith('$$') or raw.startswith('\\[')
        if display:
            tex = raw[2:-2]
        elif raw.startswith('\\('):
            tex = raw[2:-2]
        else:
            tex = raw[1:-1]
        tex = tex.strip()
        # KaTeX 不支援 align 環境，改用 aligned
        tex = re.sub(r'\\begin\{(?:align|alignat|flalign)\*?\}', r'\\begin{aligned}', tex)
        tex = re.sub(r'\\end\{(?:align|alignat|flalign)\*?\}', r'\\end{aligned}', tex)
        store.append({'tex': tex, 'display': display})
        return _MATH_PLACEHOLDER.format(len(store) - 1)

    # 只處理 fenced code block 之外的部分
    parts = _FENCE_RE.split(content)
    for i, part in enumerate(parts):
        if i % 2 == 0:
            parts[i] = _MATH_RE.sub(repl, part)
    return ''.join(parts), store


def _restore_math(html_body, store):
    """把佔位符換成 math-tex span，交由前端 KaTeX 渲染。"""
    for i, item in enumerate(store):
        display = '1' if item['display'] else '0'
        span = (
            f'<span class="math-tex" data-display="{display}">'
            f'{html.escape(item["tex"])}</span>'
        )
        html_body = html_body.replace(_MATH_PLACEHOLDER.format(i), span)
    return html_body


# 發布類動作視為等價：任務要求 create_post 時，成功 update_post 也算完成
_PUBLISH_ACTIONS = {"create_post", "update_post"}


def _required_action_satisfied(required_tool: str, required_action: str,
                               called_actions: set) -> bool:
    if not required_tool:
        return True
    if not required_action:
        return False
    if f"{required_tool}:{required_action}" in called_actions:
        return True
    if required_tool == "blogger_manager" and required_action in _PUBLISH_ACTIONS:
        return any(f"blogger_manager:{a}" in called_actions for a in _PUBLISH_ACTIONS)
    return False

# 每輪 LLM 生成超時上限（秒）：超過此時間強制跳出本輪，避免模型卡住拖垮整個任務
ROUND_TIMEOUT_SECONDS = 90

# 依任務類型的動態輪超時（P1）
MISSION_ROUND_TIMEOUTS = {
    "general":  90,
    "news":     90,
    "research": 120,
    "analysis": 150,
    "log_scan": 60,
}

_REPORT_TEMPLATE = None

def _load_report_template():
    global _REPORT_TEMPLATE
    if _REPORT_TEMPLATE is not None:
        return _REPORT_TEMPLATE
    template_path = os.path.join(BASE_DIR, "skills", "templates", "report_template.html")
    try:
        with open(template_path, "r", encoding="utf-8") as f:
            _REPORT_TEMPLATE = f.read()
    except Exception:
        _REPORT_TEMPLATE = '<html><body><h1>__TITLE__</h1><div>__BODY__</div></body></html>'
    return _REPORT_TEMPLATE

class MissionTaskRunner:
    def __init__(self, storage, session_mgr, tool_executor):
        self.storage = storage
        self.session_mgr = session_mgr
        self.tool_executor = tool_executor

    def _inject_cache_to_context(self, sess: dict, mission_id: str, cache_content: str):
        """將快取內容注入 system prompt"""
        if not cache_content:
            return
        
        # 使用 session 標記避免重複注入
        if sess.get("_cache_injected", False):
            log.debug(f"[Mission {mission_id}] 快取已注入過，跳過")
            return
        
        sess["messages"].append({
            "role": "system",
            "content": f"【已抓取的資料快取】\n以下是你已經抓取過的資料，請直接使用，不要重複抓取：\n\n{cache_content}\n\n---\n請繼續完成任務。"
        })
        sess["_cache_injected"] = True
        log.info(f"[Mission {mission_id}] 快取已注入 system prompt")

    def save_report(self, mission_id, topic, content, mission_type="general"):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        folder = os.path.join(MISSIONS_OUTPUT_DIR, mission_id)
        os.makedirs(folder, exist_ok=True)
        stem = f"{mission_id}_{timestamp}"

        content = remove_urls(content)
        content = clean_thinking_pollution(content)
        content = fix_broken_markdown(content)
        content = format_markdown_table(content)
        content = re.sub(r'^```markdown\s*\n', '', content, flags=re.MULTILINE)
        content = re.sub(r'\n```\s*$', '', content, flags=re.MULTILINE)

        if "新聞" in content[:100] or "News" in content[:100]:
            title_prefix = "定時監控報告"
        elif "分析" in content[:100] or "研究" in content[:100]:
            title_prefix = "時事分析報告"
        else:
            title_prefix = "自動任務報告"

        if content.strip().startswith("# "):
            report_md = f"執行時間: {datetime.now()}\n任務 ID: {mission_id}\n\n---\n\n{content}"
        else:
            report_md = f"# {title_prefix}: {topic}\n執行時間: {datetime.now()}\n任務 ID: {mission_id}\n\n---\n\n{content}"

        md_path = os.path.join(folder, f"{stem}.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(report_md)

        html_path = os.path.join(folder, f"{stem}.html")
        title_text = f"{title_prefix}: {topic}"
        protected_content, math_store = _protect_math(content)
        html_body = markdown2.markdown(protected_content, extras=["fenced-code-blocks", "tables", "header-ids", "strike", "task-list"])
        html_body = _restore_math(html_body, math_store)
        template = _load_report_template()
        html = template.replace("__TITLE__", title_text)
        html = html.replace("__DATE__", datetime.now().strftime('%Y-%m-%d %H:%M'))
        html = html.replace("__MISSION_ID__", mission_id)
        html = html.replace("__BODY__", html_body)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)

        return md_path

    async def _evaluate_and_learn(self, mission, sess, final_report, start_time, mission_type, failed=False):
        try:
            from auto_evaluator import AutoEvaluator, load_evaluations
            from evolution_engine import EvolutionEngine
            elapsed = (datetime.now() - start_time).total_seconds()
            evaluator = AutoEvaluator()
            eval_result = await evaluator.evaluate_mission(mission, sess, final_report, elapsed, mission_type)
            mission["last_score"] = eval_result["composite_score"]
            mission["eval_count"] = mission.get("eval_count", 0) + 1
            cs = eval_result["composite_score"]
            if mission.get("best_score") is None or cs > mission["best_score"]:
                mission["best_score"] = cs
            old_avg = mission.get("avg_score")
            if old_avg is not None:
                mission["avg_score"] = round((old_avg * (mission["eval_count"] - 1) + cs) / mission["eval_count"], 1)
            else:
                mission["avg_score"] = cs
            self.storage.save_missions()
            all_evals = load_evaluations()
            evo = EvolutionEngine()
            evo.extract_lessons(all_evals)
            # P2: 更新模型表現追蹤
            from model_router import ModelPerformanceTracker
            tracker = ModelPerformanceTracker()
            tracker.update(
                task_type=mission_type,
                provider=sess.get("provider", ""),
                model=sess.get("model_name", ""),
                score=eval_result["composite_score"],
                elapsed=elapsed,
                success=not failed,
            )
            log.info(f"[Mission {mission['id'][:8]}] 自我評估完成: {cs} 分 (avg: {mission['avg_score']})")
        except Exception as e:
            log.warning(f"[Mission {mission['id'][:8]}] 自我評估異常（已忽略）: {e}")

    async def run_mission(self, mission, model_override=None, provider_override=None):
        """核心執行邏輯"""
        mission_id = mission["id"]
        _max_steps = int(mission.get("max_steps") or AGENT_MAX_STEPS)
        _mission_start_time = datetime.now()
        log.info(f"🚀 開始執行自主任務：{mission['topic']} (ID: {mission_id})")
        show_os_popup("【Silent_Start 任務開始】", f"目前進行的任務題目：\n{mission['topic']}")

        # 清除舊快取
        self.storage.clear_cache(mission_id)

        sid = f"mission_{mission_id}"
        self.session_mgr.clear_session(sid)
        sess = self.session_mgr.get_session(sid)
        sess["_cache_injected"] = False

        tracer = RunTracer(session_id=sid, mission_id=mission_id)

        # 回溯先前任務日誌
        self.session_mgr.inject_session_log(sess)

        # 模板載入邏輯（必須在 P3 路由之前，因為路由需要 mission_type）
        mission_type = mission.get("template") or "general"
        if not mission.get("template"):
            _topic_req = mission['topic'] + " " + mission.get('requirements', '')
            excluded_terms = ["除了", "不含", "排除", "不要", "避開", "except", "without", "exclude"]
            _mapping_path = os.path.join(BASE_DIR, "config", "_mapping.json")
            if os.path.exists(_mapping_path):
                try:
                    with open(_mapping_path, "r", encoding="utf-8") as _mf:
                        _mapping = json.load(_mf)
                    for _type, _kws in _mapping.items():
                        if _type.startswith("_"): continue
                        for kw in _kws:
                            if kw in _topic_req:
                                kw_pos = _topic_req.find(kw)
                                pre_context = _topic_req[max(0, kw_pos-15):kw_pos]
                                if any(ex in pre_context for ex in excluded_terms):
                                    continue
                                mission_type = _type
                                break
                        if mission_type and mission_type != "general": break
                except Exception as _e:
                    log.warning(f"讀取 _mapping.json 失敗: {_e}")

        # ── P3: 自動模型路由 ──
        from providers import get_system_provider, resolve_model, PROVIDER_REGISTRY
        from model_router import ModelRouter
        router = ModelRouter()

        # 任務層級模型釘選：mission 可帶 model_override / provider_override
        model_override = model_override or mission.get("model_override")
        provider_override = provider_override or mission.get("provider_override")

        if model_override:
            # 手動覆寫：不自動路由
            mission_provider = provider_override or get_system_provider()
            sess["model_name"] = resolve_model(mission_provider, model_override)
            routing_info = {"source": "manual_override", "reason": "使用者手動指定模型",
                            "provider": mission_provider, "model": sess["model_name"]}
        else:
            # P3: 根據 mission_type + 歷史表現自動選模型
            current_provider = provider_override or get_system_provider()
            current_model = PROVIDER_REGISTRY[current_provider].get("default_model", "local-model")
            routing = router.select_model(mission_type, current_provider, current_model)
            mission_provider = routing["provider"]
            sess["model_name"] = resolve_model(mission_provider, routing["model"])
            routing_info = routing

        sess["provider"] = mission_provider
        sess["use_gemini"] = (mission_provider == "gemini")
        sess["model_routing"] = routing_info
        mission["model_routing"] = routing_info   # 供 API 回傳
        log.info(f"[Mission {mission_id}] 模型路由: {routing_info.get('source')} → {mission_provider}/{sess['model_name']} | {routing_info.get('reason')}")
        if routing_info.get("source") == "reroute-quota":
            log.warning(f"🔄 [Mission {mission_id}] 配額改派生效：已改用 {mission_provider}/{sess['model_name']}")
        
        try:
            await self.session_mgr.update_session_context_size(sess)
            # 🛡️ 背景任務優化：限制 context_size 上限至 131072，兼顧長上下文需求與 token 成本
            if sess.get("context_size", 0) > 131072:
                log.info(f"🛡️ [Mission {mission_id}] 背景任務 Context 從 {sess['context_size']} 調整為 131072")
                sess["context_size"] = 131072
            else:
                log.info(f"💡 [Mission {mission_id}] 偵測到 Context 上限: {sess['context_size']}")
        except Exception as e:
            log.warning(f"[Mission {mission_id}] 獲取 Context Size 失敗: {e}")

        # 🧩 動態門檻：根據任務類型調整 monitor 與輪超時
        from performance_monitor import get_token_monitor
        get_token_monitor().set_mission_type(mission_type)
        _round_timeout = MISSION_ROUND_TIMEOUTS.get(mission_type, ROUND_TIMEOUT_SECONDS)
        if _round_timeout != ROUND_TIMEOUT_SECONDS:
            log.info(f"⏱️ [Mission {mission_id}] 任務類型「{mission_type}」啟用動態超時：{_round_timeout}s")

        # ── 前置腳本執行（針對特定任務類型，先自動執行配套腳本）──
        PRE_EXEC_SCRIPTS = {
            "log_scan": os.path.join(BASE_DIR, "skills", "scripts", "analyze_logs.py"),
        }
        pre_script = PRE_EXEC_SCRIPTS.get(mission_type)
        if pre_script and os.path.exists(pre_script):
            log.info(f"🔧 [Mission {mission_id}] 前置腳本自動執行：{pre_script}")
            try:
                import subprocess, sys
                _py = sys.executable
                _env = os.environ.copy()
                _env["PYTHONIOENCODING"] = "utf-8"
                _env["PYTHONUTF8"] = "1"
                _result = subprocess.run(
                    [_py, pre_script, "--now", datetime.now().isoformat()],
                    capture_output=True, text=True, timeout=60,
                    cwd=BASE_DIR, env=_env,
                    encoding="utf-8", errors="replace"
                )
                if _result.returncode == 0:
                    log.info(f"✅ [Mission {mission_id}] 前置腳本執行成功")
                    if _result.stdout:
                        log.debug(f"  stdout: {_result.stdout[:300]}")
                else:
                    log.warning(f"⚠️ [Mission {mission_id}] 前置腳本執行失敗: {_result.stderr[:300]}")
            except Exception as _pre_e:
                log.warning(f"⚠️ [Mission {mission_id}] 前置腳本異常: {_pre_e}")

        template_path = os.path.join(BASE_DIR, "skills", "templates", f"{mission_type}.md")
        if not os.path.exists(template_path):
            template_path = os.path.join(BASE_DIR, "skills", "templates", "general.md")
        
        try:
            with open(template_path, "r", encoding="utf-8") as tf:
                template_str = tf.read()
            system_instructions = template_str.replace("{topic}", mission['topic']).replace("{requirements}", mission.get('requirements', ''))
        except Exception as te:
            log.warning(f"[Mission {mission_id}] 模板載入失敗，使用基礎指令: {te}")
            system_instructions = f"主題：{mission['topic']}\n要求：{mission.get('requirements', '')}"

        _model_name = sess.get("model_name", "local-model")
        sess["thinking_enabled"] = mission.get("thinking_enabled", False)
        sess["reasoning_effort"] = mission.get("reasoning_effort", "medium")
        sess["_mission_topic"] = mission["topic"]
        sess["_mission_requirements"] = mission.get("requirements", "")

        system_content = self.session_mgr.build_system_prompt(sess)
        
        full_system_content = f"【🔥 當前首要執行任務指令】\n{system_instructions}\n"
        full_system_content += "----------------------------------------\n"
        full_system_content += system_content
        
        if mission.get("skills"):
            full_system_content += f"\n\n請務必載入以下技能執行任務：{', '.join(mission['skills'])}"

        m_output_dir = os.path.join(MISSIONS_OUTPUT_DIR, mission_id)
        full_system_content += f"\n\n【📂 任務路徑規範】\n本任務編號為：{mission_id}\n若需額外儲存/產出任何檔案，請儲存至路徑：{m_output_dir}/"

        # 🛡️ 資料日期強制驗證指令：防止使用過月舊資料
        _current_date = datetime.now().strftime('%Y/%m/%d')
        full_system_content += f"\n\n【📅 資料日期強制驗證】（最高優先，違反即失敗）\n"
        full_system_content += f"當前系統日期：{_current_date}\n"
        full_system_content += "每次工具回傳資料後，你「必須」立即檢查資料中的日期：\n"
        full_system_content += "1. 若資料日期與系統日期相差超過 30 天（跨月），「禁止」直接使用該資料。\n"
        full_system_content += "2. 必須採取以下行動之一：\n"
        full_system_content += "   (a) 重新搜尋取得更新的資料\n"
        full_system_content += "   (b) 在報告中明確標註「⚠️ 此資料為舊資料（日期：YYYY/MM/DD），非當前數據」\n"
        full_system_content += "3. 報告的「數據來源」表格中，每筆來源都必須標註「實際資料日期」，不可使用「最新」等模糊表述。\n"

        # ── 初始化 Single Agent 迴圈 ──
        sess["messages"] = [{"role": "system", "content": full_system_content}]
        auto_inject_skill(f"{mission['topic']} {mission['requirements']}", sess["messages"])
        sess["messages"].append({"role": "user", "content": "請開始執行本任務。當你已收集到足夠資料時，請直接產出最終結構化報告，無需持續搜尋。"})

        # 🛡️ 預壓縮：任務執行前若 system prompt 已佔用大量 context（>50%），先壓縮再執行
        _pre_ctx = sess.get("context_size", 8192)
        _pre_used = SessionManager.estimate_tokens(sess["messages"])
        if _pre_used > int(_pre_ctx * 0.5):
            log.info(f"🛡️ [Mission {mission_id}] 預壓縮：{_pre_used}/{_pre_ctx} ({_pre_used*100//_pre_ctx}%)")
            try:
                _summary = await AgentCore.summarize_conversation(
                    sess["messages"],
                    {
                        "provider":         sess_provider(sess),
                        "model_name":       sess.get("model_name", "local-model"),
                        "reasoning_effort": sess.get("reasoning_effort", "medium"),
                        "thinking_enabled": sess.get("thinking_enabled", False),
                    },
                )
                if _summary:
                    self.session_mgr.apply_compression(sess, _summary)
                    sess["_cache_injected"] = False
            except Exception as _pe:
                log.warning(f"⚠️ [Mission {mission_id}] 預壓縮失敗（已跳過）: {_pe}")

        final_report = ""
        consecutive_short_rounds = 0   # 🛡️ 跨輪短回覆計數器（local 變數，多任務安全）
        SHORT_ABORT_THRESHOLD = 5       # 連續 N 輪短回覆無工具呼叫 → 強制終止

        # 🔒 搜尋工具預算計數器（程式碼層強制執行，防止 AI 無止盡搜尋）
        _search_calls = {"web_search": 0, "read_rss": 0, "fetch_webpage": 0}

        # 🎯 完成條件守衛：任務可指定 required_tool / required_tool_action
        # 例如 required_tool=blogger_manager + required_tool_action=create_post
        _called_tools = set()
        _called_tool_actions = set()
        _required_tool = (mission.get("required_tool") or "").strip()
        _required_action = (mission.get("required_tool_action") or "").strip().lower()
        _SEARCH_LIMITS = {
            "web_search":    SEARCH_BUDGET_WEB_SEARCH,
            "read_rss":      SEARCH_BUDGET_READ_RSS,
            "fetch_webpage": SEARCH_BUDGET_FETCH_WEBPAGE,
        }

        # 💾 嘗試從 checkpoint 恢復
        _ckpt = CheckpointManager()
        _saved = _ckpt.load(mission_id, "mission")
        start_round = 0
        if _saved:
            sr = _saved.get("round", -1) + 1
            if 0 < sr < _max_steps:
                start_round = sr
                sess["messages"]   = _saved.get("messages", sess["messages"])
                final_report       = _saved.get("final_report", "") or final_report
                consecutive_short_rounds = _saved.get("consecutive_short_rounds", 0)
                sess["_urge_count"]     = _saved.get("_urge_count", 0)
                sess["_timeout_count"]  = _saved.get("_timeout_count", 0)
                log.info(f"✅ [Mission {mission_id}] 從 checkpoint 恢復，從第 {start_round} 輪繼續")
            else:
                _ckpt.delete_mission(mission_id)

        for _round in range(start_round, _max_steps):
            had_tool_calls = False
            _retry_round = False
            _round_timed_out = False
            ctx_size = sess.get("context_size", 32768)
            current_used = SessionManager.estimate_tokens(sess["messages"])
            # 對齊 chat_router：動態緩衝區 + 合理上限
            buffer = max(2048, int(current_used * 0.3))
            provider_cfg = get_provider(sess_provider(sess))
            provider_max = provider_cfg.get("max_output_tokens", 8192)
            max_output_limit = provider_max * (2 if sess.get("thinking_enabled", False) else 1)
            dynamic_max_tokens = int(min(max_output_limit, max(1024, ctx_size - current_used - buffer)))

            # 🛡️ 預先壓縮：LLM 呼叫前若 context 已達 80%，先壓縮再生成
            if self.session_mgr.should_compress(sess):
                try:
                    _extra = self.storage.read_cache(mission_id)
                    _summ = await AgentCore.summarize_conversation(
                        sess["messages"],
                        {
                            "provider":         sess_provider(sess),
                            "model_name":       sess.get("model_name", "local-model"),
                            "reasoning_effort": sess.get("reasoning_effort", "medium"),
                            "thinking_enabled": sess.get("thinking_enabled", False),
                        },
                        extra_context=_extra
                    )
                    if _summ:
                        self.session_mgr.apply_compression(sess, _summ)
                        sess["_cache_injected"] = False
                        if _extra:
                            self._inject_cache_to_context(sess, mission_id, _extra)
                    ctx_size = sess.get("context_size", 32768)
                    current_used = SessionManager.estimate_tokens(sess["messages"])
                    buffer = max(2048, int(current_used * 0.3))
                    max_output_limit = provider_max * (2 if sess.get("thinking_enabled", False) else 1)
                    dynamic_max_tokens = int(min(max_output_limit, max(1024, ctx_size - current_used - buffer)))
                except Exception as _ce:
                    log.warning(f"❌ [{mission_id}] 預先壓縮失敗: {_ce}")

            # 🧭 進度感知提示：讓 AI 知道還剩幾輪，避免無止盡搜尋
            _remaining = _max_steps - _round
            if _remaining <= 5 and _remaining > 3:
                sess["messages"].append({"role": "user", "content": f"【進度提醒】你還剩 {_remaining} 輪。請開始收斂資料，準備產出最終報告，不要再發起新的搜尋。"})
            elif _remaining <= 3 and _remaining > 1:
                sess["messages"].append({"role": "user", "content": f"【進度提醒】你只剩 {_remaining} 輪。請優先產出最終報告，不要再發起新的搜尋。"})
            elif _remaining <= 1 and _round > 0:
                sess["messages"].append({"role": "user", "content": "【進度提醒】這是最後一輪。請立即根據已收集的資料產出最終結構化報告，禁止再呼叫任何工具。"})

            # ── 逐事件處理（帶 per-round 60s 超時保護）──
            # 直接用 deadline 控制整個 stream，每次 __anext__ 都用剩餘時間做 wait_for
            _stream_gen = stream_mcp_response(
                messages=sess["messages"],
                tools_schema=get_tools_schema(),
                model_name=sess.get("model_name", "local-model"),
                provider=sess_provider(sess),
                thinking_enabled=sess.get("thinking_enabled", False),
                reasoning_effort=sess.get("reasoning_effort", "medium"),
                temperature=AGENT_TEMPERATURE,
                top_p=AGENT_TOP_P,
                top_k=AGENT_TOP_K,
                max_tokens=dynamic_max_tokens,
            ).__aiter__()
            _round_deadline = asyncio.get_event_loop().time() + _round_timeout

            while True:
                remaining = _round_deadline - asyncio.get_event_loop().time()
                if remaining <= 0:
                    log.warning(f"⏰ [Mission {mission_id}] 第 {_round} 輪 LLM 生成超過 {_round_timeout}s，強制跳出本輪")
                    _round_timed_out = True
                    break
                try:
                    mcp_event = await asyncio.wait_for(_stream_gen.__anext__(), timeout=remaining)
                except asyncio.TimeoutError:
                    log.warning(f"⏰ [Mission {mission_id}] 第 {_round} 輪 LLM 回應超時（{_round_timeout}s），強制跳出本輪")
                    _round_timed_out = True
                    break
                except StopAsyncIteration:
                    break

                event_type = mcp_event.get("event_type")
                if event_type == "error":
                    err_msg = mcp_event.get("error", "")
                    err_category = mcp_event.get("error_category")
                    err_info_dict = mcp_event.get("error_info")
                    log.error(f"[Mission {mission_id}] LLM API 回傳錯誤: {err_msg}")

                    if err_info_dict:
                        err_info = ErrorInfo.from_dict(err_info_dict)
                    else:
                        err_info = ErrorInfo(
                            ErrorCategory[err_category.upper()] if err_category else ErrorCategory.UNKNOWN,
                            err_msg, source="llm_client"
                        )
                    tracer.add_event(event_type="llm_error", data=err_info.to_dict(), elapsed=0.0)

                    # 自動降級暫時性模型錯誤 + 模型下架（對齊 chat_router 行為）
                    # P1: 410 Gone / end of life 也可降級；配額用盡先標記斷路器
                    err_lower = err_msg.lower()
                    _is_eol = any(k in err_lower for k in ("end of life", "no longer available", "410", "gone", "has been removed", "model_not_found"))
                    if err_info.category in (ErrorCategory.PROVIDER_TRANSIENT, ErrorCategory.PROVIDER_NOT_FOUND) or _is_eol or any(k in err_lower for k in ("overloaded", "connection", "disconnected", "resourceexhausted", "request limit", "workers are busy")):
                        if _is_quota_exhausted(Exception(err_msg)):
                            try:
                                mark_quota_blocked(sess_provider(sess), sess.get("model_name", ""), _extract_retry_after(Exception(err_msg)))
                            except Exception:
                                pass
                        current_prov = sess_provider(sess)
                        current_model = sess.get("model_name", "")
                        fb_chain = get_fallback_chain(current_prov, current_model)
                        if fb_chain:
                            _retry_count = sess.get("_mission_retry_count", 0)
                            if _retry_count < len(fb_chain):
                                fb_prov, fb_model, fb_label = fb_chain[_retry_count]
                                sess["_mission_retry_count"] = _retry_count + 1
                                _old_provider = sess["provider"]
                                _old_model = sess.get("model_name", "")
                                sess["provider"] = fb_prov
                                sess["model_name"] = fb_model
                                log.warning(
                                    f"[Mission {mission_id}] 模型降級：{_old_provider}/{_old_model} → "
                                    f"{fb_prov}/{fb_model} ({fb_label})，第{_retry_count+1}/{len(fb_chain)}次"
                                )
                                _retry_round = True
                            else:
                                log.error(f"[Mission {mission_id}] 所有降級模型均已嘗試，放棄本輪")
                                sess["_mission_retry_count"] = 0
                        else:
                            # 無降級鏈：重試最多 3 次（本地模型）
                            _retry_count = sess.get("_mission_retry_count", 0)
                            if _retry_count < 3:
                                sess["_mission_retry_count"] = _retry_count + 1
                                wait = 10
                                log.warning(f"[Mission {mission_id}] 模型暫時不可用，{wait}s 後重試 (第{_retry_count+1}/3 次)")
                                await asyncio.sleep(wait)
                                _retry_round = True
                            else:
                                log.error(f"[Mission {mission_id}] 已重試 3 次仍失敗，放棄本輪")
                                sess["_mission_retry_count"] = 0
                        break
                    # 非可復原錯誤 → 直接中斷
                    break
                elif event_type == "usage":
                    sess["real_prompt_tokens"] = mcp_event.get("usage", {}).get("prompt_tokens", 0)
                elif event_type == "assistant_tool_calls":
                    sess["messages"].append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": mcp_event.get("tool_calls", []),
                        # IFM 多輪回放用（"" 有效；缺席由 sanitize 補 ""）
                        "reasoning_content": mcp_event.get("reasoning_content", ""),
                    })
                elif event_type == "tool_call":
                    tool_id = mcp_event.get("tool_id")
                    tool_name = mcp_event.get("tool_name")
                    _called_tools.add(tool_name)
                    had_tool_calls = True  # 所有工具呼叫都應計入，確保 AI 能在下一輪讀取結果
                    consecutive_short_rounds = 0  # 有工具呼叫 → 重置短回覆計數器
                    sess["_urge_count"] = 0  # 有工具呼叫 → 重置停滯催促計數器

                    # 🔒 搜尋工具預算守衛：超過硬性上限則攔截，不實際執行工具
                    if tool_name in _SEARCH_LIMITS:
                        _search_calls[tool_name] = _search_calls.get(tool_name, 0) + 1
                        _limit = _SEARCH_LIMITS[tool_name]
                        _count = _search_calls[tool_name]

                        # 達到一半預算時注入早期警告（只注入一次）
                        _half = max(1, _limit // 2)
                        if _count == _half:
                            log.info(f"⚠️ [Mission {mission_id}] {tool_name} 已使用 {_count}/{_limit} 次（達一半預算），注入早期提醒")
                            sess["messages"].append({
                                "role": "user",
                                "content": f"【搜尋進度提醒】你已呼叫 {tool_name} {_count} 次（上限 {_limit} 次）。請評估目前收集的資料是否已足夠，儘量減少後續搜尋，優先進入分析與報告撰寫。"
                            })

                        # 超過預算上限：攔截，不執行工具
                        if _count > _limit:
                            log.warning(f"🚫 [Mission {mission_id}] {tool_name} 超過預算上限({_limit}次)，第{_count}次呼叫被攔截")
                            budget_msg = (
                                f"❌ [搜尋預算耗盡] `{tool_name}` 已達本任務呼叫上限（{_limit} 次）。\n"
                                f"系統已停止此次搜尋。請根據已收集的資料，立即撰寫最終結構化報告，不要再發起新的搜尋。"
                            )
                            sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": budget_msg})
                            continue  # 跳過工具執行，繼續處理下一個 event

                    try:
                        tool_result = await self.tool_executor.execute_tool_structured(tool_name, mcp_event.get("arguments", {}))

                        # 🎯 追蹤「工具 + action」成功紀錄，供完成條件守衛判斷
                        _tool_args = mcp_event.get("arguments", {}) or {}
                        _act = str(_tool_args.get("action", "")).strip().lower()
                        if tool_result.ok and _act:
                            _called_tool_actions.add(f"{tool_name}:{_act}")

                        # 記錄到 RunTracer
                        tracer.add_event(
                            event_type="tool_result" if tool_result.ok else "tool_error",
                            tool_name=tool_name,
                            data=tool_result.to_dict(),
                            elapsed=tool_result.elapsed,
                        )

                        is_multimodal = isinstance(tool_result.data, list)
                        content = str(tool_result.summary) if not is_multimodal else tool_result.data
                        from core_engine import AgentCore, ToolRetryStrategy, AgentAbortException
                        if not tool_result.ok or (not is_multimodal and not AgentCore.is_useful(content)):
                            try:
                                content = ToolRetryStrategy.evaluate(sess, tool_name, content)
                            except AgentAbortException as abort_e:
                                content = f"ABORT: {str(abort_e)}"
                        else:
                            ToolRetryStrategy.reset(sess, tool_name)
                            self.session_mgr.track_tool_execution(sess, tool_name, True)
                            self.storage.write_to_cache(mission_id, tool_name, mcp_event.get("arguments", {}), str(tool_result.summary))
                        
                        sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": content})
                        if not is_multimodal and "ABORT:" in content: break
                    except Exception as te:
                        log.error(f"[Mission {mission_id}] 工具 '{tool_name}' 異常: {te}")
                        self.session_mgr.track_tool_execution(sess, tool_name, False)
                        err_info = ErrorInfo(ErrorCategory.TOOL_EXECUTION, str(te), source="mission_task_runner",
                                             context={"tool_name": tool_name, "mission_id": mission_id})
                        tracer.add_event(event_type="tool_error", tool_name=tool_name, data=err_info.to_dict(), elapsed=0.0)
                        from core_engine import ToolRetryStrategy, AgentAbortException
                        try:
                            content = ToolRetryStrategy.evaluate(sess, tool_name, f"執行失敗：{str(te)}")
                        except AgentAbortException as abort_e:
                            content = f"ABORT: {str(abort_e)}"
                        sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": content})
                        if "ABORT:" in content: break
                elif event_type == "done":
                    final_text = mcp_event.get("final_text", "")
                    _m_trunc = bool(mcp_event.get("truncated"))
                    _m_trunc_reason = mcp_event.get("truncated_reason", "")
                    if _m_trunc and final_text:
                        log.warning(
                            f"[Mission] 輪輸出疑似截斷 | finish={mcp_event.get('finish_reason')} "
                            f"reason={_m_trunc_reason} len={len(final_text)}"
                        )
                    if final_text:
                        # 清理推理洩漏（Gemma 4 等模型的 // 獨白）
                        final_text = clean_thinking_pollution(final_text)
                        # 📝 強化報表紀錄：如果是空的回報或是比原本長的，就更新
                        sess["messages"].append({
                            "role": "assistant",
                            "content": final_text,
                            # IFM 多輪回放用（"" 有效；缺席由 sanitize 補 ""）
                            "reasoning_content": mcp_event.get("reasoning_content", ""),
                        })
                        is_report_like = any(k in final_text for k in ["報告", "摘要", "總結", "結論", "Analysis", "Result"])
                        
                        # 只有實質內容（達 SAFETY_SUMMARY_MIN）且非截斷才考慮存為保底，
                        # 避免半截報告覆蓋
                        if len(final_text) >= SAFETY_SUMMARY_MIN and not _m_trunc:
                            if not final_report:
                                final_report = final_text
                            # 如果新的內容更豐富且像報告，則替換
                            elif len(final_text) > (300 if is_report_like else 200) or (is_report_like and len(final_text) > len(final_report)):
                                final_report = final_text

                    # 🔍 [補發工具調用] 偵測模型是否在文字中顯式提到了工具格式
                    # ⚠️ 安全限制：
                    #   - 只對短文字 (<200 chars) 啟用，避免抓取報告中的範例文字
                    #   - 倒數 3 輪內完全停用，讓 AI 專注產出報告
                    _remaining = _max_steps - _round
                    if not had_tool_calls and final_text and len(final_text) < 200 and _remaining > 3:
                        tool_patterns = [
                            r'(\w+)\s*\((.*?)\)',               # tool_name(args)
                            r'```(?:json)?\s*({.*?})\s*```',    # JSON block
                        ]
                        for pattern in tool_patterns:
                            match = re.search(pattern, final_text, re.DOTALL)
                            if not match: continue
                            
                            potential_name = match.group(1) if "(" in pattern else ""
                            potential_args = match.group(2) if "(" in pattern else match.group(1)
                            
                            # 驗證工具名稱
                            all_tools = [t.get("function", {}).get("name") for t in get_tools_schema()]
                            target_tool = None
                            if potential_name in all_tools:
                                target_tool = potential_name
                            elif not potential_name:
                                try:
                                    data = json.loads(potential_args)
                                    if data.get("name") in all_tools:
                                        target_tool = data["name"]
                                        potential_args = json.dumps(data.get("arguments", {}))
                                except Exception as e:
                                    log.debug(f"[Mission] 補發工具 JSON 解析失敗: {e}")
                            
                            if target_tool:
                                log.info(f"🔍 [Mission] 偵測到手動工具宣告，嘗試補發執行：{target_tool}")
                                try:
                                    clean_args = potential_args.replace("'", '"') # 處理單引號
                                    try:
                                        args = json.loads(clean_args)
                                    except Exception:
                                        # 依工具名稱正確映射參數，避免工具收到不接受的參數
                                        _known_fallbacks = {"send_discord": "message"}
                                        _key = _known_fallbacks.get(target_tool)
                                        if _key is None:
                                            # 無法解析參數且工具無已知 fallback，不強制呼叫避免參數錯誤
                                            log.warning(
                                                f"🔍 [Mission {mission_id}] 補發工具 {target_tool} 參數解析失敗，"
                                                f"且無已知參數對應，略過此次補發"
                                            )
                                            break
                                        args = {_key: potential_args}
                                    
                                    # 執行工具
                                    tool_id = f"repair_{int(asyncio.get_event_loop().time())}_{id(pattern)}"
                                    tool_result = await self.tool_executor.execute_tool(target_tool, args)
                                    
                                    # 更新 messages
                                    sess["messages"].append({
                                        "role": "assistant", "content": None,
                                        "tool_calls": [{
                                            "id": tool_id, "type": "function",
                                            "function": {"name": target_tool, "arguments": json.dumps(args)}
                                        }]
                                    })
                                    sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": tool_result})
                                    
                                    had_tool_calls = True
                                    break
                                except Exception as re_err:
                                    log.warning(f"Mission 補發工具失敗：{re_err}")

                    # 🛠️ [TOOL_CALLS] 解析：Mistral 模型可能以純文字輸出工具呼叫
                    # ⚠️ 同上述安全限制：倒數 3 輪內完全停用
                    if final_text and _remaining > 3:
                        tc_pattern = r'\[TOOL_CALLS\](\w+)\s*(\{.*?\})'
                        all_tool_names = [t.get("function", {}).get("name") for t in get_tools_schema()]
                        for tc_match in re.finditer(tc_pattern, final_text, re.DOTALL):
                            tc_name = tc_match.group(1)
                            if tc_name not in all_tool_names:
                                continue
                            try:
                                tc_args = json.loads(tc_match.group(2))
                            except json.JSONDecodeError:
                                continue
                            log.info(f"🔍 [Mission] 偵測到 [TOOL_CALLS] 文字工具，補發執行：{tc_name}")
                            tool_id = f"tc_{int(asyncio.get_event_loop().time())}_{id(tc_match)}"
                            try:
                                tool_result = await self.tool_executor.execute_tool(tc_name, tc_args)
                                sess["messages"].append({
                                    "role": "assistant", "content": None,
                                    "tool_calls": [{
                                        "id": tool_id, "type": "function",
                                        "function": {"name": tc_name, "arguments": json.dumps(tc_args)}
                                    }]
                                })
                                sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": tool_result})
                                had_tool_calls = True
                            except Exception as te:
                                log.warning(f"[Mission] [TOOL_CALLS] 工具 {tc_name} 執行失敗: {te}")
                    if not had_tool_calls and final_text:
                        stall_result = detect_stall(
                            final_text, had_tool_calls,
                            finish_reason=mcp_event.get("finish_reason") if 'mcp_event' in dir() else None
                        )

                        if stall_result.is_stalled and _round < _max_steps - 1:
                            urge_count = sess.get("_urge_count", 0)
                            sess["_urge_count"] = urge_count + 1
                            log.info(f"🔍 [Mission {mission_id}] 偵測到{stall_result.stall_type}停滯（無工具呼叫），注入催促指令（第 {urge_count + 1} 次）")
                            sess["messages"].append({"role": "user", "content": stall_result.urge_msg})
                            break
                        
                        # 非計畫模式，且無工具調用：可能是任務真的完成，或是 AI 偷懶
                        threshold = 20 if _round == 0 else 50
                        if len(final_text) < threshold:
                            consecutive_short_rounds += 1
                            msg = f"🔍 [Mission] 第 {_round} 輪回傳太短({len(final_text)}字)且無呼叫 (連續第 {consecutive_short_rounds} 次)"
                            
                            if consecutive_short_rounds >= SHORT_ABORT_THRESHOLD:
                                log.error(f"🚨 [Mission {mission_id}] 連續 {consecutive_short_rounds} 輪回傳過短，強制中斷任務迴圈，進入安全網")
                                sess["messages"].append({"role": "user", "content": f"【系統強制中斷】任務已連續 {consecutive_short_rounds} 輪無有效輸出。請『立即』根據目前收集的所有資訊，產出最終結構化報告，不需要更多工具呼叫。"})
                                break
                            
                            if _round == 0:
                                log.debug(msg + "，注入引導...")
                                sess["messages"].append({"role": "user", "content": "【核心指令】請立即啟動任務執行，直接呼叫對應工具獲取資訊，不要僅做口頭確認。"})
                                break
                            elif consecutive_short_rounds <= 2:
                                log.warning(msg + "，注入引導...")
                                sess["messages"].append({"role": "user", "content": "請繼續執行任務，直到產出完整的最終報告為止。"})
                                break
                            else:
                                log.warning(msg + "，注入強制報告指令...")
                                sess["messages"].append({"role": "user", "content": f"【強制報告指令】你已連續 {consecutive_short_rounds} 輪未能正常執行任務。請根據目前已收集的資料，『立即』產出結構化最終報告，不需要再呼叫任何工具。"})
                                break
                        break # 可能真的做完了
            
            # 單輪超時：注入拆分或強制報告指令，讓下一輪嘗試收斂
            if _round_timed_out:
                _timeout_count = sess.get("_timeout_count", 0) + 1
                sess["_timeout_count"] = _timeout_count
                if _timeout_count <= 2:
                    sess["messages"].append({"role": "user", "content": f"【超時拆分指令】本輪 LLM 生成已超過 {_round_timeout} 秒。請將剩餘未完成的任務拆分為 2-3 個較小的子任務，先完成當前可處理的部分並輸出結果，下一輪再處理其他子任務。"})
                    log.info(f"🔄 [Mission {mission_id}] 第 {_timeout_count} 次超時，注入拆分指令")
                else:
                    sess["messages"].append({"role": "user", "content": f"【超時強制指令】本輪 LLM 生成已超過 {_round_timeout} 秒。請根據目前已收集的所有資料，產出完整的結構化最終報告，不要再呼叫任何工具。"})
                    log.warning(f"🚨 [Mission {mission_id}] 第 {_timeout_count} 次超時，強制產出報告")
                had_tool_calls = False  # 確保下一輪視為「需要繼續"
                continue

            # 模型錯誤自動重試：跳過終止檢查，直接繼續下一輪
            if _retry_round:
                log.info(f"🔄 [Mission {mission_id}] 模型錯誤重試，繼續第 {_round + 1} 輪")
                continue

            # 檢查最後一筆訊息：有工具呼叫、或注入了引導指令，才繼續下一輪
            last_content = str(sess["messages"][-1].get("content", ""))
            # 由系統注入的「繼續」關鍵字
            abort_keywords = ["【執行指令】", "請繼續執行任務", "【核心指令】", "【強制報告指令】", "【系統強制中斷】"]
            # AI 自己說「完成」的自然語言關鍵字
            done_keywords = ["已完成", "最終報告", "總結完畢", "不再需要工具", "報告完畢", "任務結束"]
            is_ai_done = not had_tool_calls and any(k in last_content for k in done_keywords)

            # 🎯 完成條件守衛：必要工具／動作尚未完成 → 注入催促並繼續下一輪
            _gate_continue = False
            _gate_satisfied = True
            if _required_tool:
                if _required_action:
                    _gate_satisfied = _required_action_satisfied(
                        _required_tool, _required_action, _called_tool_actions
                    )
                else:
                    _gate_satisfied = _required_tool in _called_tools

            if not had_tool_calls and not _gate_satisfied:
                _gate_count = sess.get("_required_gate_count", 0)
                _gate_target = (
                    f"`{_required_tool}` 的 `{_required_action}` 動作"
                    if _required_action else f"`{_required_tool}`"
                )
                if _gate_count < 10:
                    sess["_required_gate_count"] = _gate_count + 1
                    _gate_continue = True
                    log.warning(
                        f"🎯 [Mission {mission_id}] 必要工具 {_gate_target} 尚未完成，"
                        f"阻止提前結束（第 {_gate_count + 1} 次催促）"
                    )
                    sess["messages"].append({
                        "role": "user",
                        "content": (
                            f"【完成條件未達成】你尚未成功執行 {_gate_target}。"
                            f"請立刻呼叫工具完成它（例如建立草稿並取得 post_id），"
                            f"不要只輸出計畫、進度說明或總結。"
                            f"若工具回傳錯誤，請修正參數後重新呼叫。"
                        ),
                    })
                else:
                    log.error(
                        f"🎯 [Mission {mission_id}] 必要工具 {_gate_target} 多次催促仍未完成，"
                        f"繼續強制執行下一輪而非進入安全網"
                    )
                    # 不放棄：繼續下一輪，讓 AI 有機會呼叫必要工具
                    _gate_continue = True

            if not had_tool_calls and not _gate_continue and not any(k in last_content for k in abort_keywords):
                break
            if is_ai_done and not _gate_continue:
                log.info(f"✅ [Mission {mission_id}] AI 自行宣告完成，跳出執行迴圈")
                break
            # 🚨 若已達硬性終止，跳出外層 for 迴圈進安全網
            if consecutive_short_rounds >= SHORT_ABORT_THRESHOLD:
                log.warning(f"[Mission {mission_id}] 已達短回覆終止門檻，跳出執行迴圈")
                break

            # 壓縮與視覺清理
            if self.session_mgr.should_compress(sess):
                try:
                    extra_ctx = self.storage.read_cache(mission_id)
                    summary = await AgentCore.summarize_conversation(
                        sess["messages"],
                        {
                            "provider":         sess_provider(sess),
                            "model_name":       sess.get("model_name", "local-model"),
                            "reasoning_effort": sess.get("reasoning_effort", "medium"),
                            "thinking_enabled": sess.get("thinking_enabled", False),
                        },
                        extra_context=extra_ctx
                    )
                    if summary:
                        self.session_mgr.apply_compression(sess, summary)
                        sess["_cache_injected"] = False
                        if extra_ctx: self._inject_cache_to_context(sess, mission_id, extra_ctx)
                except Exception as ce:
                    log.error(f"❌ [{mission_id}] 壓縮失敗: {ce}")
            self.session_mgr.prune_visual_context(sess["messages"], keep_count=1)
            # 💾 每輪結束儲存 checkpoint
            _ckpt.save(mission_id, "mission", {
                "round": _round,
                "messages": sess["messages"],
                "final_report": final_report,
                "consecutive_short_rounds": consecutive_short_rounds,
                "_urge_count": sess.get("_urge_count", 0),
                "_timeout_count": sess.get("_timeout_count", 0),
            })

        # 🎯 安全網前完成條件檢查：若任務指定了必要工具但未成功呼叫，強制嘗試一次
        if _required_tool:
            _gate_satisfied = (
                _required_action_satisfied(_required_tool, _required_action, _called_tool_actions)
                if _required_action
                else _required_tool in _called_tools
            )
            if not _gate_satisfied:
                _gate_target = (
                    f"`{_required_tool}` 的 `{_required_action}` 動作"
                    if _required_action else f"`{_required_tool}`"
                )
                log.warning(
                    f"🎯 [Mission {mission_id}] 安全網前檢查：必要工具 {_gate_target} 尚未完成，"
                    f"強制嘗試呼叫"
                )
                if _required_tool == "blogger_manager" and _required_action in _PUBLISH_ACTIONS:
                    # create_post / update_post 需要 title/content，系統無法代填；
                    # 硬呼叫只會拿到參數錯誤，這裡只記錄，交由下一輪 Agent 完成。
                    log.error(
                        f"🎯 [Mission {mission_id}] 無法強制呼叫 {_gate_target}："
                        f"blogger_manager 發布需要 title/content，請 Agent 於下一輪完成"
                    )
                else:
                    try:
                        force_result = await self.tool_executor.execute_tool_structured(
                            _required_tool,
                            {"action": _required_action} if _required_action else {},
                        )
                        if force_result.ok:
                            log.info(
                                f"🎯 [Mission {mission_id}] 安全網前強制呼叫 {_gate_target} 成功"
                            )
                            _called_tools.add(_required_tool)
                            if _required_action:
                                _called_tool_actions.add(f"{_required_tool}:{_required_action}")
                        else:
                            log.error(
                                f"🎯 [Mission {mission_id}] 安全網前強制呼叫 {_gate_target} 失敗："
                                f"{force_result.summary}"
                            )
                    except Exception as fe:
                        log.error(
                            f"🎯 [Mission {mission_id}] 安全網前強制呼叫 {_gate_target} 異常：{fe}"
                        )

        # 安全網邏輯：若最終報告還是太短或不存在
        if not final_report or len(final_report) < 200 or any(k in final_report for k in ["搜尋中", "資訊不足"]):
            log.info(f"🛡️ [Mission {mission_id}] 觸發安全網報告生成 (目前長度: {len(final_report)})")
            
            # 先嘗試從對話紀錄中撈取最後一個 Assistant 的實質回覆
            if not final_report or len(final_report) < SAFETY_SUMMARY_MIN:
                for msg in reversed(sess["messages"]):
                    if msg.get("role") == "assistant" and msg.get("content"):
                        content = msg["content"]
                        if len(content) > (len(final_report) if final_report else 0):
                            final_report = content
                            log.info(f"🛡️ [Mission] 已從歷史紀錄擷取替代報告 (長度: {len(final_report)})")
                
            # 若撈取後還是不夠長，則強行生成
            if not final_report or len(final_report) < 250:
                cache_content = self.storage.read_cache(mission_id)
                safety_prompt = "【系統安全網指令】工具執行未能產出最終結論。請根據對話歷史中的現有資訊，『立即產出』完整的結構化報告。若資料明顯不足，請明確說明「資料不足，無法完成分析」，而非憑空捏造。"
                
                # 避免重複塞入大量快取導致 API 500 錯誤 (Context Overflow)
                if cache_content and not sess.get("_cache_injected", False):
                    if len(cache_content) > 10000:
                        cache_content = cache_content[:10000] + "\n...(資料過長已截斷)"
                    safety_prompt = f"【已收集的資料如下】\n\n{cache_content}\n\n{safety_prompt}"
                
                sess["messages"].append({"role": "user", "content": safety_prompt})
                _provider_cfg_safe = get_provider(sess_provider(sess))
                _provider_max_safe = _provider_cfg_safe.get("max_output_tokens", 4096)
                safe_max_tokens = int(min(_provider_max_safe, max(1024, sess.get("context_size", 65536) - SessionManager.estimate_tokens(sess["messages"]) - 500)))
                # 安全網：嘗試讓 LLM 產出最終報告（如需呼叫 blogger_manager 等工具，會在下一輪繼續）
                try:
                    _agen = stream_mcp_response(sess["messages"], get_tools_schema(), sess.get("model_name"), provider=sess_provider(sess), thinking_enabled=False, max_tokens=safe_max_tokens)
                    while True:
                        try:
                            mcp_event = await _agen.__anext__()
                        except StopAsyncIteration:
                            break
                        ev_type = mcp_event.get("event_type")
                        if ev_type == "tool_call":
                            tool_name = mcp_event.get("tool_name")
                            tool_id = mcp_event.get("tool_id")
                            _called_tools.add(tool_name)
                            _tool_args = mcp_event.get("arguments", {}) or {}
                            _act = str(_tool_args.get("action", "")).strip().lower()
                            try:
                                tool_result = await self.tool_executor.execute_tool_structured(tool_name, _tool_args)
                                if tool_result.ok and _act:
                                    _called_tool_actions.add(f"{tool_name}:{_act}")
                                sess["messages"].append({
                                    "role": "assistant", "content": None,
                                    "tool_calls": [{"id": tool_id, "type": "function", "function": {"name": tool_name, "arguments": mcp_event.get("arguments", {})}}]
                                })
                                sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": str(tool_result.summary)})
                            except Exception as te:
                                log.error(f"🛡️ [Mission {mission_id}] 安全網工具 {tool_name} 異常: {te}")
                                sess["messages"].append({"tool_call_id": tool_id, "role": "tool", "content": f"工具執行失敗：{te}"})
                            break
                        elif ev_type == "done":
                            forced_text = mcp_event.get("final_text", "")
                            if len(forced_text) > (len(final_report) if final_report else 0):
                                final_report = forced_text
                            break
                        elif ev_type == "error":
                            log.error(f"🛡️ [Mission] 安全網 LLM 呼叫發生錯誤: {mcp_event.get('error')}")
                            break
                except Exception as se:
                    log.error(f"安全網生成異常: {se}")

        if final_report:
            self.save_report(mission_id, mission['topic'], final_report, mission_type)

            # 📝 同步到 session_logs (精簡日誌版)
            try:
                # 統計工具執行情況
                stats = sess.get("tool_stats", {})
                total_calls = sum(s["count"] for s in stats.values())
                total_success = sum(s["success"] for s in stats.values())
                
                # 擷取核心結論 (優先尋找「結論」區塊)
                import re as _re
                # 匹配 ## 結論、### 總結、**結論** 或 Conclusion 等關鍵字以後的所有內容
                patterns = [
                    r'(?:#+\s*|[*]{2})(?:結論|總結|建議|Conclusion|Summary)[:：\s\n]*([\s\S]+)',
                    r'(?:結論|總結|建議)[:：\s\n]*([\s\S]+)'
                ]
                
                conclusion_content = ""
                for p in patterns:
                    match = _re.search(p, final_report, _re.IGNORECASE)
                    if match:
                        conclusion_content = match.group(1).strip()
                        break
                
                # 如果找不到明確標籤，則取報告最後 500 字（通常結論就在尾部）
                if not conclusion_content:
                    conclusion_content = final_report[-500:].strip()
                
                # 清理 Markdown 標記並限制長度
                clean_summary = _re.sub(r'[#*`\-]', '', conclusion_content).strip()
                if len(clean_summary) > 400:
                    clean_summary = clean_summary[:400] + "..."
                
                log_entry = (
                    f"🎯【任務結案：{mission['topic']}】\n"
                    f"📊 執行統計：共呼叫 {total_calls} 次工具，成功 {total_success} 次\n"
                    f"💡 核心結論：{clean_summary}"
                )
                
                current_logs = self.session_mgr.read_session_log(sess["session_id"])
                seq = len(current_logs) + 1
                self.session_mgr.append_session_log(sess["session_id"], {
                    "session": sess["session_id"],
                    "seq": seq,
                    "type": "mission_summary",
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "content": log_entry,
                })
                log.info(f"✅ [Mission {mission_id}] 精簡日誌(結論版)已同步至 session_logs (seq={seq})")
            except Exception as le:
                log.warning(f"⚠️ [Mission {mission_id}] 同步精簡日誌失敗: {le}")

            show_os_popup("【Silent_Start 任務完成】", f"任務已完成：\n{mission['topic']}")

            await self._evaluate_and_learn(mission, sess, final_report, _mission_start_time, mission_type)

            # 儲存執行軌跡
            tracer.add_event(event_type="mission_complete", summary="success")
            tracer.save()

            # 💾 任務成功結束，清理 checkpoint
            try:
                _ckpt.delete_mission(mission_id)
            except Exception as _ce:
                log.warning(f"⚠️ [Mission {mission_id}] 清理成功任務 checkpoint 失敗: {_ce}")

            return True, final_report
        
        log.warning(f"❌ [Mission {mission_id}] 最終未能產出任何報告")
        show_os_popup("【Silent_Start 任務失敗】", f"任務執行失敗或未產出報告：\n{mission['topic']}")
        
        # 儲存執行軌跡
        tracer.add_event(event_type="mission_failed", summary=final_report or "未產出報告")
        tracer.save()

        await self._evaluate_and_learn(mission, sess, final_report or "", _mission_start_time, mission_type, failed=True)

        # 💾 任務失敗結束，清理 checkpoint
        try:
            _ckpt.delete_mission(mission_id)
        except Exception as _ce:
            log.warning(f"⚠️ [Mission {mission_id}] 清理失敗任務 checkpoint 失敗: {_ce}")

        return False, "未產出報告"
