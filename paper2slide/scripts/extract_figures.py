#!/usr/bin/env python3
"""Extract figure images from the paper and alias them to figure numbers.

Two outputs under --assets:
  page-<N>-img-<K>.png   every embedded raster image, named by where it lives
  fig-<NN>.png           an alias per discovered figure caption pointing at the
                         largest image on that caption's page

The aliasing is deliberately conservative: it only claims a `fig-NN.png` when the
caption's page actually contains a raster image large enough to be a figure. When
a figure is vector-only or its image cannot be decoded, the alias is NOT created
and the picture is reported as `unavailable` -- the deck must not then pretend to
show it.

Also records figure_assets.json: per-figure mapping, sizes and extraction status,
which is what run_log.json and the render report cite.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract paper figures")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--work", required=True, help="work dir with figure_index.json")
    parser.add_argument("--assets", default=None, help="defaults to <work>/assets")
    parser.add_argument("--min-px", type=int, default=120,
                        help="ignore images smaller than this on either side")
    args = parser.parse_args()

    work = args.work
    assets = args.assets or os.path.join(work, "assets")
    os.makedirs(assets, exist_ok=True)

    with open(os.path.join(work, "figure_index.json"), encoding="utf-8") as fh:
        index = json.load(fh)

    try:
        from pypdf import PdfReader
    except ImportError:
        report = {"status": "unavailable", "reason": "pypdf_not_installed", "figures": []}
        with open(os.path.join(work, "figure_assets.json"), "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    try:
        reader = PdfReader(args.pdf)
    except Exception as exc:  # noqa: BLE001
        report = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}", "figures": []}
        with open(os.path.join(work, "figure_assets.json"), "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    # Pass 1: dump every embedded image, indexed by page.
    page_images: dict[int, list[dict]] = {}
    warnings: list[str] = []
    for number, page in enumerate(reader.pages, start=1):
        found: list[dict] = []
        try:
            images = list(page.images)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"page {number}: image enumeration failed ({type(exc).__name__})")
            images = []
        for position, image in enumerate(images):
            try:
                data = image.data
                name = os.path.basename(image.name or f"img{position}")
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"page {number} image {position}: read failed ({type(exc).__name__})")
                continue
            suffix = os.path.splitext(name)[1].lower() or ".png"
            if suffix in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff"):
                pass
            else:
                suffix = ".png"
            target = os.path.join(assets, f"page-{number:02d}-img-{position}{suffix}")
            try:
                with open(target, "wb") as fh:
                    fh.write(data)
            except OSError as exc:
                warnings.append(f"page {number} image {position}: write failed ({exc})")
                continue
            size = None
            try:
                from PIL import Image
                with Image.open(target) as img:
                    size = img.size
            except Exception:  # noqa: BLE001
                size = None
            found.append({"file": os.path.basename(target), "suffix": suffix,
                          "bytes": len(data), "size": size})
        if found:
            page_images[number] = found

    # Pass 2: alias one image per figure caption.
    figures: list[dict] = []
    for caption in index.get("captions", {}).get("figure", []):
        label = caption["label"]
        page = caption["page"]
        candidates = [
            item for item in page_images.get(page, [])
            if item["size"] and min(item["size"]) >= args.min_px
        ]
        candidates.sort(key=lambda item: (item["size"][0] * item["size"][1]), reverse=True)
        entry = {
            "label": label,
            "page": page,
            "caption": caption["caption"],
            "candidates": [c["file"] for c in candidates],
        }
        if candidates:
            alias = f"fig-{int(label):02d}.png" if label.isdigit() else f"fig-{label}.png"
            alias_path = os.path.join(assets, alias)
            source_path = os.path.join(assets, candidates[0]["file"])
            try:
                from PIL import Image
                with Image.open(source_path) as img:
                    if img.mode not in ("RGB", "RGBA"):
                        img = img.convert("RGB")
                    img.save(alias_path, "PNG")
                entry.update({"file": alias, "extraction": "raster-from-pdf"})
            except Exception as exc:  # noqa: BLE001
                entry.update({"file": None, "extraction": "unavailable",
                              "reason": f"convert_failed: {type(exc).__name__}"})
        else:
            entry.update({
                "file": None, "extraction": "unavailable",
                "reason": ("no raster image on the caption page (likely a vector figure); "
                           "use pdf-render-tool to rasterise the page region"),
            })
        figures.append(entry)

    report = {
        "status": "ok",
        "pdf": os.path.abspath(args.pdf),
        "assets_dir": os.path.abspath(assets),
        "pages_with_images": sorted(page_images),
        "image_count": sum(len(v) for v in page_images.values()),
        "figures": figures,
        "warnings": warnings,
        "extracted": sum(1 for f in figures if f.get("file")),
        "unavailable": sum(1 for f in figures if not f.get("file")),
    }
    with open(os.path.join(work, "figure_assets.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": report["status"],
        "images": report["image_count"],
        "figures": len(figures),
        "extracted": report["extracted"],
        "unavailable": report["unavailable"],
        "files": [f.get("file") for f in figures if f.get("file")],
        "warnings": warnings[:10],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())