#!/usr/bin/env python3
"""
DOCX Merge Runs Script — Merges fragmented XML runs in DOCX files.
Adapted from Anthropic skills/docx/scripts/merge_runs.py
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def merge_runs(filepath, output_path=None):
    """Merge consecutive text runs with identical formatting in a DOCX file."""
    results = {"status": "unknown", "runs_merged": 0, "check_count": 0}

    try:
        from docx import Document
    except ImportError as e:
        results["status"] = "error"
        results["message"] = f"python-docx not installed: {e}"
        return results

    path = Path(filepath)
    if not path.exists():
        results["status"] = "error"
        results["message"] = f"File not found: {filepath}"
        return results

    if output_path is None:
        stem = path.stem
        output_path = str(path.parent / f"{stem}_merged.docx")

    try:
        from docx.oxml import parse_xml
        import lxml.etree as ET

        import zipfile as zf
        from copy import deepcopy

        doc = Document(str(filepath))
        merged_count = 0
        checked_count = 0

        for para in doc.paragraphs:
            runs = para._element.findall('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}r')
            i = 0
            while i < len(runs) - 1:
                checked_count += 1
                r1 = runs[i]
                r2 = runs[i + 1]

                # Check if consecutive runs have same formatting
                rpr1 = r1.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr')
                rpr2 = r2.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr')

                # Simple merge if same formatting (both have no rPr or same rPr)
                if (rpr1 is None and rpr2 is None) or \
                   (rpr1 is not None and rpr2 is not None and ET.tostring(rpr1) == ET.tostring(rpr2)):

                    # Merge text from r2 into r1
                    t1 = r1.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t')
                    t2 = r2.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t')

                    if t1 is not None and t2 is not None:
                        t1.text = (t1.text or '') + (t2.text or '')
                        para._element.remove(r2)
                        merged_count += 1
                        runs = para._element.findall('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}r')
                        continue
                i += 1

        doc.save(str(output_path))
        results["status"] = "pass"
        results["runs_merged"] = merged_count
        results["check_count"] = checked_count
        results["output"] = str(output_path)

    except ImportError:
        results["status"] = "skip"
        results["message"] = "lxml not installed for XML manipulation"
    except Exception as e:
        results["status"] = "error"
        results["message"] = str(e)

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python merge_runs.py <docx_path> [output_path]",
            "description": "Merges fragmented XML runs with identical formatting"
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else None

    results = merge_runs(filepath, output_path)
    safe_print(json.dumps(results, indent=2))
    sys.exit(0 if results.get("status") == "pass" else 1)


if __name__ == "__main__":
    main()