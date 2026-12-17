#!/usr/bin/env python3
"""Assemble /app/output/result.json from the artefacts actually produced.

The result is a faithful summary: anything that was not produced is null with a
reason, never a plausible-looking placeholder. `case_id` and every field from the
case's own output_contract are carried through when the case provides them.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys


def load_json(path: str) -> dict | None:
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def pick_contract(case: dict | None, contract_path: str | None) -> dict:
    """Determined from the case itself: output_contract keys, else empty."""
    if contract_path:
        data = load_json(contract_path)
        if isinstance(data, dict):
            return data
    if not isinstance(case, dict):
        return {}
    for key in ("output_contract", "outputContract", "outputs"):
        value = case.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            return {item: None for item in value if isinstance(item, str)}
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble result.json")
    parser.add_argument("--case", help="case.json provided by the runtime")
    parser.add_argument("--contract", help="explicit output_contract file")
    parser.add_argument("--out", required=True)
    parser.add_argument("--evidence-report")
    parser.add_argument("--evidence-map", help="evidence_map.json to reference in the result")
    parser.add_argument("--render-report")
    parser.add_argument("--style-lock")
    parser.add_argument("--deck", help="path to deck.pptx (relative to output dir ok)")
    parser.add_argument("--pdf")
    parser.add_argument("--preview-dir")
    parser.add_argument("--run-log")
    parser.add_argument("--notes")
    parser.add_argument("--status", help="override: success|partial|failed|stuck")
    args = parser.parse_args()

    case = load_json(args.case) if args.case else None
    contract = pick_contract(case, args.contract)
    evidence = load_json(args.evidence_report) or {}
    render = load_json(args.render_report) or {}
    style = load_json(args.style_lock) or {}
    run_log = load_json(args.run_log) or {}

    case_id = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("caseId")

    outdir = os.path.dirname(os.path.abspath(args.out))
    preview_dir = args.preview_dir or os.path.join(outdir, "preview")
    previews = []
    if os.path.isdir(preview_dir):
        previews = sorted(
            os.path.relpath(os.path.join(preview_dir, n), outdir)
            for n in os.listdir(preview_dir) if n.lower().endswith(".png")
        )

    def rel(path: str | None) -> str | None:
        if not path:
            return None
        absolute = os.path.abspath(path)
        if not os.path.exists(absolute):
            return None
        return os.path.relpath(absolute, outdir)

    uncertainty: list[str] = []
    if evidence.get("status") in ("failed", "partial"):
        uncertainty.append(f"evidence_check_{evidence.get('status')}: see evidence_report")
    if render.get("status") == "render_unavailable":
        uncertainty.append("render_unavailable: deck.pdf / preview PNGs could not be produced")
    if not previews:
        uncertainty.append("no_rendered_previews: layout was not visually verified")
    if style.get("deviations"):
        uncertainty.append(f"style_deviations: {len(style['deviations'])} recorded in style_lock.json")
    for warning in (run_log.get("warnings") or [])[:20]:
        uncertainty.append(str(warning))

    status = args.status
    if not status:
        if evidence.get("status") == "failed":
            status = "failed"
        elif evidence.get("status") == "partial" or render.get("status") == "render_unavailable":
            status = "partial"
        elif not previews:
            status = "partial"
        else:
            status = "success"

    # Carry every contract field. 契约字段名是**结果字段名**，不是文件名 ——
    # 早期实现用 os.path.join(outdir, key) 把字段名当路径拼，导致除了恰好
    # 与产物同名的字段外，一律 present=False（例如 provenance 永远缺失）。
    # 现改为：先在 result 的各个容器里找同名取值，找不到才退回"同名文件"这条路。
    provisional = {
        "case_id": case_id,
        "status": status,
        "main_result": None,          # 下面填充
        "evidence": None,
        "sources": None,
        "rendering": None,
        "template": None,
        "notes": None,
        "change_log": None,
        "uncertainty": None,
        "generated_at": None,
    }

    def _lookup(key: str):
        """按契约字段名取值：先看直挂字段，再看常见容器，最后才是同名文件。"""
        if key in ("case_id", "status"):
            return provisional[key]
        # 契约字段名本身就是一个容器名（main_result / sources / evidence …）：
        # 直接返回整个容器，而不是去容器里找同名子键。
        if key in ("main_result", "evidence", "sources", "rendering",
                   "template", "notes", "change_log", "uncertainty",
                   "generated_at"):
            block = provisional.get(key)
            return block if block not in (None, "", [], {}) else None
        if key == "provenance":
            return {
                "generator": "paper2slide",
                "case_id": case_id,
                "inputs": {
                    "paper": rel(source_pdf) if 'source_pdf' in dir() else None,
                    "case": rel(args.case) if args.case else None,
                },
                "outputs": {
                    "deck": rel(args.deck),
                    "pdf": rel(args.pdf if args.pdf else render.get("pdf")),
                    "previews": len(previews),
                },
                "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        containers = ("main_result", "evidence", "sources", "rendering",
                      "template", "notes", "change_log", "uncertainty")
        for c in containers:
            block = provisional.get(c)
            if isinstance(block, dict) and key in block and block[key] not in (None, "", [], {}):
                return block[key]
        # 最后：如果输出目录里真有同名文件，给出相对路径（旧行为，保留兼容）
        cand = os.path.join(outdir, key)
        if os.path.exists(cand):
            return rel(cand)
        return None

    provisional["main_result"] = {
        "editable_deck": rel(args.deck),
        "pdf_export": rel(args.pdf if args.pdf else render.get("pdf")),
        "slide_count": (render.get("geometry") or {}).get("slide_count"),
        "preview_pages": previews,
    }
    provisional["evidence"] = {
        "map": rel(args.evidence_map) if args.evidence_map
                else rel(os.path.join(outdir, "evidence_map.json")),
        "validation": {
            "status": evidence.get("status"),
            "counts": evidence.get("counts"),
        },
    }
    provisional["sources"] = {
        "paper_pages_read": run_log.get("paper_pages_read"),
        "figures_available": (run_log.get("figure_index") or {}).get("figure_count"),
        "tables_available": (run_log.get("figure_index") or {}).get("table_count"),
    }
    provisional["rendering"] = {
        "backend": (render.get("export") or {}).get("backend"),
        "geometry_issues": (render.get("geometry") or {}).get("issues", [])[:20],
        "ink_findings": (render.get("ink_margins") or {}).get("findings", [])[:20],
    }
    provisional["template"] = {
        "honoured": style.get("template") is not None,
        "template": style.get("template"),
        "deviations": style.get("deviations", [])[:50],
    }
    provisional["notes"] = {"file": rel(args.notes)}
    provisional["change_log"] = run_log.get("change_log", [])
    provisional["uncertainty"] = uncertainty
    provisional["generated_at"] = _dt.datetime.now().astimezone().isoformat(timespec="seconds")

    contract_fields: dict = {}
    contract_values: dict = {}
    # 契约有两种写法：
    #   {"required_fields": ["a","b"]}         <- 平台常见
    #   {"a": {...}, "b": {...}}               <- JSON-Schema 风格
    # 统一成 [(字段名, 要求)] 再遍历，避免把 "required_fields" 本身当成字段名。
    if isinstance(contract.get("required_fields"), list):
        contract_items = [(k, True) for k in contract["required_fields"] if isinstance(k, str)]
    elif isinstance(contract.get("required"), list):
        contract_items = [(k, True) for k in contract["required"] if isinstance(k, str)]
    else:
        contract_items = [(k, v) for k, v in contract.items() if isinstance(k, str)]

    for key, requirement in contract_items:
        value = _lookup(key)
        contract_values[key] = value
        contract_fields[key] = {
            "required": requirement if not isinstance(requirement, dict) else True,
            "present": value is not None,
        }

    result = {
        "case_id": case_id,
        "status": status,
        "provenance": contract_values.get("provenance"),
        "main_result": {
            "editable_deck": rel(args.deck),
            "pdf_export": rel(args.pdf if args.pdf else render.get("pdf")),
            "slide_count": (render.get("geometry") or {}).get("slide_count"),
            "preview_pages": previews,
        },
        "evidence": {
            "map": rel(args.evidence_map) if args.evidence_map
                    else rel(os.path.join(outdir, "evidence_map.json")),
            "validation": {
                "status": evidence.get("status"),
                "counts": evidence.get("counts"),
                "blocking": evidence.get("blocking", [])[:20],
                "warnings": evidence.get("warnings", [])[:20],
            },
        },
        "sources": {
            "paper_pages_read": run_log.get("paper_pages_read"),
            "figures_available": (run_log.get("figure_index") or {}).get("figure_count"),
            "tables_available": (run_log.get("figure_index") or {}).get("table_count"),
        },
        "rendering": {
            "backend": (render.get("export") or {}).get("backend"),
            "geometry_issues": (render.get("geometry") or {}).get("issues", [])[:20],
            "ink_findings": (render.get("ink_margins") or {}).get("findings", [])[:20],
        },
        "template": {
            "honoured": style.get("template") is not None,
            "template": style.get("template"),
            "deviations": style.get("deviations", [])[:50],
        },
        "notes": {"file": rel(args.notes)},
        "change_log": run_log.get("change_log", []),
        "uncertainty": uncertainty,
        "output_contract": contract_fields,
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": "paper2slide",
    }

    os.makedirs(outdir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    missing = [k for k, v in contract_fields.items() if not v["present"]]
    print(json.dumps({
        "out": os.path.abspath(args.out),
        "status": status,
        "case_id": case_id,
        "preview_pages": len(previews),
        "contract_fields_missing": missing,
        "uncertainty_items": len(uncertainty),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
