import os
import json
import pandas as pd
from openpyxl import load_workbook, Workbook
from openpyxl.utils.dataframe import dataframe_to_rows
from datetime import datetime
from security import SecurityGuard
from logger import log

class XLSXTools:
    """
    Excel (.xlsx) 進階管理工具 - 支援複雜公式、樞紐分析與數據清洗
    """
    def __init__(self, output_dir: str = "output"):
        self.output_dir = output_dir

    def create_xlsx(self, path: str, data_str: str = None) -> str:
        """建立全新 Excel 文件"""
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if data_str:
                data = json.loads(data_str)
                df = pd.DataFrame(data)
                df.to_excel(path, index=False)
            else:
                wb = Workbook()
                wb.save(path)
            return f"✅ Excel 文件已建立：{path}"
        except Exception as e:
            log.error(f"[CREATE XLSX] 錯誤：{str(e)}")
            return f"❌ 建立失敗：{str(e)}"

    def read_xlsx(self, path: str, data_str: str = None) -> str:
        """讀取 Excel 文件內容（預設僅預覽第一張工作表的前 20 列，支援分頁與選欄）

        data_str: {"sheet_name": "工作表1", "columns": ["DATE","CPI"], "start_row": 100, "max_rows": 30}
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"

            params = {}
            if data_str:
                params = json.loads(data_str)
            sheet_name = params.get("sheet_name")
            columns = params.get("columns")
            start_row = max(0, int(params.get("start_row", 0)))
            # 硬性上限：單次最多回傳 200 列，防止 context 爆量
            max_rows = max(1, min(int(params.get("max_rows", 20)), 200))

            xl = pd.ExcelFile(path)
            if sheet_name is None:
                sheet_name = xl.sheet_names[0]
            if sheet_name not in xl.sheet_names:
                return f"❌ 工作表 '{sheet_name}' 不存在。可用工作表：{xl.sheet_names}"

            df = xl.parse(sheet_name)
            total_rows, total_cols = df.shape
            if columns:
                columns = [c for c in columns if c in df.columns]
                if not columns:
                    return f"❌ 指定的欄位皆不存在。可用欄位：{list(df.columns)}"
                df = df[columns]

            chunk = df.iloc[start_row:start_row + max_rows]
            records = chunk.to_json(orient='records', force_ascii=False, date_format='iso')
            # 字元預算：避免單次輸出超過全域上限，並保證回傳的 JSON 可解析
            budget = 60000
            note = None
            if len(records) > budget and len(chunk) > 1:
                n = len(chunk)
                while n > 1 and len(chunk.iloc[:n].to_json(orient='records', force_ascii=False, date_format='iso')) > budget:
                    n = max(1, n // 2)
                chunk = chunk.iloc[:n]
                records = chunk.to_json(orient='records', force_ascii=False, date_format='iso')
                note = f"資料欄位過多，為避免輸出過大，本次僅回傳 {n} 列。建議搭配 columns 只讀取需要的欄位。"
            result = {
                "sheet": sheet_name,
                "total_rows": total_rows,
                "total_columns": total_cols,
                "columns": list(df.columns),
                "shown_start": start_row + 1,
                "shown_end": start_row + len(chunk),
                "truncated": start_row + len(chunk) < total_rows,
                "data": json.loads(records),
            }
            if note:
                result["note"] = note
            return json.dumps(result, ensure_ascii=False)
        except Exception as e:
            log.error(f"[READ XLSX] 錯誤：{str(e)}")
            return f"❌ 讀取失敗：{str(e)}"

    def info_xlsx(self, path: str) -> str:
        """回傳 Excel 結構與摘要統計（不載入全部資料，節省 context）"""
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            xl = pd.ExcelFile(path)
            info = {"path": path, "total_sheets": len(xl.sheet_names), "sheets": []}
            for s in xl.sheet_names:
                df = xl.parse(s)
                col_info = []
                for col in df.columns:
                    values = df[col].dropna().tolist()
                    col_info.append({
                        "column": str(col),
                        "dtype": str(df[col].dtype),
                        "non_null": int(df[col].notna().sum()),
                        "null_count": int(df[col].isna().sum()),
                        "sample": [str(v) for v in values[:3]],
                    })
                sheet_meta = {
                    "name": s,
                    "total_rows": int(df.shape[0]),
                    "total_columns": int(df.shape[1]),
                    "columns": col_info,
                }
                num_cols = df.select_dtypes(include=["number"])
                if len(num_cols.columns):
                    desc = num_cols.describe().T.reset_index()
                    sheet_meta["numeric_stats"] = json.loads(
                        desc.to_json(orient='records', force_ascii=False, date_format='iso'))
                info["sheets"].append(sheet_meta)
            return json.dumps(info, ensure_ascii=False)
        except Exception as e:
            log.error(f"[INFO XLSX] 錯誤：{str(e)}")
            return f"❌ 讀取失敗：{str(e)}"

    def edit_xlsx(self, path: str, data_str: str) -> str:
        """編輯單元格或範圍"""
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            wb = load_workbook(path)
            data = json.loads(data_str)
            edits = data.get("edits", [])
            for edit in edits:
                sheet_name = edit.get("sheet", wb.active.title)
                ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
                cell = edit.get("cell")
                value = edit.get("value")
                if cell:
                    ws[cell] = value
            wb.save(path)
            return f"✅ Excel 已編輯並儲存：{path}"
        except Exception as e:
            log.error(f"[EDIT XLSX] 錯誤：{str(e)}")
            return f"❌ 編輯失敗：{str(e)}"

    def apply_formula(self, path: str, data_str: str) -> str:
        """套用 Excel 公式"""
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            wb = load_workbook(path)
            data = json.loads(data_str)
            formulas = data.get("formulas", [])
            for f in formulas:
                sheet_name = f.get("sheet", wb.active.title)
                ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
                cell = f.get("cell")
                formula = f.get("formula")
                if cell and formula:
                    ws[cell] = formula
            wb.save(path)
            return f"✅ 公式已套用：{path}"
        except Exception as e:
            log.error(f"[FORMULA XLSX] 錯誤：{str(e)}")
            return f"❌ 套用失敗：{str(e)}"

    def create_pivot(self, path: str, data_str: str) -> str:
        """
        建立樞紐分析（摘要表）
        data_str: {"index": ["列"], "values": ["值"], "aggfunc": "sum", "target_sheet": "Summary"}
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            data = json.loads(data_str)
            index = data.get("index")
            values = data.get("values")
            aggfunc = data.get("aggfunc", "sum")
            target_sheet = data.get("target_sheet", "Summary")

            df = pd.read_excel(path)
            pivot_df = pd.pivot_table(df, index=index, values=values, aggfunc=aggfunc).reset_index()

            with pd.ExcelWriter(path, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
                pivot_df.to_excel(writer, sheet_name=target_sheet, index=False)
            
            return f"✅ 樞紐分析已建立在工作表 {target_sheet}：{path}"
        except Exception as e:
            log.error(f"[PIVOT XLSX] 錯誤：{str(e)}")
            return f"❌ 建立樞紐分析失敗：{str(e)}"

    def clean_data(self, path: str, data_str: str) -> str:
        """
        大規模數據清洗
        data_str: {"dropna": true, "fillna": 0, "drop_duplicates": true}
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            data = json.loads(data_str)
            df = pd.read_excel(path)
            
            if data.get("dropna"):
                df = df.dropna()
            if "fillna" in data:
                df = df.fillna(data["fillna"])
            if data.get("drop_duplicates"):
                df = df.drop_duplicates()
            
            df.to_excel(path, index=False)
            return f"✅ 數據清洗完成：{path}"
        except Exception as e:
            log.error(f"[CLEAN XLSX] 錯誤：{str(e)}")
            return f"❌ 數據清洗失敗：{str(e)}"

def xlsx_manager(action: str, path: str, data: str = None):
    """
    Excel 管理工具：支援建立、讀取、結構資訊、編輯、公式、樞紐分析與數據清洗。
    
    Args:
        action: 操作動作 ("create", "read", "info", "edit", "formula", "pivot", "clean")
        path: 檔案路徑
        data: JSON 格式的內容字串（read 可指定 sheet_name/columns/start_row/max_rows）
    """
    try:
        # 統一路徑處理（保留目錄前綴，裸檔名預設放 output/）
        path = SecurityGuard.resolve_agent_path(path)
        
        if not path.endswith(".xlsx"):
            path += ".xlsx"
        
        SecurityGuard.validate_path(path, action if action != "create" else "write")
        
        tools = XLSXTools()
        
        if action == "create":
            return tools.create_xlsx(path, data)
        elif action == "read":
            return tools.read_xlsx(path, data)
        elif action == "info":
            return tools.info_xlsx(path)
        elif action == "edit":
            return tools.edit_xlsx(path, data)
        elif action == "formula":
            return tools.apply_formula(path, data)
        elif action == "pivot":
            return tools.create_pivot(path, data)
        elif action == "clean":
            return tools.clean_data(path, data)
        else:
            return f"❌ 未知操作：{action}"
    except Exception as e:
        log.error(f"[XLSX Tool] 發生錯誤：{str(e)}")
        return f"❌ 失敗：{str(e)}"
