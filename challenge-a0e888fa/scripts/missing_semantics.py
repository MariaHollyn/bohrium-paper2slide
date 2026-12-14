# -*- coding: utf-8 -*-
"""missing_semantics.py - classify every missing marker into one of four meanings.

WHY THIS FILE EXISTS
--------------------
The most common cleaning failure in scientific tables is collapsing every
non-numeric cell into "missing".  A concentration reported as ``<LOD`` is not
missing: the analyte was measured and found below the detection limit, so the
observation is left-censored in the interval (0, LOD].  A cell reading ``未检测``
means the assay was never run.  ``-999`` is an instrument sentinel for "no
value recorded".  A literal ``0`` is a real measured zero and must survive.

This module keeps those four apart and returns an explicit rule id, a Chinese
and an English reason, and the censoring interval where one applies.

CATEGORIES (see reference/missing_tokens.json for the editable dictionary)
--------------------------------------------------------------------------
    VALID         numeric value inside the field's plausible domain
    MISSING_ENTRY 录入缺失   : blank, NA, N/A, -, null, -999 and similar sentinels
    NOT_TESTED    未检测     : 未检测 / 未测 / NOT TESTED / NT
    BELOW_LOD     低于检出限 : <LOD, BDL, ND, 未检出, "<0.05 mg/L"
    TRUE_ZERO     真值 0     : measured zero
    INVALID       无效值     : unparseable text, unresolved unit, physical violation

IMPORTANT: this module never fills a value.  It only labels.  Turning a label
into an output cell is the job of run_cleaning.py, and the only permitted output
for the three missing categories is an empty numeric cell plus an audit code.

CLI
---
    python scripts/missing_semantics.py --case /input/case.json --field ALT
    python scripts/missing_semantics.py --values "NA" "<LOD" "-999" "0" "5.2"
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Iterable

from common import (
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_USAGE,
    build_parser,
    jsonable,
    norm_cell,
    parse_number,
    read_json,
    setup_logging,
)

LOGGER = setup_logging("missing_semantics")

DEFAULT_REFERENCE = Path(__file__).resolve().parent.parent / "reference" / "missing_tokens.json"

CATEGORY_ORDER = ["VALID", "MISSING_ENTRY", "NOT_TESTED", "BELOW_LOD", "TRUE_ZERO", "INVALID"]

CATEGORY_LABELS = {
    "VALID": ("有效值", "valid value"),
    "MISSING_ENTRY": ("录入缺失", "missing entry"),
    "NOT_TESTED": ("未检测", "not tested"),
    "BELOW_LOD": ("低于检出限", "below limit of detection"),
    "TRUE_ZERO": ("真值 0", "true zero"),
    "INVALID": ("无效值", "invalid value"),
}


@dataclass
class Verdict:
    """The classification of a single cell."""

    semantics: str
    rule: str
    reason: str
    reason_en: str
    confidence: str = "high"
    matched: str = ""
    numeric_value: float | None = None
    censoring_low: float | None = None
    censoring_high: float | None = None
    extra: dict[str, Any] = dc_field(default_factory=dict)

    @property
    def is_missing(self) -> bool:
        return self.semantics in ("MISSING_ENTRY", "NOT_TESTED", "BELOW_LOD", "INVALID")

    @property
    def usable(self) -> bool:
        return self.semantics in ("VALID", "TRUE_ZERO")

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


def load_reference(path: str | Path | None = None) -> dict[str, Any]:
    """Load the editable token dictionary, falling back to embedded defaults."""
    target = Path(path) if path else DEFAULT_REFERENCE
    if target.exists():
        try:
            return read_json(target)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("reference %s unreadable (%s); using built-in defaults", target, exc)
    LOGGER.warning("reference dictionary missing; using built-in defaults")
    return {
        "version": "builtin",
        "tokens": [
            {"token": "NA", "match": "exact_ci", "semantics": "MISSING_ENTRY", "confidence": "high"},
            {"token": "N/A", "match": "exact_ci", "semantics": "MISSING_ENTRY", "confidence": "high"},
            {"token": "-", "match": "exact", "semantics": "MISSING_ENTRY", "confidence": "medium"},
            {"token": "<LOD", "match": "exact_ci", "semantics": "BELOW_LOD", "confidence": "high"},
            {"token": "BDL", "match": "exact_ci", "semantics": "BELOW_LOD", "confidence": "high"},
            {"token": "ND", "match": "exact_ci", "semantics": "BELOW_LOD", "confidence": "high"},
            {"token": "未检测", "match": "exact", "semantics": "NOT_TESTED", "confidence": "high"},
            {"token": "未检出", "match": "exact", "semantics": "BELOW_LOD", "confidence": "high"},
        ],
        "patterns": [
            {"pattern": "^[-+]?9{3,}([.]0*)?$", "semantics": "MISSING_ENTRY", "confidence": "high"},
            {"pattern": "^<\\s*[0-9]+([.][0-9]+)?\\s*[a-zA-Z%/µμ.]+$", "semantics": "BELOW_LOD",
             "confidence": "high"},
        ],
        "numeric_sentinels": [-999, -9999, -99, -888, 9999],
        "defaults": {"blank_semantics": "MISSING_ENTRY", "unknown_token_semantics": "MISSING_ENTRY",
                     "zero_semantics": "TRUE_ZERO"},
        "semantics": {},
    }


class MissingSemanticsClassifier:
    """Field-aware classifier for missing / censored / zero values."""

    def __init__(self, reference: dict[str, Any] | None = None,
                 field_rule: dict[str, Any] | None = None,
                 field_name: str = "") -> None:
        self.reference = reference or load_reference()
        self.rule = field_rule or {}
        self.field_name = field_name
        defaults = self.reference.get("defaults", {}) if isinstance(self.reference, dict) else {}
        self.defaults = defaults or {}
        self.tokens = [
            t for t in (self.reference.get("tokens") or []) if isinstance(t, dict) and t.get("token") is not None
        ]
        self.patterns: list[dict[str, Any]] = []
        for item in self.reference.get("patterns") or []:
            if not isinstance(item, dict) or not item.get("pattern"):
                continue
            try:
                self.patterns.append({**item, "_re": re.compile(item["pattern"], re.I)})
            except re.error as exc:  # pragma: no cover - bad user dictionary
                LOGGER.warning("invalid pattern %s: %s", item["pattern"], exc)
        self.sentinels = set()
        for value in self.reference.get("numeric_sentinels") or []:
            try:
                self.sentinels.add(float(value))
            except (TypeError, ValueError):
                continue
        for value in self.rule.get("numeric_sentinels") or []:
            try:
                self.sentinels.add(float(value))
            except (TypeError, ValueError):
                continue
        # field-level overrides
        self.blank_semantics = str(
            self.rule.get("blank_semantics") or self.defaults.get("blank_semantics") or "MISSING_ENTRY"
        ).upper()
        self.zero_semantics = str(
            self.rule.get("zero_semantics") or self.rule.get("zero_rule") or self.defaults.get("zero_semantics")
            or "TRUE_ZERO"
        ).upper()
        self.unknown_semantics = str(
            self.rule.get("unknown_token_semantics") or self.defaults.get("unknown_token_semantics")
            or "MISSING_ENTRY"
        ).upper()
        self.lod = _to_float(self.rule.get("lod") or self.rule.get("detection_limit"))
        self.extra_tokens = _coerce_tokens(self.rule.get("missing_tokens") or self.rule.get("na_values"))
        self.physical_min = _to_float(self.rule.get("physical_min") or self.rule.get("min"))
        self.physical_max = _to_float(self.rule.get("physical_max") or self.rule.get("max"))
        self._token_index = self._build_token_index()

    # -- construction helpers ------------------------------------------------
    def _build_token_index(self) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for item in self.tokens:
            key = norm_cell(item["token"])
            if key == "" and item.get("match") != "blank":
                continue
            index.setdefault(key.casefold(), item)
        for item in self.extra_tokens:
            index.setdefault(norm_cell(item["token"]).casefold(), item)
        return index

    # -- main API ------------------------------------------------------------
    def classify(self, raw_value: Any) -> Verdict:
        if raw_value is None:
            return self._missing_blank("cell is None")
        if isinstance(raw_value, float) and raw_value != raw_value:
            return self._missing_blank("pandas NaN")
        if isinstance(raw_value, bool):
            return Verdict("INVALID", "MS-BOOL", "布尔值不能作为测量值", "boolean is not a measurement",
                           "high", matched=str(raw_value))

        text = norm_cell(raw_value)
        if text == "":
            return self._missing_blank("空白单元格 / blank cell")

        # 1. exact token dictionary (checked before numeric parsing so that
        #    '-999' hits the sentinel rule and '0' hits the true-zero rule)
        token_hit = self._match_token(text)
        if token_hit is not None:
            return token_hit

        # 2. numeric parse
        value, status, note = parse_number(text)
        if status == "ok" and value is not None:
            return self._classify_number(value, text, note)

        # 3. inequality expressions such as '<0.05 mg/L'
        censored = self._match_censoring(text)
        if censored is not None:
            return censored

        # 4. unit-suffixed numbers '5.2 mg/L' -> valid but flagged
        if status == "unit_only" and value is not None:
            return self._classify_number(value, text, note or "value_with_unit")

        # 5. range expressions are never single values
        if status == "range":
            return Verdict(
                "INVALID",
                "MS-RANGE",
                f"区间值 '{text}' 不是单一测量值，未取中点、未插补",
                "value range is not a single measurement; no midpoint was invented",
                "high",
                matched=text,
            )

        # 6. unknown text
        return Verdict(
            self.unknown_semantics,
            "MS-UNKNOWN-TEXT",
            f"无法解析的文本 '{text}'，按 {self.unknown_semantics} 处理并保留原文",
            f"unparseable text treated as {self.unknown_semantics}; original text kept",
            "low",
            matched=text,
        )

    def classify_series(self, values: Iterable[Any]) -> list[Verdict]:
        return [self.classify(v) for v in values]

    def summarize(self, verdicts: list[Verdict]) -> dict[str, Any]:
        counts = {key: 0 for key in CATEGORY_ORDER}
        rules: dict[str, int] = {}
        examples: dict[str, list[str]] = {}
        for verdict in verdicts:
            counts[verdict.semantics] = counts.get(verdict.semantics, 0) + 1
            rules[verdict.rule] = rules.get(verdict.rule, 0) + 1
            if len(examples.setdefault(verdict.semantics, [])) < 5 and verdict.matched:
                examples[verdict.semantics].append(verdict.matched)
        total = len(verdicts)
        missing_total = sum(counts[k] for k in ("MISSING_ENTRY", "NOT_TESTED", "BELOW_LOD", "INVALID"))
        return {
            "field": self.field_name,
            "total": total,
            "counts": counts,
            "missing_total": missing_total,
            "missing_rate": round(missing_total / total, 6) if total else 0.0,
            "usable_total": counts.get("VALID", 0) + counts.get("TRUE_ZERO", 0),
            "rules": rules,
            "examples": examples,
        }

    # -- internals -----------------------------------------------------------
    def _missing_blank(self, detail: str) -> Verdict:
        semantics = self.blank_semantics if self.blank_semantics in CATEGORY_ORDER else "MISSING_ENTRY"
        label_cn, label_en = CATEGORY_LABELS.get(semantics, ("录入缺失", "missing entry"))
        return Verdict(
            semantics,
            "MS-BLANK",
            f"空白单元格，判定为{label_cn}（{detail}）",
            f"blank cell classified as {label_en}",
            "low" if semantics == "MISSING_ENTRY" else "medium",
            matched="",
        )

    def _match_token(self, text: str) -> Verdict | None:
        key = text.casefold()
        # explicit blank tokens
        item = self._token_index.get(key)
        if item is None:
            stripped = re.sub(r"\s+", " ", key)
            item = self._token_index.get(stripped)
        if item is not None:
            semantics = str(item.get("semantics", "")).upper()
            if semantics == "TRUE_ZERO":
                value, status, _ = parse_number(text)
                if status == "ok" and value is not None:
                    return self._zero_verdict(value, text, "token:TRUE_ZERO")
            if semantics in CATEGORY_ORDER:
                return Verdict(
                    semantics,
                    f"MS-TOKEN:{item.get('token', text)}",
                    f"命中缺失标记字典 '{item.get('token', text)}' → {CATEGORY_LABELS[semantics][0]}",
                    f"matched token dictionary '{item.get('token', text)}' -> {CATEGORY_LABELS[semantics][1]}",
                    str(item.get("confidence", "high")),
                    matched=text,
                    extra={"dictionary_note": item.get("note", "")},
                )
        for pattern in self.patterns:
            if pattern["_re"].match(text):
                semantics = str(pattern.get("semantics", "MISSING_ENTRY")).upper()
                if semantics not in CATEGORY_ORDER:
                    continue
                return Verdict(
                    semantics,
                    f"MS-PATTERN:{pattern.get('pattern')}",
                    f"命中缺失标记模式 /{pattern.get('pattern')}/ → {CATEGORY_LABELS[semantics][0]}",
                    f"matched token pattern /{pattern.get('pattern')}/ -> {CATEGORY_LABELS[semantics][1]}",
                    str(pattern.get("confidence", "medium")),
                    matched=text,
                )
        return None

    def _classify_number(self, value: float, text: str, note: str) -> Verdict:
        # sentinel detection: exact match against the sentinel set *and* either
        # outside the physical domain or explicitly listed by the field rule
        if value in self.sentinels and self._sentinel_applies(value):
            return Verdict(
                "MISSING_ENTRY",
                "MS-SENTINEL",
                f"数值 {text} 命中哨兵值集合，判定为录入缺失（不是真实测量值，未参与统计）",
                f"numeric sentinel {text} detected -> missing entry, excluded from statistics",
                "high",
                matched=text,
                extra={"sentinel": value},
            )
        if value == 0:
            return self._zero_verdict(value, text, note or "numeric zero")
        if self.physical_min is not None and value < self.physical_min:
            return Verdict(
                "INVALID",
                "MS-OUT-OF-RANGE-LOW",
                f"数值 {text} 低于字段物理下限 {self.physical_min}，判定为无效（保留原文，不截断、不插补）",
                f"value {text} below physical minimum {self.physical_min} -> invalid",
                "high",
                matched=text,
                numeric_value=value,
                extra={"physical_min": self.physical_min},
            )
        if self.physical_max is not None and value > self.physical_max:
            return Verdict(
                "INVALID",
                "MS-OUT-OF-RANGE-HIGH",
                f"数值 {text} 高于字段物理上限 {self.physical_max}，判定为无效（保留原文，不截断、不插补）",
                f"value {text} above physical maximum {self.physical_max} -> invalid",
                "high",
                matched=text,
                numeric_value=value,
                extra={"physical_max": self.physical_max},
            )
        return Verdict(
            "VALID",
            "MS-NUMERIC",
            f"数值 {text} 位于字段合理域内" + (f"（{note}）" if note else ""),
            f"numeric value {text} inside the plausible domain" + (f" ({note})" if note else ""),
            "high",
            matched=text,
            numeric_value=value,
            extra={"parse_note": note} if note else {},
        )

    def _zero_verdict(self, value: float, text: str, note: str) -> Verdict:
        if self.zero_semantics == "TRUE_ZERO":
            return Verdict(
                "TRUE_ZERO",
                "MS-TRUE-ZERO",
                f"数值 0 判定为真值 0（实测零），保留为数值 0，不当作缺失",
                "zero is a measured value and is kept as numeric 0, not treated as missing",
                "high",
                matched=text,
                numeric_value=0.0,
                extra={"parse_note": note},
            )
        semantics = self.zero_semantics if self.zero_semantics in CATEGORY_ORDER else "BELOW_LOD"
        label_cn, label_en = CATEGORY_LABELS[semantics]
        return Verdict(
            semantics,
            "MS-ZERO-OVERRIDE",
            f"字段规则声明 0 表示{label_cn}（非实测零），按字段规则处理",
            f"field rule declares zero means {label_en}, applied as configured",
            "medium",
            matched=text,
            numeric_value=None,
            extra={"zero_semantics": self.zero_semantics},
        )

    def _match_censoring(self, text: str) -> Verdict | None:
        m = re.match(r"^<\s*([0-9]+(?:[.,][0-9]+)?)\s*([a-zA-Z%/µμ.^]*(?:\s*/\s*[a-zA-Z0-9^]+)?)?$", text)
        if not m:
            return None
        try:
            high = float(m.group(1).replace(",", "."))
        except ValueError:
            return None
        unit = (m.group(2) or "").strip()
        return Verdict(
            "BELOW_LOD",
            "MS-CENSORED-THRESHOLD",
            f"左删失观测：0 < 真值 ≤ {high}{(' ' + unit) if unit else ''}，记录删失区间，不以 LOD/2 替代",
            f"left-censored observation in (0, {high}{(' ' + unit) if unit else ''}]; interval kept, no LOD/2 substitution",
            "high",
            matched=text,
            censoring_low=0.0,
            censoring_high=high,
            extra={"threshold_unit": unit} if unit else {},
        )

    def _sentinel_applies(self, value: float) -> bool:
        explicitly_allowed = str(self.rule.get("sentinels_are_missing", "")).lower() in {"true", "yes", "1"}
        if explicitly_allowed:
            return True
        if self.physical_min is not None and value < self.physical_min:
            return True
        if self.physical_max is not None and value > self.physical_max:
            return True
        # absolute magnitude test: real measurements in lab tables are extremely
        # rarely exactly -999 / 9999 when no physical domain is declared
        if self.physical_min is None and self.physical_max is None:
            return abs(value) >= 99 and value in self.sentinels
        return False


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _coerce_tokens(value: Any) -> list[dict[str, Any]]:
    """Accept ['NA','-'] or [{'token':'NA','semantics':'MISSING_ENTRY'}]."""
    out: list[dict[str, Any]] = []
    if value is None:
        return out
    if isinstance(value, str):
        value = [v.strip() for v in re.split(r"[,;|]", value) if v.strip()]
    if not isinstance(value, (list, tuple)):
        return out
    for item in value:
        if isinstance(item, dict):
            token = item.get("token")
            if token is None:
                continue
            out.append({
                "token": token,
                "semantics": str(item.get("semantics", "MISSING_ENTRY")).upper(),
                "confidence": item.get("confidence", "medium"),
                "note": item.get("note", "field rule"),
            })
        else:
            out.append({"token": str(item), "semantics": "MISSING_ENTRY", "confidence": "medium",
                        "note": "field rule"})
    return out


# --------------------------------------------------------------------------
# convenience wrappers used by run_cleaning.py
# --------------------------------------------------------------------------


def classify_column(values: Iterable[Any], field_rule: dict[str, Any] | None = None,
                    reference: dict[str, Any] | None = None,
                    field_name: str = "") -> tuple[list[Verdict], dict[str, Any]]:
    clf = MissingSemanticsClassifier(reference=reference, field_rule=field_rule, field_name=field_name)
    verdicts = clf.classify_series(values)
    return verdicts, clf.summarize(verdicts)


def main() -> int:
    parser = build_parser("Classify missing markers into four distinct semantics.", needs_case=False)
    parser.add_argument("--field", default="", help="Field name (used to load its rule from the case)")
    parser.add_argument("--values", nargs="*", help="Literal values to classify instead of a file")
    parser.add_argument("--reference", default=str(DEFAULT_REFERENCE), help="Token dictionary path")
    args = parser.parse_args()

    reference = load_reference(args.reference)
    field_rule: dict[str, Any] = {}
    values: list[Any] = list(args.values or [])

    if not values:
        from case_io import extract_field_rules, extract_global_settings, load_case
        from load_table import load_table

        bundle = load_case(args.case)
        if not bundle.data_files:
            print("ERROR: no data files in case")
            return EXIT_USAGE
        rules = extract_field_rules(bundle.workorder, bundle.dictionary)
        settings = extract_global_settings(bundle.workorder, bundle.dictionary, bundle.task_text)
        tables = load_table(bundle.data_files[0])
        if tables.frame.empty:
            print("ERROR: first data file is empty")
            return EXIT_PARTIAL
        field = args.field or str(tables.frame.columns[0])
        if field not in tables.frame.columns:
            print(f"ERROR: field '{field}' not in {list(tables.frame.columns)}")
            return EXIT_USAGE
        values = tables.frame[field].tolist()
        field_rule = rules.get(field, {})
        field_rule.setdefault("lod", settings.get("lod"))

    clf = MissingSemanticsClassifier(reference=reference, field_rule=field_rule, field_name=args.field)
    verdicts = clf.classify_series(values)
    summary = clf.summarize(verdicts)
    detail = [{"original": v.matched or "", **v.to_dict()} for v in verdicts[:200]]
    print(json.dumps({"summary": summary, "detail_head": detail}, ensure_ascii=False, indent=2))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
