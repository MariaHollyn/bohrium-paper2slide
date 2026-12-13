#!/usr/bin/env python3
"""Validate the page-level evidence map against the extracted paper.

This is the gate that prevents the failure modes the challenge names explicitly:
cite a figure that does not exist, quote a number that is not in the paper, or
present an illustrative diagram as experimental evidence.

Checks (each produces a machine-readable finding, never a silent pass):
  citation_exists      every Fig./Table label cited must exist in figure_index
  page_matches         the cited page must be the page the caption actually is on
  verbatim_in_source   quoted_value / verbatim must appear in that page's text
  evidence_strength    illustrative sources must not be used for direct claims
  coverage             every slide must have at least one source, or be flagged
  unit_present         quantitative claims must carry a unit or a scale marker

Exit codes: 0 = all good, 1 = blocking findings, 2 = only warnings.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

SEVERITY_ORDER = {"blocking": 2, "warning": 1, "info": 0}


def normalise(text: str) -> str:
    """Compare on content, not typography: collapse whitespace/dashes/spaces."""
    text = text.replace("\u00a0", " ").replace("\u2212", "-").replace("\u2013", "-")
    text = text.replace("\u2014", "-").replace("\u2019", "'").replace("\u201c", '"')
    text = text.replace("\u201d", '"')
    return re.sub(r"\s+", "", text).lower()


def find_page(paper: dict, page_number: int) -> str:
    for page in paper.get("pages", []):
        if page.get("page") == page_number:
            return page.get("text", "")
    return ""


def check(evidence: dict, paper: dict, index: dict, strict: bool) -> dict:
    findings: list[dict] = []
    captions = index.get("captions", {})
    caption_by_label = {
        "figure": {c["label"]: c for c in captions.get("figure", [])},
        "table": {c["label"]: c for c in captions.get("table", [])},
    }
    all_page_text = normalise("\n".join(p.get("text", "") for p in paper.get("pages", [])))

    def add(kind: str, severity: str, slide, detail: str) -> None:
        findings.append({"check": kind, "severity": severity, "slide": slide, "detail": detail})

    slides = evidence.get("slides") or []
    if not slides:
        add("coverage", "blocking", None, "evidence_map has no slides[] entries")

    for entry in slides:
        slide = entry.get("slide")
        support = entry.get("support", "none")
        sources = entry.get("sources") or []

        # --- slide-level completeness
        if not entry.get("claim"):
            add("claim_present", "blocking", slide, "slide has no claim text")
        if not sources and support != "none":
            add("coverage", "blocking", slide,
                f"support={support} but no sources[] given")

        if support == "none":
            add("coverage", "warning", slide,
                "slide declares support=none (unmapped); keep it out of the main narrative "
                "or record why it stays")
            continue

        for source in sources:
            kind = source.get("kind", "unknown")
            ref = str(source.get("ref", "")).strip()
            locator = source.get("locator") or {}
            page_number = locator.get("page")

            # --- citation_exists
            if ref and kind in ("figure", "table"):
                label_match = re.search(r"(\d+[a-z]?)", ref)
                label = label_match.group(1) if label_match else ref
                known = caption_by_label[kind].get(label)
                if not known:
                    add("citation_exists", "blocking", slide,
                        f"{kind} '{ref}' is not in the paper's figure/table index "
                        f"(known {kind}s: {sorted(caption_by_label[kind])[:12]})")
                    continue
                # --- page_matches
                if page_number is not None and known["page"] != page_number:
                    add("page_matches", "blocking", slide,
                        f"{kind} {label} caption is on page {known['page']} "
                        f"but locator says page {page_number}")

            # --- verbatim_in_source
            quoted = source.get("quoted_value")
            verbatim = source.get("verbatim")
            target_page_text = find_page(paper, page_number) if page_number else ""
            for probe, field in ((quoted, "quoted_value"), (verbatim, "verbatim")):
                if not probe:
                    continue
                needle = normalise(str(probe))
                if len(needle) < 2:
                    continue
                if target_page_text and needle in normalise(target_page_text):
                    continue
                if needle in all_page_text:
                    if target_page_text:
                        add("verbatim_in_source", "warning", slide,
                            f"{field} '{probe}' found elsewhere in the paper but NOT on cited page "
                            f"{page_number}")
                    continue
                add("verbatim_in_source", "blocking", slide,
                    f"{field} '{probe}' does not appear anywhere in the extracted paper text")

            # --- evidence_strength
            strength = source.get("strength") or source.get("kind")
            if support == "direct" and strength in ("illustrative", "diagram", "concept"):
                add("evidence_strength", "blocking", slide,
                    f"slide claims direct evidence but source {ref or kind} is illustrative "
                    "(schematic/concept figure); label it as a schematic or demote the claim")

            # --- unit_present for quantitative claims
            claim = entry.get("claim", "")
            if re.search(r"\d", claim) and not re.search(r"[%\u00b0]|\b(?:x|times|ms|s|GB|MB|KB|nm|"
                                                        r"mm|cm|m|km|kg|g|mg|mL|L|mol|K|C|F|V|W|"
                                                        r"Hz|dB|bit|byte|pt|px|em|pt)\b", claim):
                if not source.get("unit"):
                    add("unit_present", "warning", slide,
                        "claim contains a number but neither the claim nor the source declares a unit")

    counts = {"blocking": 0, "warning": 0, "info": 0}
    for finding in findings:
        counts[finding["severity"]] += 1
    blocking = [f for f in findings if f["severity"] == "blocking"]
    warnings = [f for f in findings if f["severity"] == "warning"]

    status = "failed" if blocking else ("partial" if warnings else "passed")
    if strict and warnings:
        status = "failed"

    return {
        "status": status,
        "counts": counts,
        "blocking": blocking,
        "warnings": warnings,
        "slides_checked": len(slides),
        "labels_known": {
            "figure": sorted(caption_by_label["figure"]),
            "table": sorted(caption_by_label["table"]),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate page-level evidence map")
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--paper", required=True, help="paper.json from extract_paper.py")
    parser.add_argument("--index", required=True, help="figure_index.json")
    parser.add_argument("--strict", action="store_true", help="treat warnings as failures")
    parser.add_argument("--out", help="write the report JSON here")
    args = parser.parse_args()

    with open(args.evidence, encoding="utf-8") as fh:
        evidence = json.load(fh)
    with open(args.paper, encoding="utf-8") as fh:
        paper = json.load(fh)
    with open(args.index, encoding="utf-8") as fh:
        index = json.load(fh)

    report = check(evidence, paper, index, args.strict)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": report["status"],
        "counts": report["counts"],
        "slides_checked": report["slides_checked"],
        "blocking": report["blocking"][:20],
        "warnings": report["warnings"][:20],
    }, ensure_ascii=False, indent=2))

    if report["status"] == "failed":
        return 1
    if report["status"] == "partial":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())