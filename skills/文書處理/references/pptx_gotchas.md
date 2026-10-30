---
name: PPTX 常見問題陷阱
description: PPTX 處理的 15 個常見陷阱，包含 coordinate bounds、color format、layout、chart data 等。
type: reference
license: MIT
compatibility:
- opencode>=1.0
---

# PPTX 常見問題陷阱 (gotchas)

## 1. Coordinate Bounds
All positions and sizes use EMUs (English Metric Units). 1 inch = 914400 EMUs, 1 cm = 360000 EMUs.

## 2. Color Format
Colors are specified as hex without `#`. Use `"FF0000"` for red, not `"#FF0000"` or RGB tuples.

## 3. Shadow Offsets
Shadow effects use EMU offsets. Ensure shadows don't extend beyond slide boundaries.

## 4. List Formatting
Bullet/numbering formats are stored in the XML level properties, not in the paragraph run itself.

## 5. Slide Layout Names
Layout names vary by template. Always check available layouts with `prs.slide_layouts` instead of hardcoding names.

## 6. Placeholder Indexing
Placeholders on slide layouts have type IDs that must match when adding content.

## 7. Image Embedding
Images are stored in `ppt/media/`. Reusing the same image references saves space.

## 8. Font Substitution
If a font is not installed, PowerPoint will substitute it, potentially breaking layout.

## 9. Chart Data
Charts store data in embedded Excel workbooks inside the PPTX. Modifying chart data requires modifying the embedded XLSX.

## 10. Slide Master Relationship
Each slide references a layout, which references a master. Changing layouts may break formatting.

## 11. Notes Pages
Speaker notes are stored separately in `ppt/notesSlides/`. Notes slides have different dimensions than regular slides.

## 12. Table Cell Margins
Table cells have default margins. Always explicitly set cell margins for consistent rendering.

## 13. Group Shapes
Shapes can be grouped. Operations on groups apply to all member shapes.

## 14. Animation Sequences
Animations are stored in `ppt/slideMasters/`. python-pptx has limited support for reading animations.

## 15. Embedded OLE Objects
OLE objects (embedded files) require the source application to process, which is not possible on the server.
