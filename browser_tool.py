import os,base64,asyncio,threading
from playwright.async_api import async_playwright

from datetime import datetime
from typing import Optional

_loop: asyncio.AbstractEventLoop = None
_loop_thread: threading.Thread = None

def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop,_loop_thread
    if _loop and _loop.is_running():
        return _loop
    import sys
    if sys.platform=='win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    _loop=asyncio.new_event_loop()
    def _run():
        asyncio.set_event_loop(_loop)
        _loop.run_forever()
    _loop_thread=threading.Thread(target=_run,daemon=True)
    _loop_thread.start()
    return _loop

try:
    from logger import log
except ImportError:
    import logging
    log=logging.getLogger(__name__)

_browser=None
_playwright=None
_page=None
_browser_lock=asyncio.Lock()
_pages={}
_active_tab="main"
_SESSION_STATE_FILE=os.path.join("output","browser_session.json")
_action_history=[]

async def _ensure_browser():
    global _browser,_playwright,_page
    async with _browser_lock:
        if _browser is None or not _browser.is_connected():
            HEADLESS=True
            log.info(f"啟動 Chrome headless={HEADLESS} ...")
            _playwright=await async_playwright().start()
            _browser=await _playwright.chromium.launch(headless=HEADLESS,args=["--no-sandbox","--disable-dev-shm-usage"])
            ctx_kwargs=dict(viewport={"width":1024,"height":768},user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",locale="zh-TW",timezone_id="Asia/Taipei",extra_http_headers={"Accept-Language":"zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7"})
            if os.path.exists(_SESSION_STATE_FILE):
                ctx_kwargs["storage_state"]=_SESSION_STATE_FILE
                log.info(f"[Browser] * 已載入 session {_SESSION_STATE_FILE}")
            context=await _browser.new_context(**ctx_kwargs)
            _page=await context.new_page()
            _pages[_active_tab]=_page
            log.info("無頭 Chrome 啟動完成")
        return _pages.get(_active_tab,_page)

async def _set_site_cookies(page,url:str):
    if "ptt.cc" in url:
        await page.context.add_cookies([{"name":"over18","value":"1","domain":"www.ptt.cc","path":"/"}])
        log.info("[Browser] PTT over18 cookie 已注入")

async def _save_session():
    global _page,_pages
    try:
        page=_pages.get(_active_tab,_page)
        if page and page.context:
            os.makedirs("output",exist_ok=True)
            await page.context.storage_state(path=_SESSION_STATE_FILE)
            log.info(f"[Browser] * Session 已保存 {_SESSION_STATE_FILE}")
    except Exception as e:
        log.warning(f"[Browser] Session 保存失敗 {e}")

async def _close_browser():
    global _browser,_playwright,_page,_pages
    await _save_session()
    for p in list(_pages.values()):
        try: await p.close()
        except: pass
    _pages.clear();_page=None
    if _browser:
        try: await _browser.close()
        except: pass
        _browser=None
    if _playwright:
        try: await _playwright.stop()
        except: pass
        _playwright=None

def _save_screenshot(page_obj)->str:
    os.makedirs("output",exist_ok=True)
    ts=datetime.now().strftime("%Y%m%d_%H%M%S")
    path=f"output/browser_{ts}.jpg"
    return path

def browser_action(action:str,url:""="",selector:""="",text:""="",scroll_y:int=0,screenshot:bool=False,wait_for:""="",wait_for_text:""="",tab_id:""="",timeout:int=15000)->str:
    loop=_get_loop()
    future=asyncio.run_coroutine_threadsafe(_browser_action_async(action,url,selector,text,scroll_y,screenshot,wait_for,wait_for_text,tab_id,timeout),loop)
    return future.result(timeout=timeout/1000+10)

async def _browser_action_async(action,url,selector,text,scroll_y,screenshot,wait_for,wait_for_text,tab_id,timeout):
    global _pages,_active_tab,_action_history
    _action_history.append({"time":datetime.now().strftime("%Y-%m-%d %H:%M:%S"),"action":action,"url":url,"selector":selector,"text":text[:50],"tab_id":tab_id or _active_tab})
    if len(_action_history)>50: _action_history.pop(0)
    if action=="close":
        await _close_browser()
        return "✅ 瀏覽器已關閉 session 已自動保存"
    if action=="save_session":
        await _save_session()
        return f"✅ Session 已保存 {_SESSION_STATE_FILE}"
    if action=="list_tabs":
        if not _pages: return "目前無分頁"
        lines=[f"{'*' if tid==_active_tab else ' '} [{tid}] {p.url}" for tid,p in _pages.items()]
        return "📑 目前分頁\n"+"\n".join(lines)
    if action=="new_tab":
        page=await _ensure_browser()
        new_id=tab_id or f"tab_{len(_pages)}"
        new_page=await page.context.new_page()
        _pages[new_id]=new_page;_active_tab=new_id
        if url: await new_page.goto(url,timeout=timeout,wait_until="load");return f"✅ 新分頁 [{new_id}] 已開啟 {url}"
        return f"✅ 新分頁 [{new_id}] 已開啟 空白頁"
    if action=="switch_tab":
        target=tab_id or text
        if target not in _pages: return f"❌ 找不到分頁 [{target}] 可用 {list(_pages.keys())}"
        _active_tab=target; p=_pages[_active_tab]
        return f"✅ 已切換到分頁 [{_active_tab}] {p.url}"
    if action=="close_tab":
        target=tab_id or text or _active_tab
        if target not in _pages: return f"❌ 找不到分頁 [{target}]"
        await _pages[target].close(); del _pages[target]
        if _active_tab==target: _active_tab=next(iter(_pages),"main")
        return f"✅ 分頁 [{target}] 已關閉 目前作用中 [{_active_tab}]"
    page=await _ensure_browser()
    try:
        if action=="goto":
            if not url: return "❌ goto 需要提供 url 參數"
            log.info(f"[Browser] goto: {url}")
            await _set_site_cookies(page,url)
            await page.goto(url,timeout=timeout,wait_until="load")
            if wait_for:
                try: await page.wait_for_selector(wait_for,timeout=5000)
                except: pass
            if wait_for_text:
                try: await page.wait_for_function(f"document.body.innerText.includes({repr(wait_for_text)})",timeout=8000)
                except: pass
            res=f"✅ 已前往 {url}\n目前標題 {await page.title()}"
            if screenshot:
                path=_save_screenshot(page); await page.screenshot(path=path,full_page=False,type="jpeg",quality=75); res+=f"\n截圖 {path}"
            return res
        if action=="click":
            if not selector: return "❌ click 需要提供 selector 參數"
            log.info(f"[Browser] click: {selector}")
            try: await page.click(selector,timeout=timeout)
            except: await page.get_by_text(selector).first.click(timeout=timeout)
            await page.wait_for_load_state("domcontentloaded")
            res=f"✅ 已點擊 {selector}\n目前網址 {page.url}"
            if screenshot:
                path=_save_screenshot(page); await page.screenshot(path=path,type="jpeg",quality=75); res+=f"\n截圖 {path}"
            return res
        if action=="fill":
            if not selector or not text: return "❌ fill 需要 selector 和 text 參數"
            log.info(f"[Browser] fill: {selector} = {text[:30]}")
            await page.fill(selector,text,timeout=timeout)
            path=_save_screenshot(page); await page.screenshot(path=path,type="jpeg",quality=75)
            return f"✅ 已填入 {text[:50]}{'...' if len(text)>50 else ''}\n📸 填入後截圖 {path} 請用 read_image 確認填入是否正確"
        if action=="press":
            key=text or "Enter"
            log.info(f"[Browser] press: {key}")
            if selector: await page.press(selector,key)
            else: await page.keyboard.press(key)
            await page.wait_for_load_state("domcontentloaded")
            return f"✅ 已按鍵 {key}\n目前網址 {page.url}"
        if action=="scroll":
            if scroll_y==0 and not text:
                prev=0; rounds=0
                while rounds<10:
                    cur=await page.evaluate("document.body.scrollHeight")
                    if cur==prev: break
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(800)
                    prev=cur; rounds+=1
                res=f"✅ 已捲動到底部 {rounds} 次"
            elif text=="top":
                await page.evaluate("window.scrollTo(0, 0)"); res="✅ 已捲回頂部"
            else:
                await page.evaluate(f"window.scrollTo(0, {scroll_y})"); res=f"✅ 已捲動到 Y={scroll_y}"
            if screenshot:
                path=_save_screenshot(page); await page.screenshot(path=path,type="jpeg",quality=75); res+=f"\n截圖 {path}"
            return res
        if action=="get_text":
            log.info(f"[Browser] get_text: {page.url}")
            if selector:
                el=page.locator(selector)
                cnt=await el.count()
                if cnt==0: content=f"⚠️ 找不到元素 {selector}"
                elif cnt==1: content=await el.inner_text(timeout=timeout)
                else:
                    texts=await el.all_inner_texts()
                    content=" 找到 {cnt} 個元素 合併輸出 \n"+"\n".join(f"• {t.strip()}" for t in texts if t.strip())
            else:
                content=await page.inner_text("body")
            if len(content)>3000: content=content[:3000]+f"\n\n...(共 {len(content)} 字 已截斷至 3000 字)"
            path=_save_screenshot(page); await page.screenshot(path=path,type="jpeg",quality=75)
            return f"📄 [{page.url}]\n\n{content}\n\n📸 頁面截圖 {path} 請用 read_image 確認內容是否完整渲染"
        if action=="screenshot":
            path=_save_screenshot(page)
            full=text.lower()=="full"
            await page.screenshot(path=path,full_page=full,type="jpeg",quality=75)
            return f"✅ 截圖已存 {path}\n目前網址 {page.url}\n目前標題 {await page.title()}"
        if action=="get_url":
            return f"目前網址 {page.url}\n標題 {await page.title()}\n作用分頁 [{_active_tab}]"
        if action=="get_history":
            if not _action_history: return " 目前無操作歷史"
            lines=[f"[{r['time']}] {r['action']} | tab={r['tab_id']} | url={r['url']} | sel={r['selector']} | text={r['text']}" for r in _action_history[-20:]]
            return "📋 操作歷史 最近 20 筆 \n"+"\n".join(lines)
        return f"❌ 不支援的 action {action}"
    except Exception as e:
        err=str(e); log.error(f"[Browser] 操作失敗 [{action}] {err}")
        try:
            path=_save_screenshot(page); await page.screenshot(path=path,type="jpeg",quality=75)
            return f"❌ 操作失敗 {action} {err}\n失敗截圖 {path}"
        except:
            return f"❌ 操作失敗 {action} {err}"

BROWSER_TOOLS_MAP={"browser_action":browser_action}
BROWSER_TOOLS_SCHEMA=[{"type":"function","function":{"name":"browser_action","description":"控制真實 Chrome 瀏覽器執行操作。支援 goto、click、fill、press、scroll、get_text、screenshot、get_url、new_tab、switch_tab、close_tab、list_tabs、save_session、get_history、close。","parameters":{"type":"object","properties":{"action":{"type":"string","enum":["goto","click","fill","press","scroll","get_text","screenshot","get_url","new_tab","switch_tab","close_tab","list_tabs","save_session","get_history","close"],"description":"操作類型"},"url":{"type":"string","description":"目標網址"},"selector":{"type":"string","description":"CSS 選擇器或文字"},"text":{"type":"string","description":"填入文字或按鍵名稱"},"scroll_y":{"type":"integer","description":"捲動 Y 座標"},"screenshot":{"type":"boolean","description":"是否額外截圖"},"wait_for":{"type":"string","description":"等待 CSS 選擇器"},"wait_for_text":{"type":"string","description":"等待文字出現"},"tab_id":{"type":"string","description":"分頁 ID"},"timeout":{"type":"integer","description":"逾時毫秒"}},"required":["action"]}}}]
