#!/usr/bin/env python3
"""Report which capabilities are actually available in this runtime.

The Skill must never claim a check it did not run. This script is the honest
inventory: it probes every optional dependency and every export backend, then
prints a JSON verdict the agent can act on. It exits 0 even when capabilities are
missing -- missing capability is a fact to record, not a crash.
"""
from __future__ import annotations

import importlib.util
import json
import glob
import os
import shutil
import subprocess
import sys
import tempfile


def module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def binary_available(name: str) -> str | None:
    return shutil.which(name)


def powerpoint_com() -> dict:
    """Windows-only: is PowerPoint reachable through COM for rendering?"""
    if sys.platform != "win32":
        return {"available": False, "reason": "not_windows"}
    script = (
        "try { $app = New-Object -ComObject PowerPoint.Application; "
        "$v = $app.Version; $app.Quit(); "
        "Write-Output \"OK:$v\" } catch { Write-Output \"NO\" }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "reason": f"probe_failed: {exc}"}
    out = (proc.stdout or "").strip()
    if out.startswith("OK:"):
        return {"available": True, "version": out.split(":", 1)[1]}
    return {"available": False, "reason": "com_unavailable"}


def soffice() -> dict:
    for candidate in ("soffice", "libreoffice"):
        found = binary_available(candidate)
        if found:
            try:
                proc = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=60)
                return {"available": True, "path": found, "version": (proc.stdout or "").strip()[:120]}
            except (OSError, subprocess.SubprocessError):
                return {"available": True, "path": found, "version": None}
    return {"available": False, "reason": "soffice_not_found"}


def wps_cli() -> dict:
    """WPS's headless converter is the most reliable export path on WPS machines."""
    found = shutil.which("kwpsconvert") or shutil.which("wpscli")
    if not found:
        patterns = [
            os.path.expandvars(r"%LOCALAPPDATA%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe"),
        ]
        for pattern in patterns:
            hits = sorted(glob.glob(pattern))
            if hits:
                found = hits[-1]
                break
    if not found:
        return {"available": False, "reason": "wps_cli_not_found"}
    return {"available": True, "path": found,
            "supports": ["ppt2pdf", "ppt2photo"]}


def pdf_text_route() -> dict:
    """Which PDF text extractor should the pipeline use?"""
    routes = []
    if module_available("pypdf"):
        routes.append("pypdf")
    if module_available("fitz"):
        routes.append("pymupdf")
    if binary_available("pdftotext"):
        routes.append("pdftotext")
    # The bundled dependency-free reader always exists next to this file.
    try:
        import pdf_text  # noqa: F401  (same directory)
        routes.append("builtin_pdf_text")
    except ImportError:
        pass
    return {"routes": routes, "preferred": routes[0] if routes else None}


def main() -> int:
    report = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "modules": {
            name: module_available(name)
            for name in ("pptx", "PIL", "pypdf", "fitz", "numpy")
        },
        "binaries": {
            name: binary_available(name)
            for name in ("pdftotext", "pdftoppm", "qpdf", "soffice", "tesseract")
        },
        "pdf_text": pdf_text_route(),
        "render_backends": {
            "wps_cli": wps_cli(),
            "powerpoint_com": powerpoint_com(),
            "libreoffice": soffice(),
        },
        "notes": [],
    }

    if not report["modules"]["pptx"]:
        report["notes"].append(
            "python-pptx missing: deck cannot be generated. Install python-pptx>=0.6.21."
        )
    if not report["modules"]["PIL"]:
        report["notes"].append(
            "Pillow missing: preview PNG inspection is unavailable; PDF export may still work."
        )
    if not report["pdf_text"]["routes"]:
        report["notes"].append(
            "no PDF text route: cannot read the paper. Treat result as failed, do not invent content."
        )
    usable_render = (
        report["render_backends"]["wps_cli"].get("available")
        or
        report["render_backends"]["powerpoint_com"].get("available")
        or report["render_backends"]["libreoffice"].get("available")
    )
    if not usable_render:
        report["notes"].append(
            "no export backend: deck.pptx can still be produced, but deck.pdf and preview/*.png "
            "cannot. Record render_unavailable in run_log.json and set status=partial."
        )

    report["ready_for_full_pipeline"] = bool(
        report["modules"]["pptx"] and usable_render and report["pdf_text"]["routes"]
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
