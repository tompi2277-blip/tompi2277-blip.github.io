#!/usr/bin/env python3
"""
TWSE 上市公司月報 - 大盤/產業/個股本益比、殖利率、股價淨值比 下載程式
=======================================================================
目標：下載指定西元年月的 ZIP 壓縮檔（內含 .xls），並解壓縮、讀取內容。

使用方式：
    python download_twse_pe_yield.py            # 預設下載 202611（115年11月）
    python download_twse_pe_yield.py 202610     # 指定其他月份

資料來源：
    https://www.twse.com.tw/zh/trading/statistics/index04.html
    API 端點：https://www.twse.com.tw/rwd/zh/statistics/download?type=04
    下載端點：https://www.twse.com.tw/rwd/zh/statistics/count?...&url=/staticFiles/...
    實際檔案：https://www.twse.com.tw/rwd/staticFiles/inspection/inspection/04/001/{YYYYMM}_C04001.zip

依赖：requests、pandas、xlrd（讀取 .xls 需要）
"""

import os
import sys
import json
import zipfile
import requests
from pathlib import Path

# ====================== 設定區 ======================
DEFAULT_YEAR_MONTH = "202611"          # 預設：115年11月（西元 2026-11）
OUTPUT_DIR = Path("output/twse_data")   # 下載存放目錄
REPORT_TYPE = "04"                     # TWSE 報表代碼：04 = 上市公司月報
REPORT_CODE = "C04001"                 # 本益比/殖利率/股價淨值比 的檔案代碼
# ==================================================


def build_download_url(year_month: str) -> str:
    """組出 TWSE 下載連結（經過 count 統計頁 redirect 到 staticFiles）"""
    file_name = f"{year_month}_{REPORT_CODE}.zip"
    static_path = f"/staticFiles/inspection/inspection/{REPORT_TYPE}/001/{file_name}"
    count_url = (
        "https://www.twse.com.tw/rwd/zh/statistics/count"
        "?l1=上市公司月報"
        "&l2=【大盤、各產業類股及上市股票本益比、殖利率及股價淨值比】月報"
        f"&url={static_path}"
    )
    return count_url, file_name


def download_zip(year_month: str, output_dir: Path = OUTPUT_DIR) -> tuple[Path, str]:
    """
    下載指定年月的 ZIP 檔並解壓縮。

    參數:
        year_month: 西元年月，例如 "202611"
        output_dir: 儲存目錄

    回傳:
        (zip_path, xls_filename)
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    count_url, file_name = build_download_url(year_month)

    print(f"下載中：{count_url}")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    resp = requests.get(count_url, headers=headers, allow_redirects=True, timeout=60)
    resp.raise_for_status()

    # 驗證是 ZIP
    if resp.content[:4] != b'PK\x03\x04':
        raise ValueError(f"回傳非 ZIP 格式：{resp.headers.get('content-type')}，前 4 bytes: {resp.content[:4]}")

    zip_path = output_dir / file_name
    with open(zip_path, "wb") as f:
        f.write(resp.content)
    print(f"✓ ZIP 已存：{zip_path}（{len(resp.content):,} bytes）")
    print(f"  最終 URL：{resp.url}")

    # 解壓縮
    with zipfile.ZipFile(zip_path, "r") as zf:
        extracted = zf.namelist()
        zf.extractall(output_dir)
        print(f"✓ 解壓縮完成：{extracted}")

    return zip_path, extracted[0]


def load_data(year_month: str, output_dir: Path = OUTPUT_DIR) -> dict:
    """
    讀取已解壓的 .xls 檔，回傳結構化資料。

    回傳 dict:
        {
            "market": {...},       # 大盤
            "sectors": {...},      # 各產業類股
            "stocks": [...]        # 個股（list of dict）
        }
    """
    import pandas as pd

    # 找 .xls 檔
    xls_files = list(output_dir.glob("*.xls"))
    if not xls_files:
        raise FileNotFoundError(f"{output_dir} 下找不到 .xls 檔，請先執行 download_zip()")

    xls_path = xls_files[0]
    print(f"讀取：{xls_path}")

    df = pd.read_excel(xls_path, sheet_name="new", header=None, engine="xlrd")
    print(f"資料：{df.shape[0]} 列 × {df.shape[1]} 欄")

    # 結構：
    # 行 0-4: 標題區
    # 行 5:   大盤（col 5=PER, col 7=Yield, col 9=PBR）
    # 行 6-30: 產業類股
    # 行 31 起: 個股（col 0=代碼, col 1=名稱, col 3=市價, col 5=PER, col 7=Yield, col 9=PBR）

    result = {"market": {}, "sectors": {}, "stocks": []}

    # 大盤（行 5）
    row = df.iloc[5]
    result["market"] = {
        "name": str(row.iloc[0]).replace(" ", ""),
        "per": float(row.iloc[5]) if pd.notna(row.iloc[5]) else None,
        "yield": float(row.iloc[7]) if pd.notna(row.iloc[7]) else None,
        "pbr": float(row.iloc[9]) if pd.notna(row.iloc[9]) else None,
    }
    print(f"大盤：PER={result['market']['per']}, Yield={result['market']['yield']}%, PBR={result['market']['pbr']}")

    # 產業類股（行 6 起，直到遇到有代碼數值的行）
    for i in range(6, len(df)):
        name_val = df.iloc[i, 0]
        code_val = df.iloc[i, 0]
        # 產業類股名稱不含純數字代碼；個股行的 col 0 是數字代碼
        if isinstance(code_val, (int, float)) and not pd.isna(code_val):
            break  # 開始是個股區
        sector_name = str(name_val).replace(" ", "") if pd.notna(name_val) else None
        if sector_name:
            result["sectors"][sector_name] = {
                "per": float(df.iloc[i, 5]) if pd.notna(df.iloc[i, 5]) else None,
                "yield": float(df.iloc[i, 7]) if pd.notna(df.iloc[i, 7]) else None,
                "pbr": float(df.iloc[i, 9]) if pd.notna(df.iloc[i, 9]) else None,
            }

    print(f"產業類股：{len(result['sectors'])} 個類別")

    # 個股（從 break 點開始）
    stock_start = None
    for i in range(6, len(df)):
        val = df.iloc[i, 0]
        if isinstance(val, (int, float)) and not pd.isna(val):
            stock_start = i
            break

    if stock_start is not None:
        for i in range(stock_start, len(df)):
            row = df.iloc[i]
            code = int(row.iloc[0]) if pd.notna(row.iloc[0]) else None
            name = str(row.iloc[1]).strip() if pd.notna(row.iloc[1]) else ""
            price = float(row.iloc[3]) if pd.notna(row.iloc[3]) else None
            per = float(row.iloc[5]) if pd.notna(row.iloc[5]) else None
            yld = float(row.iloc[7]) if pd.notna(row.iloc[7]) else None
            pbr = float(row.iloc[9]) if pd.notna(row.iloc[9]) else None
            if code is not None:
                result["stocks"].append({
                    "code": code, "name": name, "price": price,
                    "per": per, "yield": yld, "pbr": pbr,
                })

    print(f"個股：{len(result['stocks'])} 筆")
    return result


def main():
    year_month = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_YEAR_MONTH

    print("=" * 60)
    print("TWSE 本益比 / 殖利率 / 股價淨值比 下載")
    print(f"目標月份：{year_month}")
    print("=" * 60)

    try:
        # 1. 下載 + 解壓
        zip_path, xls_name = download_zip(year_month)

        # 2. 讀取資料
        data = load_data(year_month)

        # 3. 存 JSON 摘要
        json_path = OUTPUT_DIR / f"{year_month}_summary.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        print(f"\n✓ JSON 摘要已存：{json_path}")

        print(f"\n=== 大盤 ===")
        print(f"  PER: {data['market']['per']}, Yield: {data['market']['yield']}%, PBR: {data['market']['pbr']}")
        print(f"\n=== 產業類股（前 5）===")
        for i, (k, v) in enumerate(data["sectors"].items()):
            if i >= 5:
                break
            print(f"  {k}: PER={v['per']}, Yield={v['yield']}%, PBR={v['pbr']}")
        print(f"\n=== 個股前 5 ===")
        for s in data["stocks"][:5]:
            print(f"  {s['code']} {s['name']}: 市價={s['price']}, PER={s['per']}, Yield={s['yield']}%, PBR={s['pbr']}")
        print(f"\n✅ 完成！")

    except Exception as e:
        print(f"\n❌ 失敗：{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
