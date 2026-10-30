---
name: DOCX 常見問題陷阱
description: DOCX 處理的 15 個常見陷阱，包含 table width、page size、TOC、style inheritance、section breaks 等。
type: reference
license: MIT
compatibility:
- opencode>=1.0
---

# DOCX 常見問題陷阱 (gotchas)

## 1. Table Column Width Duplication
Table column widths are often stored twice (in the column and cell XML). Both must match.

## 2. List Symbol Characters
Bullet and numbering formats are stored in the abstract numbering definition, not in the paragraph.

## 3. Page Size Units
Page dimensions are in twips (1/1440 of an inch). A4 = 11906 x 16838 twips, Letter = 12240 x 15840 twips.

## 4. TOC (Table of Contents) Structure
TOC fields require field codes and proper heading styles. Just adding heading text doesn't update the TOC.

## 5. Fragmented XML Runs
Text edits in Word often split runs into fragments. Use `merge_runs.py` to consolidate them.

## 6. Style Inheritance
Styles inherit from parent styles (Normal -> Heading 1 -> custom). Changing a parent style affects all children.

## 7. Image Anchoring
Images can be inline (anchored to text) or floating (absolute position). Floating images are in the drawingML namespace.

## 8. Tracked Changes (Revisions)
Tracked changes are stored as separate XML elements. Disable track changes before automated edits.

## 9. Section Breaks
Section breaks control headers, footers, page size, and orientation. Each section can have different settings.

## 10. Content Control Tags
Structured document tags (content controls) are used for templates. Bind them to custom XML parts for data-driven docs.

## 11. Embedded Fonts
Fonts embedded in the document increase file size significantly. Only embed when necessary.

## 12. Hyperlink Base
Relative hyperlinks use the `o:hyperlink` relationship ID. Moving the file breaks relative links.

## 13. Footnotes and Endnotes
Footnotes have separate content XML in `word/footnotes.xml`. They are NOT part of the main document body.

## 14. VBA Macros
Macros are stored in `word/vbaProject.bin` (binary OLE). They cannot be inspected or modified with python-docx.

## 15. Watermark Images
Watermarks are stored as images in the header XML with special rendering properties (semi-transparent, behind text).
