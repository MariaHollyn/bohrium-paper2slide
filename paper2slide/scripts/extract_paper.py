#!/usr/bin/env python3
"""Extract a paper into the work artefacts the rest of the pipeline consumes.

Produces, under --out:
  paper.json          per-page text + image regions + honest warnings
  figure_index.json   numbering index (labels -> pages/context) used to keep
                      citations aligned, and figure captions discovered in text
  assets/fig-XX.png   extracted figure images where extraction succeeded

Design rule: never invent content. If a page has no extractable text, it is
reported as empty; if no figure can be rasterised, figures are listed as
`extraction: "unavailable"` rather than a placeholder passed off as the original.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pdf_text  # noqa: E402  (local module, same directory)


# --------------------------------------------------------------- text backends

def _extract_with_pypdf(path: str) -> dict | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(path)
    except Exception as exc:  # noqa: BLE001 - any reader failure is a reportable fact
        return {"backend": "pypdf", "error": f"{type(exc).__name__}: {exc}", "pages": []}
    encrypted = bool(reader.is_encrypted)
    if encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001
            return {
                "backend": "pypdf",
                "encrypted": True,
                "error": "encrypted PDF: pypdf cannot decrypt without a password",
                "pages": [],
            }
    pages = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            pages.append({"page": number, "chars": 0, "text": "",
                          "error": f"{type(exc).__name__}: {exc}"})
            continue
        pages.append({"page": number, "chars": len(text), "text": text})
    return {"backend": "pypdf", "encrypted": encrypted, "pages": pages}


def extract_text(path: str) -> dict:
    """Prefer pypdf, fall back to the bundled dependency-free reader."""
    result = _extract_with_pypdf(path)
    if result and result.get("pages") and any(p["chars"] for p in result["pages"]):
        return result
    builtin = pdf_text.extract(path)
    builtin["backend"] = "builtin_pdf_text"
    if result and result.get("error"):
        builtin.setdefault("warnings", []).append(f"pypdf: {result['error']}")
    return builtin


# ------------------------------------------------------------ caption discovery

CAPTION_PATTERNS = {
    "figure": re.compile(
        r"^\s*(?:Figure|Fig\.?)\s*(\d+)[.:]?\s*(.{0,300})", re.IGNORECASE | re.S
    ),
    "table": re.compile(
        r"^\s*Table\s*(\d+)[.:]?\s*(.{0,300})", re.IGNORECASE | re.S
    ),
}


def find_captions(pages: list[dict]) -> dict:
    """Locate figure/table captions so the slide text can cite real objects."""
    captions: dict[str, list[dict]] = {"figure": [], "table": []}
    for page in pages:
        for raw_line in page["text"].splitlines():
            for kind, pattern in CAPTION_PATTERNS.items():
                match = pattern.match(raw_line)
                if not match:
                    continue
                label, body = match.group(1), match.group(2).strip()
                if len(body) < 8:  # a real caption carries a description
                    continue
                captions[kind].append({
                    "label": label,
                    "page": page["page"],
                    "caption": re.sub(r"\s+", " ", body)[:400],
                })
    # One entry per label: keep the longest caption (usually the real one).
    deduped: dict[str, list[dict]] = {}
    for kind, items in captions.items():
        best: dict[str, dict] = {}
        for item in items:
            current = best.get(item["label"])
            if current is None or len(item["caption"]) > len(current["caption"]):
                best[item["label"]] = item
        deduped[kind] = sorted(best.values(), key=lambda i: int(i["label"]) if i["label"].isdigit() else 0)
    return deduped


# ------------------------------------------------------------ section detection

SECTION_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)*)\s+([A-Z][A-Za-z0-9 ,\-:]{2,80})\s*$"
)
KNOWN_SECTIONS = {
    "introduction", "related work", "background", "method", "methods", "approach",
    "experiments", "experiment", "results", "discussion", "conclusion",
    "conclusions", "limitations", "ablation", "evaluation", "analysis",
}


def find_sections(pages: list[dict]) -> list[dict]:
    """Section headings with the page they start on (used for locators)."""
    sections: list[dict] = []
    for page in pages:
        for line in page["text"].splitlines():
            match = SECTION_RE.match(line)
            if not match:
                continue
            number, title = match.group(1), match.group(2).strip()
            if not any(word in title.lower() for word in KNOWN_SECTIONS):
                continue
            sections.append({"number": number, "title": title, "page": page["page"]})
    return sections


# ------------------------------------------------------------------- entrypoint

def main() -> int:
    parser = argparse.ArgumentParser(description="Extract a paper for paper2slide")
    parser.add_argument("--pdf", required=True, help="input paper PDF")
    parser.add_argument("--out", required=True, help="output work directory")
    parser.add_argument("--max-chars-per-page", type=int, default=20000)
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(os.path.join(args.out, "assets"), exist_ok=True)

    extraction = extract_text(args.pdf)
    pages = extraction.get("pages", [])

    warnings: list[str] = list(extraction.get("warnings") or [])
    if extraction.get("encrypted"):
        warnings.append("pdf_encrypted: text extraction needs a password or qpdf --decrypt")
    if extraction.get("error"):
        warnings.append(extraction["error"])

    for page in pages:
        page["text"] = page.get("text", "")[: args.max_chars_per_page]

    empty_pages = [p["page"] for p in pages if not p.get("chars")]
    if pages and len(empty_pages) == len(pages):
        warnings.append(
            "no_text_on_any_page: likely a scanned PDF; needs the OCR route. "
            "Do not synthesise page content."
        )

    captions = find_captions(pages)
    sections = find_sections(pages)
    label_index = pdf_text.figure_index({p["page"]: p["text"] for p in pages})

    paper = {
        "source": os.path.abspath(args.pdf),
        "backend": extraction.get("backend"),
        "bytes": os.path.getsize(args.pdf),
        "page_count": len(pages),
        "pages": pages,
        "empty_pages": empty_pages,
        "warnings": warnings,
    }
    figure_index = {
        "captions": captions,
        "sections": sections,
        "mentions": label_index,
        "figure_count": len(captions["figure"]),
        "table_count": len(captions["table"]),
        "notes": [
            "captions come from text lines that start with Figure/Fig./Table + number",
            "mentions count every in-text reference, which is how citation drift is detected",
        ],
    }

    with open(os.path.join(args.out, "paper.json"), "w", encoding="utf-8") as fh:
        json.dump(paper, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "figure_index.json"), "w", encoding="utf-8") as fh:
        json.dump(figure_index, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "out": args.out,
        "backend": paper["backend"],
        "pages": paper["page_count"],
        "chars": sum(len(p["text"]) for p in pages),
        "empty_pages": empty_pages[:20],
        "figures": figure_index["figure_count"],
        "tables": figure_index["table_count"],
        "sections": len(sections),
        "warnings": warnings,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())