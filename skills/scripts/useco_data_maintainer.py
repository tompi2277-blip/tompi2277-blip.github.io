#!/usr/bin/env python3
"""
USECO_DATA 經濟數據自動維護腳本 (嚴格區分週/日頻規則版)
專案版：移除 Colab 依賴，改用相對路徑與環境變數
"""

import os
import sys
import subprocess
import requests
import pandas as pd
import yfinance as yf
import re
import calendar
from datetime import datetime, timedelta
from lxml import etree
from tvDatafeed import TvDatafeed, Interval
from fredapi import Fred

# ============================================================
# 1. 參數與環境設定
# ============================================================
# 專案根目錄 = 此腳本所在目錄的上兩層 (skills/scripts/ -> 專案根目錄)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXCEL_PATH = os.path.join(PROJECT_ROOT, "output", "ResDATA", "USECO_DATA.xlsx")

# FRED API Key - 建議從環境變數讀取，預設值為原腳本內建
FRED_API_KEY = os.getenv("FRED_API_KEY", "dddda6819bc0dff72bf479b517ed526d")

now = datetime.now()
current_ym = now.strftime('%Y-%m')
print(f"✅ 腳本執行月份：{current_ym}")
print(f"📁 專案根目錄：{PROJECT_ROOT}")
print(f"📄 目標 Excel：{EXCEL_PATH}")

# 取得「最近一個已收盤交易日」作為無明確日期資料源的保守 as_of
def last_us_close_date():
    """回傳美股最近一個已收盤交易日（不含今天，若今天尚未收盤）。"""
    today = pd.Timestamp.now().normalize()
    try:
        df = yf.download("^GSPC", period="7d", progress=False, auto_adjust=True)
        if not df.empty:
            idx = df.index[-1]
            if hasattr(idx, "tzinfo") and idx.tzinfo is not None:
                idx = idx.tz_convert(None)
            return pd.Timestamp(idx).normalize()
    except Exception:
        pass
    # fallback：今天若為週末則往前推
    d = today
    while d.weekday() >= 5:
        d -= pd.Timedelta(days=1)
    return d

RECENT_CLOSE = last_us_close_date()
print(f"✅ 最近已收盤交易日 (as_of fallback)：{RECENT_CLOSE.date()}")

# ============================================================
# 2. Treasury 殖利率
# ============================================================
def fetch_treasury_yields():
    url = "https://home.treasury.gov/sites/default/files/interest-rates/yield.xml"
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        parser = etree.XMLParser(recover=True)
        root = etree.fromstring(r.content, parser=parser)
        date_nodes = root.xpath('//*[local-name()="G_NEW_DATE"]')
        latest_date, latest_node = None, None
        for node in date_nodes:
            date_text = node.xpath('.//*[local-name()="BID_CURVE_DATE"]/text()')
            if date_text:
                try:
                    node_date = datetime.strptime(date_text[0].strip(), "%d-%b-%y")
                    if latest_date is None or node_date > latest_date:
                        latest_date, latest_node = node_date, node
                except ValueError:
                    continue
        if latest_node is not None:
            yields = {}
            tags = {
                "BC_3MONTH": "DGS3MO",
                "BC_1YEAR": "DGS1",
                "BC_2YEAR": "DGS2",
                "BC_5YEAR": "DGS5",
                "BC_10YEAR": "DGS10",
                "BC_30YEAR": "DGS30"
            }
            for xml_tag, col_name in tags.items():
                data_text = latest_node.xpath(f'.//*[local-name()="{xml_tag}"]/text()')
                yields[col_name] = float(data_text[0].strip()) if data_text else None
            return {"as_of": pd.Timestamp(latest_date), "yields": yields}
    except Exception as e:
        print(f"❌ Treasury 失敗: {e}")
    return {}

# ============================================================
# 3. Yahoo 高頻數據
# ============================================================
def fetch_yahoo_data():
    tickers = {
        "DXY": "DX-Y.NYB",
        "SPX": "^GSPC",
        "GOLDS": "GC=F",
        "WTI": "CL=F"
    }
    results = {}
    for name, ticker in tickers.items():
        try:
            df = yf.download(ticker, period="5d", progress=False, auto_adjust=True)
            if not df.empty:
                idx = df.index[-1]
                if hasattr(idx, "tzinfo") and idx.tzinfo is not None:
                    idx = idx.tz_convert(None)
                results[name] = {
                    "value": float(df['Close'].iloc[-1].item()),
                    "as_of": pd.Timestamp(idx).normalize(),
                }
            else:
                results[name] = None
        except Exception as e:
            print(f"⚠️ Yahoo {name} 失敗: {e}")
            results[name] = None
    return results

# ============================================================
# 4. BCOM 指數
# ============================================================
def fetch_bcom_data():
    # 第 1 層：tvdatafeed (BBG:BCOM)
    try:
        tv = TvDatafeed()
        df = tv.get_hist(symbol='BCOM', exchange='BBG',
                         interval=Interval.in_daily, n_bars=5)
        if df is not None and not df.empty:
            val = float(df['close'].iloc[-1])
            as_of = pd.Timestamp(df.index[-1]).normalize()
            print(f"✅ BCOM 來源: tvdatafeed (BBG:BCOM) = {val} @ {as_of.date()}")
            return {"value": val, "as_of": as_of}
    except Exception as e:
        print(f"⚠️ BCOM tvdatafeed 失敗: {e}")

    # 第 2 層：YCharts (^BC) 網頁解析
    try:
        url = "https://ycharts.com/indices/%5EBC"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36"
        }
        r = requests.get(url, headers=headers, timeout=20)
        r.raise_for_status()
        html = r.text

        # 策略 A（主）
        match = re.search(
            r'\(\^BC\)\s*</h1>\s*'
            r'.{0,500}?'
            r'(?<![\d.])([0-9]{2,4}\.[0-9]{2})'
            r'\s+[-+]?[0-9]+\.[0-9]{2}\s*'
            r'\([-+]?[0-9]+\.[0-9]{2}%\)',
            html, re.DOTALL
        )
        if match:
            val = float(match.group(1))
            as_of = RECENT_CLOSE
            print(f"✅ BCOM 來源: YCharts (^BC) = {val} @ {as_of.date()} (fallback as_of)")
            return {"value": val, "as_of": as_of}

        # 策略 B（備援）
        match_alt = re.search(
            r'(?<![\d.])'
            r'([1-9][0-9]{2}\.[0-9]{2})'
            r'\s+[-+]?[0-9]+\.[0-9]{2}\s*'
            r'\([-+]?[0-9]+\.[0-9]{2}%\)',
            html
        )
        if match_alt:
            val = float(match_alt.group(1))
            as_of = RECENT_CLOSE
            print(f"✅ BCOM 來源: YCharts (^BC) [備援regex] = {val} @ {as_of.date()} (fallback as_of)")
            return {"value": val, "as_of": as_of}

        print("⚠️ BCOM YCharts: 頁面抓到但 regex 沒匹配到數字")
    except Exception as e:
        print(f"⚠️ BCOM YCharts 失敗: {e}")

    print("❌ BCOM 全部來源失敗，當月留空")
    return None

# ============================================================
# 4.5 ISM 採購經理人指數
# ============================================================
def fetch_ism_pmi():
    url = "https://ycharts.com/indicators/us_pmi"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        match = re.search(r'([0-9]{2}\.[0-9]{2})\s+for\s+([A-Za-z]+\s+[0-9]{4})', r.text)
        if match:
            val = float(match.group(1))
            try:
                as_of = pd.Timestamp(datetime.strptime(match.group(2), "%B %Y"))
                as_of = as_of + pd.offsets.MonthEnd(0)
            except Exception:
                as_of = RECENT_CLOSE
            return {"value": val, "as_of": as_of}
        match_alt = re.search(r'Last Value.*?([0-9]{2}\.[0-9]{2})', r.text, re.DOTALL)
        if match_alt:
            return {"value": float(match_alt.group(1)), "as_of": RECENT_CLOSE}
    except Exception as e:
        print(f"⚠️ ISM PMI 失敗: {e}")
    return None

# ============================================================
# 5. V-Lab GJR-GARCH 波動率
# ============================================================
def fetch_vlab_volatility():
    url = "https://vlab.stern.nyu.edu/zh/volatility/VOL.SPX%3AIND-R.GJR-GARCH"
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        match = re.search(r'([0-9]{2}\.[0-9]{2})%', r.text)
        if match:
            return {"value": float(match.group(1)) / 100.0, "as_of": RECENT_CLOSE}
    except Exception as e:
        print(f"⚠️ V-Lab 失敗: {e}")
    return None

# ============================================================
# 6. FRED 宏觀數據 (嚴格區分月/週/日頻率)
# ============================================================
def fetch_fred_recent_data():
    fred = Fred(api_key=FRED_API_KEY)
    start_date = (now - pd.DateOffset(months=15)).strftime('%Y-%m-%d')
    results = {}

    FRED_MONTHLY = [
        "UMCSENT", "TOTALSL", "BUSLOANS", "PERMIT", "INDPRO", "AMTMNO",
        "CMRMTSPL", "UNRATE", "AHETPI", "PAYEMS", "W875RX1", "CLF16OV",
        "WPSFD49207", "CPIAUCSL", "CPILFESL", "CPIENGSL", "CUSR0000SAH1",
        "PCEPI", "PCEPILFE", "M2SL", "M1SL", "USALOLITOAASTSAM", "USREC",
        "SAHMREALTIME"
    ]

    FRED_WEEKLY = ["ICSA", "CCSA", "MORTGAGE30US"]
    FRED_DAILY = ["DFEDTARU", "BAA"]

    # 1. 月頻：嚴格限制只取最近 6 筆
    for ticker in FRED_MONTHLY:
        try:
            s = fred.get_series(ticker, observation_start=start_date).dropna()
            if not s.empty:
                for date, val in s.tail(6).items():
                    results[(ticker, date.strftime('%Y-%m'))] = val
        except Exception as e:
            print(f"⚠️ FRED {ticker} 失敗: {e}")

    # 2. 週頻：更新近 12 個月，且「若當月有數據」也更新當月
    for ticker in FRED_WEEKLY:
        try:
            s = fred.get_series(ticker, observation_start=start_date).dropna()
            if not s.empty:
                s_monthly = s.resample('ME').last()
                for date, val in s_monthly.items():
                    ym = date.strftime('%Y-%m')
                    if ym < current_ym or (ym == current_ym and s.index[-1].strftime('%Y-%m') == current_ym):
                        results[(ticker, ym)] = val
        except Exception as e:
            print(f"⚠️ FRED {ticker} 失敗: {e}")

    # 3. 日頻：改以「該月已過完」為邊界
    month_start = pd.Timestamp.now().normalize().replace(day=1)
    for ticker in FRED_DAILY:
        try:
            s = fred.get_series(ticker, observation_start=start_date).dropna()
            if not s.empty:
                s_monthly = s.resample('ME').last()
                for date, val in s_monthly.items():
                    if date < month_start:
                        results[(ticker, date.strftime('%Y-%m'))] = val
        except Exception as e:
            print(f"⚠️ FRED {ticker} 失敗: {e}")

    return results

# ============================================================
# 7. 更新 Excel 檔案
# ============================================================
def update_excel():
    if not os.path.exists(EXCEL_PATH):
        print(f"❌ 找不到檔案: {EXCEL_PATH}")
        return

    try:
        xls = pd.ExcelFile(EXCEL_PATH)
        target_sheet = xls.sheet_names[0]
        df = pd.read_excel(EXCEL_PATH, header=None, sheet_name=target_sheet)

        ticker_row = [str(t).strip() for t in df.iloc[0].tolist()]

        try:
            date_col_idx = ticker_row.index("DATE")
        except ValueError:
            date_col_idx = 0

        date_row_map = {}
        for idx, row_date in df.iloc[2:, date_col_idx].items():
            if pd.notna(row_date):
                dt = pd.to_datetime(row_date)
                date_row_map[dt.strftime('%Y-%m')] = idx

        # 依「目標月份」定位或新增列
        def get_or_create_row(target_ym):
            if target_ym in date_row_map:
                return date_row_map[target_ym]
            y, m = map(int, target_ym.split('-'))
            last_idx = df.iloc[:, date_col_idx].last_valid_index()
            new_idx = (last_idx + 1) if last_idx is not None else 3
            _, last_day = calendar.monthrange(y, m)
            df.iloc[new_idx, date_col_idx] = pd.Timestamp(year=y, month=m, day=last_day)
            date_row_map[target_ym] = new_idx
            print(f"📅 新增列 {new_idx} ({target_ym})")
            return new_idx

        # === 階段一：FRED 歷史增量更新 ===
        print("\n--- 📈 正在執行 FRED 歷史增量更新 ---")
        fred_recent = fetch_fred_recent_data()
        update_count = 0

        for (ticker, ym), value in fred_recent.items():
            if ticker in ticker_row and ym in date_row_map:
                col_idx = ticker_row.index(ticker)
                row_idx = date_row_map[ym]
                df.iloc[row_idx, col_idx] = value
                update_count += 1
        print(f"✅ 已更新 {update_count} 筆歷史數據點")

        # === 階段二：即時數據（改用各資料 as_of 月份定位列） ===
        print("\n--- 🚀 正在更新即時數據（as-of 驅動） ---")
        update_items = []  # (ticker_col, value, as_of)

        treasury = fetch_treasury_yields()
        if treasury:
            for col, val in treasury["yields"].items():
                if val is not None:
                    update_items.append((col, float(val), treasury["as_of"]))

        yahoo_data = fetch_yahoo_data()
        yahoo_map = {
            "DXY": "DXY Index",
            "SPX": "SPX Index",
            "GOLDS": "GOLDS Comdty",
            "WTI": "MCOILWTICO",
        }
        for key, col in yahoo_map.items():
            item = yahoo_data.get(key)
            if item and item.get("value") is not None:
                update_items.append((col, item["value"], item["as_of"]))

        bcom = fetch_bcom_data()
        if bcom and bcom.get("value") is not None:
            update_items.append(("BCOM Index", bcom["value"], bcom["as_of"]))

        vlab = fetch_vlab_volatility()
        if vlab and vlab.get("value") is not None:
            update_items.append(("VIX Index", vlab["value"], vlab["as_of"]))

        ism = fetch_ism_pmi()
        if ism and ism.get("value") is not None:
            update_items.append(("NAPMPMI Index", ism["value"], ism["as_of"]))

        for col, value, as_of in update_items:
            if col not in ticker_row:
                print(f"⚠️ 欄位不存在於 Excel: {col}")
                continue
            target_ym = pd.Timestamp(as_of).strftime('%Y-%m')
            row_idx = get_or_create_row(target_ym)
            col_idx = ticker_row.index(col)
            df.iloc[row_idx, col_idx] = value
            print(f"📝 {col:15s} = {value}  → 寫入 {target_ym} (as_of {pd.Timestamp(as_of).date()})")

        with pd.ExcelWriter(EXCEL_PATH, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
            df.to_excel(writer, sheet_name=target_sheet, header=False, index=False)
        print("\n✅ Excel 更新完成！")

    except Exception as e:
        print(f"❌ 更新失敗: {e}")
        import traceback
        traceback.print_exc()

# ============================================================
# 8. 主程式入口
# ============================================================
if __name__ == "__main__":
    print(f"\n{'='*60}")
    print(f"🚀 執行 USECO_DATA 數據更新 (腳本月份 {current_ym})")
    print(f"{'='*60}\n")
    update_excel()
    print(f"\n{'='*60}")
    print("🎉 維護程序完成！")
    print(f"{'='*60}\n")