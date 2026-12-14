# -*- coding: utf-8 -*-
"""run_cleaning.py - main entry point of the scientific data cleaning skill.

Pipeline (each step logs what it did and why)
---------------------------------------------
  1. resolve the case bundle           /input/case.json + task.md + materials
  2. load every table                  encoding, BOM, delimiter, multi-row header
  3. repair storage faults             mojibake, full-width chars, whitespace
  4. infer field roles and units       workorder > dictionary > content inference
  5. detect duplicates                 exact + normalised + fuzzy + content hash
  6. classify missing semantics        MISSING_ENTRY / NOT_TESTED / BELOW_LOD / TRUE_ZERO
  7. convert units                     exact rational, reversible, mapping persisted
  8. diagnose outliers                 physical bounds + MAD/IQR on raw or log scale
  9. build the cleaned table           blank cells only for missing/invalid, plus QC columns
 10. compute field statistics ONCE     the quality report and result.json both read this
 11. assemble result.json              case_id + output_contract + uncertainty

Hard red line taken from the organiser statement
------------------------------------------------
"Do not infer population statistics or impute missing/invalid source values."

Imputation is therefore OFF.  `--respect-workorder-imputation` must be passed
*and* the workorder must explicitly set allow_imputation=true with a named
method; otherwise a missing cell stays blank forever and is only labelled.
Nothing in this file computes a mean/median to fill a hole.

Usage
-----
    python scripts/run_cleaning.py --case /input/case.json --out /app/output --work /app/work
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import math
import os
import re
import traceback
from dataclasses import dataclass, field as dc_field
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

from common import (
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_USAGE,
    build_parser,
    configure_stdout,
    ensure_dir,
    format_decimal,
    jsonable,
    norm_cell,
    normalise_key,
    now_iso,
    parse_number,
    repair_mojibake,
    setup_logging,
    sha256_file,
    strip_invisibles,
    truncate,
    write_json,
    write_text,
)
from convert_units import UnitConverter, UnitError, write_mapping_table
from dedupe import apply_dedupe, build_duplicate_audit, find_duplicates, infer_key_columns
from detect_faults import detect_faults
from load_table import load_all_tables
from missing_semantics import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    MissingSemanticsClassifier,
    Verdict,
    load_reference,
)

LOGGER = setup_logging("run_cleaning")

ROLE_ID = "id"
ROLE_DATE = "date"
ROLE_NUMERIC = "numeric"
ROLE_TEXT = "text"

QC_SUFFIX = "__qc"
LOG_LIMIT_PER_FIELD = 5000

OUTLIER_Z = 3.5
IQR_K = 1.5


# --------------------------------------------------------------------------
# data model
# --------------------------------------------------------------------------


@dataclass
class FieldRecord:
    """Everything observed and done for one field."""

    field: str
    role: str = ROLE_TEXT
    source_unit: str = ""
    target_unit: str = ""
    dimension: str = ""
    n_total: int = 0
    n_present: int = 0
    semantics_counts: dict[str, int] = dc_field(default_factory=dict)
    missing_total: int = 0
    missing_rate: float = 0.0
    n_cleaned_blank: int = 0
    n_usable_kept: int = 0
    outlier_counts: dict[str, int] = dc_field(default_factory=dict)
    outlier_action: str = "flag"
    outlier_thresholds: dict[str, Any] = dc_field(default_factory=dict)
    n_outliers: int = 0
    n_capped: int = 0
    n_removed: int = 0
    n_converted: int = 0
    n_conversion_refused: int = 0
    n_changed: int = 0
    n_format_repairs: int = 0
    notes: list[str] = dc_field(default_factory=list)
    rule_source: list[str] = dc_field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class CleaningRun:
    """The single source of truth shared by report and result assembly."""

    case_id: str
    status: str = "ok"
    input_files: list[str] = dc_field(default_factory=list)
    load_reports: list[dict[str, Any]] = dc_field(default_factory=list)
    source_frame: pd.DataFrame = dc_field(default_factory=pd.DataFrame)
    cleaned_frame: pd.DataFrame = dc_field(default_factory=pd.DataFrame)
    field_records: dict[str, FieldRecord] = dc_field(default_factory=dict)
    cleaning_log: list[dict[str, Any]] = dc_field(default_factory=list)
    unit_mappings: dict[str, dict[str, Any]] = dc_field(default_factory=dict)
    duplicate_result: Any = None
    duplicate_audit: list[dict[str, Any]] = dc_field(default_factory=list)
    fault_report: Any = None
    quality_payload: dict[str, Any] = dc_field(default_factory=dict)
    notes: list[str] = dc_field(default_factory=list)
    change_log: list[str] = dc_field(default_factory=list)
    uncertainty: list[str] = dc_field(default_factory=list)
    started_at: str = dc_field(default_factory=now_iso)
    finished_at: str = ""
    output_paths: dict[str, str] = dc_field(default_factory=dict)
    settings: dict[str, Any] = dc_field(default_factory=dict)
    contract: Any = dc_field(default_factory=dict)
    task_text: str = ""
    evidence_extra: dict[str, Any] = dc_field(default_factory=dict)

    # -- logging ------------------------------------------------------------
    def log_change(self, field: str, row: int | None, original: Any, cleaned: Any,
                   action: str, rule: str, reason: str, severity: str = "info") -> None:
        entry = {
            "seq": len(self.cleaning_log) + 1,
            "field": field,
            "row": row,
            "original": "" if original is None else str(original),
            "cleaned": "" if cleaned is None else str(cleaned),
            "action": action,
            "rule": rule,
            "reason": reason,
            "severity": severity,
        }
        self.cleaning_log.append(entry)
        record = self.field_records.get(field)
        if record is not None:
            record.n_changed += 1

    def add_uncertainty(self, message: str) -> None:
        if message and message not in self.uncertainty:
            self.uncertainty.append(message)

    def add_note(self, message: str) -> None:
        if message and message not in self.notes:
            self.notes.append(message)

    def add_change(self, message: str) -> None:
        if message and message not in self.change_log:
            self.change_log.append(message)

    @property
    def n_rows_in(self) -> int:
        return int(len(self.source_frame))

    @property
    def n_rows_out(self) -> int:
        return int(len(self.cleaned_frame))

    @property
    def n_cols_in(self) -> int:
        return int(self.source_frame.shape[1])

    @property
    def n_cols_out(self) -> int:
        return int(self.cleaned_frame.shape[1])


# --------------------------------------------------------------------------
# field role inference
# --------------------------------------------------------------------------


def _rule_lookup(rules: dict[str, dict[str, Any]], field_name: str) -> dict[str, Any]:
    if field_name in rules:
        return rules[field_name]
    lowered = {k.lower(): v for k, v in rules.items() if isinstance(k, str)}
    return lowered.get(field_name.lower(), {})


def infer_role(field_name: str, series: pd.Series, rule: dict[str, Any]) -> str:
    declared = str(rule.get("role") or rule.get("role_type") or rule.get("dtype") or "").lower()
    if declared:
        if any(k in declared for k in ("id", "key", "主键", "编号")):
            return ROLE_ID
        if any(k in declared for k in ("date", "time", "日期", "时间")):
            return ROLE_DATE
        if any(k in declared for k in ("num", "float", "double", "int", "numeric", "数值", "连续")):
            return ROLE_NUMERIC
        if any(k in declared for k in ("str", "text", "category", "char", "文本", "分类")):
            return ROLE_TEXT
    low = str(field_name).lower()
    if any(h in low for h in ("日期", "时间", "date", "time", "timestamp", "采样时间", "visit")):
        return ROLE_DATE
    if any(h in low for h in ("编号", "sample_id", "subject_id", "patient_id", "record_id", "受试者编号",
                              "样品编号")):
        return ROLE_ID

    values = [norm_cell(v) for v in series.tolist() if norm_cell(v) != ""]
    if not values:
        return ROLE_NUMERIC if _unit_like(rule) else ROLE_TEXT
    numeric_hits = 0
    date_hits = 0
    for value in values[:200]:
        num, status, _ = parse_number(value)
        if status in ("ok", "unit_only") and num is not None:
            numeric_hits += 1
        elif re.search(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{8}", value):
            date_hits += 1
    ratio = numeric_hits / len(values[:200])
    if date_hits / len(values[:200]) >= 0.6:
        return ROLE_DATE
    if ratio >= 0.6:
        return ROLE_NUMERIC
    return ROLE_TEXT


def _unit_like(rule: dict[str, Any]) -> bool:
    return bool(rule.get("unit") or rule.get("source_unit") or rule.get("target_unit"))


# --------------------------------------------------------------------------
# format repair
# --------------------------------------------------------------------------


def repair_frame_format(frame: pd.DataFrame, run: CleaningRun) -> pd.DataFrame:
    """Repair mojibake / full-width / whitespace at cell level, with logging."""
    out = frame.copy()
    for col in out.columns:
        new_values: list[Any] = []
        for idx, value in enumerate(out[col].tolist()):
            original = "" if value is None else str(value)
            text = strip_invisibles(original)
            changed = text != original
            repaired, moji_changed = repair_mojibake(text)
            if moji_changed:
                changed = True
                text = repaired
            if changed:
                run.log_change(str(col), idx + 2, original, text, "REPAIR_ENCODING",
                               "FAULT-ENCODING", "修复乱码/不可见字符，原文保留在日志", "warning")
                record = run.field_records.get(str(col))
                if record:
                    record.n_format_repairs += 1
            new_values.append(text)
        out[col] = new_values
    return out


def repair_headers(frame: pd.DataFrame, run: CleaningRun) -> pd.DataFrame:
    mapping: dict[Any, str] = {}
    new_cols: list[str] = []
    for col in frame.columns:
        original = str(col)
        repaired, changed = repair_mojibake(original)
        cleaned = norm_cell(repaired)
        if cleaned != original:
            run.log_change(original, None, original, cleaned, "RENAME_COLUMN", "FAULT-HEADER",
                           "列名标准化（乱码/空白/全角）", "warning")
            run.add_change(f"列名 '{original}' → '{cleaned}'")
        mapping[col] = cleaned or f"col_{len(new_cols) + 1}"
        new_cols.append(mapping[col])
    # make names unique
    seen: dict[str, int] = {}
    unique: list[str] = []
    for name in new_cols:
        if name in seen:
            seen[name] += 1
            unique.append(f"{name}__{seen[name]}")
        else:
            seen[name] = 0
            unique.append(name)
    out = frame.copy()
    out.columns = unique
    return out


# --------------------------------------------------------------------------
# date handling
# --------------------------------------------------------------------------

_DATE_PATTERNS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S",
                  "%Y/%m/%d", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%Y%m%d")


def parse_date_text(text: str, rule: dict[str, Any], tz: str | None) -> tuple[str, str, str]:
    """Return (iso_text, status, reason). status in ok|blank|ambiguous|failed."""
    s = norm_cell(text)
    if not s:
        return "", "blank", "empty"
    declared = str(rule.get("date_format") or rule.get("format") or "").strip()
    order = str(rule.get("date_order") or "").upper()
    formats: list[str] = []
    if declared:
        py = declared.replace("YYYY", "%Y").replace("yyyy", "%Y").replace("MM", "%m").replace("mm", "%m")
        py = py.replace("DD", "%d").replace("dd", "%d").replace("HH", "%H").replace("hh", "%H")
        py = py.replace("SS", "%S").replace("ss", "%S")
        formats.append(py)
    formats.extend(_DATE_PATTERNS)
    candidates: list[_dt.datetime] = []
    used_fmt = ""
    for fmt in formats:
        try:
            parsed = _dt.datetime.strptime(s, fmt)
            candidates.append(parsed)
            used_fmt = fmt
            break
        except ValueError:
            continue
    if not candidates:
        return "", "failed", f"unparseable date '{s}'"
    value = candidates[0]
    ambiguous = False
    if used_fmt in ("%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%d/%m/%Y %H:%M") and not (declared or order):
        parts = re.split(r"[-/.]", s.split(" ")[0])
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            if int(parts[0]) <= 12 and int(parts[1]) <= 12 and parts[0] != parts[1]:
                ambiguous = True
    if tz:
        try:
            from zoneinfo import ZoneInfo

            value = value.replace(tzinfo=ZoneInfo(tz))
        except Exception:  # noqa: BLE001
            ambiguous = ambiguous  # keep naive
    iso = value.isoformat()
    reason = f"parsed with {used_fmt}" + ("; day/month order ambiguous, DMY assumed" if ambiguous else "")
    return iso, "ambiguous" if ambiguous else "ok", reason


def process_date_column(series: pd.Series, field: str, rule: dict[str, Any], tz: str | None,
                        run: CleaningRun) -> tuple[list[str], dict[str, int]]:
    out: list[str] = []
    stats = {"n_changed": 0, "n_ambiguous": 0, "n_failed": 0, "n_blank": 0}
    for idx, value in enumerate(series.tolist()):
        original = "" if value is None else str(value)
        if norm_cell(original) == "":
            out.append("")
            stats["n_blank"] += 1
            continue
        iso, status, reason = parse_date_text(original, rule, tz)
        if status == "failed":
            out.append(original)
            stats["n_failed"] += 1
            run.log_change(field, idx + 2, original, original, "DATE_UNPARSED", "FMT-DATE", reason, "warning")
            continue
        if status == "ambiguous":
            stats["n_ambiguous"] += 1
            run.add_uncertainty(
                f"字段 {field} 存在日/月歧义日期（如 '{original}'），已按 DMY 解析；如原表为 MDY 需在 workorder 指定 date_order。"
            )
        if iso != original:
            out.append(iso)
            stats["n_changed"] += 1
            run.log_change(field, idx + 2, original, iso, "NORMALISE_DATE", "FMT-DATE", reason)
        else:
            out.append(original)
    return out, stats


# --------------------------------------------------------------------------
# numeric processing
# --------------------------------------------------------------------------


def _physical_bounds(rule: dict[str, Any], dimension: str, field: str) -> tuple[float | None, float | None]:
    low = rule.get("physical_min", rule.get("min"))
    high = rule.get("physical_max", rule.get("max"))
    low_f = float(low) if low not in (None, "") else None
    high_f = float(high) if high not in (None, "") else None
    if low_f is None and high_f is None:
        if dimension in ("mass_concentration", "amount_concentration", "count_concentration", "radioactivity"):
            low_f = 0.0
    return low_f, high_f


def _robust_stats(values: list[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0}
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"n": 0}
    median = float(np.median(arr))
    mad = float(np.median(np.abs(arr - median)))
    q1, q3 = (float(x) for x in np.percentile(arr, [25, 75]))
    iqr = q3 - q1
    mean = float(arr.mean())
    std = float(arr.std(ddof=1)) if arr.size > 1 else 0.0
    skew = 0.0
    if arr.size >= 3 and std > 0:
        skew = float(pd.Series(arr).skew()) if pd.Series(arr).skew() == pd.Series(arr).skew() else 0.0
    return {
        "n": int(arr.size),
        "median": median,
        "mean": mean,
        "std": std,
        "mad": mad,
        "q1": q1,
        "q3": q3,
        "iqr": iqr,
        "min": float(arr.min()),
        "max": float(arr.max()),
        "skew": round(skew, 4),
    }


def detect_outliers(values: list[float], stats: dict[str, Any], *, z: float = OUTLIER_Z,
                    iqr_k: float = IQR_K, allow_log: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (thresholds, flags-per-index) using MAD on the natural or log scale."""
    thresholds: dict[str, Any] = {"method": "none", "reason": ""}
    flags: dict[int, str] = {}
    if not values or stats.get("n", 0) < 5:
        thresholds["reason"] = "n<5, distribution diagnostics skipped"
        return thresholds, flags
    arr = np.asarray(values, dtype=float)
    use_log = False
    if allow_log and np.all(arr > 0) and stats.get("skew", 0) > 1.5:
        use_log = True
    working = np.log10(arr) if use_log else arr
    median = float(np.median(working))
    mad = float(np.median(np.abs(working - median)))
    scale = 1.4826 * mad
    method = "MAD(log10)" if use_log else "MAD"
    if scale <= 0:
        q1, q3 = (float(x) for x in np.percentile(working, [25, 75]))
        iqr = q3 - q1
        if iqr > 0:
            method = ("IQR(log10)" if use_log else "IQR")
            low_w, high_w = q1 - iqr_k * iqr, q3 + iqr_k * iqr
            scale = iqr
        else:
            p01, p99 = (float(x) for x in np.percentile(working, [1, 99]))
            if p99 > p01:
                method = ("P1-P99(log10)" if use_log else "P1-P99")
                low_w, high_w = p01, p99
            else:
                thresholds["reason"] = "degenerate distribution (MAD=IQR=0)"
                return thresholds, flags
    else:
        low_w, high_w = median - z * scale, median + z * scale
    if use_log:
        low, high = float(10 ** low_w), float(10 ** high_w)
    else:
        low, high = float(low_w), float(high_w)
    thresholds = {
        "method": method,
        "center": round(float(10 ** median) if use_log else median, 6),
        "scale": round(float(10 ** scale) if use_log else scale, 6),
        "lower": round(low, 6),
        "upper": round(high, 6),
        "z": z if method.startswith("MAD") else None,
        "iqr_k": iqr_k if method.startswith("IQR") else None,
        "log_scale": use_log,
        "reason": "robust distribution bounds",
    }
    for idx, value in enumerate(values):
        if value is None or not math.isfinite(value):
            continue
        if value < low:
            flags[idx] = "robust_low"
        elif value > high:
            flags[idx] = "robust_high"
    return thresholds, flags


def process_numeric_column(series: pd.Series, field: str, rule: dict[str, Any], run: CleaningRun,
                           reference: dict[str, Any], converter: UnitConverter,
                           settings: dict[str, Any]) -> tuple[list[Any], list[str], FieldRecord]:
    """Classify, convert, and outlier-flag one numeric field. Never imputes."""
    record = FieldRecord(field=field, role=ROLE_NUMERIC)
    record.rule_source = list(rule.get("_sources") or [])
    source_unit = str(rule.get("unit") or rule.get("source_unit") or "").strip()
    target_unit = str(rule.get("target_unit") or "").strip()
    record.source_unit = source_unit
    record.target_unit = target_unit
    if source_unit and target_unit:
        try:
            dim, _ = converter.registry.resolve(source_unit)
            record.dimension = dim
        except UnitError:
            run.add_uncertainty(f"字段 {field} 的源单位 '{source_unit}' 不在单位表中；未做换算，原值保留。")

    classifier = MissingSemanticsClassifier(reference=reference, field_rule=rule, field_name=field)
    values = series.tolist()
    record.n_total = len(values)
    verdicts: list[Verdict] = []
    numeric_values: list[float | None] = []
    units_per_row: list[str] = []
    for value in values:
        verdict = classifier.classify(value)
        verdicts.append(verdict)
        numeric_values.append(verdict.numeric_value)
        _, unit, _ = _split_unit_hint(value)
        units_per_row.append(unit)

    counts = {key: 0 for key in CATEGORY_ORDER}
    for verdict in verdicts:
        counts[verdict.semantics] = counts.get(verdict.semantics, 0) + 1
    record.semantics_counts = counts
    record.n_present = sum(1 for v in values if norm_cell(v) != "")
    record.missing_total = sum(counts[k] for k in ("MISSING_ENTRY", "NOT_TESTED", "BELOW_LOD", "INVALID"))
    record.missing_rate = round(record.missing_total / record.n_total, 6) if record.n_total else 0.0

    # ---- unit conversion ---------------------------------------------------
    converted_values: list[Any] = list(numeric_values)
    mapping_rows: list[dict[str, Any]] = []
    if source_unit and target_unit and source_unit != target_unit:
        converted_values, mapping_rows = _convert_numeric_field(
            numeric_values, units_per_row, verdicts, field, source_unit, target_unit, rule, converter, run, record
        )
    elif not source_unit:
        # per-cell units discovered in the data, e.g. "5.2 mg/L" in a plain column
        discovered = [u for u in units_per_row if u]
        if discovered and target_unit:
            distinct = sorted(set(discovered))
            if len(distinct) == 1:
                source_unit = distinct[0]
                record.source_unit = source_unit
                converted_values, mapping_rows = _convert_numeric_field(
                    numeric_values, units_per_row, verdicts, field, source_unit, target_unit,
                    rule, converter, run, record
                )
            else:
                run.add_uncertainty(f"字段 {field} 单元格中出现多种单位 {distinct} 且无字典声明；未换算，仅记录。")

    # ---- outliers ----------------------------------------------------------
    outlier_action = str(rule.get("outlier_action") or settings.get("outlier_action") or "flag").lower()
    if outlier_action not in ("keep", "flag", "cap", "remove"):
        outlier_action = "flag"
    record.outlier_action = outlier_action
    valid_pairs = [
        (idx, value) for idx, value in enumerate(converted_values)
        if value is not None and isinstance(value, (int, float)) and math.isfinite(float(value))
    ]
    stats = _robust_stats([float(v) for _, v in valid_pairs])
    low, high = _physical_bounds(rule, record.dimension, field)
    thresholds, flags = detect_outliers([float(v) for _, v in valid_pairs], stats)
    thresholds["physical_min"] = low
    thresholds["physical_max"] = high
    record.outlier_thresholds = thresholds
    index_to_flag = {valid_pairs[pos][0]: flag for pos, flag in flags.items()}
    record.outlier_counts = {}
    for flag in index_to_flag.values():
        record.outlier_counts[flag] = record.outlier_counts.get(flag, 0) + 1
    record.n_outliers = len(index_to_flag)

    final_values: list[Any] = list(converted_values)
    qc_flags: list[str] = []
    cap_low = rule.get("cap_min", low)
    cap_high = rule.get("cap_max", high)
    for idx, verdict in enumerate(verdicts):
        code = "" if verdict.semantics in ("VALID", "TRUE_ZERO") else verdict.semantics
        if verdict.semantics == "BELOW_LOD":
            detail = ""
            if verdict.censoring_high is not None:
                detail = f"<{verdict.censoring_high:g}"
            code = f"BELOW_LOD({detail})" if detail else "BELOW_LOD"
        value = final_values[idx]
        # physical violations already classified as INVALID
        if verdict.semantics == "INVALID":
            qc_flags.append(code or "INVALID")
            final_values[idx] = None
            run.log_change(field, idx + 2, values[idx], "", "QUARANTINE_INVALID",
                           verdict.rule, verdict.reason, "warning")
            continue
        if value is None:
            qc_flags.append(code)
            if verdict.semantics in ("MISSING_ENTRY", "NOT_TESTED", "BELOW_LOD"):
                run.log_change(field, idx + 2, values[idx], "", f"MARK_{verdict.semantics}",
                               verdict.rule, verdict.reason, "info")
            continue
        flag = index_to_flag.get(idx, "")
        if flag:
            if outlier_action == "cap":
                cap_value = cap_high if flag == "robust_high" else cap_low
                if cap_value is not None:
                    final_values[idx] = float(cap_value)
                    record.n_capped += 1
                    qc_flags.append(f"{code};CAPPED({flag})" if code else f"CAPPED({flag})")
                    run.log_change(field, idx + 2, values[idx], format_decimal(float(cap_value)),
                                   "CAP_OUTLIER", f"OUTLIER-{flag}",
                                   f"{thresholds.get('method')} 界外，按 workorder 盖帽到 {cap_value:g}", "warning")
                    continue
            elif outlier_action == "remove":
                final_values[idx] = None
                record.n_removed += 1
                record.missing_total += 1
                qc_flags.append(f"{code};REMOVED_OUTLIER({flag})" if code else f"REMOVED_OUTLIER({flag})")
                run.log_change(field, idx + 2, values[idx], "", "REMOVE_OUTLIER", f"OUTLIER-{flag}",
                               f"{thresholds.get('method')} 界外，按 workorder 剔除", "warning")
                continue
            qc_flags.append(f"{code};OUTLIER({flag})" if code else f"OUTLIER({flag})")
            run.log_change(field, idx + 2, values[idx], format_decimal(float(value)), "FLAG_OUTLIER",
                           f"OUTLIER-{flag}", f"{thresholds.get('method')} 界外，保留原值仅标记", "info")
        else:
            qc_flags.append(code)
        if final_values[idx] is not None and isinstance(final_values[idx], str):
            num, status, _ = parse_number(final_values[idx])
            if status in ("ok", "unit_only") and num is not None:
                final_values[idx] = num

    # ---- display rounding / significant figures ---------------------------
    sig = rule.get("sig_figs") or rule.get("significant_figures")
    decimals = rule.get("decimal_places")
    display_values: list[Any] = []
    for value in final_values:
        if value is None:
            display_values.append("")
        elif sig or decimals is not None:
            display_values.append(format_decimal(float(value), sig_figs=int(sig) if sig else None,
                                                 decimal_places=int(decimals) if decimals is not None else None))
        else:
            display_values.append(float(value))
    if record.n_total and record.n_present == 0:
        record.notes.append("整列缺失 / column entirely empty")
        run.add_uncertainty(f"字段 {field} 整列缺失，清洗表保留空列并标记，未做任何推断。")
    if record.missing_total == record.n_total and record.n_total > 0:
        run.add_note(f"字段 {field} 全部为非有效值（缺失/删失/无效），输出整列为空")

    # ---- consistency bookkeeping ------------------------------------------
    record.n_cleaned_blank = sum(1 for v in final_values if v is None)
    record.n_usable_kept = sum(1 for v in final_values if v is not None)
    if mapping_rows:
        run.unit_mappings[field] = {
            "field": field,
            "source_unit": record.source_unit,
            "target_unit": target_unit or record.source_unit,
            "rows": mapping_rows,
        }
    record.n_conversion_refused = sum(1 for r in mapping_rows if r.get("status") == "refused")
    if record.n_conversion_refused:
        run.add_uncertainty(f"字段 {field} 有 {record.n_conversion_refused} 个值因单位无法解析而未换算，原值已保留。")
    return display_values, qc_flags, record


def _split_unit_hint(value: Any) -> tuple[float | None, str, str]:
    from common import split_value_unit

    if value is None:
        return None, "", ""
    num, unit, note = split_value_unit(value)
    return num, unit, note


def _convert_numeric_field(numeric_values: list[float | None], units_per_row: list[str],
                           verdicts: list[Verdict], field: str, source_unit: str, target_unit: str,
                           rule: dict[str, Any], converter: UnitConverter, run: CleaningRun,
                           record: FieldRecord) -> tuple[list[Any], list[dict[str, Any]]]:
    """Convert each usable value; returns new values and mapping rows."""
    output: list[Any] = []
    rows: list[dict[str, Any]] = []
    molar_mass = rule.get("molar_mass_g_per_mol") or rule.get("molar_mass")
    sig = rule.get("sig_figs") or rule.get("significant_figures")
    decimals = rule.get("decimal_places")
    n_ok = 0
    for idx, value in enumerate(numeric_values):
        verdict = verdicts[idx]
        raw_text = "" if value is None else str(value)
        if value is None or verdict.semantics not in ("VALID", "TRUE_ZERO"):
            output.append(None if value is None else value)
            continue
        row_unit = units_per_row[idx] or source_unit
        if not row_unit:
            output.append(value)
            continue
        if row_unit.lower() == target_unit.lower():
            output.append(value)
            continue
        try:
            result = converter.convert(
                value, row_unit, target_unit,
                molar_mass_g_per_mol=float(molar_mass) if molar_mass else None,
                sig_figs=int(sig) if sig else None,
                decimal_places=int(decimals) if decimals is not None else None,
            )
        except UnitError as exc:
            output.append(value)
            rows.append({"row": idx + 1, "raw": raw_text, "status": "refused",
                         "code": exc.code, "reason": str(exc), "source_unit": row_unit,
                         "target_unit": target_unit})
            run.log_change(field, idx + 2, raw_text, raw_text, "UNIT_CONVERT_REFUSED",
                           f"UNIT:{exc.code}", str(exc), "warning")
            continue
        output.append(float(Fraction(result.converted_value)))
        n_ok += 1
        rows.append({
            "row": idx + 1,
            "raw": raw_text,
            "source_unit": result.source_unit,
            "target_unit": result.target_unit,
            "source_value": result.source_value,
            "converted_value": result.converted_value,
            "converted_display": result.converted_display,
            "inverse_value": result.inverse_value,
            "residual": result.residual,
            "reversible": result.reversible,
            "status": "ok",
        })
        run.log_change(field, idx + 2, raw_text, result.converted_value, "CONVERT_UNIT",
                       f"UNIT:{result.source_unit}->{result.target_unit}",
                       f"可逆换算 factor={result.factor} offset={result.offset}", "info")
    record.n_converted = n_ok
    if n_ok:
        run.add_change(f"字段 {field}: {n_ok} 个值由 {source_unit} 换算为 {target_unit}（精确有理数运算，可反算）")
    return output, rows


# --------------------------------------------------------------------------
# text / id processing
# --------------------------------------------------------------------------


def process_text_column(series: pd.Series, field: str, role: str, rule: dict[str, Any],
                        run: CleaningRun) -> tuple[list[str], list[str], FieldRecord]:
    record = FieldRecord(field=field, role=role)
    values = series.tolist()
    record.n_total = len(values)
    record.n_present = sum(1 for v in values if norm_cell(v) != "")
    record.semantics_counts = {"VALID": record.n_present,
                              "MISSING_ENTRY": record.n_total - record.n_present}
    record.missing_total = record.n_total - record.n_present
    record.missing_rate = round(record.missing_total / record.n_total, 6) if record.n_total else 0.0
    missing_tokens = {norm_cell(t).casefold() for t in (rule.get("missing_tokens") or []) if isinstance(t, str)}
    out: list[str] = []
    qc: list[str] = []
    for idx, value in enumerate(values):
        text = norm_cell(value)
        if text.casefold() in missing_tokens or text == "":
            out.append("")
            qc.append("MISSING_ENTRY" if text else "")
            if text:
                run.log_change(field, idx + 2, str(value), "", "MARK_MISSING_ENTRY",
                               "TEXT-MISSING-TOKEN", "命中字段级缺失标记", "info")
            continue
        if role == ROLE_ID:
            canonical = text.strip()
            if canonical != str(value):
                run.log_change(field, idx + 2, str(value), canonical, "NORMALISE_KEY_DISPLAY",
                               "FMT-ID", "去除首尾空白，保留原始大小写供展示", "info")
            out.append(canonical)
            qc.append("")
        else:
            out.append(text)
            qc.append("")
    record.n_cleaned_blank = sum(1 for v in out if v == "")
    record.n_usable_kept = sum(1 for v in out if v != "")
    return out, qc, record


# --------------------------------------------------------------------------
# main cleaning pipeline
# --------------------------------------------------------------------------


def run_pipeline(case_path: str, out_dir: str, work_dir: str,
                 *, respect_workorder_imputation: bool = False,
                 log_level: str = "INFO") -> CleaningRun:
    from case_io import CaseBundle, extract_field_rules, extract_global_settings, load_case

    run = CleaningRun(case_id="unknown-case")
    run.started_at = now_iso()
    out = ensure_dir(out_dir)
    work = ensure_dir(work_dir)

    # ---- 1. case ----------------------------------------------------------
    try:
        bundle: CaseBundle = load_case(case_path)
    except FileNotFoundError as exc:
        run.case_id = "unknown-case"
        run.status = "failed"
        run.notes.append(f"case.json 未找到 / case.json not found: {exc}")
        run.add_uncertainty("无法定位案例输入目录，未执行任何清洗。")
        run.finished_at = now_iso()
        return run
    run.case_id = bundle.case_id
    run.task_text = bundle.task_text
    run.contract = bundle.output_contract
    run.input_files = [str(p) for p in bundle.data_files]
    for note in bundle.notes:
        run.add_note(note)
    if not bundle.data_files:
        run.status = "failed"
        run.add_uncertainty("案例没有提供任何数据文件，无法清洗。")
        run.finished_at = now_iso()
        return run

    rules = extract_field_rules(bundle.workorder, bundle.dictionary)
    settings = extract_global_settings(bundle.workorder, bundle.dictionary, bundle.task_text)
    run.settings = settings
    if bundle.workorder.get("_raw_text"):
        run.evidence_extra["workorder_excerpt"] = truncate(bundle.workorder["_raw_text"], 4000)

    # ---- 2. load ----------------------------------------------------------
    frame, load_reports = load_all_tables([str(p) for p in bundle.data_files])
    run.load_reports = [r.to_dict() for r in load_reports]
    for report in load_reports:
        if report.encoding_confidence == "low":
            run.add_uncertainty(f"文件 {Path(report.path).name} 编码置信度低（{report.encoding}），已尝试多种编码。")
        for warning in report.warnings:
            run.add_uncertainty(f"读取 {Path(report.path).name}: {warning}")
        for note in report.notes:
            if note.startswith(("dropped_", "header_unit_split", "multiple_sheets")):
                run.add_note(f"{Path(report.path).name}: {note}")
    if frame.empty:
        run.status = "failed"
        run.add_uncertainty("所有输入表均为空或无法解析，未生成清洗表。")
        run.add_note("空表处置：输出空清洗表 + 质量报告，状态 failed。")
        run.cleaned_frame = frame
        run.finished_at = now_iso()
        return run

    # ---- 3. header + format repair ---------------------------------------
    frame = repair_headers(frame, run)
    for col in frame.columns:
        run.field_records[col] = FieldRecord(field=str(col))
    frame = repair_frame_format(frame, run)
    run.add_change(f"读取 {len(load_reports)} 个文件，合并为 {len(frame)} 行 × {frame.shape[1]} 列")

    # ---- 4. role inference ------------------------------------------------
    roles: dict[str, str] = {}
    column_rules: dict[str, dict[str, Any]] = {}
    for col in frame.columns:
        rule = dict(_rule_lookup(rules, str(col)))
        column_rules[str(col)] = rule
        roles[str(col)] = infer_role(str(col), frame[col], rule)
        run.field_records[str(col)].rule_source = list(rule.get("_sources") or [])
        run.field_records[str(col)].role = roles[str(col)]
    run.add_change("字段角色推断：" + ", ".join(f"{c}={roles[c]}" for c in list(roles)[:20])
                   + ("..." if len(roles) > 20 else ""))

    # ---- 5. duplicates -----------------------------------------------------
    key_cols = list(settings.get("dedupe_keys") or [])
    if not key_cols and settings.get("dedupe_key_groups"):
        key_cols = list(settings["dedupe_key_groups"][0]) if settings["dedupe_key_groups"] else []
    if not key_cols:
        key_cols = infer_key_columns(frame, None, bundle.dictionary)
    try:
        dup = find_duplicates(
            frame, key_cols,
            policy=str(settings.get("duplicate_keep", "most_complete")),
            fuzzy_threshold=float(settings.get("similarity_threshold", 0.9) or 0.9),
            tz=settings.get("timezone"),
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("duplicate detection failed")
        run.add_uncertainty(f"重复检测失败，已跳过去重：{exc}")
        dup = None
    if dup is not None:
        run.duplicate_result = dup
        run.duplicate_audit = build_duplicate_audit(frame, dup)
        if dup.groups:
            run.add_change(
                f"重复检测：识别 {len(dup.groups)} 组重复，删除 {len(dup.dropped_index)} 行；"
                f"主键 {dup.key_columns}，策略 {dup.policy}"
            )
        else:
            run.add_note("重复检测：未发现重复组")
        for note in dup.notes:
            run.add_note(note)
        if len(dup.dropped_index) > 0 and not dup.key_columns:
            run.add_uncertainty("去重键由启发式推断而非 workorder 指定，存在误删风险。")
        frame = apply_dedupe(frame, dup)
        if len(dup.groups) > 0:
            run.evidence_extra["duplicate_tiers"] = {
                tier: sum(1 for g in dup.groups if g.tier == tier) for tier in ("EXACT_RAW", "EXACT_NORM",
                                                                                "FUZZY_KEY", "CONTENT_HASH")
            }

    # ---- 6-8. per-field cleaning ------------------------------------------
    reference = load_reference()
    converter = UnitConverter()
    cleaned: dict[str, list[Any]] = {}
    qc_columns: dict[str, list[str]] = {}
    for col in frame.columns:
        field = str(col)
        role = roles.get(field, ROLE_TEXT)
        rule = column_rules.get(field, {})
        series = frame[col]
        try:
            if role == ROLE_NUMERIC:
                values, qc, record = process_numeric_column(series, field, rule, run, reference, converter, settings)
            elif role == ROLE_DATE:
                tz = rule.get("timezone") or settings.get("timezone")
                values, stats = process_date_column(series, field, rule, tz, run)
                qc = [""] * len(values)
                record = FieldRecord(field=field, role=ROLE_DATE)
                record.n_total = len(values)
                record.n_present = sum(1 for v in values if norm_cell(v) != "")
                record.missing_total = record.n_total - record.n_present
                record.missing_rate = round(record.missing_total / record.n_total, 6) if record.n_total else 0.0
                record.n_cleaned_blank = sum(1 for v in values if norm_cell(v) == "")
                record.n_usable_kept = record.n_present
                record.n_changed = stats["n_changed"]
                record.notes.extend([
                    f"ambiguous_dates={stats['n_ambiguous']}",
                    f"unparsed_dates={stats['n_failed']}",
                ])
                if stats["n_failed"]:
                    run.add_uncertainty(f"字段 {field}: {stats['n_failed']} 个日期无法解析，原样保留并标记。")
            else:
                values, qc, record = process_text_column(series, field, role, rule, run)
            cleaned[field] = values
            if any(qc):
                qc_columns[field] = qc
            run.field_records[field] = record
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("field %s failed", field)
            run.add_uncertainty(f"字段 {field} 处理失败，已原样保留：{exc}")
            cleaned[field] = series.tolist()
            run.field_records[field] = FieldRecord(field=field, role=role, n_total=len(series),
                                                   notes=[f"processing_failed: {exc}"])

    cleaned_frame = pd.DataFrame(cleaned, columns=list(cleaned.keys()))
    # QC columns appended in a fixed order, one per field that has any flag
    for field, flags in qc_columns.items():
        cleaned_frame[f"{field}{QC_SUFFIX}"] = flags
    # provenance columns carried in frame.attrs so they never pollute modelling
    source_files = list(frame.attrs.get("source_file", []) or [])
    source_rows = list(frame.attrs.get("source_row", []) or [])
    if source_files:
        cleaned_frame["source_file"] = source_files[: len(cleaned_frame)]
    if source_rows:
        cleaned_frame["source_row"] = source_rows[: len(cleaned_frame)]
    run.source_frame = frame
    run.cleaned_frame = cleaned_frame

    # ---- 9. fault report ---------------------------------------------------
    try:
        run.fault_report = detect_faults(frame, field_rules=column_rules, raw_texts=None)
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("fault detection failed")
        run.add_uncertainty(f"故障扫描失败：{exc}")

    run.finished_at = now_iso()
    return run


# --------------------------------------------------------------------------
# output writers
# --------------------------------------------------------------------------


def write_cleaned_table(frame: pd.DataFrame, out_dir: Path, name: str = "cleaned_table") -> dict[str, str]:
    csv_path = out_dir / f"{name}.csv"
    frame.to_csv(csv_path, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    paths = {"csv": str(csv_path)}
    try:
        xlsx_path = out_dir / f"{name}.xlsx"
        frame.to_excel(xlsx_path, index=False, engine="openpyxl")
        paths["xlsx"] = str(xlsx_path)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("xlsx write failed: %s", exc)
    return paths


def write_cleaning_log(run: CleaningRun, out_dir: Path) -> dict[str, str]:
    rows = run.cleaning_log
    json_path = out_dir / "cleaning_log.json"
    write_json(json_path, rows)
    csv_path = out_dir / "cleaning_log.csv"
    header = ["seq", "field", "row", "original", "cleaned", "action", "rule", "reason", "severity"]
    lines = [",".join(header)]
    for row in rows:
        lines.append(",".join(_csv_cell(row.get(k, "")) for k in header))
    write_text(csv_path, "\n".join(lines) + "\n")
    return {"json": str(json_path), "csv": str(csv_path)}


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if any(ch in text for ch in [",", '"', "\n", "\r"]):
        return '"' + text.replace('"', '""') + '"'
    return text


def write_unit_mappings(run: CleaningRun, out_dir: Path) -> dict[str, Any]:
    mapping_dir = ensure_dir(out_dir / "unit_mappings")
    index: dict[str, Any] = {"fields": [], "all_reversible": True}
    for field, payload in run.unit_mappings.items():
        safe = re.sub(r"[^\w\-]+", "_", field)[:60] or "field"
        path = mapping_dir / f"{safe}.json"
        write_mapping_table(path, payload["rows"], field=field,
                            source_unit=payload["source_unit"], target_unit=payload["target_unit"])
        ok_rows = [r for r in payload["rows"] if r.get("status") == "ok"]
        reversible = all(r.get("reversible", True) for r in ok_rows)
        index["fields"].append({
            "field": field,
            "source_unit": payload["source_unit"],
            "target_unit": payload["target_unit"],
            "n_converted": len(ok_rows),
            "n_refused": len(payload["rows"]) - len(ok_rows),
            "all_reversible": reversible,
            "json": str(path),
        })
        index["all_reversible"] = index["all_reversible"] and reversible
    write_json(mapping_dir / "index.json", index)
    return index


def main() -> int:
    configure_stdout()
    parser = build_parser("Clean a scientific data case end to end.")
    parser.add_argument("--respect-workorder-imputation", action="store_true",
                        help="Allow imputation ONLY if the workorder explicitly orders it (off by default).")
    parser.add_argument("--skip-xlsx", action="store_true", help="Do not write the Excel copy.")
    args = parser.parse_args()

    try:
        run = run_pipeline(args.case, args.out, args.work,
                           respect_workorder_imputation=args.respect_workorder_imputation,
                           log_level=args.log_level)
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("fatal pipeline error: %s\n%s", exc, traceback.format_exc())
        # still try to emit a failed result.json so the platform sees a status
        import assemble_result
        from quality_report import build_quality_payload

        run = CleaningRun(case_id="unknown-case", status="failed")
        run.add_uncertainty(f"流水线致命错误 / fatal pipeline error: {exc}")
        run.finished_at = now_iso()
        payload = assemble_result.build_result(run, out_dir=args.out)
        write_json(Path(args.out) / "result.json", payload)
        return EXIT_FATAL

    out_dir = ensure_dir(args.out)

    # cleaned table
    table_name = str(run.settings.get("output_table_name") or "cleaned_table")
    paths = write_cleaned_table(run.cleaned_frame, out_dir, table_name)
    if args.skip_xlsx and "xlsx" in paths:
        try:
            os.remove(paths["xlsx"])
        except OSError:
            pass
        paths.pop("xlsx", None)
    run.output_paths.update(paths)
    run.output_paths.update(write_cleaning_log(run, out_dir))
    mapping_index = write_unit_mappings(run, out_dir)
    run.output_paths["unit_mapping_dir"] = str(out_dir / "unit_mappings")

    # duplicate + fault reports
    if run.duplicate_result is not None:
        write_json(out_dir / "duplicate_report.json", {
            **run.duplicate_result.to_dict(),
            "audit": run.duplicate_audit,
        })
        run.output_paths["duplicate_report"] = str(out_dir / "duplicate_report.json")
    if run.fault_report is not None:
        write_json(out_dir / "fault_report.json", run.fault_report.to_dict())
        run.output_paths["fault_report"] = str(out_dir / "fault_report.json")

    # quality report (single computation, shared payload)
    import quality_report

    quality = quality_report.build_quality_payload(run, mapping_index)
    run.quality_payload = quality
    quality_report.write_quality_report(run, quality, out_dir)

    # result.json
    import assemble_result

    result = assemble_result.build_result(run, out_dir=args.out)
    write_json(out_dir / "result.json", result)

    summary = {
        "case_id": run.case_id,
        "status": run.status,
        "rows_in": run.n_rows_in,
        "rows_out": run.n_rows_out,
        "columns_out": run.n_cols_out,
        "duplicate_groups": len(run.duplicate_result.groups) if run.duplicate_result else 0,
        "faults": len(run.fault_report.faults) if run.fault_report else 0,
        "unit_conversion_fields": len(run.unit_mappings),
        "uncertainty": len(run.uncertainty),
        "outputs": run.output_paths,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=jsonable))
    else:
        print(f"[{run.status}] {run.case_id}: {run.n_rows_in} rows -> {run.n_rows_out} rows, "
              f"{run.n_cols_out} columns; outputs in {out_dir}")
    return EXIT_OK if run.status == "ok" else (EXIT_PARTIAL if run.status == "partial" else EXIT_FATAL)


if __name__ == "__main__":
    raise SystemExit(main())
