---
name: PDF 常見問題陷阱
description: PDF 處理的 15 個常見陷阱，包含 hex color、bullet、page dimension、font embedding、OCR 等。
type: reference
license: MIT
compatibility:
- opencode>=1.0
---

# PDF 常見問題陷阱 (gotchas)

## 1. Hex Color Format
PDF hex colors are `#RRGGBB`, NOT `#RRGGBBAA`. Adding alpha breaks rendering.

## 2. List Bullet Characters
PDF lists often use non-standard bullet characters. Use `-`, `*`, or explicit Unicode bullets.

## 3. Page Dimension Units
PDF page sizes are in points (1 pt = 1/72 inch). A4 = 595.28 x 841.89 pts, Letter = 612 x 792 pts.

## 4. Missing Font Embedding
Text might render incorrectly if the font is not embedded. Always embed fonts or use standard PDF fonts.

## 5. Text Extraction Limitations
Some PDFs store text as images (scanned documents). Use OCR (pdfplumber) for such files.

## 6. PDF/A Compliance
If creating archival PDFs, ensure PDF/A compliance. Some features (transparency, JavaScript) are not allowed.

## 7. Table Detection
`pdfplumber` might miss tables without visible borders. Test with sample data.

## 8. Encryption/Password Protection
Encrypted PDFs cannot be processed without the password. Check `is_encrypted` first.

## 9. Large File Handling
PDFs > 50MB should be processed page-by-page, not loaded entirely into memory.

## 10. Invalid Cross-Reference Table
Some PDFs have corrupted xref tables. `pypdf` handles this better than `pdfplumber`.

## 11. Embedded Files (Attachments)
PDFs can contain embedded files. Use `reader.embedded_files` to access them.

## 12. Form Fields
PDF forms (AcroForm) have fillable fields. Check `reader.get_fields()` for field names.

## 13. Image Extraction
Images in PDFs may be compressed with JPEG2000, JBIG2, or CCITT. Not all formats are extractable.

## 14. Scanned PDF OCR
Always indicate when text is extracted via OCR (the output may have errors).

## 15. Page Rotation
Some pages have rotation metadata. Check `page.rotation` before extracting images or text.
