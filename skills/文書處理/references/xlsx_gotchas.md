---
name: XLSX 常見問題陷阱
description: XLSX 處理的 15 個常見陷阱，包含 font、formulas、cell format、pivot table、date serial 等。
type: reference
license: MIT
compatibility:
- opencode>=1.0
---

# XLSX 常見問題陷阱 (gotchas)

## 1. Professional Fonts
Use professional fonts: Arial, Times New Roman, Calibri. Avoid decorative fonts in spreadsheets.

## 2. Formulas vs Hard-Coded Values
Always use formulas (e.g., `=SUM(A1:A10)`) instead of hard-coded computation results. This allows recalculation.

## 3. Source Attribution
Every assumption, estimate, or external data point must have a source annotation (comment or adjacent cell).

## 4. Cell Format Mismatch
Numbers formatted as text cannot be used in formulas. Check `cell.number_format` before calculations.

## 5. Hidden Rows/Columns
Data in hidden rows/columns IS still included in calculations. Verify they should be excluded if intended.

## 6. Excel Table References
Structured references (e.g., `=Table1[Column1]`) break if the table name changes. Prefer cell references.

## 7. Merged Cells
Merged cells cause issues with sorting, filtering, and formula references. Avoid when possible.

## 8. External References
Formulas referencing external workbooks (e.g., `=[Other.xlsx]Sheet1!$A$1`) will break if the file is moved.

## 9. Circular References
Formulas that reference themselves (directly or indirectly) cause calculation errors. Check before saving.

## 10. Pivot Table Cache
Pivot tables use a cached data source. The cache may not update automatically after data changes.

## 11. Conditional Formatting Overlap
Multiple conditional formatting rules on the same range cause unpredictable results.

## 12. Data Validation
Data validation rules can prevent valid data from being entered. Test with sample data.

## 13. Very Large Files
XLSX with > 100K rows should use pandas/openpyxl write-only mode to avoid memory issues.

## 14. Date Serial Numbers
Excel stores dates as serial numbers (days since 1900-01-01). Use `datetime` types in openpyxl.

## 15. Chart Data Ranges
Chart data ranges must be contiguous. Non-contiguous ranges need VBA or manual setup.
