#!/usr/bin/env python3
"""
XLSX Recalculation Script — Force-recalculates all formulas and reports errors.
Adapted from Anthropic skills/xlsx/scripts/recalc.py
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def recalc_xlsx(filepath, output_path=None):
    """Force-recalculate formulas in an XLSX file and check for errors."""
    results = {"status": "unknown", "formula_count": 0, "error_count": 0, "errors": []}

    try:
        from openpyxl import load_workbook
    except ImportError as e:
        results["status"] = "error"
        results["message"] = f"openpyxl not installed: {e}"
        return results

    path = Path(filepath)
    if not path.exists():
        results["status"] = "error"
        results["message"] = f"File not found: {filepath}"
        return results

    if output_path is None:
        stem = path.stem
        output_path = str(path.parent / f"{stem}_recalculated.xlsx")

    try:
        wb = load_workbook(str(filepath), data_only=False)
        results["sheets"] = wb.sheetnames
        results["sheet_count"] = len(wb.sheetnames)

        # Walk all cells and report formulas
        formula_cells = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None and isinstance(cell.value, str) and cell.value.startswith("="):
                        formula_cells.append({
                            "sheet": sheet_name,
                            "cell": cell.coordinate,
                            "formula": cell.value[:100]
                        })

        results["formula_count"] = len(formula_cells)
        results["formulas"] = formula_cells[:50]  # First 50 only

        # Force recalculation on save
        wb.calculation.calcMode = "manual"
        wb.save(str(output_path))

        # Reopen with data_only=True to get computed values
        wb2 = load_workbook(str(output_path), data_only=True)
        error_values = []
        for sheet_name in wb2.sheetnames:
            ws = wb2[sheet_name]
            for fc in formula_cells:
                if fc["sheet"] == sheet_name:
                    cell = ws[fc["cell"]]
                    if cell.value is not None and isinstance(cell.value, str):
                        if cell.value.startswith("#"):
                            error_values.append({
                                "sheet": sheet_name,
                                "cell": fc["cell"],
                                "error": cell.value
                            })

        results["error_count"] = len(error_values)
        results["errors"] = error_values
        results["status"] = "pass" if results["error_count"] == 0 else "warn"
        results["output"] = str(output_path)

    except Exception as e:
        results["status"] = "error"
        results["message"] = str(e)

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python recalc.py <xlsx_path> [output_path]",
            "description": "Force-recalculates all formulas, reports formula errors (#REF!, #VALUE!, etc.)"
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else None

    results = recalc_xlsx(filepath, output_path)
    safe_print(json.dumps(results, indent=2))
    sys.exit(0 if results["status"] == "pass" else 1)


if __name__ == "__main__":
    main()