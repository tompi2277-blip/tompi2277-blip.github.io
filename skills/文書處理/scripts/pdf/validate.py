#!/usr/bin/env python3
"""
PDF Validation Script — Schema, Content, and Relationship Checks
Adapted from Anthropic skills/pdf/scripts/validate.py
Validates PDF files against expected structure and content rules.
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def run_pypdf_checks(filepath):
    """Run pypdf-based schema and content checks."""
    results = {"checks": [], "errors": 0, "warnings": 0}
    try:
        from pypdf import PdfReader
    except ImportError:
        results["checks"].append({"check": "pypdf_import", "status": "skip", "message": "pypdf not installed"})
        return results

    reader = PdfReader(str(filepath))
    metadata = reader.metadata
    pages = len(reader.pages)

    # Check 1: Page count > 0
    if pages > 0:
        results["checks"].append({"check": "page_count", "status": "pass", "value": pages})
    else:
        results["checks"].append({"check": "page_count", "status": "error", "message": "PDF has 0 pages"})
        results["errors"] += 1

    # Check 2: Metadata present
    if metadata and metadata.get("/Title"):
        results["checks"].append({"check": "metadata_title", "status": "pass", "value": metadata["/Title"]})
    else:
        results["checks"].append({"check": "metadata_title", "status": "warn", "message": "No title in metadata"})
        results["warnings"] += 1

    # Check 3: Text extraction works
    try:
        total_text = ""
        for page in reader.pages[:3]:
            total_text += page.extract_text() or ""
        if total_text.strip():
            results["checks"].append({"check": "text_extraction", "status": "pass", "chars": len(total_text)})
        else:
            results["checks"].append({"check": "text_extraction", "status": "warn", "message": "No text extracted from first 3 pages"})
            results["warnings"] += 1
    except Exception as e:
        results["checks"].append({"check": "text_extraction", "status": "error", "message": str(e)})
        results["errors"] += 1

    # Check 4: No encrypted content (can't read = problem)
    if reader.is_encrypted:
        results["checks"].append({"check": "encryption", "status": "warn", "message": "PDF is encrypted"})
        results["warnings"] += 1
    else:
        results["checks"].append({"check": "encryption", "status": "pass"})

    # Check 5: Tables extraction (first page)
    try:
        with pdfplumber.open(str(filepath)) as pdf2:
            tables = pdf2.pages[0].extract_tables() if len(pdf2.pages) > 0 else []
            results["checks"].append({"check": "tables_present", "status": "pass", "count": len(tables)})
    except ImportError:
        results["checks"].append({"check": "tables_present", "status": "skip", "message": "pdfplumber not installed"})
    except Exception as e:
        results["checks"].append({"check": "tables_present", "status": "warn", "message": str(e)})
        results["warnings"] += 1

    return results


def run_pdfplumber_checks(filepath):
    """Run pdfplumber-based structural checks."""
    results = {"checks": [], "errors": 0, "warnings": 0}
    try:
        import pdfplumber
    except ImportError:
        results["checks"].append({"check": "pdfplumber_import", "status": "skip", "message": "pdfplumber not installed"})
        return results

    with pdfplumber.open(str(filepath)) as pdf:
        pages = pdf.pages

        # Check page dimensions consistency
        widths = set()
        heights = set()
        for page in pages[:5]:
            w = page.width
            h = page.height
            widths.add(round(w, 2))
            heights.add(round(h, 2))

        if len(widths) > 1:
            results["checks"].append({"check": "page_dimensions_consistent", "status": "warn", "message": f"Inconsistent widths: {widths}"})
            results["warnings"] += 1
        else:
            results["checks"].append({"check": "page_dimensions_consistent", "status": "pass", "value": f"{widths.pop()}x{heights.pop()}" if widths else "N/A"})

        # Check for empty pages
        empty_pages = []
        for i, page in enumerate(pages):
            text = page.extract_text() or ""
            if not text.strip():
                empty_pages.append(i + 1)
        if empty_pages:
            results["checks"].append({"check": "empty_pages", "status": "warn", "message": f"Empty pages: {empty_pages[:5]}"})
            results["warnings"] += 1
        else:
            results["checks"].append({"check": "empty_pages", "status": "pass"})

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({"usage": "python validate.py <pdf_path>", "checks": ["schema", "metadata", "text_extraction", "tables", "dimensions", "encryption", "empty_pages"]}))
        sys.exit(1)

    filepath = sys.argv[1]
    path = Path(filepath)

    if not path.exists():
        safe_print(json.dumps({"error": f"File not found: {filepath}"}))
        sys.exit(1)

    all_results = {
        "file": str(filepath),
        "file_size_bytes": path.stat().st_size,
        "results": []
    }

    pypdf_results = run_pypdf_checks(filepath)
    all_results["results"].extend(pypdf_results["checks"])

    pdfplumber_results = run_pdfplumber_checks(filepath)
    all_results["results"].extend(pdfplumber_results["checks"])

    all_results["total_errors"] = pypdf_results["errors"] + pdfplumber_results["errors"]
    all_results["total_warnings"] = pypdf_results["warnings"] + pdfplumber_results["warnings"]
    all_results["valid"] = all_results["total_errors"] == 0

    safe_print(json.dumps(all_results, indent=2, ensure_ascii=False))
    sys.exit(0 if all_results["valid"] else 1)


if __name__ == "__main__":
    main()