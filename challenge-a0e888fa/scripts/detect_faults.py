# -*- coding: utf-8 -*-
"""detect_faults.py - find injected storage/encoding faults before cleaning.

The organiser's revision 2 statement is explicit: the inputs are *published
aggregate table transcriptions with explicitly injected storage/encoding
faults*.  That means most damage is mechanical, not scientific, and can be
catalogued deterministically.  This module produces that catalogue.

Fault families detected
-----------------------
    ENCODING      mojibake (UTF-8 read as latin-1/cp1252), replacement chars
    BOM           byte-order mark leaking into the first header
    DELIMITER     wrong / inconsistent delimiter, ragged rows
    WHITESPACE    leading/trailing/double spaces, non-breaking space
    FULLWIDTH     full-width digits, letters, punctuation, ideographic space
    NUMERIC_TEXT  numbers stored as text, thousands separators, decimal comma,
                  scientific notation, value+unit in one cell
    UNIT_MIXED    several units inside one column, or unit contradicting header
    DATE_SHIFT    dates that parse with a day/month swap, impossible dates,
                  mixed date formats, timezone-less timestamps
    PLACEHOLDER   sentinel / token values that are not numbers (-999, NA, ...)
    HEADER        duplicated or empty column names, unit embedded in header

Every finding carries: column, row (1-based, header excluded), raw value,
fault type, severity, and a suggested action.  Findings are *suggestions*; the
cleaning step decides, logs, and can be overridden by the workorder.

CLI
---
    python scripts/detect_faults.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from common import (
    EXIT_OK,
    EXIT_PARTIAL,
    build_parser,
    has_fullwidth,
    has_mojibake,
    jsonable,
    norm_cell,
    parse_number,
    repair_mojibake,
    setup_logging,
    write_json,
    write_text,
)

LOGGER = setup_logging("detect_faults")

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

DATE_HINTS = ("date", "time", "日期", "时间", "采集", "collection", "visit", "采样")
ID_HINTS = ("id", "编号", "sample", "subject", "受试", "患者", "patient", "subject_id", "sample_id")


@dataclass
class Fault:
    column: str
    row: int | None
    fault_type: str
    severity: str
    raw_value: str
    detail: str
    suggested_action: str
    evidence: dict[str, Any] = dc_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class FaultReport:
    faults: list[Fault] = dc_field(default_factory=list)
    column_summary: dict[str, dict[str, Any]] = dc_field(default_factory=dict)
    global_findings: list[dict[str, Any]] = dc_field(default_factory=list)
    n_rows: int = 0
    n_columns: int = 0

    def add(self, fault: Fault) -> None:
        self.faults.append(fault)
        bucket = self.column_summary.setdefault(
            fault.column, {"counts": {}, "examples": [], "severity_max": "info"}
        )
        bucket["counts"][fault.fault_type] = bucket["counts"].get(fault.fault_type, 0) + 1
        if len(bucket["examples"]) < 3:
            bucket["examples"].append({"row": fault.row, "value": fault.raw_value, "type": fault.fault_type})
        if SEVERITY_ORDER[fault.severity] < SEVERITY_ORDER[bucket["severity_max"]]:
            bucket["severity_max"] = fault.severity

    def by_type(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for fault in self.faults:
            counts[fault.fault_type] = counts.get(fault.fault_type, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def fault_list(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Structured fault list for result.json (id / category / evidence)."""
        out: list[dict[str, Any]] = []
        for index, fault in enumerate(self.faults[: limit or len(self.faults)], start=1):
            out.append({
                "id": f"F{index:04d}",
                "category": fault.fault_type,
                "severity": fault.severity,
                "phenomenon": fault.detail,
                "symbol": fault.raw_value,
                "fields": [fault.column],
                "row": fault.row,
                "evidence": fault.detail,
                "suggested_action": fault.suggested_action,
            })
        return jsonable(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_rows": self.n_rows,
            "n_columns": self.n_columns,
            "total_faults": len(self.faults),
            "faults_by_type": self.by_type(),
            "column_summary": jsonable(self.column_summary),
            "global_findings": jsonable(self.global_findings),
            "faults": [f.to_dict() for f in self.faults],
        }


# --------------------------------------------------------------------------
# individual detectors
# --------------------------------------------------------------------------

_SCI_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+$")
_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(?:[, ]\d{3})+(?:\.\d+)?$")
_DECIMAL_COMMA_RE = re.compile(r"^[+-]?\d+,\d+$")
_UNIT_SUFFIX_RE = re.compile(
    r"^[+-]?(?:\d{1,3}(?:[ ,]\d{3})+|\d+)(?:[.,]\d+)?\s+?"
    r"(mg|g|kg|µg|μg|ug|ng|pg|mL|ml|L|dL|uL|µL|μL|mmol|μmol|umol|nmol|mol|U|IU|%|Bq|kBq|MBq|Ci|mCi|°C|°F|K|h|min|s|d)\b",
    re.I,
)
_DATE_ISO_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
_DATE_DMY_RE = re.compile(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}([ T]\d{1,2}:\d{2}(:\d{2})?)?$")
_DATE_COMPACT_RE = re.compile(r"^\d{8}$")
_TIME_ONLY_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")


def _is_date_column(name: str, series: pd.Series) -> bool:
    low = name.lower()
    if any(h in low for h in DATE_HINTS):
        return True
    sample = [norm_cell(v) for v in series.dropna().head(50) if norm_cell(v)]
    if not sample:
        return False
    hits = sum(
        1
        for v in sample
        if _DATE_ISO_RE.match(v) or _DATE_DMY_RE.match(v) or _DATE_COMPACT_RE.match(v) or _TIME_ONLY_RE.match(v)
    )
    return hits / len(sample) >= 0.6


def _looks_numeric_text(text: str) -> tuple[bool, str]:
    """Detect a number stored as text: returns (is_numeric_text, note)."""
    s = text.strip()
    if not s:
        return False, ""
    if parse_number(s)[1] == "ok":
        if _THOUSANDS_RE.match(s):
            return True, "thousands_separator"
        if _DECIMAL_COMMA_RE.match(s):
            return True, "decimal_comma"
        if _SCI_RE.match(s):
            return True, "scientific_notation"
        return False, ""
    if _THOUSANDS_RE.match(s):
        return True, "thousands_separator"
    if _DECIMAL_COMMA_RE.match(s):
        return True, "decimal_comma"
    if _SCI_RE.match(s):
        return True, "scientific_notation"
    if _UNIT_SUFFIX_RE.match(s):
        return True, "value_with_unit"
    return False, ""


def _date_shift_flags(text: str) -> list[str]:
    """Return possible date faults for one cell."""
    flags: list[str] = []
    s = text.strip()
    if not s:
        return flags
    if _DATE_COMPACT_RE.match(s):
        flags.append("compact_yyyymmdd")
    if _DATE_DMY_RE.match(s):
        parts = re.split(r"[-/.]", s.split(" ")[0])
        if len(parts) == 3:
            a, b, _ = parts
            if a.isdigit() and b.isdigit() and int(a) <= 12 and int(b) <= 12 and a != b:
                flags.append("ambiguous_day_month")
            elif int(a) > 31:
                flags.append("impossible_day")
    if re.search(r"\s(\d{1,2}):\d{2}", s) and not re.search(r"(Z|[+-]\d{2}:?\d{2})$", s):
        flags.append("timezone_missing")
    if "T" not in s and re.search(r"\d{1,2}:\d{2}", s) and re.search(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", s):
        flags.append("space_datetime")
    return flags


def _unit_from_text(text: str) -> str:
    m = _UNIT_SUFFIX_RE.match(text.strip())
    return m.group(1) if m else ""


def detect_faults(frame: pd.DataFrame, *, field_rules: dict[str, dict[str, Any]] | None = None,
                  raw_texts: dict[str, list[str]] | None = None) -> FaultReport:
    """Scan a table and return the fault catalogue."""
    report = FaultReport(n_rows=int(len(frame)), n_columns=int(frame.shape[1]))
    field_rules = field_rules or {}

    # ---- table-level checks ------------------------------------------------
    cols = list(frame.columns)
    if len(cols) == 0:
        report.global_findings.append({"type": "EMPTY_TABLE", "severity": "critical",
                                       "detail": "表没有任何列 / table has no columns"})
        return report
    if len(frame) == 0:
        report.global_findings.append({"type": "EMPTY_TABLE", "severity": "critical",
                                       "detail": "表有列但没有数据行 / table has columns but zero rows"})
    dup_cols = [c for c in cols if cols.count(c) > 1]
    if dup_cols:
        report.global_findings.append({"type": "DUPLICATE_COLUMN", "severity": "high",
                                       "detail": f"重复列名 / duplicated column names: {sorted(set(dup_cols))}"})
    for c in cols:
        if str(c).startswith("Unnamed") or str(c).strip() == "":
            report.global_findings.append({"type": "EMPTY_COLUMN_NAME", "severity": "medium",
                                           "detail": f"列名为空 / empty header at column {c!r}"})
    if len(frame) > 0:
        blank_cols = [c for c in cols if all(norm_cell(v) == "" for v in frame[c])]
        if blank_cols:
            report.global_findings.append({"type": "ALL_BLANK_COLUMN", "severity": "high",
                                           "detail": f"整列缺失 / entirely blank columns: {blank_cols}"})
        const_cols = [c for c in cols if frame[c].astype(str).nunique() <= 1 and len(frame) > 1]
        if const_cols:
            report.global_findings.append({"type": "CONSTANT_COLUMN", "severity": "info",
                                           "detail": f"常量列 / single-value columns: {const_cols}"})

    # ---- column-level checks ----------------------------------------------
    for col in cols:
        series = frame[col]
        rule = field_rules.get(col, {}) or {}
        declared_unit = norm_cell(rule.get("unit") or rule.get("source_unit") or "")
        name_low = str(col).lower()
        is_id = any(h in name_low for h in ID_HINTS) and not _is_date_column(str(col), series)
        is_date = _is_date_column(str(col), series)
        units_seen: dict[str, int] = {}
        n_parsed = 0

        for idx, value in enumerate(series.tolist()):
            row = idx + 2  # +1 for header, +1 for 1-based display
            text = "" if value is None else str(value)
            stripped = text.strip()

            # whitespace faults
            if stripped and stripped != text:
                report.add(Fault(col, row, "WHITESPACE", "low", text,
                                 "首尾存在空白字符 / leading or trailing whitespace",
                                 "strip"))
            if "\u3000" in text:
                report.add(Fault(col, row, "FULLWIDTH", "low", text,
                                 "包含全角空格 U+3000 / ideographic space",
                                 "replace_with_ascii_space"))
            if "  " in stripped:
                report.add(Fault(col, row, "WHITESPACE", "low", text,
                                 "连续多个空格 / repeated inner spaces", "collapse_spaces"))

            # encoding faults
            if has_mojibake(text):
                repaired, changed = repair_mojibake(text)
                report.add(Fault(col, row, "ENCODING", "critical", text,
                                 "疑似乱码（UTF-8 被按 latin-1/cp1252 解码）"
                                 f" / probable mojibake, repair suggestion: {repaired!r}",
                                 "repair_mojibake" if changed else "quarantine",
                                 {"repaired": repaired, "changed": changed}))
            if "\ufffd" in text:
                report.add(Fault(col, row, "ENCODING", "critical", text,
                                 "替换字符 U+FFFD，原文已不可恢复 / replacement character, source bytes lost",
                                 "quarantine"))

            # full-width characters
            if has_fullwidth(text) and "\u3000" not in text:
                report.add(Fault(col, row, "FULLWIDTH", "medium", text,
                                 "全角字符（数字/字母/标点）/ full-width characters",
                                 "normalize_nfkc"))

            if not stripped:
                continue

            # numeric-as-text
            is_num_text, note = _looks_numeric_text(stripped)
            if is_num_text:
                report.add(Fault(col, row, "NUMERIC_TEXT", "medium", text,
                                 f"数值以文本形式存储（{note}）/ number stored as text ({note})",
                                 "parse_to_number", {"kind": note}))
                n_parsed += 1

            # unit handling
            unit = _unit_from_text(stripped)
            if unit:
                units_seen[unit] = units_seen.get(unit, 0) + 1
                if declared_unit and unit.lower() != declared_unit.lower():
                    report.add(Fault(col, row, "UNIT_MIXED", "high", text,
                                     f"单元格单位 '{unit}' 与字典单位 '{declared_unit}' 不一致"
                                     " / cell unit contradicts dictionary unit",
                                     "convert_to_declared_unit", {"cell_unit": unit, "declared": declared_unit}))

            # date checks
            if is_date:
                for flag in _date_shift_flags(stripped):
                    severity = "high" if flag in ("impossible_day", "ambiguous_day_month") else "medium"
                    report.add(Fault(col, row, "DATE_SHIFT", severity, text,
                                     f"日期格式问题：{flag} / date format issue: {flag}",
                                     "parse_date_with_declared_format", {"flag": flag}))

            # ID formatting
            if is_id:
                if stripped != stripped.strip() or stripped != stripped.upper():
                    report.add(Fault(col, row, "ID_FORMAT", "low", text,
                                     "主键大小写或空白不一致 / key case or whitespace differs",
                                     "normalise_key_for_matching"))
                if re.fullmatch(r"\d+", stripped) and len(stripped) < 4:
                    report.add(Fault(col, row, "ID_FORMAT", "low", text,
                                     "主键数字未补零 / unpadded numeric key",
                                     "zero_pad_key_for_matching"))

        if len(units_seen) > 1:
            report.global_findings.append({
                "type": "MIXED_UNITS_IN_COLUMN",
                "severity": "high",
                "column": col,
                "detail": f"同一列出现多种单位 / multiple units in one column: {units_seen}",
                "units": units_seen,
            })
        if n_parsed >= max(3, int(0.5 * len(series))):
            report.global_findings.append({
                "type": "COLUMN_NUMERIC_AS_TEXT",
                "severity": "medium",
                "column": col,
                "detail": f"{n_parsed}/{len(series)} 个单元格是文本型数值 / numeric column stored as text",
            })

    # ---- header-level encoding -------------------------------------------
    for col in cols:
        if has_mojibake(str(col)):
            report.global_findings.append({"type": "HEADER_MOJIBAKE", "severity": "critical", "column": col,
                                           "detail": f"列名疑似乱码 / mojibake header: {col!r}"})
        name, unit = _split_header_unit(str(col))
        if unit:
            report.global_findings.append({"type": "UNIT_IN_HEADER", "severity": "info", "column": col,
                                           "detail": f"单位写在列名中 ('{name}', '{unit}') / unit embedded in header",
                                           "unit": unit, "clean_name": name})

    report.faults.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.column, f.row or 0))
    return report


def _split_header_unit(header: str) -> tuple[str, str]:
    m = re.match(r"^(.+?)\s*[（(\[]\s*([A-Za-zµμ%0-9^/·.\-]+)\s*[）)\]]\s*$", header)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return header, ""


def summarize_for_workorder(report: FaultReport) -> dict[str, Any]:
    """Compact view used by the cleaning step to decide per-column actions."""
    payload = report.to_dict()
    payload.pop("faults", None)
    return payload


def main() -> int:
    from case_io import extract_field_rules, load_case
    from load_table import load_table

    parser = build_parser("Detect storage/encoding faults in a scientific table.")
    parser.add_argument("--file", help="Table to scan (default: first case data file)")
    parser.add_argument("--max-faults-in-report", type=int, default=5000)
    args = parser.parse_args()

    bundle = load_case(args.case)
    path = args.file or (str(bundle.data_files[0]) if bundle.data_files else None)
    if not path:
        print("ERROR: no data file available")
        return EXIT_PARTIAL
    tables = load_table(path)
    rules = extract_field_rules(bundle.workorder, bundle.dictionary)
    report = detect_faults(tables.frame, field_rules=rules, raw_texts=tables.raw_texts)
    payload = report.to_dict()
    payload["file"] = path
    payload["load_report"] = tables.report.to_dict()
    if len(payload["faults"]) > args.max_faults_in_report:
        payload["faults_truncated"] = len(payload["faults"]) - args.max_faults_in_report
        payload["faults"] = payload["faults"][: args.max_faults_in_report]
    out = Path(args.out)
    write_json(out / "fault_report.json", payload)
    lines = ["# Fault scan", "", f"File: `{path}`", "",
             f"- rows: {report.n_rows}", f"- columns: {report.n_columns}",
             f"- total faults: {len(report.faults)}", "",
             "## Faults by type", ""]
    for key, count in report.by_type().items():
        lines.append(f"- {key}: {count}")
    lines += ["", "## Column summary", "", "| column | max severity | fault types | examples |", "|---|---|---|---|"]
    for col, info in report.column_summary.items():
        types = ", ".join(f"{k}×{v}" for k, v in sorted(info["counts"].items()))
        ex = "; ".join(f"row {e['row']}: {e['value']!r}" for e in info["examples"][:2])
        lines.append(f"| {col} | {info['severity_max']} | {types} | {ex} |")
    if report.global_findings:
        lines += ["", "## Table-level findings", ""]
        for finding in report.global_findings:
            lines.append(f"- **{finding['type']}** ({finding.get('severity')}): {finding.get('detail')}")
    write_text(out / "fault_report.md", "\n".join(lines) + "\n")
    print(json.dumps({"file": path, "total_faults": len(report.faults),
                      "faults_by_type": report.by_type(), "columns": report.n_columns,
                      "rows": report.n_rows}, ensure_ascii=False, indent=2))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
