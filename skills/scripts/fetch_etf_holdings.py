"""ETF 完整持股抓取器 - 0050 (元大) + 00981A (統一主動)
供「股票池批量評分」技能母體使用。單一來源，勿另存副本。

- 0050: 官方 etfapi 直接接口 (免 Node.js, 免解析 __NUXT__)
  GET https://etfapi.yuantaetfs.com/ectranslation/api/bridge?APIType=ETFAPI&FuncId=PCF/Daily&ticker=0050
- 00981A (fundCode 49YTW): 優先解析官方 Info 頁內嵌 DataAsset JSON，
  失敗才下載官方 Excel (/ETF/Fund/AssetExcelNPOI)，最後備援 etfinfo.tw
- SSL: 元大憑證在 Python 3.13 會驗證失敗，統一 verify=False

執行 (本機除錯用；agent 主路徑請用 run_python 內嵌 import，或
run_python_file 只吃 filepath、不吃 CLI 參數，故需帶參數時請用內嵌)：
  python skills/scripts/fetch_etf_holdings.py --etf all --output-dir output/etf_holdings

輸出：
  output/etf_holdings/0050_holdings.json
  output/etf_holdings/00981A_holdings.json
"""

import argparse
import html as htmlmod
import io
import json
import re
import time
import warnings
from datetime import datetime
from pathlib import Path

import requests

warnings.filterwarnings("ignore")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9",
}

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output" / "etf_holdings"


def fetch_0050(session=None):
    """抓取 0050 完整持股 - 官方 etfapi 直連"""
    session = session or requests.Session()
    session.verify = False
    url = "https://etfapi.yuantaetfs.com/ectranslation/api/bridge"
    params = {
        "APIType": "ETFAPI",
        "CompanyName": "YUANTAFUNDS",
        "PageName": "/product/detail/0050",
        "DeviceId": "null",
        "FuncId": "PCF/Daily",
        "AppName": "ETF",
        "Device": "3",
        "Platform": "ETF",
        "ticker": "0050",
    }
    r = session.get(url, headers=HEADERS, params=params, timeout=20, verify=False)
    r.raise_for_status()
    data = r.json()
    comps = data.get("InKind", {}).get("FundComposition", [])
    if not comps:
        raise Exception(f"0050 API 回傳無持股: {str(data)[:300]}")
    pcf = data.get("PCF", {})
    trandate = pcf.get("trandate", "")  # YYYYMMDD
    if re.match(r"^\d{8}$", trandate):
        date = f"{trandate[:4]}-{trandate[4:6]}-{trandate[6:8]}"
    else:
        date = datetime.now().strftime("%Y-%m-%d")
    holdings = []
    for c in comps:
        holdings.append({
            "stock_id": c.get("stkcd"),
            "stock_name": c.get("name"),
            "stock_ename": c.get("ename"),
            "shares": c.get("qty"),
        })
    return {
        "etf": "0050",
        "date": date,
        "count": len(holdings),
        "nav": pcf.get("nav"),
        "trandate_raw": trandate,
        "holdings": holdings,
        "source": "etfapi.yuantaetfs.com/ectranslation/api/bridge PCF/Daily",
    }


def _parse_ezmoney_info_html(html_text):
    """從官方 Info 頁 DataAsset JSON 解析持股"""
    m = re.search(r'id="DataAsset" data-content="([^"]{100,})"', html_text)
    if not m:
        raise Exception("找不到 DataAsset")
    s = htmlmod.unescape(m.group(1))
    j = json.loads(s)
    st = [x for x in j if x.get("AssetCode") == "ST"]
    if not st:
        raise Exception("DataAsset 無 ST 區塊")
    details = st[0].get("Details") or []
    if not details:
        raise Exception("ST Details 為空")
    holdings = []
    for d in details:
        holdings.append({
            "stock_id": d.get("DetailCode"),
            "stock_name": d.get("DetailName"),
            "shares": int(d.get("Share")) if d.get("Share") is not None else None,
            "market_value": d.get("Amount"),
            "weight": d.get("NavRate"),
            "trandate": (d.get("TranDate") or "")[:10],
        })
    date = (details[0].get("TranDate") or "")[:10] or datetime.now().strftime("%Y-%m-%d")
    return holdings, date


def _fetch_00981A_excel(session, fund_code="49YTW"):
    """正確端點 /ETF/Fund/AssetExcelNPOI 下載 Excel"""
    import openpyxl  # lazy：僅 Excel 備援路徑需要，避免頂層 import 被沙箱攔截
    urls = [
        f"https://www.ezmoney.com.tw/ETF/Fund/AssetExcelNPOI?fundCode={fund_code}",
        f"https://www.ezmoney.com.tw/ETF/Fund/AssetExcelNPOI?fundCode={fund_code}&type=1",
    ]
    content = None
    for u in urls:
        r = session.get(u, headers=HEADERS, timeout=20)
        if r.status_code == 200 and r.content[:2] == b"PK":
            content = r.content
            break
    if not content:
        raise Exception("Excel 下載失敗 (非 xlsx)")
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    holdings = []
    in_stock_section = False
    for row in ws.iter_rows(values_only=True):
        if not row or not any(row):
            continue
        row_str = " ".join([str(x) for x in row if x])
        if "股票" in row_str or "stock" in row_str.lower():
            in_stock_section = True
            continue
        if ("期貨" in row_str or "現金" in row_str or "債券" in row_str):
            if in_stock_section and holdings:
                break
        first = str(row[0]).strip() if row[0] else ""
        if re.match(r"^\d{4}[A-Z]?$", first) or re.match(r"^\d{3,4}$", first):
            if "/" in first and len(first) <= 10:
                continue
            holdings.append({
                "stock_id": first,
                "stock_name": str(row[1]).strip() if len(row) > 1 and row[1] else "",
                "shares": str(row[2]).strip() if len(row) > 2 and row[2] else "",
                "weight": str(row[3]).strip() if len(row) > 3 and row[3] else "",
                "market_value": str(row[4]).strip() if len(row) > 4 and row[4] else "",
            })
    etf_date = datetime.now().strftime("%Y-%m-%d")
    for row in ws.iter_rows(values_only=True, max_rows=10):
        for cell in row:
            if cell and isinstance(cell, str) and re.match(r"^\d{2,3}/\d{1,2}/\d{1,2}", cell):
                try:
                    parts = cell.split("/")
                    year = int(parts[0]) + 1911
                    etf_date = f"{year}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                except Exception:
                    pass
    return holdings, etf_date


def _fetch_00981A_etfinfo(session):
    """備援: etfinfo.tw (HTML 表格第一頁)"""
    from bs4 import BeautifulSoup
    r = session.get("https://www.etfinfo.tw/etf/00981A/holdings", headers=HEADERS, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")
    holdings = []
    for tr in soup.select("table tr"):
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if not tds or len(tds) < 5:
            continue
        m = re.match(r"^(\d{4}[A-Z]?)\s*(.*)$", tds[0])
        if not m:
            continue
        code, name = m.group(1), m.group(2).strip()
        holdings.append({
            "stock_id": code,
            "stock_name": name,
            "weight": tds[5] if len(tds) > 5 else "",
            "shares": tds[6] if len(tds) > 6 else "",
        })
    mdate = re.search(r"20\d\d-\d\d-\d\d", r.text)
    date = mdate.group(0) if mdate else datetime.now().strftime("%Y-%m-%d")
    if not holdings:
        raise Exception("etfinfo 解析為空")
    return holdings, date


def fetch_00981A(session=None):
    """抓取 00981A 完整持股 - 官方 Info 頁優先"""
    session = session or requests.Session()
    session.verify = False
    session.headers.update(HEADERS)
    fund_code = "49YTW"
    errors = []

    # 方法1: 官方 Info 頁 DataAsset JSON (最穩)
    try:
        r = session.get(
            f"https://www.ezmoney.com.tw/ETF/Fund/Info?fundCode={fund_code}",
            headers={**HEADERS, "Referer": "https://www.ezmoney.com.tw/"},
            timeout=20, verify=False,
        )
        r.raise_for_status()
        holdings, date = _parse_ezmoney_info_html(r.text)
        return {
            "etf": "00981A",
            "fund_code": fund_code,
            "date": date,
            "count": len(holdings),
            "holdings": holdings,
            "source": "ezmoney ETF/Fund/Info DataAsset",
        }
    except Exception as e:
        errors.append(f"Info頁: {e}")

    # 方法2: 官方 Excel (修正端點)
    try:
        holdings, date = _fetch_00981A_excel(session, fund_code)
        if holdings:
            return {
                "etf": "00981A",
                "fund_code": fund_code,
                "date": date,
                "count": len(holdings),
                "holdings": holdings,
                "source": "ezmoney ETF/Fund/AssetExcelNPOI",
            }
    except Exception as e:
        errors.append(f"Excel: {e}")

    # 方法3: etfinfo.tw 備援
    try:
        holdings, date = _fetch_00981A_etfinfo(session)
        return {
            "etf": "00981A",
            "fund_code": fund_code,
            "date": date,
            "count": len(holdings),
            "holdings": holdings,
            "source": "etfinfo.tw fallback",
        }
    except Exception as e:
        errors.append(f"etfinfo: {e}")

    raise Exception("00981A 全部失敗: " + " | ".join(errors))


def save_json(data, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def main(etf="all", output_dir=None):
    outdir = Path(output_dir) if output_dir else DEFAULT_OUTPUT_DIR
    outdir.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    results = {}
    if etf in ("all", "0050"):
        try:
            data_0050 = fetch_0050(sess)
            print(f"[0050] 成功: {data_0050['count']} 檔, 日期 {data_0050['date']}")
            save_json(data_0050, outdir / "0050_holdings.json")
            results["0050"] = data_0050
        except Exception as e:
            print(f"[0050] 失敗: {e}")
        time.sleep(2)
    if etf in ("all", "00981A"):
        try:
            data_981 = fetch_00981A(sess)
            print(f"[00981A] 成功: {data_981['count']} 檔, 日期 {data_981['date']}")
            save_json(data_981, outdir / "00981A_holdings.json")
            results["00981A"] = data_981
        except Exception as e:
            print(f"[00981A] 失敗: {e}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ETF 持股抓取器 (0050 + 00981A)")
    parser.add_argument("--etf", choices=["all", "0050", "00981A"], default="all")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()
    main(etf=args.etf, output_dir=args.output_dir)
