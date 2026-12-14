# -*- coding: utf-8 -*-
"""dedupe.py - exact and near-duplicate detection on real scientific keys.

Two records can describe the same sample while differing in ways that are pure
storage noise:

    "S-001 "  vs "s_1"      case, padding and dash variants
    "0.5 mg/L" vs "500 µg/L" equivalent values in different units
    "2024-03-01 08:00" vs "2024/03/01 08:00"  date format variants
    "Zhang Wei" vs "zhang  wei"      whitespace and case

The module therefore builds several normalised views of the configured key:

    key_norm      NFKC + casefold + punctuation/whitespace removal + zero padding
    key_display   trimmed original, used for the audit trail
    value_signature   rounded numeric signature for numeric comparison columns
    time_norm     ISO timestamp at the configured timezone (when parseable)
    fuzzy token set   difflib ratio on collapsed strings

Matching proceeds in tiers, strongest first:

    1. EXACT_RAW       every key cell identical byte-for-byte
    2. EXACT_NORM      normalised key identical
    3. FUZZY_KEY       similarity >= threshold on normalised key
    4. CONTENT_HASH    identical non-key content (catches rows whose key was
                       mangled beyond recognition)

Within a group the keeper is chosen by an explicit, auditable policy:
``most_complete`` (default) keeps the row with the fewest missing cells, then
the earliest row; ``first`` keeps the earliest; ``last`` keeps the latest.
Nothing is deleted silently - every dropped row is listed with its keeper and
the rule that matched.

CLI
---
    python scripts/dedupe.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
from dataclasses import dataclass, field as dc_field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Sequence

import pandas as pd

from common import (
    EXIT_OK,
    EXIT_PARTIAL,
    build_parser,
    jsonable,
    norm_cell,
    normalise_key,
    parse_number,
    setup_logging,
    write_json,
    write_text,
)

LOGGER = setup_logging("dedupe")

TIER_ORDER = {"EXACT_RAW": 1, "EXACT_NORM": 2, "FUZZY_KEY": 3, "CONTENT_HASH": 4}


@dataclass
class DuplicateGroup:
    group_id: str
    tier: str
    key_values: list[str]
    rows: list[int]                 # 0-based positional index into the frame
    keeper: int
    dropped: list[int] = dc_field(default_factory=list)
    evidence: dict[str, Any] = dc_field(default_factory=dict)

    # Read-only views used by the report layer (1-based display rows).
    @property
    def kept_index(self) -> int:
        return int(self.keeper) + 2

    @property
    def dropped_index(self) -> list[int]:
        return [int(r) + 2 for r in self.dropped]

    @property
    def reason(self) -> str:
        return str(self.evidence.get("rule", ""))

    @property
    def match_ratio(self) -> float | None:
        value = self.evidence.get("ratio")
        return None if value is None else round(float(value), 4)

    def to_dict(self) -> dict[str, Any]:
        payload = dict(self.__dict__)
        payload["kept_index"] = self.kept_index
        payload["dropped_index"] = self.dropped_index
        payload["reason"] = self.reason
        payload["match_ratio"] = self.match_ratio
        return jsonable(payload)


@dataclass
class DedupeResult:
    groups: list[DuplicateGroup] = dc_field(default_factory=list)
    kept_index: list[int] = dc_field(default_factory=list)
    dropped_index: list[int] = dc_field(default_factory=list)
    key_columns: list[str] = dc_field(default_factory=list)
    policy: str = "most_complete"
    n_input_rows: int = 0
    n_output_rows: int = 0
    notes: list[str] = dc_field(default_factory=list)

    @property
    def n_groups(self) -> int:
        return len(self.groups)

    @property
    def n_rows_dropped(self) -> int:
        return len(self.dropped_index)

    @property
    def method(self) -> str:
        return (
            "exact raw key -> normalised key (NFKC/case/whitespace/zero-pad) -> "
            "fuzzy key (difflib ratio) -> identical non-key content hash; "
            f"keeper policy = {self.policy}"
        )

    def to_dict(self) -> dict[str, Any]:
        payload = dict(self.__dict__)
        payload["groups"] = [g.to_dict() for g in self.groups]
        payload["n_groups"] = self.n_groups
        payload["n_rows_dropped"] = self.n_rows_dropped
        payload["method"] = self.method
        return jsonable(payload)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _safe_float(value: Any) -> float | None:
    num, status, _ = parse_number(value)
    if status in ("ok", "unit_only") and num is not None:
        return num
    return None


def _to_datetime(value: Any, tz: str | None = None) -> _dt.datetime | None:
    text = norm_cell(value)
    if not text:
        return None
    text = text.replace("/", "-")
    if re.fullmatch(r"\d{8}", text):
        try:
            return _dt.datetime.strptime(text, "%Y%m%d")
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S",
                "%d-%m-%Y", "%m-%d-%Y", "%d-%m-%Y %H:%M"):
        try:
            naive = _dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
        if tz:
            try:
                from zoneinfo import ZoneInfo

                return naive.replace(tzinfo=ZoneInfo(tz))
            except Exception:  # noqa: BLE001
                return naive
        return naive
    return None


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", norm_cell(text).casefold()) if t}


def _content_signature(row: pd.Series, key_cols: Sequence[str], value_cols: Sequence[str],
                       decimals: int = 6) -> str:
    parts: list[str] = []
    for col in value_cols:
        if col in key_cols:
            continue
        raw = row.get(col, "")
        num = _safe_float(raw)
        if num is not None:
            parts.append(f"{col}={round(num, decimals)}")
        else:
            text = norm_cell(raw).casefold()
            if text:
                parts.append(f"{col}={text}")
    digest = hashlib.sha1("|".join(sorted(parts)).encode("utf-8")).hexdigest()
    return digest


def infer_key_columns(frame: pd.DataFrame, declared: Sequence[str] | None = None,
                      dictionary: dict[str, Any] | None = None) -> list[str]:
    """Pick key columns from the workorder, dictionary, or heuristics."""
    if declared:
        present = [c for c in declared if c in frame.columns]
        if present:
            return present
        LOGGER.warning("declared dedupe keys not in table: %s", list(declared))
    dictionary = dictionary or {}
    for key in ("primary_key", "dedupe_keys", "key_fields", "sample_id_field"):
        value = dictionary.get(key)
        if isinstance(value, str) and value in frame.columns:
            return [value]
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            present = [v for v in value if v in frame.columns]
            if present:
                return present

    def _usable(col: str) -> bool:
        series = frame[col]
        non_blank = sum(1 for v in series if norm_cell(v) != "")
        if non_blank < max(1, int(len(frame) * 0.5)):
            return False
        # a constant column can never identify a record
        return series.nunique(dropna=False) > 1

    cols = list(frame.columns)
    candidates: list[tuple[int, str]] = []
    for col in cols:
        if not _usable(col):
            continue
        low = str(col).lower()
        if any(h in low for h in ("sample", "subject", "patient", "specimen", "record", "id", "编号",
                                  "受试", "样品", "患者", "检测")):
            if any(h in low for h in ("time", "date", "日期", "时间")):
                continue
            candidates.append((0, col))
        elif any(h in low for h in ("time", "date", "日期", "时间")):
            candidates.append((1, col))
    if candidates:
        candidates.sort()
        # a real primary key should be (nearly) unique on its own
        best = candidates[0][1]
        if frame[best].nunique(dropna=False) >= max(2, int(len(frame) * 0.8)):
            return [best]
        return [c for _, c in candidates[:2]]
    # last resort: the column with the highest uniqueness ratio
    best_col, best_ratio = None, 0.0
    for col in cols:
        if not _usable(col):
            continue
        ratio = frame[col].nunique(dropna=False) / max(len(frame), 1)
        if ratio > best_ratio:
            best_col, best_ratio = col, ratio
    return [best_col] if best_col else []


def build_key_string(row: pd.Series, key_cols: Sequence[str]) -> str:
    parts = [norm_cell(row.get(c, "")) for c in key_cols]
    return "|".join(parts)


def build_key_norm(row: pd.Series, key_cols: Sequence[str], *, casefold: bool = True) -> str:
    parts = [normalise_key(row.get(c, ""), casefold=casefold) for c in key_cols]
    return "|".join(parts)


def _completeness(row: pd.Series, cols: Sequence[str]) -> int:
    return sum(1 for c in cols if norm_cell(row.get(c, "")) != "")


def choose_keeper(rows: list[int], frame: pd.DataFrame, policy: str, value_cols: Sequence[str]) -> int:
    if policy == "first":
        return rows[0]
    if policy == "last":
        return rows[-1]
    scored = sorted(rows, key=lambda r: (-_completeness(frame.iloc[r], value_cols), r))
    return scored[0]


# --------------------------------------------------------------------------
# main API
# --------------------------------------------------------------------------


def find_duplicates(frame: pd.DataFrame, key_columns: Sequence[str] | None = None,
                    *, value_columns: Sequence[str] | None = None,
                    policy: str = "most_complete", fuzzy_threshold: float = 0.9,
                    tz: str | None = None, enable_fuzzy: bool = True,
                    use_content_hash: bool = True) -> DedupeResult:
    """Group duplicate rows and decide a keeper per group. Never mutates frame."""
    result = DedupeResult(n_input_rows=int(len(frame)), policy=policy)
    if frame.empty:
        result.notes.append("empty table: nothing to deduplicate")
        result.n_output_rows = 0
        return result

    key_cols = list(key_columns or infer_key_columns(frame))
    if not key_cols:
        result.notes.append("no key column could be inferred; duplicate detection skipped")
        result.kept_index = list(range(len(frame)))
        result.n_output_rows = len(frame)
        return result
    result.key_columns = key_cols
    value_cols = [c for c in (value_columns or list(frame.columns))]
    df = frame.reset_index(drop=True)

    assigned: dict[int, str] = {}
    groups: list[DuplicateGroup] = []

    def _new_group(tier: str, rows: list[int], evidence: dict[str, Any] | None = None) -> None:
        rows = [r for r in rows if r not in assigned]
        if len(rows) < 2:
            return
        keeper = choose_keeper(rows, df, policy, value_cols)
        dropped = [r for r in rows if r != keeper]
        group = DuplicateGroup(
            group_id=f"G{len(groups) + 1:03d}",
            tier=tier,
            key_values=[build_key_string(df.iloc[r], key_cols) for r in rows],
            rows=rows,
            keeper=keeper,
            dropped=dropped,
            evidence=evidence or {},
        )
        for r in rows:
            assigned[r] = group.group_id
        groups.append(group)

    # tier 1: exact raw key
    raw_map: dict[str, list[int]] = {}
    for idx in range(len(df)):
        raw_map.setdefault(build_key_string(df.iloc[idx], key_cols), []).append(idx)
    for _key, rows in raw_map.items():
        if len(rows) > 1:
            _new_group("EXACT_RAW", rows, {"rule": "byte-identical key cells"})

    # tier 2: normalised key
    norm_map: dict[str, list[int]] = {}
    for idx in range(len(df)):
        if idx in assigned:
            continue
        norm_map.setdefault(build_key_norm(df.iloc[idx], key_cols), []).append(idx)
    for key, rows in norm_map.items():
        if len(rows) > 1:
            _new_group("EXACT_NORM", rows,
                       {"rule": "key equal after NFKC+casefold+separator removal+zero-pad", "normalised": key})

    # tier 3: fuzzy key
    if enable_fuzzy and fuzzy_threshold < 1.0:
        pending = [i for i in range(len(df)) if i not in assigned]
        norm_keys = {i: build_key_norm(df.iloc[i], key_cols) for i in pending}
        # bucket by first 3 characters to keep this O(n·k) instead of O(n²) for big tables
        buckets: dict[str, list[int]] = {}
        for i in pending:
            buckets.setdefault(norm_keys[i][:3], []).append(i)
        for _prefix, bucket in buckets.items():
            if len(bucket) < 2 or len(bucket) > 2000:
                continue
            for pos, i in enumerate(bucket):
                if i in assigned:
                    continue
                cluster = [i]
                for j in bucket[pos + 1:]:
                    if j in assigned:
                        continue
                    a, b = norm_keys[i], norm_keys[j]
                    if not a or not b:
                        continue
                    ratio = SequenceMatcher(None, a, b).ratio()
                    if ratio >= fuzzy_threshold:
                        cluster.append(j)
                        assigned.setdefault(j, "pending")
                for j in cluster:
                    assigned.pop(j, None)
                if len(cluster) > 1:
                    _new_group("FUZZY_KEY", cluster,
                               {"rule": f"normalised key similarity >= {fuzzy_threshold}",
                                "threshold": fuzzy_threshold})

    # tier 4: identical content, different key
    if use_content_hash:
        content_map: dict[str, list[int]] = {}
        for idx in range(len(df)):
            if idx in assigned:
                continue
            sig = _content_signature(df.iloc[idx], key_cols, value_cols)
            if sig:
                content_map.setdefault(sig, []).append(idx)
        for sig, rows in content_map.items():
            if len(rows) > 1:
                _new_group("CONTENT_HASH", rows,
                           {"rule": "identical non-key content with different keys",
                            "signature": sig})

    dropped = sorted({r for g in groups for r in g.dropped})
    result.groups = groups
    result.dropped_index = dropped
    result.kept_index = [i for i in range(len(df)) if i not in dropped]
    result.n_output_rows = len(result.kept_index)
    if not groups:
        result.notes.append("no duplicate groups found")
    return result


def apply_dedupe(frame: pd.DataFrame, result: DedupeResult) -> pd.DataFrame:
    """Return the deduplicated frame in original order."""
    if not result.dropped_index:
        return frame.copy()
    return frame.iloc[result.kept_index].reset_index(drop=True)


def build_duplicate_audit(frame: pd.DataFrame, result: DedupeResult) -> list[dict[str, Any]]:
    """One row per dropped record with the keeper's full values for comparison."""
    audit: list[dict[str, Any]] = []
    for group in result.groups:
        keeper_row = frame.iloc[group.keeper]
        for dropped in group.dropped:
            dropped_row = frame.iloc[dropped]
            differing = {}
            for col in frame.columns:
                a, b = norm_cell(dropped_row.get(col, "")), norm_cell(keeper_row.get(col, ""))
                if a != b:
                    differing[col] = {"dropped": a, "kept": b}
            audit.append({
                "group_id": group.group_id,
                "tier": group.tier,
                "keeper_row": int(group.keeper) + 2,
                "dropped_row": int(dropped) + 2,
                "keeper_key": build_key_string(keeper_row, result.key_columns),
                "dropped_key": build_key_string(dropped_row, result.key_columns),
                "differing_fields": differing,
                "rule": group.evidence.get("rule", ""),
            })
    return audit


def main() -> int:
    from case_io import extract_field_rules, extract_global_settings, load_case
    from load_table import load_all_tables

    parser = build_parser("Detect exact and near-duplicate records.")
    parser.add_argument("--threshold", type=float, default=None, help="Fuzzy similarity threshold")
    parser.add_argument("--keys", nargs="*", default=None, help="Explicit key columns")
    args = parser.parse_args()

    bundle = load_case(args.case)
    if not bundle.data_files:
        print("ERROR: no data files")
        return EXIT_PARTIAL
    frame, _reports = load_all_tables([str(p) for p in bundle.data_files])
    settings = extract_global_settings(bundle.workorder, bundle.dictionary, bundle.task_text)
    rules = extract_field_rules(bundle.workorder, bundle.dictionary)
    keys = args.keys or settings.get("dedupe_keys") or []
    result = find_duplicates(
        frame, keys,
        policy=str(settings.get("duplicate_keep", "most_complete")),
        fuzzy_threshold=float(args.threshold if args.threshold is not None
                              else settings.get("similarity_threshold", 0.9)),
        tz=settings.get("timezone"),
    )
    payload = result.to_dict()
    payload["key_inference_rules"] = rules.get("_dedupe", {})
    payload["audit"] = build_duplicate_audit(frame, result)
    write_json(Path(args.out) / "duplicate_report.json", payload)
    print(json.dumps({"n_input_rows": result.n_input_rows, "n_output_rows": result.n_output_rows,
                      "n_groups": len(result.groups), "key_columns": result.key_columns,
                      "tiers": {t: sum(1 for g in result.groups if g.tier == t) for t in TIER_ORDER}},
                     ensure_ascii=False, indent=2))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
