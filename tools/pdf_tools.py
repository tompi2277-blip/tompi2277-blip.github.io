import os
import json
import fitz  # pymupdf
from pypdf import PdfReader, PdfWriter
from datetime import datetime
from security import SecurityGuard
from config import BASE_DIR
from logger import log


class PDFTools:
    """
    PDF 文件管理工具 - 支援讀取、表格提取、合併、分割與旋轉
    """
    
    def __init__(self, output_dir: str = "output"):
        self.output_dir = output_dir

    def read_pdf(self, path: str, pages: str = None, max_chars: int = None) -> dict:
        """
        讀取 PDF 文件的純文字內容
        
        Args:
            path: PDF 檔案路徑
            pages: 頁面範圍，如 "1-3,5,7-9" (選填，預設讀取全部)
            max_chars: 最大字元數限制 (選填，超過會截斷)
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            doc = fitz.open(path)
            total_pages = len(doc)
            
            # 解析頁面範圍
            if pages:
                page_numbers = self._parse_page_range(pages, total_pages)
            else:
                page_numbers = list(range(1, total_pages + 1))
            
            result = {
                "metadata": self._get_metadata(doc),
                "total_pages": total_pages,
                "read_pages": len(page_numbers),
                "pages": [],
                "text": ""
            }
            
            full_text = []
            char_count = 0
            truncated = False
            
            for page_num in page_numbers:
                if page_num < 1 or page_num > total_pages:
                    continue
                
                # 檢查字數限制
                if max_chars and char_count >= max_chars:
                    truncated = True
                    break
                
                page = doc.load_page(page_num - 1)
                text = page.get_text()
                
                # 字數限制處理
                if max_chars:
                    remaining = max_chars - char_count
                    if len(text) > remaining:
                        text = text[:remaining]
                        truncated = True
                
                result["pages"].append({
                    "page": page_num,
                    "content": text.strip()
                })
                full_text.append(text)
                char_count += len(text)
            
            result["text"] = "\n\n".join(full_text)
            result["truncated"] = truncated
            result["total_chars"] = char_count
            
            doc.close()
            
            return result
        except Exception as e:
            log.error(f"[READ PDF] 錯誤：{str(e)}")
            return {"error": f"讀取失敗：{str(e)}"}

    def search_text(self, path: str, keyword: str, max_results: int = 10) -> dict:
        """
        搜尋 PDF 中包含特定關鍵字的頁面
        
        Args:
            path: PDF 檔案路徑
            keyword: 搜尋關鍵字
            max_results: 最大回傳頁面數 (預設 10)
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            doc = fitz.open(path)
            results = {
                "keyword": keyword,
                "total_matches": 0,
                "matches": []
            }
            
            for page_num in range(len(doc)):
                if len(results["matches"]) >= max_results:
                    break
                
                page = doc.load_page(page_num)
                text = page.get_text()
                
                # 搜尋關鍵字（不區分大小寫）
                if keyword.lower() in text.lower():
                    # 找到關鍵字在文字中的位置
                    lines = text.split('\n')
                    matched_lines = []
                    for i, line in enumerate(lines):
                        if keyword.lower() in line.lower():
                            matched_lines.append({
                                "line_num": i + 1,
                                "content": line.strip()
                            })
                    
                    results["matches"].append({
                        "page": page_num + 1,
                        "line_count": len(matched_lines),
                        "lines": matched_lines[:5]  # 每頁最多回傳 5 行
                    })
                    results["total_matches"] += len(matched_lines)
            
            doc.close()
            return results
        except Exception as e:
            log.error(f"[SEARCH TEXT] 錯誤：{str(e)}")
            return {"error": f"搜尋失敗：{str(e)}"}

    def get_page_count(self, path: str) -> int:
        """
        只取得 PDF 頁數（最省 token 的方式）
        """
        try:
            if not os.path.exists(path):
                return -1
            
            doc = fitz.open(path)
            count = len(doc)
            doc.close()
            return count
        except Exception as e:
            log.error(f"[GET PAGE COUNT] 錯誤：{str(e)}")
            return -1

    def extract_tables(self, path: str, page: int = None) -> list:
        """
        從 PDF 中提取表格數據
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            doc = fitz.open(path)
            tables = []
            
            if page is not None:
                # 提取特定頁面
                if 1 <= page <= len(doc):
                    page_tables = self._extract_page_tables(doc, page - 1)
                    tables.extend(page_tables)
            else:
                # 提取所有頁面
                for page_num in range(len(doc)):
                    page_tables = self._extract_page_tables(doc, page_num)
                    tables.extend(page_tables)
            
            doc.close()
            return tables
        except Exception as e:
            log.error(f"[EXTRACT TABLES] 錯誤：{str(e)}")
            return {"error": f"提取失敗：{str(e)}"}

    def get_metadata(self, path: str) -> dict:
        """
        獲取 PDF 文件的元數據
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            doc = fitz.open(path)
            metadata = self._get_metadata(doc)
            doc.close()
            
            return metadata
        except Exception as e:
            log.error(f"[GET METADATA] 錯誤：{str(e)}")
            return {"error": f"獲取失敗：{str(e)}"}

    def extract_pages(self, path: str, pages: str = None) -> str:
        """
        提取 PDF 中的特定頁面範圍
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            
            doc = fitz.open(path)
            total_pages = len(doc)
            
            # 解析頁面範圍
            page_numbers = self._parse_page_range(pages, total_pages) if pages else list(range(1, total_pages + 1))
            
            # 建立新 PDF
            new_doc = fitz.open()
            for page_num in page_numbers:
                new_doc.insert_pdf(doc, from_page=page_num - 1, to_page=page_num - 1)
            
            # 儲存
            output_path = self._get_output_path(path, "_extracted")
            new_doc.save(output_path)
            new_doc.close()
            doc.close()
            
            return f"✅ 已提取 {len(page_numbers)} 頁至：{output_path}"
        except Exception as e:
            log.error(f"[EXTRACT PAGES] 錯誤：{str(e)}")
            return f"❌ 提取失敗：{str(e)}"

    def merge_pdfs(self, paths: list) -> str:
        """
        合併多個 PDF 文件
        """
        try:
            if not paths or len(paths) < 2:
                return "❌ 至少需要兩個 PDF 檔案才能合併"
            
            writer = PdfWriter()
            
            for pdf_path in paths:
                if not os.path.exists(pdf_path):
                    return f"❌ 檔案不存在：{pdf_path}"
                
                reader = PdfReader(pdf_path)
                for page in reader.pages:
                    writer.add_page(page)
            
            # 儲存
            output_path = self._get_output_path(paths[0], "_merged", force_name="merged.pdf")
            with open(output_path, "wb") as f:
                writer.write(f)
            
            return f"✅ 已合併 {len(paths)} 個 PDF 至：{output_path}"
        except Exception as e:
            log.error(f"[MERGE PDFS] 錯誤：{str(e)}")
            return f"❌ 合併失敗：{str(e)}"

    def split_pdf(self, path: str, pages: str = None) -> str:
        """
        分割 PDF 檔案
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            
            reader = PdfReader(path)
            total_pages = len(reader.pages)
            
            # 解析頁面範圍
            page_numbers = self._parse_page_range(pages, total_pages) if pages else list(range(1, total_pages + 1))
            
            # 按頁面分割
            output_files = []
            for page_num in page_numbers:
                writer = PdfWriter()
                writer.add_page(reader.pages[page_num - 1])
                
                output_path = self._get_output_path(path, f"_page{page_num}")
                with open(output_path, "wb") as f:
                    writer.write(f)
                output_files.append(output_path)
            
            return f"✅ 已分割為 {len(output_files)} 個檔案：{', '.join(output_files)}"
        except Exception as e:
            log.error(f"[SPLIT PDF] 錯誤：{str(e)}")
            return f"❌ 分割失敗：{str(e)}"

    def rotate_pages(self, path: str, pages: str = None, angle: int = 90) -> str:
        """
        旋轉 PDF 中的特定頁面
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            
            if angle not in [90, 180, 270]:
                return "❌ 旋轉角度必須為 90、180 或 270"
            
            reader = PdfReader(path)
            total_pages = len(reader.pages)
            
            # 解析頁面範圍
            page_numbers = self._parse_page_range(pages, total_pages) if pages else list(range(1, total_pages + 1))
            
            # 旋轉頁面
            writer = PdfWriter()
            for i, page in enumerate(reader.pages):
                if (i + 1) in page_numbers:
                    page.rotate(angle)
                writer.add_page(page)
            
            # 儲存
            output_path = self._get_output_path(path, "_rotated")
            with open(output_path, "wb") as f:
                writer.write(f)
            
            return f"✅ 已旋轉 {len(page_numbers)} 頁，儲存至：{output_path}"
        except Exception as e:
            log.error(f"[ROTATE PAGES] 錯誤：{str(e)}")
            return f"❌ 旋轉失敗：{str(e)}"

    def _get_metadata(self, doc) -> dict:
        """
        內部方法：提取 PDF 元數據
        """
        metadata = doc.metadata
        return {
            "title": metadata.get("title", ""),
            "author": metadata.get("author", ""),
            "subject": metadata.get("subject", ""),
            "creator": metadata.get("creator", ""),
            "producer": metadata.get("producer", ""),
            "creation_date": metadata.get("creationDate", ""),
            "modification_date": metadata.get("modDate", ""),
            "total_pages": len(doc)
        }

    def _extract_page_tables(self, doc, page_num: int) -> list:
        """
        內部方法：提取特定頁面的表格
        """
        page = doc.load_page(page_num)
        tables = []
        
        # 使用 PyMuPDF 的表格提取功能
        tabs = page.find_tables()
        if tabs and tabs.tables:
            for tab in tabs.tables:
                table_data = tab.extract()
                if table_data:
                    tables.append({
                        "page": page_num + 1,
                        "rows": table_data
                    })
        
        return tables

    def _parse_page_range(self, pages_str: str, total_pages: int) -> list:
        """
        內部方法：解析頁面範圍字串 (如 "1-3,5,7-9")
        """
        pages = set()
        parts = pages_str.split(",")
        
        for part in parts:
            part = part.strip()
            if "-" in part:
                start, end = part.split("-", 1)
                start = max(1, min(int(start), total_pages))
                end = max(1, min(int(end), total_pages))
                pages.update(range(start, end + 1))
            else:
                page_num = int(part)
                if 1 <= page_num <= total_pages:
                    pages.add(page_num)
        
        return sorted(list(pages))

    def _get_output_path(self, original_path: str, suffix: str, force_name: str = None) -> str:
        """
        內部方法：生成輸出路徑
        """
        if force_name:
            filename = force_name
        else:
            basename = os.path.basename(original_path)
            name, ext = os.path.splitext(basename)
            filename = f"{name}{suffix}{ext}"
        
        output_path = os.path.join(BASE_DIR, self.output_dir, filename)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        return output_path


def pdf_manager(action: str, path: str = None, data: str = None) -> str:
    """
    PDF 文件管理工具：支援讀取、表格提取、合併、分割與旋轉。
    
    Args:
        action: 操作動作 ("read", "extract_tables", "metadata", "extract_pages", "merge", "split", "rotate")
        path: PDF 檔案路徑 (選填，merge 時不需要)
        data: JSON 格式的附加參數 (選填)
    """
    try:
        tools = PDFTools()
        
        # 路徑處理（merge 不需要路徑）
        if action != "merge" and path:
            path = SecurityGuard.resolve_agent_path(path)
            
            SecurityGuard.validate_path(path, action if action != "extract_pages" else "read")
        
        # 解析附加參數
        extra_params = {}
        if data:
            try:
                extra_params = json.loads(data)
            except json.JSONDecodeError:
                return "❌ data 參數格式錯誤，必須為 JSON 格式"
        
        # 執行對應操作
        if action == "read":
            pages = extra_params.get("pages")
            max_chars = extra_params.get("max_chars")
            result = tools.read_pdf(path, pages, max_chars)
            return json.dumps(result, ensure_ascii=False, indent=2)
        
        elif action == "search":
            keyword = extra_params.get("keyword")
            max_results = extra_params.get("max_results", 10)
            if not keyword:
                return "❌ search 操作必須提供 keyword 參數"
            result = tools.search_text(path, keyword, max_results)
            return json.dumps(result, ensure_ascii=False, indent=2)
        
        elif action == "page_count":
            count = tools.get_page_count(path)
            return json.dumps({"total_pages": count}, ensure_ascii=False)
        
        elif action == "extract_tables":
            page = extra_params.get("page")
            result = tools.extract_tables(path, page)
            return json.dumps(result, ensure_ascii=False, indent=2)
        
        elif action == "metadata":
            result = tools.get_metadata(path)
            return json.dumps(result, ensure_ascii=False, indent=2)
        
        elif action == "extract_pages":
            pages = extra_params.get("pages")
            return tools.extract_pages(path, pages)
        
        elif action == "merge":
            paths = json.loads(data) if isinstance(data, str) else data
            if not isinstance(paths, list):
                return "❌ merge 時 data 必須為 JSON 陣列格式"
            return tools.merge_pdfs(paths)
        
        elif action == "split":
            pages = extra_params.get("pages")
            return tools.split_pdf(path, pages)
        
        elif action == "rotate":
            pages = extra_params.get("pages")
            angle = extra_params.get("angle", 90)
            return tools.rotate_pages(path, pages, angle)
        
        else:
            return f"❌ 未知操作：{action}"
    
    except Exception as e:
        log.error(f"[PDF Tool] 發生錯誤：{str(e)}")
        return f"❌ 失敗：{str(e)}"
