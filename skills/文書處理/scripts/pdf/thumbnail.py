#!/usr/bin/env python3
"""
PDF Thumbnail Generation Script
Generates a visual preview grid of PDF pages as a single image.
Adapted from Anthropic skills/pdf/scripts/thumbnail.py pattern.
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def generate_thumbnail(filepath, output_path=None, max_pages=9, page_size=(200, 250)):
    """Generate a thumbnail grid of PDF pages."""
    results = {"status": "unknown", "pages_processed": 0}

    try:
        import fitz  # PyMuPDF
    except ImportError:
        try:
            import pdf2image
            has_pdf2image = True
        except ImportError:
            results["status"] = "error"
            results["message"] = "Neither PyMuPDF (fitz) nor pdf2image is installed"
            return results

    path = Path(filepath)
    if not path.exists():
        results["status"] = "error"
        results["message"] = f"File not found: {filepath}"
        return results

    if output_path is None:
        output_path = str(path.parent / f"{path.stem}_thumbnails.png")

    try:
        import fitz
        doc = fitz.open(str(filepath))
        total_pages = len(doc)
        pages_to_process = min(total_pages, max_pages)

        images = []
        for i in range(pages_to_process):
            page = doc[i]
            pix = page.get_pixmap(dpi=72)
            img_data = pix.tobytes("png")
            from io import BytesIO
            from PIL import Image
            img = Image.open(BytesIO(img_data))
            images.append(img)

        doc.close()

        # Create grid
        cols = min(3, len(images))
        rows = (len(images) + cols - 1) // cols
        w, h = page_size
        grid = Image.new("RGB", (cols * w, rows * h), color="white")

        for idx, img in enumerate(images):
            row = idx // cols
            col = idx % cols
            resized = img.resize((w, h), Image.LANCZOS)
            grid.paste(resized, (col * w, row * h))

        grid.save(str(output_path), "PNG")
        results["status"] = "pass"
        results["output"] = str(output_path)
        results["pages_processed"] = pages_to_process
        results["total_pages"] = total_pages

    except ImportError:
        results["status"] = "error"
        results["message"] = "PIL/Pillow required for thumbnail generation"
    except Exception as e:
        results["status"] = "error"
        results["message"] = str(e)

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python thumbnail.py <pdf_path> [output_path]",
            "options": {
                "max_pages": 9,
                "page_size": [200, 250],
                "output_format": "PNG"
            }
        }))
        sys.exit(1)

    filepath = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else None

    results = generate_thumbnail(filepath, output_path)
    safe_print(json.dumps(results, indent=2))
    sys.exit(0 if results["status"] == "pass" else 1)


if __name__ == "__main__":
    main()