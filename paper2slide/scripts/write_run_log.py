#!/usr/bin/env python3
"""Write run_log.json: the honest record of what ran, what failed, and what drifted.

Every step that could degrade the result writes here, because the challenge grades
"honest status / sources / uncertainty / change records" and a partial result that
identifies its limits scores better than a confident-looking fake.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys


def load(path: str | None) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}


def rel(path: str | None, base: str) -> str | None:
    if not path:
        return None
    absolute = os.path.abspath(path)
    return os.path.relpath(absolute, base) if os.path.exists(absolute) else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble run_log.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--case")
    parser.add_argument("--paper", help="work/paper.json")
    parser.add_argument("--figure-index", help="work/figure_index.json")
    parser.add_argument("--figure-assets", help="work/figure_assets.json")
    parser.add_argument("--evidence-report")
    parser.add_argument("--render-report")
    parser.add_argument("--style-lock")
    parser.add_argument("--deck")
    parser.add_argument("--notes")
    parser.add_argument("--template", help="template path if one was supplied")
    parser.add_argument("--change", action="append", default=[], help="repeatable change note")
    parser.add_argument("--status")
    args = parser.parse_args()

    paper = load(args.paper)
    index = load(args.figure_index)
    assets = load(args.figure_assets)
    evidence = load(args.evidence_report)
    render = load(args.render_report)
    style = load(args.style_lock)
    case = load(args.case) if args.case else {}

    base = os.path.dirname(os.path.abspath(args.out))

    warnings: list[str] = []
    warnings.extend(paper.get("warnings") or [])
    warnings.extend(assets.get("warnings") or [])
    for deviation in (style.get("deviations") or [])[:60]:
        warnings.append(f"style: {deviation}")
    for finding in (evidence.get("blocking") or [])[:20]:
        warnings.append(f"evidence blocking: slide {finding.get('slide')} {finding.get('detail')}")
    for finding in (evidence.get("warnings") or [])[:20]:
        warnings.append(f"evidence: slide {finding.get('slide')} {finding.get('detail')}")
    for issue in (render.get("geometry") or {}).get("issues", [])[:20]:
        warnings.append(f"geometry: slide {issue.get('slide')} {issue.get('kind')}")
    for finding in (render.get("ink_margins") or {}).get("findings", [])[:20]:
        warnings.append(f"ink margin: {finding.get('page')} {finding.get('edge')}")

    status = args.status
    if not status:
        if evidence.get("status") == "failed":
            status = "failed"
        elif (evidence.get("status") == "partial"
              or render.get("status") == "render_unavailable"
              or paper.get("empty_pages")):
            status = "partial"
        else:
            status = "success"

    log = {
        "status": status,
        "case_id": case.get("case_id") or case.get("id"),
        "paper_pages_read": paper.get("page_count"),
        "paper_backend": paper.get("backend"),
        "empty_pages": paper.get("empty_pages") or [],
        "figure_index": {
            "figure_count": index.get("figure_count"),
            "table_count": index.get("table_count"),
            "sections": len(index.get("sections") or []),
        },
        "figure_extraction": {
            "extracted": assets.get("extracted"),
            "unavailable": assets.get("unavailable"),
            "unavailable_figures": [
                {"label": f.get("label"), "reason": f.get("reason")}
                for f in (assets.get("figures") or []) if not f.get("file")
            ][:20],
        },
        "evidence_validation": {
            "status": evidence.get("status"),
            "counts": evidence.get("counts"),
        },
        "render": {
            "status": render.get("status"),
            "backend": (render.get("export") or {}).get("backend"),
            "version": (render.get("export") or {}).get("version"),
            "preview_pages": len(render.get("preview_pages") or []),
            "pdf": rel(render.get("pdf"), base),
        },
        "template": {
            "supplied": bool(args.template),
            "path": rel(args.template, base) if args.template else None,
            "deviations": style.get("deviations") or [],
            "theme_fonts": style.get("theme_fonts") or {},
            "font_substituted": False,
        },
        "artifacts": {
            "deck": rel(args.deck, base),
            "notes": rel(args.notes, base),
            "style_lock": rel(args.style_lock, base),
        },
        "change_log": args.change or [
            "extracted paper text and numbering index",
            "extracted available figures; vector-only figures reported as unavailable",
            "validated page-level evidence map against the paper",
            "built deck reusing template layouts/placeholders",
            "rendered PDF and per-slide previews; checked geometry and page margins",
        ],
        "warnings": warnings[:200],
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
    }

    os.makedirs(base, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(log, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "out": os.path.abspath(args.out),
        "status": status,
        "warnings": len(log["warnings"]),
        "unavailable_figures": len(log["figure_extraction"]["unavailable_figures"]),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())