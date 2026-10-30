#!/usr/bin/env python3
"""
PDF Recalculation/Content Verification Script
Verifies extracted content matches expected structure (Analogous to Anthropic xlsx recalc.py)
Checks that key content is present and not corrupted.
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def count_pages(filepath):
    """Count total pages in PDF."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(filepath))
        return len(reader.pages)
    except ImportError:
        return None
    except Exception:
        return None


def verify_text_content(filepath, expected_phrases=None):
    """Verify PDF contains expected text phrases."""
    results = {"found": [], "missing": []}
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(filepath))
        all_text = ""
        for page in reader.pages:
            all_text += page.extract_text() or ""

        if expected_phrases:
            for phrase in expected_phrases:
                if phrase.lower() in all_text.lower():
                    results["found"].append(phrase)
                else:
                    results["missing"].append(phrase)

        results["total_chars"] = len(all_text)
        results["total_pages"] = len(reader.pages)
    except Exception as e:
        results["error"] = str(e)

    return results


def check_file_integrity(filepath):
    """Check PDF file integrity (not corrupted)."""
    results = {"checks": []}
    path = Path(filepath)

    # Check file is not empty
    if path.stat().st_size == 0:
        results["checks"].append({"check": "file_size", "status": "error", "message": "File is empty"})
        return results

    results["checks"].append({"check": "file_size", "status": "pass", "bytes": path.stat().st_size})

    # Check PDF header
    with open(str(filepath), "rb") as f:
        header = f.read(5)
    if header == b"%PDF-":
        results["checks"].append({"check": "pdf_header", "status": "pass"})
    else:
        results["checks"].append({"check": "pdf_header", "status": "error", "message": f"Invalid PDF header: {header}"})

    # Check PDF has proper EOF marker
    with open(str(filepath), "rb") as f:
        f.seek(-1024, 2)
        trailer = f.read(1024)
    if b"%%EOF" in trailer:
        results["checks"].append({"check": "pdf_eof", "status": "pass"})
    else:
        results["checks"].append({"check": "pdf_eof", "status": "warn", "message": "No %%EOF marker found in last 1KB"})

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python recalc.py <pdf_path> [expected_phrase1] [expected_phrase2] ...",
            "checks": ["file_integrity", "page_count", "text_content_verification"]
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    expected_phrases = sys.argv[2:] if len(sys.argv) > 2 else None

    all_results = {
        "file": str(filepath),
        "checks": {}
    }

    # File integrity
    all_results["checks"]["file_integrity"] = check_file_integrity(filepath)

    # Page count
    pages = count_pages(filepath)
    all_results["checks"]["page_count"] = {"status": "pass", "pages": pages} if pages else {"status": "error", "message": "Could not count pages"}

    # Text content verification
    all_results["checks"]["text_content"] = verify_text_content(filepath, expected_phrases)

    # Overall status
    has_errors = any(
        c.get("status") == "error"
        for check_group in all_results["checks"].values()
        for c in (check_group["checks"] if isinstance(check_group, dict) and "checks" in check_group else [check_group])
    )
    all_results["valid"] = not has_errors

    safe_print(json.dumps(all_results, indent=2, ensure_ascii=False))
    sys.exit(0 if all_results["valid"] else 1)


if __name__ == "__main__":
    main()