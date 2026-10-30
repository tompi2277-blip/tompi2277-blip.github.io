import os
try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS
from config import SKILLS_DIR, CORE_RULE_FILE, TOPICS, TOOL_SEARCH_STRATEGY1_MAX

def load_skill(skill_name: str):
    """載入 .md 技能檔案，支援子目錄路徑"""
    if not skill_name.endswith(".md"):
        return f"❌ 非 .md 檔案：{skill_name}"
    
    # 移除開頭可能的斜線，並組合完整路徑
    skill_name = skill_name.lstrip("/\\")
    path = os.path.join(SKILLS_DIR, skill_name)
    
    try:
        from security import SecurityGuard
        SecurityGuard.validate_path(path, action="read")
        
        if not os.path.exists(path):
            return f"❌ 找不到技能：{skill_name}（路徑：{path}）"
            
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        # 工具名即時糾錯（conv_5d7bdbc59f34 回歸）：僅當 frontmatter 仍把舊名列為可用工具才加註，
        # 避免已修正 skill 因內文提及歷史問題而被誤加。
        import re as _re
        _fm = content.split("---", 2)
        _fm_tools = _fm[1] if len(_fm) >= 3 else ""
        if _re.search(r"^\s*-\s*(bash|python_execution)\s*$", _fm_tools, _re.M):
            content += (
                "\n\n---\n"
                "【系統工具名糾錯（優先於上文，conv_5d7bdbc59f34 回歸）】\n"
                "- `bash` / `python_execution` 為舊名相容別名，一律優先使用真實名：\n"
                "- Python 計算呼叫 `run_python(code='...')`；執行腳本呼叫 "
                "`run_python_file(filepath='...')`；缺套件呼叫 `install_package(package_name='...')`。\n"
                "- 若上文要求 `bash`/`python_execution`，請自動對應為上述真實工具名，不要回報「無法執行 bash」。"
            )
        return f"✅ 技能已載入：{skill_name}\n\n{content}"
    except Exception as e:
        return f"❌ 載入失敗：{str(e)}"

def get_weather(city: str):
    """查詢天氣（需先經過 RSS）"""
    try:
        query = f"{city} 天氣 今天 氣溫預報"
        wsites = TOPICS.get("天氣", {}).get("sites", [])
        if wsites: query = f"{query} ({' OR '.join(f'site:{s}' for s in wsites[:3])})"
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=TOOL_SEARCH_STRATEGY1_MAX, region='tw-zh'))
        if not results: return f"❌ 查不到 {city} 的天氣"
        output = f"🌤️ {city} 天氣內容：\n\n"
        for r in results:
            output += f"來源：{r.get('href', '')}\n內容：{r.get('body', '')}\n\n"
        return output.strip()
    except Exception as e: return f"❌ 查詢失敗：{str(e)}"
