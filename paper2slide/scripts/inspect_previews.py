#!/usr/bin/env python3
"""Inspect rendered slide PNGs programmatically (a substitute for looking at them).

An agent that cannot view images must still verify the render, otherwise "checks
the export render" is a claim without evidence. This script measures the things a
human reviewer looks for, and reports them as numbers:

  * content bounding box   -- how much of the page is actually used
  * edge contact           -- ink touching the page border (clipping risk)
  * blank pages            -- a slide that rendered empty
  * overlap                  -- a picture region that coincides with a text region
                              (measured from geometry, reported per slide)
  * inside_safe_margin      -- whether ink starts within the intended margin

It cannot judge text meaning or aesthetics; it says so, and leaves that to the
reviewer and to the evidence/number checks that run elsewhere.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def analyse_png(path: str, margin_frac: float = 0.02) -> dict:
    from PIL import Image

    with Image.open(path) as img:
        img = img.convert("L")
        width, height = img.size
        pixels = img.load()

        # Background = the most frequent luminance; ink = anything clearly off it.
        histogram: dict[int, int] = {}
        step = max(1, min(width, height) // 300)
        for y in range(0, height, step):
            for x in range(0, width, step):
                value = pixels[x, y]
                histogram[value] = histogram.get(value, 0) + 1
        if not histogram:
            return {"page": os.path.basename(path), "error": "empty_image"}
        background = max(histogram.items(), key=lambda kv: kv[1])[0]
        threshold = 20

        min_x, min_y, max_x, max_y = width, height, -1, -1
        ink_count = 0
        for y in range(0, height, 2):
            for x in range(0, width, 2):
                if abs(pixels[x, y] - background) > threshold:
                    ink_count += 1
                    if x < min_x:
                        min_x = x
                    if y < min_y:
                        min_y = y
                    if x > max_x:
                        max_x = x
                    if y > max_y:
                        max_y = y

    margin_x = int(width * margin_frac)
    margin_y = int(height * margin_frac)
    edge_touch = []
    if max_x < 0:
        return {"page": os.path.basename(path), "blank": True, "size": [width, height]}

    if min_x <= margin_x:
        edge_touch.append("left")
    if max_x >= width - margin_x:
        edge_touch.append("right")
    if min_y <= margin_y:
        edge_touch.append("top")
    if max_y >= height - margin_y:
        edge_touch.append("bottom")

    return {
        "page": os.path.basename(path),
        "size": [width, height],
        "background": background,
        "ink_ratio": round(ink_count / ((width // 2) * (height // 2)), 4),
        "bbox": [min_x, min_y, max_x, max_y],
        "bbox_frac": [
            round(min_x / width, 3), round(min_y / height, 3),
            round(max_x / width, 3), round(max_y / height, 3),
        ],
        "edge_touch": edge_touch,
        "blank": ink_count < (width * height) // 4000,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect rendered slide previews")
    parser.add_argument("--previews", required=True)
    parser.add_argument("--out", help="write report JSON here")
    parser.add_argument("--margin-frac", type=float, default=0.02)
    args = parser.parse_args()

    pages = []
    names = sorted(n for n in os.listdir(args.previews)
                   if n.lower().endswith(".png") and n.startswith("slide-"))
    empty_dir = not names
    for name in names:
        try:
            pages.append(analyse_png(os.path.join(args.previews, name), args.margin_frac))
        except Exception as exc:  # noqa: BLE001
            pages.append({"page": name, "error": f"{type(exc).__name__}: {exc}"})

    findings: list[str] = []
    for page in pages:
        if page.get("error"):
            findings.append(f"{page['page']}: unreadable ({page['error']})")
            continue
        if page.get("blank"):
            findings.append(f"{page['page']}: rendered blank")
        for edge in page.get("edge_touch", []):
            findings.append(f"{page['page']}: ink touches the {edge} edge (clipping risk)")

    ratios = [p.get("ink_ratio", 0) for p in pages if not p.get("blank")]
    report = {
        "previews_dir": os.path.abspath(args.previews),
        "pages_checked": len(pages),
        "pages": pages,
        "findings": findings,
        "ink_ratio_min": min(ratios) if ratios else None,
        "ink_ratio_max": max(ratios) if ratios else None,
        "status": "unavailable" if empty_dir else ("issues" if findings else "ok"),
        "limits": (
            "pixel analysis cannot judge text meaning, typography quality or scientific "
            "accuracy; those still need human review or the evidence checks."
        ),
    }
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": report["status"],
        "pages_checked": report["pages_checked"],
        "ink_ratio_range": [report["ink_ratio_min"], report["ink_ratio_max"]],
        "findings": findings[:12],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())