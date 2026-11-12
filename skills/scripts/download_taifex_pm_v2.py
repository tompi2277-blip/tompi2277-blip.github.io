import os
import re
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# ---------- 設定 ----------
URL = "https://www.taifex.com.tw/cht/3/futPrevious30DaysSalesData"
SAVE_DIR = Path("output")          # 下載存放資料夾（專案相對路徑）
SAVE_DIR.mkdir(exist_ok=True)

# 想下載哪一種： "rpt" / "csv" / "both"
DOWNLOAD_TYPE = "both"

# 同時下載幾個檔案（建議 3~5，太高可能被擋）
MAX_WORKERS = 4
# --------------------------

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def get_download_links():
    r = requests.get(URL, headers=headers, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    links = {"rpt": [], "csv": []}

    for inp in soup.select('input[onclick*="Daily_"]'):
        onclick = inp.get("onclick", "")
        # 抓出網址
        m = re.search(r"window\.open\('([^']+)'\)", onclick)
        if not m:
            continue
        url = m.group(1)

        if "/Dailydownload/Dailydownload/" in url:      # RPT
            links["rpt"].append(url)
        elif "/DailydownloadCSV/" in url:               # CSV
            links["csv"].append(url)

    # 去重並排序（新到舊）
    for k in links:
        links[k] = sorted(set(links[k]), reverse=True)

    return links

def download_one(url: str, save_dir: Path):
    filename = url.split("/")[-1]
    filepath = save_dir / filename

    if filepath.exists() and filepath.stat().st_size > 1000:
        return f"已存在，跳過：{filename}"

    try:
        with requests.get(url, headers=headers, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(filepath, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
        return f"完成：{filename}"
    except Exception as e:
        return f"失敗：{filename} → {e}"

def main():
    print("正在解析網頁連結...")
    links = get_download_links()

    targets = []
    if DOWNLOAD_TYPE in ("rpt", "both"):
        targets.extend(links["rpt"])
    if DOWNLOAD_TYPE in ("csv", "both"):
        targets.extend(links["csv"])

    print(f"共找到 {len(targets)} 個檔案（RPT: {len(links['rpt'])}, CSV: {len(links['csv'])})")
    if not targets:
        print("沒有找到任何下載連結，請檢查網頁是否有變動。")
        return

    print("開始下載...")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(download_one, url, SAVE_DIR): url for url in targets}
        for f in as_completed(futures):
            print(f.result())

    print(f"\n全部完成！檔案存放在：{SAVE_DIR.resolve()}")

if __name__ == "__main__":
    main()
