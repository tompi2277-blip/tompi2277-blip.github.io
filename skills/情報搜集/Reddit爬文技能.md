---
name: Reddit 爬文技能 v3.1
description: 高效率、無 API 的 Reddit 社群討論抓取。支援 JSON 數據介面與 browser_action。
changelog:
- 'v3.0: 優化爬蟲效率，改用 Reddit JSON 數據介面'
license: MIT
compatibility:
- opencode>=1.0
allowed-tools:
- read
- write
- bash
- web_search
- fetch_webpage
- read_rss
- file_manager
- save_memory
- load_memory
metadata:
  version: '1.0'
version: '1.0'
---


# 🕸️ Reddit 爬文技能 V3.0 (Reddit Crawler Skill - High Efficiency & No API)

## 📋 技能概述
本技能專為**高效率、無 API、符合安全規範**的環境設計。捨棄資源消耗高的 Selenium，改用 Reddit 原生支援的 JSON 數據介面以及系統內建的 `browser_action` 工具。

---

## 🤝 多技能協作規範
當本技能與其他技能（如新聞搜尋）同時注入時，請遵循以下原則：

### 協作模式
- **角色**：本技能負責 Reddit 社群數據蒐集
- **資料共享**：搜尋結果視為「公共資料池」，供其他技能取用
- **去重原則**：若其他技能已執行相同 subreddit 搜尋，直接取用結果

### 執行前檢查
1. 檢查是否有其他技能已執行 Reddit 搜尋
2. 若有 → 直接取用已有結果
3. 若無 → 執行搜尋並將結果加入公共資料池

---

## 🔍 適用場景
- Reddit 社群討論快速抓取（免登入、免 API）
- 特定 subreddit 熱門內容監控
- 關鍵字輿情分析
- 自動化報告資料來源

---

## 🛠️ 核心功能模組

### 1. **Reddit JSON 數據介面 (推薦方案 - 最快)**
Reddit 絕大多數頁面只要在網址後方加上 `.json` 即可獲取結構化數據。
使用系統授權的 `curl_cffi` 模組，可以輕鬆繞過基本的反爬蟲檢測。

```python
from curl_cffi import requests
import json

def get_reddit_posts(subreddit, limit=10):
    # 使用 .json 結尾獲取數據
    url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit={limit}"
    
    # 必須設置完整 Headers，否則會被 Reddit 403 阻擋
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.5",
        "Referer": "https://www.google.com/",
    }
    
    # 提示：若 www.reddit.com 失敗，可嘗試改用 old.reddit.com
    response = requests.get(url, headers=headers, impersonate="chrome")
    
    if response.status_code == 200:
        data = response.json()
        posts = []
        for post in data['data']['children']:
            p = post['data']
            posts.append({
                "title": p['title'],
                "author": p['author'],
                "score": p['score'],
                "url": f"https://www.reddit.com{p['permalink']}",
                "num_comments": p['num_comments']
            })
        return posts
    elif response.status_code == 403:
        print(f"抓取失敗，狀態碼：403 (Forbidden)。這通常是 Reddit 的反爬蟲機制。")
        print(f"建議：1. 檢查 User-Agent。2. 嘗試改用 old.reddit.com 網址。3. 改用系統內建的 browser_action 工具。")
        return []
    else:
        print(f"抓取失敗，狀態碼：{response.status_code}")
        return []

# 執行抓取
results = get_reddit_posts("StockMarket", limit=5)
for r in results:
    print(f"[{r['score']}] {r['title']} - {r['url']}")
```

**優點**：極速、低資源消耗、數據精準、無需瀏覽器。  
**限制**：僅限公開內容，無法處理需要複雜互動的頁面。

---

### 2. **內建瀏覽器自動化 (互動方案)**
若頁面需要捲動、點擊或處理 JavaScript 渲染，**禁止匯入 selenium**，請直接呼叫系統工具 `browser_action`。

**操作步驟：**
1. 呼叫 `browser_action` 並傳入 `action="navigate"`, `url="https://www.reddit.com/r/..."`
2. 使用 `action="screenshot"` 或 `action="get_content"` 獲取頁面資訊。
3. 若需抓取特定元素，可配合 `action="click"` 或 `action="type"`。

---

### 3. **RSS Feed 監控 (訂閱方案)**
適用於追蹤最新動態，配合系統內建的 `read_rss` 工具。
URL 格式：`https://www.reddit.com/r/{subreddit}/.rss`

---

## 📊 資料處理規範

### **解析 Reddit JSON**
從 `.json` 介面獲取的數據包含豐富欄位：
- `ups`: 正評數
- `selftext`: 文章內文
- `created_utc`: 建立時間戳
- `over_18`: 是否為限制級內容

---

## 🚀 執行流程建議

1. **優先嘗試 JSON 方案**：速度最快，適合批次抓取標題與連結。
2. **需要全文/評論時**：可以嘗試單篇帖子的 `.json` 連結，例如 `https://www.reddit.com/r/.../comments/.../.json`。
3. **遇到阻擋或需截圖時**：切換使用 `browser_action` 工具。

---

## ⚠️ 安全與合規性 (Security & Compliance)

1. **禁止匯入 Selenium/Playwright**：系統已內建高效工具，自行匯入會觸發 `🛡️ 安全警報`。
2. **尊重 Robots.txt**：不要過於頻繁地發送請求（建議間隔 2-5 秒）。
3. **User-Agent**：使用 `curl_cffi` 時務必模仿真實瀏覽器。

---

## 📌 使用自訂腳本 (skills/scripts/reddit_analyzer.py)
若您已將 `reddit_analyzer.py` 放置於 `skills/scripts/` 目錄下，可直接透過系統工具執行：

```
run_python_file({
  "filepath": "skills/scripts/reddit_analyzer.py"
})
```

該腳本會：
- 抓取最近兩天內的 Reddit 貼文（依設定的 subreddit 列表）
- 依關鍵字群組（經濟、失業、通膨、利率/FED、科技類股）統計命中次數
- 輸出前 10 高分貼文
- 將原始資料寫入 `output/reddit_recent.json`
執行完成後，您可直接讀取該 JSON 檔案進行後續分析。

---

## 🔄 更新日誌

| 版本 | 日期 | 變更內容 |
|------|------|----------|
| V3.0 | 2026-04-27 | **重大更新**：移除 Selenium，全面改用 JSON API 與內建工具，解決安全警報問題。 |
| V2.1 | 2026-04-27 | 移除 API 依賴，專注瀏覽器抓取。 |
| V1.0 | 2026-04-15 | 初始版本。 |
| V3.1 | 2026-05-04 | 新增使用說明：如何呼叫 skills/scripts/reddit_analyzer.py 腳本進行自動化 Reddit 經濟／科技討論分析。 |
