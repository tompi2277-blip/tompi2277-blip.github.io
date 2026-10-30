import os
import json
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH
from datetime import datetime
from security import SecurityGuard
from logger import log


class DOCXTools:
    """
    Word 文件 (.docx) 管理工具 - 支援建立、讀取、追加與編輯
    """
    
    def __init__(self, output_dir: str = "output"):
        self.output_dir = output_dir

    def create_docx(self, path: str, data_str: str = None) -> str:
        """
        建立全新 Word 文件
        """
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            doc = Document()
            
            if data_str:
                data = json.loads(data_str)
                title = data.get("title")
                if title:
                    doc.add_heading(title, 0)
                
                content = data.get("content", [])
                for item in content:
                    self._add_content_to_doc(doc, item)
            
            doc.save(path)
            return f"✅ Word 文件已建立：{path}"
        except Exception as e:
            log.error(f"[CREATE DOCX] 錯誤：{str(e)}")
            return f"❌ 建立失敗：{str(e)}"

    def read_docx(self, path: str) -> dict:
        """
        讀取 Word 文件內容
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            doc = Document(path)
            result = {
                "paragraphs": [],
                "tables": []
            }
            
            for para in doc.paragraphs:
                if para.text.strip():
                    result["paragraphs"].append({
                        "text": para.text,
                        "style": para.style.name
                    })
            
            for table in doc.tables:
                table_data = []
                for row in table.rows:
                    row_data = [cell.text.strip() for cell in row.cells]
                    table_data.append(row_data)
                result["tables"].append(table_data)
            
            return result
        except Exception as e:
            log.error(f"[READ DOCX] 錯誤：{str(e)}")
            return {"error": f"讀取失敗：{str(e)}"}

    def append_docx(self, path: str, data_str: str) -> str:
        """
        在現有 Word 文件末尾追加內容
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在，請使用 create 動作"
            
            doc = Document(path)
            data = json.loads(data_str)
            content = data.get("content", [])
            
            for item in content:
                self._add_content_to_doc(doc, item)
            
            doc.save(path)
            return f"✅ 已追加內容至：{path}"
        except Exception as e:
            log.error(f"[APPEND DOCX] 錯誤：{str(e)}")
            return f"❌ 追加失敗：{str(e)}"

    def edit_docx(self, path: str, data_str: str) -> str:
        """
        編輯現有 Word 文件（取代文字）
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            
            doc = Document(path)
            data = json.loads(data_str)
            edits = data.get("edits", [])
            
            for edit in edits:
                old_text = edit.get("old_text")
                new_text = edit.get("new_text")
                if not old_text:
                    continue
                
                # 在段落中搜尋並取代
                for paragraph in doc.paragraphs:
                    if old_text in paragraph.text:
                        paragraph.text = paragraph.text.replace(old_text, new_text)
                
                # 在表格中搜尋並取代
                for table in doc.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            if old_text in cell.text:
                                cell.text = cell.text.replace(old_text, new_text)
            
            doc.save(path)
            return f"✅ Word 文件已編輯並儲存：{path}"
        except Exception as e:
            log.error(f"[EDIT DOCX] 錯誤：{str(e)}")
            return f"❌ 編輯失敗：{str(e)}"

    def _add_content_to_doc(self, doc, item):
        """
        輔助函式：根據數據類型添加內容
        """
        if isinstance(item, str):
            doc.add_paragraph(item)
        elif isinstance(item, dict):
            ctype = item.get("type", "paragraph")
            text = item.get("text", "")
            
            if ctype == "heading":
                level = item.get("level", 1)
                doc.add_heading(text, level=level)
            elif ctype == "paragraph":
                p = doc.add_paragraph(text)
                if item.get("bold"):
                    p.runs[0].bold = True
                if item.get("italic"):
                    p.runs[0].italic = True
                if item.get("align"):
                    align_map = {
                        "center": WD_ALIGN_PARAGRAPH.CENTER,
                        "right": WD_ALIGN_PARAGRAPH.RIGHT,
                        "left": WD_ALIGN_PARAGRAPH.LEFT,
                        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY
                    }
                    p.alignment = align_map.get(item["align"].lower())
            elif ctype == "image":
                img_path = item.get("path")
                if img_path and os.path.exists(img_path):
                    width = item.get("width", 5)
                    doc.add_picture(img_path, width=Inches(width))
            elif ctype == "table":
                rows = item.get("rows", [])
                if rows:
                    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
                    table.style = 'Table Grid'
                    for i, row_data in enumerate(rows):
                        for j, cell_data in enumerate(row_data):
                            table.cell(i, j).text = str(cell_data)


def docx_manager(action: str, path: str, data: str = None):
    """
    Word 文件管理工具：支援建立、讀取、追加與編輯 DOCX 檔案。
    
    Args:
        action: 操作動作 ("create", "read", "append", "edit")
        path: 檔案路徑 (相對於項目根目錄或絕對路徑)
        data: JSON 格式的內容字串
    """
    try:
        # 統一路徑處理（保留目錄前綴，裸檔名預設放 output/）
        path = SecurityGuard.resolve_agent_path(path)
        
        if not path.endswith(".docx"):
            path += ".docx"
        
        SecurityGuard.validate_path(path, action if action != "create" else "write")
        
        tools = DOCXTools()
        
        if action == "create":
            return tools.create_docx(path, data)
        elif action == "read":
            result = tools.read_docx(path)
            return json.dumps(result, ensure_ascii=False, indent=2)
        elif action == "append":
            return tools.append_docx(path, data)
        elif action == "edit":
            return tools.edit_docx(path, data)
        else:
            return f"❌ 未知操作：{action}"
    
    except Exception as e:
        log.error(f"[DOCX Tool] 發生錯誤：{str(e)}")
        return f"❌ 失敗：{str(e)}"
