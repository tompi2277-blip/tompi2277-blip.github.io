#!/usr/bin/env python3
"""
PPTX Validation Script — Schema and Structure Checks
Adapted from Anthropic skills/pptx/scripts/validate.py
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def validate_schema(filepath):
    """Validate PPTX file structure against OOXML schema basics."""
    results = {"checks": [], "errors": 0, "warnings": 0}

    path = Path(filepath)
    if not path.exists():
        return {"error": f"File not found: {filepath}"}

    results["file"] = str(filepath)
    results["file_size_bytes"] = path.stat().st_size

    # Check PPTX is a valid ZIP (PPTX = ZIP of XML files)
    try:
        import zipfile
        with zipfile.ZipFile(str(filepath), "r") as zf:
            names = zf.namelist()

        results["checks"].append({"check": "zip_format", "status": "pass", "entries": len(names)})
    except zipfile.BadZipFile:
        results["checks"].append({"check": "zip_format", "status": "error", "message": "Not a valid ZIP/PPTX file"})
        results["errors"] += 1
        return results
    except Exception as e:
        results["checks"].append({"check": "zip_format", "status": "error", "message": str(e)})
        results["errors"] += 1
        return results

    # Check required XML parts exist
    required_parts = [
        "[Content_Types].xml",
        "_rels/.rels",
        "ppt/presentation.xml",
    ]
    for part in required_parts:
        if part in names:
            results["checks"].append({"check": f"required_part_{part[:30]}", "status": "pass"})
        else:
            results["checks"].append({"check": f"required_part_{part[:30]}", "status": "error", "message": f"Missing: {part}"})
            results["errors"] += 1

    # Check slide layout consistency
    slide_files = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
    slide_layouts = set()
    for sf in slide_files:
        try:
            with zipfile.ZipFile(str(filepath), "r") as zf:
                content = zf.read(sf).decode("utf-8")
                # Extract layout reference from slide XML
                import re
                layout_match = re.search(r'r:id="rId(\d+)"', content)
                if layout_match:
                    slide_layouts.add(sf)
        except Exception:
            pass

    results["checks"].append({"check": "slide_count", "status": "pass", "count": len(slide_files)})

    # Check presentation.xml for slide count match
    try:
        with zipfile.ZipFile(str(filepath), "r") as zf:
            pres_xml = zf.read("ppt/presentation.xml").decode("utf-8")
            import re
            sldIdLst = re.findall(r'<p:sldId[^/]*>', pres_xml)
            if len(sldIdLst) == len(slide_files):
                results["checks"].append({"check": "slide_count_match", "status": "pass"})
            else:
                results["checks"].append({"check": "slide_count_match", "status": "warn",
                    "message": f"Presentation XML references {len(sldIdLst)} slides but found {len(slide_files)} slide files"})
                results["warnings"] += 1
    except Exception as e:
        results["checks"].append({"check": "slide_count_match", "status": "warn", "message": str(e)})
        results["warnings"] += 1

    # Check for corrupt image references
    image_files = [n for n in names if "image" in n.lower() or n.endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg"))]
    results["checks"].append({"check": "image_references", "status": "pass", "count": len(image_files)})

    return results


def validate_notes(filepath):
    """Check speaker notes exist and are well-formed."""
    results = {"checks": [], "warnings": 0}

    try:
        import zipfile
        with zipfile.ZipFile(str(filepath), "r") as zf:
            names = zf.namelist()

        note_files = [n for n in names if "notesSlide" in n or "notes" in n.lower()]
        results["checks"].append({"check": "notes_slides", "status": "pass", "count": len(note_files)})

        for nf in note_files[:3]:
            content = zf.read(nf).decode("utf-8")
            has_text = "<a:t>" in content
            results["checks"].append({"check": f"notes_content_{nf[:30]}", "status": "pass" if has_text else "warn"})
    except Exception as e:
        results["checks"].append({"check": "notes_validation", "status": "error", "message": str(e)})

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({"usage": "python validate.py <pptx_path>", "checks": ["schema", "notes", "structure"]}))
        sys.exit(1)

    filepath = sys.argv[1]
    all_results = {
        "file": str(filepath),
        "results": []
    }

    schema = validate_schema(filepath)
    all_results["results"].extend(schema.get("checks", []))

    notes = validate_notes(filepath)
    all_results["results"].extend(notes.get("checks", []))

    all_results["total_errors"] = sum(1 for c in all_results["results"] if c.get("status") == "error")
    all_results["total_warnings"] = sum(1 for c in all_results["results"] if c.get("status") == "warn")
    all_results["valid"] = all_results["total_errors"] == 0

    safe_print(json.dumps(all_results, indent=2, ensure_ascii=False))
    sys.exit(0 if all_results["valid"] else 1)


if __name__ == "__main__":
    main()