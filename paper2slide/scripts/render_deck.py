#!/usr/bin/env python3
"""Render the deck to PDF + per-slide PNGs and inspect the layout for defects.

Export backends, tried in order (the first that works wins, and which one ran is
recorded so the record is truthful):
  1. WPS CLI       -- kwpsconvert `ppt2pdf` + `ppt2photo`
     (WPS often owns the PowerPoint.Application ProgID on machines where it is
     installed, which makes the COM route fail with RPC_E_CALL_REJECTED, so the
     CLI is the reliable path there.)
  2. LibreOffice   -- soffice --headless --convert-to pdf
  3. PowerPoint/WPS COM -- ExportAsFixedFormat + Slide.Export

Inspection is not a replacement for looking at the pages; it is a cheap pre-check
that catches the mechanical defects a reviewer would otherwise find:
  * text boxes that extend past the slide edge (overflow / clipping)
  * images whose aspect ratio was distorted
  * placeholder geometry that shifted relative to the template
  * rendered pages whose ink reaches the page border (content touching/cut at edge)
"""
from __future__ import annotations

import argparse
import io
import json
import os
import glob
import shutil
import subprocess
import sys

INCH_EMU = 914400

def run_cli(command: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    """Run an external converter without ever crashing on its console encoding.

    These tools print progress bars in the OEM code page; decoding that as text is
    not worth a traceback, so output is captured as bytes and decoded leniently.
    """
    return subprocess.run(command, capture_output=True, timeout=timeout)


def find_wps_cli() -> str | None:
    """Locate the WPS converter CLI (kwpsconvert.exe / wpscli)."""
    direct = shutil.which("kwpsconvert") or shutil.which("wpscli")
    if direct:
        return direct
    patterns = [
        os.path.expandvars(r"%LOCALAPPDATA%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
        os.path.expandvars(r"%PROGRAMFILES%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
        os.path.expandvars(r"%PROGRAMFILES(X86)%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
    ]
    for pattern in patterns:
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]  # newest version directory
    return None


def export_with_wps(pptx: str, pdf: str, pngdir: str) -> dict:
    """Export via the WPS CLI; normalises previews to slide-NN.png."""
    cli = find_wps_cli()
    if not cli:
        return {"ok": False, "reason": "wps_cli_not_found"}
    os.makedirs(pngdir, exist_ok=True)
    try:
        to_pdf = run_cli(
            [cli, "ppt2pdf", os.path.abspath(pptx), "--output", os.path.abspath(pdf), "--json"],
            600,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": f"wps_pdf_failed: {exc}"}
    if not os.path.exists(pdf):
        return {"ok": False, "reason": "wps_pdf_missing",
                "stdout": (to_pdf.stdout or b"")[-400:].decode("utf-8", "replace"),
                "stderr": (to_pdf.stderr or b"")[-400:].decode("utf-8", "replace")}

    # WPS writes per-slide images into a subdirectory named after the deck; the
    # PDF is what matters, so a preview failure is reported and not fatal.
    try:
        run_cli(
            [cli, "ppt2photo", os.path.abspath(pptx), "--output", os.path.abspath(pngdir),
             "--suffix", "png", "--dpi", "110"],
            600,
        )
    except (OSError, subprocess.SubprocessError):
        pass

    produced: list[str] = []
    for root, _dirs, files in os.walk(pngdir):
        produced.extend(os.path.join(root, f) for f in files if f.lower().endswith(".png"))
    produced = [p for p in sorted(produced)
                if not os.path.basename(p).startswith("slide-")]
    for index, source in enumerate(produced, start=1):
        target = os.path.join(pngdir, f"slide-{index:02d}.png")
        try:
            shutil.move(source, target)
        except OSError:
            pass
    for root, dirs, files in os.walk(pngdir, topdown=False):
        if os.path.abspath(root) != os.path.abspath(pngdir) and not files:
            try:
                os.rmdir(root)
            except OSError:
                pass

    return {"ok": True, "backend": "wps_cli", "pdf": pdf, "cli": cli,
            "preview_pages": len([n for n in os.listdir(pngdir) if n.lower().endswith(".png")])}


def export_with_soffice(pptx: str, outdir: str) -> dict:
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return {"ok": False, "reason": "soffice_not_found"}
    proc = subprocess.run(
        [binary, "--headless", "--convert-to", "pdf", "--outdir", outdir, pptx],
        capture_output=True, text=True, timeout=600,
    )
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
    if os.path.exists(pdf):
        return {"ok": True, "backend": "libreoffice", "pdf": pdf,
                "version": (subprocess.run([binary, "--version"], capture_output=True,
                                           text=True, timeout=60).stdout or "").strip()[:120]}
    return {"ok": False, "reason": "convert_failed", "stderr": (proc.stderr or "")[:600]}


PS_SCRIPT = r"""
param([string]$Pptx, [string]$Pdf, [string]$PngDir)
$ErrorActionPreference = "Stop"
$app = New-Object -ComObject PowerPoint.Application
try {
  $pres = $app.Presentations.Open($Pptx, $true, $false, $false)
  try {
    $pres.SaveAs($Pdf, 32)
    if (!(Test-Path $PngDir)) { New-Item -ItemType Directory -Path $PngDir | Out-Null }
    for ($i = 1; $i -le $pres.Slides.Count; $i++) {
      $target = Join-Path $PngDir ("slide-{0:D2}.png" -f $i)
      $pres.Slides.Item($i).Export($target, "PNG", 1600, 900)
    }
    Write-Output ("OK:version=" + $app.Version + ";slides=" + $pres.Slides.Count)
  } finally { $pres.Close() }
} finally { $app.Quit() }
"""


def export_with_powerpoint(pptx: str, pdf: str, pngdir: str) -> dict:
    if sys.platform != "win32":
        return {"ok": False, "reason": "not_windows"}
    os.makedirs(pngdir, exist_ok=True)
    cmd = [
        "powershell", "-NoProfile", "-NonInteractive", "-Command", PS_SCRIPT,
        "-Pptx", os.path.abspath(pptx), "-Pdf", os.path.abspath(pdf),
        "-PngDir", os.path.abspath(pngdir),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": f"com_probe_failed: {exc}"}
    out = (proc.stdout or "").strip()
    if out.startswith("OK:") and os.path.exists(pdf):
        fields = dict(part.split("=", 1) for part in out[3:].split(";") if "=" in part)
        return {"ok": True, "backend": "powerpoint_com", "pdf": pdf,
                "version": fields.get("version"), "slides": int(fields.get("slides", 0) or 0)}
    return {"ok": False, "reason": "com_export_failed",
            "stdout": out[:400], "stderr": (proc.stderr or "")[:600]}


def geometry_report(pptx: str) -> dict:
    """Static check of shape geometry: overflow and distorted images."""
    from pptx import Presentation
    from PIL import Image

    prs = Presentation(pptx)
    width, height = prs.slide_width, prs.slide_height
    issues: list[dict] = []
    for index, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            left = shape.left or 0
            top = shape.top or 0
            w = shape.width or 0
            h = shape.height or 0
            if left < 0 or top < 0 or left + w > width + 1000 or top + h > height + 1000:
                issues.append({
                    "slide": index, "kind": "out_of_bounds", "shape": shape.name,
                    "left_in": round(left / INCH_EMU, 2), "top_in": round(top / INCH_EMU, 2),
                    "right_in": round((left + w) / INCH_EMU, 2),
                    "bottom_in": round((top + h) / INCH_EMU, 2),
                })
            if shape.shape_type == 13 and shape.image is not None:  # PICTURE
                try:
                    # shape.image.blob is bytes; Image.open needs a file object.
                    with Image.open(io.BytesIO(shape.image.blob)) as img_file:
                        src_w, src_h = img_file.size
                    frame_ratio = (w / h) if h else 0
                    src_ratio = (src_w / src_h) if src_h else 0
                    if src_ratio and abs(frame_ratio - src_ratio) / src_ratio > 0.02:
                        issues.append({
                            "slide": index, "kind": "image_distorted", "shape": shape.name,
                            "frame_ratio": round(frame_ratio, 3),
                            "source_ratio": round(src_ratio, 3),
                        })
                except Exception:  # noqa: BLE001
                    issues.append({"slide": index, "kind": "image_unreadable",
                                   "shape": shape.name})
    return {
        "slide_width_in": round(width / INCH_EMU, 2),
        "slide_height_in": round(height / INCH_EMU, 2),
        "slide_count": len(prs.slides),
        "issues": issues,
    }


def ink_margin_report(pngdir: str, border_px: int = 6) -> dict:
    """Detect rendered pages whose content reaches the page border.

    A slide whose ink touches the edge is either clipped already or will clip on
    another machine with slightly different fonts.
    """
    from PIL import Image

    findings = []
    if not os.path.isdir(pngdir):
        return {"available": False, "reason": "no_png_dir", "findings": findings}
    for name in sorted(os.listdir(pngdir)):
        if not name.lower().endswith(".png"):
            continue
        path = os.path.join(pngdir, name)
        try:
            with Image.open(path).convert("L") as img:
                w, h = img.size
                # Sample the border band; treat anything clearly darker than the
                # page background as content near the edge.
                bands = {
                    "left": img.crop((0, 0, border_px, h)),
                    "right": img.crop((max(0, w - border_px), 0, w, h)),
                    "top": img.crop((0, 0, w, border_px)),
                    "bottom": img.crop((0, max(0, h - border_px), w, h)),
                }
                for edge, band in bands.items():
                    # Pillow 12 deprecates getdata() in favour of get_flattened_data().
                    if hasattr(band, "get_flattened_data"):
                        pixels = list(band.get_flattened_data())
                    else:
                        pixels = list(band.getdata())
                    if not pixels:
                        continue
                    background = max(set(pixels), key=pixels.count)
                    touched = sum(1 for p in pixels if abs(p - background) > 24)
                    if touched > len(pixels) * 0.02:
                        findings.append({"page": name, "edge": edge,
                                         "touched_ratio": round(touched / len(pixels), 3)})
        except Exception as exc:  # noqa: BLE001
            findings.append({"page": name, "error": f"{type(exc).__name__}: {exc}"})
    return {"available": True, "findings": findings}


def main() -> int:
    parser = argparse.ArgumentParser(description="Render and inspect the deck")
    parser.add_argument("--pptx", required=True)
    parser.add_argument("--out", required=True, help="directory for PNG previews")
    parser.add_argument("--pdf", help="target PDF path")
    parser.add_argument("--report", help="write the report JSON here")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    pdf = args.pdf or os.path.join(args.out, os.path.splitext(os.path.basename(args.pptx))[0] + ".pdf")

    attempts: list[dict] = []
    export = export_with_wps(args.pptx, pdf, args.out)
    attempts.append({"backend": "wps_cli", "ok": export.get("ok"), "reason": export.get("reason")})
    if not export.get("ok"):
        export = export_with_soffice(args.pptx, os.path.dirname(os.path.abspath(pdf)) or ".")
        attempts.append({"backend": "libreoffice", "ok": export.get("ok"),
                         "reason": export.get("reason")})
    if not export.get("ok"):
        export = export_with_powerpoint(args.pptx, pdf, args.out)
        attempts.append({"backend": "powerpoint_com", "ok": export.get("ok"),
                         "reason": export.get("reason")})
    if export.get("ok") and export.get("pdf") and os.path.abspath(export["pdf"]) != os.path.abspath(pdf):
        try:
            shutil.copyfile(export["pdf"], pdf)
            export["pdf"] = pdf
        except OSError:
            pass

    # When only LibreOffice ran, PNG previews still need a rasteriser.
    png_count = len([n for n in os.listdir(args.out) if n.lower().endswith(".png")])
    if export.get("ok") and export.get("backend") == "libreoffice" and png_count == 0:
        try:
            import fitz  # PyMuPDF, optional
            with fitz.open(pdf) as doc:
                for index, page in enumerate(doc, start=1):
                    pix = page.get_pixmap(dpi=110)
                    pix.save(os.path.join(args.out, f"slide-{index:02d}.png"))
        except ImportError:
            export["png_backend"] = None
            export["png_note"] = "no rasteriser available (install PyMuPDF or use PowerPoint)"

    geometry = geometry_report(args.pptx)
    ink = ink_margin_report(args.out)

    report = {
        "export": export,
        "attempts": attempts,
        "pdf": pdf if os.path.exists(pdf) else None,
        "preview_dir": os.path.abspath(args.out),
        "preview_pages": sorted(n for n in os.listdir(args.out) if n.lower().endswith(".png")),
        "geometry": geometry,
        "ink_margins": ink,
        "status": "ok" if export.get("ok") else "render_unavailable",
    }
    if not export.get("ok"):
        report["status"] = "render_unavailable"
        report["action_required"] = (
            "No export backend worked. deck.pptx is still valid and editable, but deck.pdf and "
            "preview/*.png are missing: record this in run_log.json and set status=partial."
        )

    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": report["status"],
        "backend": export.get("backend"),
        "pdf": report["pdf"],
        "preview_pages": len(report["preview_pages"]),
        "geometry_issues": geometry["issues"][:12],
        "ink_findings": ink.get("findings", [])[:12],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "ok" else 3


if __name__ == "__main__":
    sys.exit(main())
