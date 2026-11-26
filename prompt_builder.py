"""
prompt_builder.py
System prompt 組裝與技能注入：
  - auto_inject_skill()           程式層關鍵字比對，自動注入技能
  - get_skill_by_tool_name()      工具名稱反查技能
  - record_skill_usage()          記錄技能使用輪次
"""
import os
import re

from logger import log
from config import (
    SKILLS_DIR, CORE_RULE_FILE, SKILL_INJECT_TAG,
    SKILL_DRAFTS_DIR, SKILL_SCAN_EXCLUDE_DIRS,
    SKILL_TOOL_MAP,
    BASE_DIR,
)


def auto_inject_skill(user_message: str, messages: list) -> None:
    """
    程式層技能路由預篩。
    動態掃描 skills/ 目錄，從 frontmatter name/description 與 markdown 標題萃取關鍵字，
    命中則自動注入；不等 AI 自己決定要不要 load_skill。
    """
    if not os.path.exists(SKILLS_DIR):
        return

    NOISE = {"md", "功能說明", "核心能力", "系統自主技能", "使用說明", "注意事項"}
    scan_targets = []
    for root, dirs, files in os.walk(SKILLS_DIR):
        dirs[:] = [
            d for d in dirs
            if os.path.join(root, d) != SKILL_DRAFTS_DIR
            and d not in SKILL_SCAN_EXCLUDE_DIRS
        ]
        for fname in files:
            if not fname.endswith(".md") or fname == "README.md":
                continue
            full_path    = os.path.join(root, fname)
            rel_path     = os.path.relpath(full_path, SKILLS_DIR).replace("\\", "/")
            
            if rel_path == CORE_RULE_FILE.replace("\\", "/"):
                continue
                
            scan_targets.append((full_path, rel_path))

    matched = []
    for skill_path, display_name in scan_targets:
        try:
            with open(skill_path, "r", encoding="utf-8") as f:
                raw = f.read()

            kw_sources = []
            if raw.startswith("---"):
                fm_end = raw.find("---", 3)
                if fm_end > 0:
                    fm = raw[3:fm_end]
                    for fm_line in fm.splitlines():
                        for key in ("name:", "description:", "keywords:"):
                            if fm_line.strip().startswith(key):
                                kw_sources.append(fm_line.split(":", 1)[-1].strip())
            for line in raw.splitlines()[:10]:
                if line.startswith("#"):
                    kw_sources.append(line.lstrip("#").strip())

            dyn_keywords = []
            for src in kw_sources:
                tokens = re.split(r"[\s，。、／,.]+", src)
                dyn_keywords += [
                    t for t in tokens
                    if len(t) >= 2 and t not in NOISE and not t.endswith(".md")
                ]

            if any(kw in user_message for kw in dyn_keywords):
                matched.append((skill_path, display_name))
        except Exception:
            continue

    for skill_path, display_name in matched:
        already = any(
            msg.get("role") == "system" and display_name in msg.get("content", "")
            for msg in messages
        )
        if already:
            continue
        try:
            with open(skill_path, "r", encoding="utf-8") as f:
                skill_content = f.read()
            messages.append({
                "role": "system",
                "content": f"{SKILL_INJECT_TAG}\n【自動路由技能：{display_name}】\n{skill_content}"
            })
            log.info(f"程式層自動路由注入技能：{display_name}")
        except Exception as e:
            log.warning(f"技能注入失敗 [{display_name}]：{e}")


def get_skill_by_tool_name(tool_name: str, session: dict = None) -> str | None:
    """
    從工具名稱反推是哪個技能被使用。
    優先使用 session 中動態學習的映射，否則使用 config 中的靜態映射。
    """
    if session and session.get("skill_tool_map_runtime"):
        for skill, tools in session["skill_tool_map_runtime"].items():
            if tool_name in tools:
                return skill
    for skill, tools in SKILL_TOOL_MAP.items():
        if tool_name in tools:
            return skill
    return None


def record_skill_usage(session: dict, skill_name: str, current_round: int) -> None:
    """記錄技能被使用的輪次，用於後續技能自動卸載判斷。"""
    if session is None:
        return
    if "skill_last_used_round" not in session:
        session["skill_last_used_round"] = {}
    old_round = session["skill_last_used_round"].get(skill_name, -1)
    session["skill_last_used_round"][skill_name] = current_round
    if old_round != current_round:
        log.debug(f"記錄技能使用：{skill_name} at round {current_round}")



