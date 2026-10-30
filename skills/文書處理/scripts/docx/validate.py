#!/usr/bin/env python3
"""
DOCX Validation Script — Schema and Structure Checks
Adapted from Anthropic skills/docx/scripts/validate.py
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def validate_docx(filepath, auto_repair=False):
    """Validate DOCX file structure and content."""
    results = {"checks": [], "errors": 0, "warnings": 0}

    path = Path(filepath)
    if not path.exists():
        results["error"] = f"File not found: {filepath}"
        return results

    results["file"] = str(filepath)
    results["file_size_bytes"] = path.stat().st_size

    # Check DOCX is a valid ZIP
    try:
        import zipfile
        with zipfile.ZipFile(str(filepath), "r") as zf:
            names = zf.namelist()
        results["checks"].append({"check": "zip_format", "status": "pass", "entries": len(names)})
    except zipfile.BadZipFile:
        results["checks"].append({"check": "zip_format", "status": "error", "message": "Not a valid ZIP/DOCX file"})
        results["errors"] += 1
        return results

    # Check required XML parts
    required_parts = [
        "[Content_Types].xml",
        "word/document.xml",
    ]
    for part in required_parts:
        if part in names:
            results["checks"].append({"check": f"required_part_{part[:30]}", "status": "pass"})
        else:
            results["checks"].append({"check": f"required_part_{part[:30]}", "status": "error", "message": f"Missing: {part}"})
            results["errors"] += 1

    # Check document.xml well-formed
    try:
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(str(filepath), "r") as zf:
            doc_xml = zf.read("word/document.xml")
        ET.fromstring(doc_xml)
        results["checks"].append({"check": "document_xml_well_formed", "status": "pass"})
    except ET.ParseError as e:
        results["checks"].append({"check": "document_xml_well_formed", "status": "error", "message": str(e)})
        results["errors"] += 1
        if auto_repair:
            results["checks"].append({"check": "auto_repair", "status": "warn", "message": "Auto-repair not implemented yet"})
            results["warnings"] += 1

    # Validate using python-docx
    try:
        from docx import Document
        doc = Document(str(filepath))

        results["checks"].append({"check": "paragraph_count", "status": "pass", "count": len(doc.paragraphs)})
        results["checks"].append({"check": "section_count", "status": "pass", "count": len(doc.sections)})

        # Check for tables
        table_count = len(doc.tables)
        results["checks"].append({"check": "table_count", "status": "pass", "count": table_count})

        # Check styles used
        styles = set()
        for p in doc.paragraphs[:50]:
            if p.style:
                styles.add(p.style.name)
        results["checks"].append({"check": "styles_used", "status": "pass", "count": len(styles), "styles": list(styles)[:10]})

    except Exception as e:
        results["checks"].append({"check": "docx_parse", "status": "error", "message": str(e)})
        results["errors"] += 1

    # Check for images
    image_files = [n for n in names if "image" in n.lower() or n.endswith((".png", ".jpg", ".jpeg", ".gif"))]
    results["checks"].append({"check": "image_references", "status": "pass", "count": len(image_files)})

    # Check for headers/footers
    has_header = any("header" in n.lower() for n in names)
    has_footer = any("footer" in n.lower() for n in names)
    results["checks"].append({"check": "headers_footers", "status": "pass", "has_header": has_header, "has_footer": has_footer})

    # Check for comments
    comment_files = [n for n in names if "comments" in n.lower()]
    results["checks"].append({"check": "comments", "status": "pass", "count": len(comment_files)})

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python validate.py <docx_path> [--auto-repair]",
            "checks": ["zip_format", "xml_well_formed", "structure", "styles", "images", "headers_footers"]
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    auto_repair = "--auto-repair" in sys.argv

    all_results = validate_docx(filepath, auto_repair)
    all_results["valid"] = all_results.get("errors", 0) == 0

    safe_print(json.dumps(all_results, indent=2, ensure_ascii=False))
    sys.exit(0 if all_results["valid"] else 1)


if __name__ == "__main__":
    main()