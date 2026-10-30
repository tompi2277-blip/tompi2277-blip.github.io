#!/usr/bin/env python3
"""
PPTX Add Slide Script — Adds a new slide from a template or layout.
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def add_slide(filepath, layout_name=None, output_path=None):
    """Add a new slide to an existing PPTX file."""
    results = {"status": "unknown"}

    try:
        from pptx import Presentation
        from pptx.util import Inches
    except ImportError as e:
        results["status"] = "error"
        results["message"] = f"python-pptx not installed: {e}"
        return results

    path = Path(filepath)
    if not path.exists():
        results["status"] = "error"
        results["message"] = f"File not found: {filepath}"
        return results

    if output_path is None:
        stem = path.stem
        output_path = str(path.parent / f"{stem}_with_extra.pptx")

    try:
        prs = Presentation(str(filepath))

        # Find the target layout
        if layout_name:
            target_layout = None
            for layout in prs.slide_layouts:
                if layout_name.lower() in layout.name.lower():
                    target_layout = layout
                    break
            if target_layout is None:
                results["status"] = "warn"
                results["message"] = f"Layout '{layout_name}' not found, using first available"
                target_layout = prs.slide_layouts[0]
        else:
            target_layout = prs.slide_layouts[0]

        # Add slide
        slide = prs.slides.add_slide(target_layout)
        results["status"] = "pass"
        results["new_slide_index"] = len(prs.slides)
        results["layout_used"] = target_layout.name
        results["shapes_in_layout"] = len(target_layout.placeholders)

        prs.save(str(output_path))
        results["output"] = str(output_path)

    except Exception as e:
        results["status"] = "error"
        results["message"] = str(e)

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python add_slide.py <pptx_path> [layout_name] [output_path]"
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    layout_name = sys.argv[2] if len(sys.argv) > 2 else None
    output_path = sys.argv[3] if len(sys.argv) > 3 else None

    results = add_slide(filepath, layout_name, output_path)
    safe_print(json.dumps(results, indent=2))
    sys.exit(0 if results["status"] == "pass" else 1)


if __name__ == "__main__":
    main()