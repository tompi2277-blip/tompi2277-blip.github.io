#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TAIFEX 期貨成交資料動態下載腳本 (自動解析網頁)
自動爬取期交所前 30 個交易日網頁，動態解析並僅下載「下午 (PM)」的 Daily zip 檔案。
起始日期自動設為網頁查詢到的最舊日期。
"""

import os
import re
import requests
from bs4 import BeautifulSoup

# 設定
TARGET_URL = "https://www.taifex.com.tw/cht/3/futPrevious30DaysSalesData"
BASE_DOWNLOAD_URL = "https://www.taifex.com.tw/file/taifex/Dailydownload/Dailydownload/Daily_{}.zip"
OUTPUT_DIR = "output"

def get_pm_dates_dynamically():
    """
    動態解析期交所網頁，獲取前 30 個交易日的下午 (PM) 日期清單
    """
    pm_dates = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    try:
        response = requests.get(TARGET_URL, headers=headers, timeout=30)
        if response.status_code != 200:
            print(f"[Error] 無法讀取期交所網頁，HTTP 狀態碼: {response.status_code}")
            return pm_dates
        
        soup = BeautifulSoup(response.text, 'html.parser')
        
        # 尋找網頁中的表格行 (tr)
        rows = soup.find_all('tr')
        for row in rows:
            cells = row.find_all('td')
            if len(cells) >= 2:  # 確保至少有時間和日期欄位
                # cells[0] = 時間欄位 (例如: 2026/06/12 PM 04:44:31)
                # cells[1] = 日期欄位 (例如: 2026/06/12)
                time_text = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                
                # 從時間欄位中檢查是否為 PM
                if "PM" in time_text.upper():
                    # 格式化日期為 YYYY_MM_DD
                    date_match = re.search(r'(\d{4})/(\d{2})/(\d{2})', date_text)
                    if date_match:
                        formatted_date = f"{date_match.group(1)}_{date_match.group(2)}_{date_match.group(3)}"
                        if formatted_date not in pm_dates:
                            pm_dates.append(formatted_date)
                            
        print(f"[Info] 成功動態獲取 {len(pm_dates)} 個下午(PM)交易日。")
    except Exception as e:
        print(f"[Exception] 解析網頁失敗: {e}")
        
    return pm_dates

def download_pm_files():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    
    # 動態獲取日期
    pm_dates = get_pm_dates_dynamically()
    if not pm_dates:
        print("[Warning] 未獲取到任何交易日，請檢查網路或網頁結構。")
        return
    
    # 動態取得起始日期：取最舊的日期（清單最後一筆）
    start_date = pm_dates[-1]
    print(f"[Info] 起始日期（最舊）：{start_date}")
    
    for ds in pm_dates:
        url = BASE_DOWNLOAD_URL.format(ds)
        fname = f"Daily_{ds}.zip"
        out_path = os.path.join(OUTPUT_DIR, fname)
        
        # 排除早於最舊日期的檔案
        if ds < start_date:
            print(f"[skip] {fname} (早於起始日期 {start_date})")
            continue
            
        if os.path.exists(out_path):
            print(f"[skip] {fname} (已存在)")
            continue
            
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 200:
                with open(out_path, 'wb') as f:
                    f.write(r.content)
                print(f"[ok] {fname} ({len(r.content):,} bytes)")
            else:
                print(f"[fail] {fname} HTTP {r.status_code}")
        except Exception as e:
            print(f"[error] {fname}: {e}")

if __name__ == "__main__":
    download_pm_files()