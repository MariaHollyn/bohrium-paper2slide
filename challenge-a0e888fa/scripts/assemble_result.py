# -*- coding: utf-8 -*-
"""assemble_result.py - build result.json exactly to output_contract.json.

Design rules
------------
* `output_contract.schema.properties` is the key list; we emit every contract key
  we can supply and fill unavailable ones with an honest placeholder, never by
  inventing data.
* Every value is JSON-native (no numpy scalars / NaN / Infinity).
* `field_statistics` is copied from the single quality payload, so the report and
  result.json always agree.
* Output paths are relative to the output directory when the platform expects
  that (`file` is conventionally relative; we provide both relative and absolute).
"""

from __future__ import annotations

import datetime as _dt
import json
import math
from pathlib import Path
from typing import Any

from common import jsonable, norm_cell

DEFAULT_SCHEMA_KEYS = [
    "case_id",
    "cleaning_summary",
    "cleaned_output",
    "field_statistics",
    "duplicate_handling",
    "outlier_handling",
    "unit_conversion",
    "fault_diagnosis",
    "uncertainty_notes",
]


def _relative(path: str | None, out_dir: str | None) -> str:
    if not path:
        return ""
    try:
        if out_dir:
            return str(Path(path).resolve().relative_to(Path(out_dir).resolve()))
    except Exception:  # noqa: BLE001
        pass
    return str(path)


def _clean_number(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _field_statistics(run: Any) -> dict[str, Any]:
    payload = run.quality_payload or {}
    stats: dict[str, Any] = {}
    for name, field in (payload.get("fields") or {}).items():
        stats[name] = {
            "role": field.get("role"),
            "unit": field.get("target_unit") or field.get("source_unit") or "",
            "source_unit": field.get("source_unit", ""),
            "target_unit": field.get("target_unit", ""),
            "n_total": field.get("n_total"),
            "n_valid": field.get("n_valid_final", field.get("n_present_raw")),
            "n_missing": field.get("n_missing_total"),
            "missing_rate": _clean_number(field.get("missing_rate")),
            "missing_semantics": {k: v for k, v in (field.get("semantics_counts") or {}).items() if v},
            "n_outliers": field.get("n_outliers", 0),
            "outlier_counts": field.get("outlier_counts") or {},
            "outlier_thresholds": field.get("outlier_thresholds") or {},
            "n_changed": field.get("n_changed", 0),
            "n_converted": field.get("n_converted", 0),
            "n_conversion_refused": field.get("n_conversion_refused", 0),
            "n_capped": field.get("n_capped", 0),
            "n_removed": field.get("n_removed", 0),
            "notes": field.get("notes") or [],
        }
        for key in ("min", "max", "mean", "median", "std", "q1", "q3", "iqr", "p05", "p95"):
            if key in field:
                stats[name][key] = _clean_number(field[key])
    return jsonable(stats)


def build_result(run: Any, out_dir: str | None = None) -> dict[str, Any]:
    payload = run.quality_payload or {}
    dup = payload.get("duplicates") or {}
    contract = getattr(run, "contract", None)
    schema = {}
    if isinstance(contract, dict):
        schema = (contract.get("schema") or {})
    required = []
    if isinstance(schema, dict):
        required = list(((schema.get("properties") or {})).keys()) or list(schema.get("required") or [])
    if not required:
        required = DEFAULT_SCHEMA_KEYS

    cleaned = run.output_paths or {}
    cleaned_output = {
        "file": _relative(cleaned.get("csv"), out_dir),
        "format": "csv" if "csv" in run.output_paths else "xlsx",
        "encoding": "utf-8-sig",
        "rows": run.n_rows_out,
        "columns": run.n_cols_out,
        "absolute_path": cleaned.get("csv") or cleaned.get("xlsx") or "",
        "xlsx_file": _relative(cleaned.get("xlsx"), out_dir) if "xlsx" in cleaned else "",
    }

    mapping_index_path = None
    if cleaned.get("unit_mapping_dir"):
        mapping_index_path = _relative(str(Path(cleaned["unit_mapping_dir"]) / "index.json"), out_dir)

    result: dict[str, Any] = {
        "case_id": run.case_id,
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "status": run.status,
        "cleaning_summary": {
            "rows_in": run.n_rows_in,
            "rows_out": run.n_rows_out,
            "columns_in": run.source_frame.shape[1],
            "columns_out": run.n_cols_out,
            "n_duplicate_groups": dup.get("n_groups", 0),
            "n_duplicates_removed": dup.get("n_rows_dropped", 0),
            "n_faults": len(run.fault_report.faults) if run.fault_report is not None else 0,
            "n_fields_converted": len(run.unit_mappings),
            "n_cleaning_operations": len(run.cleaning_log),
            "changes": list(run.change_log),
            "inputs": [Path(p).name for p in run.input_files],
        },
        "cleaned_output": cleaned_output,
        "field_statistics": _field_statistics(run),
        "duplicate_handling": {
            "evaluated": dup is not None,
            "key_columns": dup.get("key_columns") or [],
            "policy": dup.get("policy") or "most_complete",
            "n_groups": dup.get("n_groups", 0),
            "n_rows_dropped": dup.get("n_rows_dropped", 0),
            "groups": jsonable(dup.get("groups") or [])[:50],
            "method": dup.get("method", ""),
        },
        "outlier_handling": _outlier_handling(run, payload),
        "unit_conversion": {
            "n_fields": len(run.unit_mappings),
            "mapping_table": mapping_index_path or "",
            "all_reversible": (run.quality_payload or {}).get("overview", {}).get("unit_mapping_reversible", True),
            "fields": jsonable({
                name: {
                    "source_unit": p.get("source_unit"),
                    "target_unit": p.get("target_unit"),
                    "n_converted": sum(1 for r in p.get("rows", []) if r.get("status") == "ok"),
                    "n_refused": sum(1 for r in p.get("rows", []) if r.get("status") == "refused"),
                }
                for name, p in run.unit_mappings.items()
            }),
        },
        "fault_diagnosis": run.fault_report.fault_list() if run.fault_report is not None else [],
        "uncertainty_notes": list(run.uncertainty),
        "artifacts": {k: _relative(v, out_dir) for k, v in run.output_paths.items()},
    }

    result = jsonable(result)
    missing = [key for key in required if key not in result]
    for key in missing:
        result[key] = None
    result["contract_coverage"] = {
        "required_keys": required,
        "missing_keys": missing,
        "covered": not missing,
    }
    # stable key order: contract keys first, then the extras
    ordered: dict[str, Any] = {}
    for key in required:
        ordered[key] = result.pop(key)
    for key, value in result.items():
        ordered[key] = value
    return ordered


def _outlier_handling(run: Any, payload: dict[str, Any]) -> dict[str, Any]:
    fields = payload.get("fields") or {}
    actions = [(name, f.get("outlier_action")) for name, f in fields.items() if f.get("n_outliers")]
    return {
        "policy": str(run.settings.get("outlier_action") or "flag"),
        "n_fields_with_outliers": len(actions),
        "n_outliers_total": sum(f.get("n_outliers", 0) for f in fields.values()),
        "by_field": jsonable({name: {
            "n_outliers": fields[name].get("n_outliers", 0),
            "action": fields[name].get("outlier_action"),
            "thresholds": fields[name].get("outlier_thresholds"),
            "counts": fields[name].get("outlier_counts", {}),
        } for name, _ in actions}),
        "note": "差异未否决；默认只标记不删改，原始值保留在 cleaned 表中。",
    }