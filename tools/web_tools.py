import json
import requests
import random
import time
import re
import warnings
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS
from logger import log
from config import (
    TOPICS, TOOL_SEARCH_MAX_RESULTS, TOOL_SEARCH_STRATEGY1_MAX, 
    TOOL_SEARCH_STRATEGY2_MAX, TOOL_SEARCH_DELAY_MIN, TOOL_SEARCH_DELAY_MAX,
    TOOL_WEBPAGE_MAX_LEN, TOOL_TIMEOUT_FETCH, TAVILY_API_KEY, 
    EXA_API_KEY, SEARCH_ENGINE_ORDER, TOOL_SUMMARIZE_TRIGGER, TOOL_SEARCH_SUMMARIZE_TRIGGER
)
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from search_cache import normalize_query, cache_get, cache_put

# Summarizer 摘要失敗時回傳的標記；失敗內容不寫入快取，避免凍結一整天
_SUMMARY_FAIL_MARKER = "摘要失敗"

# RSS 新聞最大可接受天數；超過即視為舊聞過濾；發布日不明者同樣視為不可信
RSS_MAX_AGE_DAYS = 7

def detect_topic(query: str) -> list[str]:
    """對 query 進行加權計分，回傳命中分數最高的前兩個主題。"""
    scores: dict[str, int] = {}
    for topic, cfg in TOPICS.items():
        hit = sum(1 for kw in cfg.get("keywords", []) if kw in query)
        if hit > 0:
            scores[topic] = hit
    ranked = sorted(scores, key=lambda t: scores[t], reverse=True)
    return ranked[:2]

def build_site_query(query: str, topics: list[str]) -> str:
    """將多個主題的網站清單合併加入查詢字串"""
    sites: list[str] = []
    for topic in topics:
        sites.extend(TOPICS.get(topic, {}).get("sites", []))
    if not sites:
        return query
    site_filter = " OR ".join(f"site:{s}" for s in sites)
    return f"{query} ({site_filter})"

def tavily_search(query: str, days: int = None):
    """使用 Tavily API 進行搜尋 (AI 優化)"""
    url = "https://api.tavily.com/search"
    payload = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "search_depth": "basic",
        "max_results": TOOL_SEARCH_MAX_RESULTS
    }
    if days:
        payload["time_range"] = f"d{days}" if days <= 7 else "w"
        
    try:
        response = requests.post(url, json=payload, timeout=TOOL_TIMEOUT_FETCH)
        response.raise_for_status()
        data = response.json()
        
        results = []
        for r in data.get("results", []):
            results.append({
                "title": r.get("title", ""),
                "href": r.get("url", ""),
                "body": r.get("content", "")
            })
        return results
    except Exception as e:
        log.error(f"Tavily 搜尋失敗: {e}")
        return None

def exa_search(query: str, days: int = None):
    """使用 Exa API 進行語義搜尋 (更適合高品質與深度內容)"""
    if not EXA_API_KEY:
        log.warning("未配置 EXA_API_KEY，跳過 Exa 搜尋。")
        return None

    url = "https://api.exa.ai/search"
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "x-api-key": EXA_API_KEY
    }
    
    payload = {
        "query": query,
        "useAutoprompt": True,
        "numResults": TOOL_SEARCH_MAX_RESULTS
    }
    
    if days:
        start_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        payload["startPublishedDate"] = start_date

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=TOOL_TIMEOUT_FETCH)
        response.raise_for_status()
        data = response.json()
        
        results = []
        for r in data.get("results", []):
            results.append({
                "title": r.get("title", ""),
                "href": r.get("url", ""),
                "body": r.get("text", "") or r.get("summary", "") # Exa 有時回傳 text 或 summary
            })
        return results
    except Exception as e:
        log.error(f"Exa 搜尋失敗: {e}")
        return None

def _extract_days_from_query(query: str) -> int:
    """嘗試從查詢字串中提取『過去 X 日』的含義。"""
    match = re.search(r'(?:過去|最近)(\d+) ?[日天]', query)
    if match:
        return int(match.group(1))
    if "今日" in query or "今天" in query:
        return 1
    if "本週" in query:
        return 7
    return None

def web_search(query: str):
    """
    分層搜尋系統 - 支援多引擎跳轉 (Exa -> Tavily -> DDG)
    💡 提示：優先級為 Exa (語義) > Tavily (廣度)。如需新聞，請優先使用 read_rss。
    """
    _cache_key = normalize_query(query)
    _cached = cache_get("ws", _cache_key)
    if _cached is not None:
        log.info(f"⚡ 搜尋快取命中 (web_search)：{query}")
        return f"【⚡今日快取｜web_search】資料時間: {datetime.now().strftime('%Y-%m-%d')}\n{_cached}"

    days = _extract_days_from_query(query)
    
    # 根據 config.py 中的 SEARCH_ENGINE_ORDER 進行循環嘗試
    for engine in SEARCH_ENGINE_ORDER:
        results = None
        
        if engine == "exa":
            log.info(f"正在嘗試 Exa 搜尋: {query} (時間範圍: {days if days else '不限'} 日)")
            results = exa_search(query, days=days)
            
        elif engine == "tavily":
            log.info(f"正在嘗試 Tavily 搜尋: {query} (時間範圍: {days if days else '不限'} 日)")
            results = tavily_search(query, days=days)
            
        elif engine == "ddg":
            log.info(f"正在嘗試 DuckDuckGo 搜尋: {query}")
            try:
                with DDGS() as ddgs:
                    raw = list(ddgs.text(query, max_results=TOOL_SEARCH_MAX_RESULTS))
                if raw:
                    results = [
                        {
                            "title": r.get("title", ""),
                            "href":  r.get("href", ""),
                            "body":  r.get("body", ""),
                        }
                        for r in raw
                    ]
                else:
                    results = None
            except Exception as e:
                log.warning(f"DuckDuckGo 搜尋失敗: {e}")
                results = None

        if results:
            from summarizer import summarize_search
            content = json.dumps(results, ensure_ascii=False, indent=2)
            if len(content) > TOOL_SEARCH_SUMMARIZE_TRIGGER:
                summarized = summarize_search(content)
                if _SUMMARY_FAIL_MARKER in summarized:
                    content = json.dumps(results, ensure_ascii=False, indent=2)
                else:
                    content = summarized
                    cache_put("ws", _cache_key, content)
            else:
                cache_put("ws", _cache_key, content)
            return content
            
        log.warning(f"引擎 {engine} 無法取得結果，準備跳轉至下一個引擎...")

    return "❌ 搜尋失敗：所有啟用的搜尋引擎 (如 Exa, Tavily) 均未能回傳結果。這可能是由於 API 額度用盡或頻率限制所致。建議稍後再試，或手動嘗試 browser_action。"

def _resolve_google_news_url(url: str) -> str:
    """
    解析 Google News RSS 中間跳轉 URL，取得原始文章連結。
    Google News RSS 的 <link> 欄位是 news.google.com/rss/articles/... 格式，
    必須追蹤 HTTP 302 重定向才能取得原始文章。
    """
    if "news.google.com" not in url:
        return url
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'zh-TW,zh;q=0.9,en;q=0.8',
        }
        resp = requests.get(url, headers=headers, allow_redirects=True, timeout=10)
        # 追蹤後的最終 URL 即為原始文章
        if resp.url and resp.url != url and "news.google.com" not in resp.url:
            log.info(f"✅ [Google News] 重定向解析成功: {url[:60]} → {resp.url[:80]}")
            return resp.url
        # Fallback: 嘗試從 HTML 跟價硬解析最終跳轉網址
        soup = BeautifulSoup(resp.text, "html.parser")
        meta_refresh = soup.find("meta", attrs={"http-equiv": "refresh"})
        if meta_refresh:
            content = meta_refresh.get("content", "")
            match = re.search(r'url=(.+)', content, re.IGNORECASE)
            if match:
                resolved = match.group(1).strip().strip('"\'')
                log.info(f"✅ [Google News] meta-refresh 解析成功: {resolved[:80]}")
                return resolved
    except Exception as e:
        log.debug(f"[Google News] URL 解析失敗，使用原始 URL: {e}")
    return url  # 解析失敗時回傳原 URL


def _trafilatura_fetch(url: str, timeout: float) -> str | None:
    """trafilatura.fetch_url 本身無 timeout 參數，用 thread 包一層超時，避免卡死 MCP pipe。"""
    import concurrent.futures as _cf
    import trafilatura as _tf

    def _do():
        return _tf.fetch_url(url)

    _ex = _cf.ThreadPoolExecutor(max_workers=1)
    fut = _ex.submit(_do)
    try:
        return fut.result(timeout=timeout)
    except _cf.TimeoutError:
        log.warning(f"trafilatura 下載逾時（{timeout:.0f}s），走 requests 降級：{url[:80]}")
        return None
    finally:
        # shutdown(wait=False)：逾時執行緒在背景收尾，不阻塞回傳（否則 with 會等滿全程）
        try:
            _ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            _ex.shutdown(wait=False)


def fetch_webpage(url: str):
    """
    抓取特定網頁內容並提取高品質正文 (Markdown 格式)。
    💡 提示：若已從 web_search 或 read_rss 獲取連結，應優先使用此工具。
    """
    _cache_key = normalize_query(url)
    _cached = cache_get("wp", _cache_key)
    if _cached is not None:
        log.info(f"⚡ 搜尋快取命中 (fetch_webpage)：{url}")
        return f"【⚡今日快取｜fetch_webpage】資料時間: {datetime.now().strftime('%Y-%m-%d')}\n{_cached}"

    try:
        import trafilatura
        import html2text

        # === 🔄 先置處理：解析 Google News 中間跳轉 URL ===
        if "news.google.com" in url:
            resolved_url = _resolve_google_news_url(url)
            if resolved_url != url:
                url = resolved_url  # 改用原始文章 URL 繼續提取
            else:
                log.info(f"⚠️ [Google News] 無法解析重定向，嘗試直接抷取: {url[:80]}")

        # 1. 嘗試使用 trafilatura 進行高品質正文提取（帶超時，避免無限卡住）
        downloaded = _trafilatura_fetch(url, TOOL_TIMEOUT_FETCH)
        if downloaded:
            # 優先提取為 Markdown，這對 LLM 最友善
            result = trafilatura.extract(
                downloaded, 
                output_format='markdown',
                include_links=True,
                include_images=False,
                include_tables=True
            )
            if result and len(result.strip()) > 100:
                log.info(f"✅ 使用 trafilatura 成功提取正文：{url}")
                content = result[:TOOL_WEBPAGE_MAX_LEN]
                return _finish_webpage(_cache_key, url, content)

        # 2. 降級方案：使用 requests + html2text 轉 Markdown
        log.info(f"ℹ️ trafilatura 降級至 html2text（正常回退）：{url[:80]}")
        
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'zh-TW,zh;q=0.9,en;q=0.8',
        }
        response = requests.get(url, headers=headers, timeout=TOOL_TIMEOUT_FETCH)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or 'utf-8'
        
        h = html2text.HTML2Text()
        h.ignore_links = False
        h.ignore_images = True
        h.body_width = 0 # 不自動換行
        markdown_content = h.handle(response.text)
        
        if len(markdown_content.strip()) > 50:
            return _finish_webpage(_cache_key, url, markdown_content[:TOOL_WEBPAGE_MAX_LEN])

        # 3. 最後底線：使用 BeautifulSoup 提取純文字
        soup = BeautifulSoup(response.text, 'html.parser')
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        text = soup.get_text(separator='\n')
        return _finish_webpage(_cache_key, url, "\n".join([l.strip() for l in text.splitlines() if l.strip()])[:TOOL_WEBPAGE_MAX_LEN])

    except Exception as e:
        return f"❌ 無法讀取網頁: {str(e)}"


def _finish_webpage(cache_key: str, url: str, content: str) -> str:
    """網頁成功提取後：超過門檻則摘要，並寫入當日快取。"""
    if len(content) > TOOL_SUMMARIZE_TRIGGER:
        from summarizer import summarize_webpage
        original = content
        content = summarize_webpage(content)
        if _SUMMARY_FAIL_MARKER in content:
            content = original
        else:
            cache_put("wp", cache_key, content)
    else:
        cache_put("wp", cache_key, content)
    return content

def _parse_rss_datetime(pub_date: str):
    """解析 RSS pubDate，支援 RFC822 與常見 ISO 格式；無法解析回傳 None。"""
    raw = (pub_date or "").strip()
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            return dt
    except (TypeError, ValueError, OverflowError, IndexError):
        pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def read_rss(url: str = "", query: str = "", topic: str = "", max_items: int = 10):
    """
    讀取 RSS Feed。
    💡 提示：『首選工具』。獲取即時新聞、傳媒頭條或大範圍時事資訊的最佳、最快且低消耗路徑。
    """
    _cache_key = normalize_query(url, query, topic) or "__top_news__"
    _cached = cache_get("rss", _cache_key)
    if _cached is not None:
        log.info(f"⚡ 搜尋快取命中 (read_rss)：{query or topic or url or '綜合新聞'}")
        return f"【⚡今日快取｜read_rss】資料時間: {datetime.now().strftime('%Y-%m-%d')}\n{_cached}"

    try:
        # ── 1. 隨機延遲，避免過於頻繁 ──
        time.sleep(random.uniform(0.3, 0.8))

        urls_to_fetch = []
        is_english = False
        if query:
            eng_chars = len(re.findall(r'[a-zA-Z0-9]', query))
            if eng_chars > len(query) * 0.4:
                is_english = True

        gn_suffix = "&hl=en-US&gl=US&ceid=US:en" if is_english else "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"

        if topic and topic in TOPICS:
            rss_list = TOPICS[topic].get("rss", [])
            if query:
                encoded = requests.utils.quote(query)
                urls_to_fetch.append(f"https://news.google.com/rss/search?q={encoded}{gn_suffix}")
            if rss_list:
                urls_to_fetch.extend(rss_list[:5])
        elif topic:
            # topic 不在 TOPICS（例如「美國經濟數據」等自由主題）：自動當成 query 做 Google News 搜尋，
            # 避免 fallback 到綜合新聞而與任務主題完全無關
            encoded = requests.utils.quote(topic)
            urls_to_fetch.append(f"https://news.google.com/rss/search?q={encoded}{gn_suffix}")
        elif url:
            urls_to_fetch = [url]
        elif query:
            encoded = requests.utils.quote(query)
            urls_to_fetch = [f"https://news.google.com/rss/search?q={encoded}{gn_suffix}"]
        else:
            urls_to_fetch = [f"https://news.google.com/rss?{gn_suffix.lstrip('&')}"]

        urls_to_fetch = list(dict.fromkeys(urls_to_fetch))
        headers = {'User-Agent': 'Mozilla/5.0', 'Accept': 'application/rss+xml, application/xml, text/xml'}
        all_items = []
        dropped_stale = 0
        dropped_unknown = 0
        now_utc = datetime.now(timezone.utc)
        per_source_limit = max(2, max_items // len(urls_to_fetch) + 1)
        
        for fetch_url in urls_to_fetch:
            try:
                response = requests.get(fetch_url, headers=headers, timeout=TOOL_TIMEOUT_FETCH)
                response.raise_for_status()
                
                # ✅ 正確調用 fallback 解析邏輯
                soup = _parse_rss_with_fallback(response.content)
                
                items_found = 0
                for item in soup.find_all('item'):
                    if items_found >= per_source_limit: break
                    
                    title = item.title.text.strip() if item.title else ''
                    link = item.link.text.strip() if item.link else ''
                    pub_date = item.pubDate.text.strip() if item.pubDate else ''
                    source = item.find('source').text.strip() if item.find('source') else ''
                    
                    # 日期過濾：發布日不明或超過 RSS_MAX_AGE_DAYS 天一律丟棄，避免舊聞混入
                    pub_dt = _parse_rss_datetime(pub_date)
                    if pub_dt is None:
                        dropped_unknown += 1
                        continue
                    if pub_dt.tzinfo is None:
                        pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                    pub_dt = pub_dt.astimezone(timezone.utc)
                    age_days = (now_utc - pub_dt).total_seconds() / 86400
                    if age_days > RSS_MAX_AGE_DAYS:
                        dropped_stale += 1
                        continue
                    
                    all_items.append({
                        '標題': title,
                        '來源': source,
                        '時間': pub_date,
                        '發布日': pub_dt.strftime('%Y-%m-%d'),
                        'published_date_known': True,
                        'age_days': round(age_days, 1),
                        'is_stale': False,
                        '連結': link
                    })
                    items_found += 1
            except Exception:
                continue
        
        seen_titles = set()
        unique_items = []
        for item in all_items:
            if item['標題'] not in seen_titles:
                unique_items.append(item)
                seen_titles.add(item['標題'])
        
        all_items = unique_items[:max_items]
        if not all_items:
            return "❌ RSS 未回傳任何項目"
        
        if dropped_stale or dropped_unknown:
            log.info(
                f"[read_rss] 已過濾 {dropped_stale} 則超過 {RSS_MAX_AGE_DAYS} 天的舊聞、"
                f"{dropped_unknown} 則發布日不明的項目"
            )
            
        result = json.dumps(all_items, ensure_ascii=False, indent=2)
        result += (
            f"\n\n📌 提示：已過濾發布日不明或超過 {RSS_MAX_AGE_DAYS} 天的項目；"
            "如需細讀文章，請對連結呼叫 fetch_webpage。"
        )
        cache_put("rss", _cache_key, result)
        return result
    except Exception as e:
        return f"❌ RSS 讀取失敗：{str(e)}"

# ── 輔助函式：優化 XML/RSS 解析 ────────────────────────────────
def _parse_rss_with_fallback(content):
    """嘗試使用 lxml 解析 RSS，失敗後嘗試 html.parser"""
    for parser in ["xml", "lxml", "html.parser"]:
        try:
            soup = BeautifulSoup(content, parser)
            if soup and soup.find_all('item'):
                return soup
        except Exception:
            continue
    # 最慘的情況下，使用 html.parser 暴力解析
    return BeautifulSoup(content, "html.parser")
