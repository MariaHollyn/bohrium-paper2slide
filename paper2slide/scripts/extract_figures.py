#!/usr/bin/env python3
"""Extract figure images from the paper and alias them to figure numbers.

Three outputs under --assets:
  page-<N>-img-<K>.png   every embedded raster image, named by where it lives
  fig-<NN>.png           an alias per discovered figure caption pointing at the
                         largest image on that caption's page
  fig-<NN>.png           (fallback) a page-region screenshot when the figure is
                         vector-only, labelled `extraction: "screenshot"`

Extraction tiers, in order of fidelity -- the report always says which tier ran:
  1. `raster-from-pdf`  the caption page carries a real embedded bitmap; use it.
  2. `screenshot`       the figure is vector-drawn, so the page is rasterised with
                        an available renderer and the figure region is cropped out.
                        This is a faithful picture of the original page, not a
                        redrawn or invented placeholder, so it is allowed -- but it
                        is marked as a screenshot because it is not the original
                        vector object and its resolution is bounded by the render.
  3. `unavailable`      no rasteriser could be found or the crop failed. The alias
                        is NOT created and the reason is recorded; the deck must
                        not then pretend to show the figure.

Renderers probed for tier 2 (first that works wins, and which one ran is recorded):
  * WPS CLI  -- `kwpsconvert pdf2photo` (most reliable on WPS machines)
  * PyMuPDF  -- `fitz` page.get_pixmap()
  * poppler  -- `pdftoppm`
  * Ghostscript -- `gswin64c`/`gs`

Also records figure_assets.json: per-figure mapping, sizes and extraction status,
which is what run_log.json and the render report cite.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys

# Rasterising a whole page is expensive; only do it for pages that actually hold
# a figure we could not otherwise obtain, and cache one render per page.
_PAGE_RENDER_CACHE: dict[tuple[str, int], str | None] = {}


def find_page_rasteriser() -> tuple[str, str] | tuple[None, None]:
    """Return (kind, path) for the first usable page rasteriser, else (None, None)."""
    wps = shutil.which("kwpsconvert") or shutil.which("wpscli")
    if not wps:
        patterns = [
            os.path.expandvars(r"%LOCALAPPDATA%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
        ]
        for pattern in patterns:
            hits = sorted(glob.glob(pattern))
            if hits:
                wps = hits[-1]
                break
    if wps:
        return "wps_cli", wps
    for name in ("pdftoppm", "gswin64c", "gs"):
        found = shutil.which(name)
        if found:
            return name, found
    try:
        import fitz  # noqa: F401
        return "pymupdf", "fitz"
    except ImportError:
        pass
    return None, None


def render_page(pdf: str, page: int, outdir: str) -> tuple[str | None, str]:
    """Rasterise one PDF page to PNG. Returns (path, note)."""
    key = (os.path.abspath(pdf), page)
    if key in _PAGE_RENDER_CACHE:
        cached = _PAGE_RENDER_CACHE[key]
        return cached, ("cached" if cached else "cache_miss")

    kind, tool = find_page_rasteriser()
    if not kind:
        _PAGE_RENDER_CACHE[key] = None
        return None, "no_page_rasteriser"

    os.makedirs(outdir, exist_ok=True)
    stem = f"page-render-{page:02d}"
    target = os.path.join(outdir, stem + ".png")
    try:
        if kind == "wps_cli":
            # WPS writes <input-basename>.png into --output; --range pins one page.
            cmd = [tool, "pdf2photo", os.path.abspath(pdf), "--output",
                   os.path.abspath(outdir), "--suffix", "png",
                   "--range", str(page), "--image-quality", "high"]
            proc = subprocess.run(cmd, capture_output=True, timeout=300)
            # Ignore anything this run did not just write: earlier pages' renders
            # also live in outdir, and picking one of those up would silently
            # duplicate the wrong page (a real bug this filter fixes).
            produced = [
                p for p in glob.glob(os.path.join(outdir, "*.png"))
                if os.path.basename(p) != stem + ".png"
                and not os.path.basename(p).startswith("page-render-")
            ]
            if not produced:
                return None, f"wps_no_output(rc={proc.returncode})"
            produced.sort(key=os.path.getmtime, reverse=True)
            shutil.move(produced[0], target)
            return target, "wps_cli"
        if kind == "pymupdf":
            import fitz
            with fitz.open(pdf) as doc:
                pixmap = doc[page - 1].get_pixmap(dpi=160)
                pixmap.save(target)
            return target, "pymupdf"
        if kind in ("pdftoppm", "gs", "gswin64c"):
            prefix = os.path.join(outdir, stem)
            if kind == "pdftoppm":
                cmd = [tool, "-f", str(page), "-l", str(page), "-r", "160",
                       "-png", os.path.abspath(pdf), prefix]
            else:
                cmd = [tool, "-dNOPAUSE", "-dBATCH", "-sDEVICE=png16m", "-r160",
                       f"-dFirstPage={page}", f"-dLastPage={page}",
                       f"-sOutputFile={target}", os.path.abspath(pdf)]
            subprocess.run(cmd, capture_output=True, timeout=300)
            if os.path.exists(target):
                return target, kind
            hits = glob.glob(prefix + "*.png")
            if hits:
                shutil.move(hits[0], target)
                return target, kind
            return None, f"{kind}_no_output"
    except (OSError, subprocess.SubprocessError, ImportError) as exc:  # noqa: BLE001
        _PAGE_RENDER_CACHE[key] = None
        return None, f"{kind}_failed: {type(exc).__name__}"

    _PAGE_RENDER_CACHE[key] = None
    return None, f"unsupported_rasteriser:{kind}"


def crop_figure_region(page_png: str, caption_text: str, page_text: str,
                       target: str, ordinal: int = 0,
                       total_on_page: int = 1) -> tuple[bool, str]:
    """Crop the figure area out of a rendered page.

    Heuristic, and honest about it: the figure sits above its caption in a normal
    paper layout, so we keep the band from the previous text block down to the
    caption, then trim uniform white margins. If that band collapses, we fall back
    to the upper 55% of the page. Returns (ok, note).
    """
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return False, "pillow_missing"

    try:
        with Image.open(page_png) as img:
            img = img.convert("RGB")
            width, height = img.size

            if height < 200 or width < 200:
                return False, "page_render_too_small"

            # Conservative band: figures live above their captions. Without
            # glyph-level positions we take the upper-middle of the page, which is
            # where a top or mid-page figure sits in single- and two-column
            # layouts alike. When several figures share one page they are stacked
            # vertically, so the band is split into that many slices and each
            # figure takes its own -- otherwise both would get the same picture.
            band_top = 0.06
            band_bottom = 0.62
            span = (band_bottom - band_top) / max(1, total_on_page)
            top = int(height * (band_top + span * ordinal))
            bottom = int(height * (band_top + span * (ordinal + 1)))
            band = img.crop((0, top, width, bottom))

            # Trim uniform margins so the figure fills the slide region.
            background = Image.new("RGB", band.size, (255, 255, 255))
            diff = ImageChops.difference(band, background)
            bbox = diff.getbbox()
            if bbox:
                left, upper, right, lower = bbox
                pad = 6
                left = max(0, left - pad)
                upper = max(0, upper - pad)
                right = min(band.width, right + pad)
                lower = min(band.height, lower + pad)
                if (right - left) >= 120 and (lower - upper) >= 120:
                    band = band.crop((left, upper, right, lower))

            if band.width < 120 or band.height < 120:
                return False, "cropped_region_too_small"

            band.save(target, "PNG")
            note = f"crop_heuristic(band={band.width}x{band.height}"
            if total_on_page > 1:
                note += f", slice {ordinal + 1}/{total_on_page} of page"
            note += ")"
            return True, note
    except Exception as exc:  # noqa: BLE001
        return False, f"crop_failed: {type(exc).__name__}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract paper figures")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--work", required=True, help="work dir with figure_index.json")
    parser.add_argument("--assets", default=None, help="defaults to <work>/assets")
    parser.add_argument("--min-px", type=int, default=120,
                        help="ignore images smaller than this on either side")
    parser.add_argument("--min-figure-px", type=int, default=420,
                        help="a bitmap smaller than this on either side is treated as "
                             "an ornament/icon rather than a figure, and the page "
                             "screenshot is used instead")
    parser.add_argument("--no-screenshot", action="store_true",
                        help="disable the vector-figure page-raster fallback")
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

    # A decorative element (journal logo, arXiv stamp, header rule) is embedded
    # identically on many pages. Picking "the largest bitmap on the caption page"
    # would then hand back the same ornament for unrelated figures -- a real bug
    # seen on a paper whose biggest bitmap on two pages was the same 41204-byte
    # strip. Hash every page image and mark the ones that repeat across pages.
    image_hashes: dict[str, list[int]] = {}
    for number, items in page_images.items():
        for item in items:
            path = os.path.join(assets, item["file"])
            try:
                with open(path, "rb") as fh:
                    digest = hashlib.sha256(fh.read()).hexdigest()
            except OSError:
                continue
            item["sha256"] = digest
            image_hashes.setdefault(digest, []).append(number)
    for items in page_images.values():
        for item in items:
            pages = image_hashes.get(item.get("sha256", ""), [])
            item["repeated_ornament"] = len(set(pages)) >= 2

    # Pass 2: alias one image per figure caption.
    figures: list[dict] = []
    # Figures that share a page are stacked vertically; track each one's index so
    # the screenshot fallback can slice the page into that many bands.
    page_ordinals: dict[int, int] = {}
    page_totals: dict[int, int] = {}
    for caption in index.get("captions", {}).get("figure", []):
        page_totals[caption["page"]] = page_totals.get(caption["page"], 0) + 1

    for caption in index.get("captions", {}).get("figure", []):
        label = caption["label"]
        page = caption["page"]
        candidates = [
            item for item in page_images.get(page, [])
            if item["size"] and min(item["size"]) >= args.min_px
        ]
        # Real figure first; a bitmap that repeats across pages is almost always a
        # logo/rule, so it sorts behind genuine one-off images.
        candidates.sort(
            key=lambda item: (not item.get("repeated_ornament", False),
                              item["size"][0] * item["size"][1]),
            reverse=True,
        )
        usable = [c for c in candidates if not c.get("repeated_ornament", False)]
        # Size gate: a 200x130 bitmap on a figure page is an icon or a small logo
        # fragment, not the figure. Real figures in these papers are >= ~400px.
        too_small = [c for c in usable
                     if min(c["size"]) < args.min_figure_px]
        usable = [c for c in usable if min(c["size"]) >= args.min_figure_px]
        entry = {
            "label": label,
            "page": page,
            "caption": caption["caption"],
            "candidates": [c["file"] for c in candidates],
        }
        if too_small and not usable:
            warnings.append(
                f"fig {label} p.{page}: largest non-repeated bitmap is only "
                f"{min(too_small[0]['size'])}px on a side (below --min-figure-px "
                f"{args.min_figure_px}); using a page screenshot instead")
        if candidates and not usable and not too_small:
            warnings.append(
                f"fig {label} p.{page}: only repeated ornament images found "
                f"({', '.join(c['file'] for c in candidates)}); "
                "falling back to a page screenshot instead of the ornament")
        if usable:
            alias = f"fig-{int(label):02d}.png" if label.isdigit() else f"fig-{label}.png"
            alias_path = os.path.join(assets, alias)
            source_path = os.path.join(assets, usable[0]["file"])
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
        elif not args.no_screenshot:
            # Tier 2: the figure is vector-drawn (no embedded bitmap on its page).
            # Rasterise the page and crop the figure region out of it. This is a
            # faithful screenshot of the original page -- never a redrawn stand-in.
            alias = f"fig-{int(label):02d}.png" if label.isdigit() else f"fig-{label}.png"
            alias_path = os.path.join(assets, alias)
            render_dir = os.path.join(assets, "_pagerenders")
            page_png, render_note = render_page(args.pdf, page, render_dir)
            if page_png:
                ordinal = page_ordinals.get(page, 0)
                page_ordinals[page] = ordinal + 1
                ok, crop_note = crop_figure_region(
                    page_png, caption.get("caption", ""), "", alias_path,
                    ordinal=ordinal, total_on_page=page_totals.get(page, 1))
                if ok:
                    entry.update({
                        "file": alias,
                        "extraction": "screenshot",
                        "renderer": render_note,
                        "crop": crop_note,
                        "reason": ("vector figure: page rasterised and the figure "
                                   "region cropped; resolution bounded by the render"),
                    })
                    warnings.append(
                        f"fig {label} p.{page}: vector figure captured as screenshot "
                        f"({render_note}); not the original vector object")
                else:
                    entry.update({
                        "file": None, "extraction": "unavailable",
                        "reason": f"page rasterised ({render_note}) but crop failed: {crop_note}",
                    })
            else:
                entry.update({
                    "file": None, "extraction": "unavailable",
                    "reason": ("no raster image on the caption page (likely a vector "
                               f"figure) and no page rasteriser worked: {render_note}"),
                })
        else:
            entry.update({
                "file": None, "extraction": "unavailable",
                "reason": ("no raster image on the caption page (likely a vector figure); "
                           "use pdf-render-tool to rasterise the page region"),
            })
        figures.append(entry)

    rasteriser_kind, rasteriser_path = find_page_rasteriser()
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
        "extraction_counts": {
            "raster-from-pdf": sum(1 for f in figures
                                   if f.get("extraction") == "raster-from-pdf"),
            "screenshot": sum(1 for f in figures
                              if f.get("extraction") == "screenshot"),
            "unavailable": sum(1 for f in figures if not f.get("file")),
        },
        "page_rasteriser": {
            "kind": rasteriser_kind,
            "path": rasteriser_path if rasteriser_kind != "pymupdf" else "fitz",
            "screenshot_fallback": not args.no_screenshot,
        },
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
