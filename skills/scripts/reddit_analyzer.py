#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Reddit Economic/Tech Discussion Analyzer
Fetches recent posts from finance/tech subreddits, filters by keywords,
and outputs statistics for economic/tech sentiment analysis.

Designed for reliable execution in this agent environment.
Outputs: 
- Console summary (keyword hits, top posts)
- Raw data JSON: output/reddit_recent.json
"""

import json
from datetime import datetime, timezone, timedelta
try:
    from curl_cffi import requests  # Preferred for Reddit JSON access
except ImportError:
    # Fallback only if curl_cffi unavailable (should not happen in this env)
    import requests

# ===== CONFIGURATION =====
SUBREDDITS = [
    'economy', 'unemployment', 'inflation', 'FedNews',
    'technology', 'stocks', 'investing', 'wallstreetbets',
    'StockMarket', 'Daytrading', 'algotrading', 'quant',
    'ValueInvesting', 'SecurityAnalysis', 'options',
    'pennystocks', 'cryptocurrency', 'Bitcoin', 'etf'
]

KEYWORD_GROUPS = {
    'economy': ['economy', 'economic', 'recession', 'gdp', 'growth', 'stimulus', 'deficit', 'debt'],
    'unemployment': ['unemployment', 'job', 'jobs', 'layoff', 'hiring', 'workforce', 'employment', 'payroll'],
    'inflation': ['inflation', 'cpi', 'pce', 'price', 'cost', 'gas', 'oil', 'food'],
    'interest': ['interest rate', 'rates', 'fed', 'federal reserve', 'powell', 'hike', 'cut', 'tightening', 'easing'],
    'tech': ['technology', 'tech', 'ai', 'semiconductor', 'chip', 'nvidia', 'amd', 'apple', 'microsoft', 'google', 'software', 'hardware']
}

DAYS_BACK = 2
POST_LIMIT_PER_SUB = 100  # Max posts to fetch per subreddit
OUTPUT_JSON = 'output/reddit_recent.json'
# =========================


def fetch_reddit_json(subreddit, limit=POST_LIMIT_PER_SUB):
    """Fetch new posts from a subreddit via .json endpoint"""
    url = f"https://www.reddit.com/r/{subreddit}/new.json?limit={limit}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.5",
        "Referer": "https://www.google.com/",
    }
    try:
        resp = requests.get(url, headers=headers, impersonate="chrome", timeout=10)
        if resp.status_code != 200:
            print(f"[WARN] r/{subreddit}: HTTP {resp.status_code}")
            return []
        data = resp.json()
        posts = []
        for child in data.get('data', {}).get('children', []):
            p = child.get('data', {})
            created_dt = datetime.fromtimestamp(p.get('created_utc', 0), tz=timezone.utc)
            posts.append({
                'title': p.get('title', ''),
                'selftext': p.get('selftext', ''),
                'score': p.get('score', 0),
                'num_comments': p.get('num_comments', 0),
                'url': f"https://www.reddit.com{p.get('permalink', '')}",
                'subreddit': subreddit,
                'created_dt': created_dt.isoformat(),
                'created_utc': p.get('created_utc', 0)
            })
        return posts
    except Exception as e:
        print(f"[ERROR] r/{subreddit}: {str(e)}")
        return []


def main():
    print(f"Fetching Reddit posts from last {DAYS_BACK} day(s)...")
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)
    
    all_posts = []
    for sub in SUBREDDITS:
        posts = fetch_reddit_json(sub)
        recent = [p for p in posts if datetime.fromisoformat(p['created_dt'].replace('Z', '+00:00')) >= cutoff]
        all_posts.extend(recent)
        print(f"  r/{sub}: {len(recent)} recent posts")
    
    print(f"\nTotal recent posts: {len(all_posts)}")
    
    # Keyword matching
    kw_counts = {group: 0 for group in KEYWORD_GROUPS}
    for post in all_posts:
        text = (post['title'] + ' ' + post.get('selftext', '')).lower()
        for group, keywords in KEYWORD_GROUPS.items():
            if any(kw in text for kw in keywords):
                kw_counts[group] += 1
    
    print("\n=== KEYWORD HIT COUNTS ===")
    for group, count in kw_counts.items():
        print(f"{group.upper():<12}: {count}")
    
    # Top posts by score
    top_posts = sorted(all_posts, key=lambda x: x['score'], reverse=True)[:10]
    print("\n=== TOP 10 POSTS BY SCORE ===")
    for i, post in enumerate(top_posts, 1):
        print(f"{i:2d}. [{post['subreddit']}] {post['score']:>5} pts | {post['num_comments']:>3} cmts")
        print(f"    {post['title']}")
        print(f"    {post['url']}\n")
    
    # Save raw data
    try:
        with open(OUTPUT_JSON, 'w', encoding='utf-8') as f:
            json.dump(all_posts, f, ensure_ascii=False, indent=2)
        print(f"[INFO] Raw data saved to {OUTPUT_JSON}")
    except Exception as e:
        print(f"[ERROR] Failed to save JSON: {str(e)}")


if __name__ == '__main__':
    main()