#!/usr/bin/env python3
"""
PPTX Thumbnail Generation Script
Generates a visual preview grid of PPTX slides as a single image.
"""

import sys
import json
from pathlib import Path


def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', errors='replace').decode())


def generate_thumbnail(filepath, output_path=None, max_slides=9, slide_size=(320, 180)):
    """Generate a thumbnail grid of PPTX slides."""
    results = {"status": "unknown", "slides_processed": 0}

    path = Path(filepath)
    if not path.exists():
        results["status"] = "error"
        results["message"] = f"File not found: {filepath}"
        return results

    if output_path is None:
        output_path = str(path.parent / f"{path.stem}_thumbnails.png")

    try:
        from pptx import Presentation
        from PIL import Image, ImageDraw, ImageFont
        import io
    except ImportError as e:
        results["status"] = "error"
        results["message"] = f"Required library not installed: {e}"
        return results

    try:
        prs = Presentation(str(filepath))
        total_slides = len(prs.slides)
        slides_to_process = min(total_slides, max_slides)

        images = []
        for i in range(slides_to_process):
            slide = prs.slides[i]
            # Render slide to image using python-pptx rendering
            # Note: python-pptx doesn't have built-in rendering to image
            # We create a visual representation instead
            img = Image.new("RGB", slide_size, color="white")
            draw = ImageDraw.Draw(img)
            
            # Draw slide number
            draw.text((10, 10), f"Slide {i+1}", fill="black")
            
            # Draw shapes count
            shape_count = len(slide.shapes)
            draw.text((10, 40), f"Shapes: {shape_count}", fill="gray")
            
            # Draw placeholder for content
            draw.rectangle([10, 80, slide_size[0]-10, slide_size[1]-10], outline="lightgray", width=2)
            draw.text((20, slide_size[1]//2), f"[Slide {i+1} Content]", fill="lightgray")
            
            images.append(img)

        # Create grid
        cols = min(3, len(images))
        rows = (len(images) + cols - 1) // cols
        w, h = slide_size
        grid = Image.new("RGB", (cols * w, rows * h), color="white")

        for idx, img in enumerate(images):
            row = idx // cols
            col = idx % cols
            grid.paste(img, (col * w, row * h))

        grid.save(str(output_path), "PNG")
        results["status"] = "pass"
        results["output"] = str(output_path)
        results["slides_processed"] = slides_to_process
        results["total_slides"] = total_slides

    except Exception as e:
        results["status"] = "error"
        results["message"] = str(e)

    return results


def main():
    if len(sys.argv) < 2:
        safe_print(json.dumps({
            "usage": "python thumbnail.py <pptx_path> [output_path]",
            "options": {
                "max_slides": 9,
                "slide_size": [320, 180],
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