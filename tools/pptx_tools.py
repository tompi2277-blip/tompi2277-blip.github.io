import os
import json
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.shapes import MSO_SHAPE
from pptx.dml.color import RGBColor
from datetime import datetime
from security import SecurityGuard
from config import BASE_DIR
from logger import log


class PPTXTheme:
    """
    PPT 主題配色與字體管理類
    """
    
    @staticmethod
    def get_theme(name: str) -> dict:
        """取得主題配色配置"""
        themes = {
            "business": {
                "primary": "#2E75B6",      # 標題藍色
                "secondary": "#1F497D",    # 副標題深藍
                "accent": "#FFA000",       # 強調色橘黃
                "text_light": "#FFFFFF",   # 淺色文字（用於深色背景）
                "text_dark": "#333333",    # 深色文字
                "background": "#F5F7FA",   # 背景灰白
                "grid_color": "#E0E6ED"    # 網格線色
            },
            "tech": {
                "primary": "#00D4FF",      # 科技藍
                "secondary": "#7B1FA2",    # 紫色副標題
                "accent": "#00E676",       # 綠色強調
                "text_light": "#FFFFFF",
                "text_dark": "#2C3E50",
                "background": "#F8F9FA",
                "grid_color": "#BDC3C7"
            },
            "minimal": {
                "primary": "#1A1A1A",      # 純黑標題
                "secondary": "#424242",    # 深灰副標題
                "accent": "#E0E0E0",       # 淺灰強調
                "text_light": "#FFFFFF",
                "text_dark": "#1A1A1A",
                "background": "#FFFFFF",
                "grid_color": "#EEEEEE"
            },
            "creative": {
                "primary": "#E91E63",      # 粉紅標題
                "secondary": "#FF5722",    # 橘色副標題
                "accent": "#00BCD4",       # 青色強調
                "text_light": "#FFFFFF",
                "text_dark": "#263238",
                "background": "#FAFAFA",
                "grid_color": "#CFD8DC"
            }
        }
        return themes.get(name, themes["business"])
    
    @staticmethod
    def hex_to_rgb(hex_color: str) -> tuple:
        """將十六進制顏色轉換為 RGB 元組"""
        hex_color = hex_color.lstrip('#')
        if len(hex_color) == 6:
            return (
                int(hex_color[0:2], 16),
                int(hex_color[2:4], 16),
                int(hex_color[4:6], 16)
            )
        return (0, 0, 0)


class PPTXFontManager:
    """
    PPT 字體管理類
    """
    
    @staticmethod
    def apply_font(prs: Presentation, theme_name: str = "business") -> None:
        """
        為整個簡報套用主題字體
        """
        fonts = {
            "title": "Microsoft JhengHei Bold",
            "body": "Microsoft JhengHei Regular",
            "caption": "Microsoft JhengHei Light"
        }
        
        for slide in prs.slides:
            if hasattr(slide, "shapes") and slide.shapes.title:
                try:
                    slide.shapes.title.text_frame.paragraphs[0].font.name = fonts["title"]
                    slide.shapes.title.text_frame.paragraphs[0].font.size = Pt(32)
                except:
                    pass
            
            for shape in slide.shapes:
                if hasattr(shape, "text_frame") and shape.text_frame and shape is not slide.shapes.title:
                    try:
                        for para in shape.text_frame.paragraphs:
                            para.font.name = fonts["body"]
                            para.font.size = Pt(18)
                    except:
                        pass


class PPTXToolsAdvanced:
    """
    進階 PPTX 工具 - 支援模板、主題、圖表與美化排版
    """
    
    def __init__(self, output_dir: str = "output"):
        self.output_dir = output_dir
        self.template_cache = {}
    
    def create_pptx(self, path: str, data_str: str = None) -> str:
        """
        建立全新 PPT，支援模板選擇與主題套用
        """
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            prs = Presentation()
            
            # 檢查是否有模板檔案
            template_path = self._get_template_path(data_str or "")
            if template_path and os.path.exists(template_path):
                prs = Presentation(template_path)
                log.info(f"✅ 使用模板：{template_path}")
            
            # 套用主題字體
            theme_name = self._extract_theme(data_str or "")
            PPTXFontManager.apply_font(prs, theme_name)
            
            if data_str:
                data = json.loads(data_str)
                slides_data = data.get("slides", [])
                theme = self._get_theme(theme_name)
                for s in slides_data:
                    self._add_slide_to_prs_advanced(prs, s, theme)
            
            prs.save(path)
            return f"✅ PPT 已建立：{path}"
        except Exception as e:
            log.error(f"[CREATE PPT] 錯誤：{str(e)}")
            return f"❌ 建立失敗：{str(e)}"
    
    def append_pptx(self, path: str, data_str: str) -> str:
        """
        追加投影片
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在，請使用 create 動作"
            
            prs = Presentation(path)
            theme_name = self._extract_theme(data_str or "")
            data = json.loads(data_str)
            slides_data = data.get("slides", [])
            theme = self._get_theme(theme_name)
            for s in slides_data:
                self._add_slide_to_prs_advanced(prs, s, theme)
            
            prs.save(path)
            return f"✅ 已追加投影片至：{path}"
        except Exception as e:
            log.error(f"[APPEND PPT] 錯誤：{str(e)}")
            return f"❌ 追加失敗：{str(e)}"
    
    def edit_pptx(self, path: str, data_str: str) -> str:
        """
        編輯現有投影片文字
        """
        try:
            if not os.path.exists(path):
                return "❌ 檔案不存在"
            
            prs = Presentation(path)
            data = json.loads(data_str)
            edits = data.get("edits", [])
            
            for edit in edits:
                s_idx = int(edit.get("slide_index", 0))
                if s_idx < len(prs.slides):
                    slide = prs.slides[s_idx]
                    old_txt = str(edit.get("old_text", ""))
                    new_txt = str(edit.get("new_text", ""))
                    
                    for shape in slide.shapes:
                        if hasattr(shape, "text") and old_txt and old_txt in shape.text:
                            shape.text = shape.text.replace(old_txt, new_txt)
            
            prs.save(path)
            return f"✅ PPT 已編輯並儲存：{path}"
        except Exception as e:
            log.error(f"[EDIT PPT] 錯誤：{str(e)}")
            return f"❌ 編輯失敗：{str(e)}"
    
    def read_pptx(self, path: str) -> dict:
        """
        讀取 PPTX 結構與內容
        """
        try:
            if not os.path.exists(path):
                return {"error": "❌ 檔案不存在"}
            
            prs = Presentation(path)
            result = {
                "total_slides": len(prs.slides),
                "slides": []
            }
            
            for i, slide in enumerate(prs.slides):
                slide_info = {
                    "index": i,
                    "layout": str(slide.slide_layout.name) if hasattr(slide, 'slide_layout') else "Unknown",
                    "shapes": []
                }
                
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text and shape.text.strip():
                        text_preview = shape.text[:100] + "..." if len(shape.text) > 100 else shape.text
                        slide_info["shapes"].append({
                            "type": str(shape.shape_type),
                            "text_preview": text_preview
                        })
                
                result["slides"].append(slide_info)
            
            return result
        except Exception as e:
            log.error(f"[READ PPT] 錯誤：{str(e)}")
            return {"error": f"讀取失敗：{str(e)}"}
    
    def _get_template_path(self, data_str: str) -> str:
        """
        根據數據提取模板路徑
        """
        if not data_str:
            return None
        
        try:
            data = json.loads(data_str)
            template = data.get("template", "")
        except:
            return None
        
        templates_dir = os.path.join(BASE_DIR, "templates")
        
        if template and os.path.exists(templates_dir):
            template_path = os.path.join(templates_dir, f"{template}.pptx")
            if os.path.exists(template_path):
                return template_path
        
        # 預設模板檢查
        default_templates = ["business", "tech", "minimal"]
        for t in default_templates:
            tp = os.path.join(templates_dir, f"{t}.pptx")
            if os.path.exists(tp):
                return tp
        
        return None
    
    def _extract_theme(self, data_str: str) -> str:
        """
        從數據中提取主題名稱
        """
        if not data_str:
            return "business"
        
        try:
            data = json.loads(data_str)
            theme = data.get("theme", "")
        except:
            return "business"
        
        valid_themes = ["business", "tech", "minimal", "creative"]
        return theme if theme in valid_themes else "business"
    
    def _get_theme(self, theme_name: str) -> dict:
        """
        取得主題配置
        """
        return PPTXTheme.get_theme(theme_name)
    
    def _add_slide_to_prs_advanced(self, prs, slide_data: dict, theme: dict = None):
        """
        進階投影片生成函式 - 支援多種佈局與美化排版
        """
        layout_map = {
            "title": (0, True),
            "bullet": (1, False),
            "content": (1, False),
            "section": (2, True),
            "blank": (6, False)
        }
        
        layout_name = slide_data.get("type", "content")
        layout_data = layout_map.get(layout_name, (1, False))
        layout_idx = layout_data[0]
        has_title = layout_data[1]
        
        if layout_idx >= len(prs.slide_layouts):
            layout_idx = 1
        
        slide_layout = prs.slide_layouts[layout_idx]
        slide = prs.slides.add_slide(slide_layout)
        
        # 套用主題背景色（針對 blank 佈局）
        if layout_name == "blank" and theme:
            try:
                background = slide.background
                fill = background.fill
                fill.solid()
                rgb = PPTXTheme.hex_to_rgb(theme["background"])
                fill.fore_color.rgb = RGBColor(rgb[0], rgb[1], rgb[2])
            except:
                pass
        
        # 填入標題
        if has_title and "title" in slide_data and slide.shapes.title:
            title_text = str(slide_data["title"])
            if len(title_text) > 50:
                title_text = title_text[:47] + "..."
            slide.shapes.title.text = title_text
        
        # 填入內容
        content = slide_data.get("content")
        if content is not None:
            self._add_content_to_slide(slide, content, theme)
        
        # 處理圖片
        image_path = slide_data.get("image_path")
        if image_path and os.path.exists(image_path):
            self._add_image_to_slide(slide, image_path, layout_name, theme)
        
        # 添加裝飾性元素（針對特定主題）
        if theme and layout_name == "title":
            self._add_decorative_shape(slide, theme["accent"])
    
    def _add_content_to_slide(self, slide, content, theme: dict = None):
        """
        添加內容到投影片 - 支援多層級與格式化排版
        """
        if isinstance(content, list):
            # 條列式內容
            for item in content:
                if isinstance(item, dict):
                    self._add_list_item(slide, item.get("text", ""), item.get("level", 0), theme)
                else:
                    self._add_paragraph(slide, str(item))
        elif isinstance(content, dict):
            # 結構化內容
            if "title" in content and "body" in content:
                self._add_title_body(slide, content["title"], content["body"], theme)
            elif "bullet_points" in content:
                for point in content["bullet_points"]:
                    self._add_list_item(slide, str(point), 1, theme)
        else:
            # 純文字內容
            self._add_paragraph(slide, str(content)[:500])
    
    def _add_list_item(self, slide, text: str, level: int = 0, theme: dict = None):
        """
        添加條列項目
        """
        if not hasattr(slide, 'placeholders'):
            return
        
        # 尋找第一個可用的內容佔位符
        body_shape = None
        for shape in slide.placeholders:
            try:
                if shape.placeholder_format.idx == 1 and shape.has_text_frame:
                    body_shape = shape
                    break
            except:
                continue
        
        if not body_shape:
            # 如果找不到佔位符，嘗試創建文字框
            try:
                left = Inches(1)
                top = Inches(2)
                width = Inches(8)
                height = Inches(5)
                body_shape = slide.shapes.add_textbox(left, top, width, height)
            except:
                return
        
        try:
            tf = body_shape.text_frame
            p = tf.add_paragraph()
            p.text = text
            p.level = level
            
            # 套用條列樣式
            p.left_indent = Pt(20) * level
            
            if theme:
                if level == 0:
                    p.font.bold = True
                    rgb = PPTXTheme.hex_to_rgb(theme["text_dark"])
                    p.font.color.rgb = RGBColor(rgb[0], rgb[1], rgb[2])
                else:
                    rgb = PPTXTheme.hex_to_rgb(theme["accent"])
                    p.font.color.rgb = RGBColor(rgb[0], rgb[1], rgb[2])
        except:
            pass
    
    def _add_paragraph(self, slide, text: str):
        """
        添加段落文字
        """
        if not hasattr(slide, 'placeholders'):
            return
        
        body_shape = None
        for shape in slide.placeholders:
            try:
                if shape.placeholder_format.idx == 1 and shape.has_text_frame:
                    body_shape = shape
                    break
            except:
                continue
        
        if not body_shape:
            try:
                left = Inches(1)
                top = Inches(2)
                width = Inches(8)
                height = Inches(5)
                body_shape = slide.shapes.add_textbox(left, top, width, height)
            except:
                return
        
        try:
            tf = body_shape.text_frame
            p = tf.add_paragraph()
            p.text = text
            p.space_after = Pt(6)
        except:
            pass
    
    def _add_title_body(self, slide, title: str, body_text, theme: dict = None):
        """
        添加標題與內容區塊
        """
        if slide.shapes.title:
            short_title = title[:40] + "..." if len(title) > 40 else title
            slide.shapes.title.text = short_title
            try:
                slide.shapes.title.text_frame.paragraphs[0].font.bold = True
                slide.shapes.title.text_frame.paragraphs[0].font.size = Pt(32)
            except:
                pass
        
        content = body_text if isinstance(body_text, list) else [body_text]
        for item in content[:5]:  # 最多顯示 5 個項目
            self._add_paragraph(slide, str(item))
    
    def _add_image_to_slide(self, slide, image_path: str, layout_name: str, theme: dict = None):
        """
        添加圖片到投影片 - 支援自動調整大小與位置
        """
        left = Inches(1)
        top = Inches(2)
        width = Inches(6)
        height = Inches(4)
        
        if layout_name == "blank":
            left = Inches(0.5)
            top = Inches(1)
            width = Inches(9)
            height = Inches(6)
        elif layout_name in ["title", "section"]:
            left = Inches(5.5)
            top = Inches(2)
            width = Inches(3.5)
            height = Inches(4)
        
        # 確保圖片不會超出頁面
        if left + width > Inches(10):
            width = Inches(8) - left
        if top + height > Inches(9):
            height = Inches(7) - top
        
        try:
            slide.shapes.add_picture(image_path, left, top, width=width, height=height)
        except Exception as e:
            log.warning(f"添加圖片失敗：{str(e)}")
    
    def _add_decorative_shape(self, slide, accent_color: str):
        """
        添加裝飾性幾何圖形（右上角）
        """
        try:
            shape = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE,
                Inches(8.5), Inches(0.2),
                Inches(1), Inches(3)
            )
            
            fill = shape.fill
            fill.solid()
            rgb = PPTXTheme.hex_to_rgb(accent_color)
            fill.fore_color.rgb = RGBColor(rgb[0], rgb[1], rgb[2])
            
            # 設定無框線
            shape.line.fill.background()
        except Exception as e:
            log.warning(f"添加裝飾圖形失敗：{str(e)}")


# 保留舊的 pptx_manager 函式以確保相容性
def pptx_manager(action: str, path: str, data: str = None):
    """
    PowerPoint 管理工具：支援建立、讀取、追加與編輯 PPT 檔案。
    
    Args:
        action: 操作動作 ("create", "read", "append", "edit")
        path: 檔案路徑 (相對於項目根目錄或絕對路徑)
        data: JSON 格式的內容字串
    """
    try:
        # 統一路徑處理（保留目錄前綴，裸檔名預設放 output/）
        path = SecurityGuard.resolve_agent_path(path)
        
        if not path.endswith(".pptx"):
            path += ".pptx"
        
        SecurityGuard.validate_path(path, action if action != "create" else "write")
        
        # 使用進階工具
        tools = PPTXToolsAdvanced(output_dir="output")
        
        if action == "create":
            return tools.create_pptx(path, data)
        elif action == "read":
            result = tools.read_pptx(path)
            return json.dumps(result, ensure_ascii=False, indent=2)
        elif action == "append":
            return tools.append_pptx(path, data)
        elif action == "edit":
            return tools.edit_pptx(path, data)
        else:
            return f"❌ 未知操作：{action}"
    
    except Exception as e:
        log.error(f"[PPT Tool] 發生錯誤：{str(e)}")
        return f"❌ 失敗：{str(e)}"