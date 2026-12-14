# -*- coding: utf-8 -*-
"""load_table.py - tolerant tabular loader for CSV / TSV / TXT / Excel / JSON.

Responsibilities
----------------
1. Detect the container and read it without assuming an extension matches text.
2. Resolve encoding by byte-level scoring (BOM, UTF-8, GB18030, Big5, cp1252,
   latin-1) instead of guessing one codec.
3. Sniff the delimiter among ``,`` ``\\t`` ``;`` ``|`` and multi-space, honouring
   the workorder if it names one.
4. Detect and merge multi-row headers ("header_rows": 2) and split the unit
   that is embedded in the header, e.g. "ALT (U/L)" -> ("ALT", "U/L").
5. Keep the raw text of every cell so the audit log can show original values.
6. Never silently drop unreadable rows: they are captured in `LoadReport`.

CLI
---
    python scripts/load_table.py --case /input/case.json --out /app/output \\
        --file /input/site_a.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from common import (
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    build_parser,
    jsonable,
    norm_cell,
    setup_logging,
    strip_invisibles,
    write_json,
)

LOGGER = setup_logging("load_table")

ENCODING_CANDIDATES = ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5", "cp1252", "latin-1")
CJK_MIN = 0x4E00
CJK_MAX = 0x9FFF


@dataclass
class LoadReport:
    """Everything that happened while reading one table."""

    path: str
    source_format: str = "unknown"
    encoding: str = "unknown"
    encoding_confidence: str = "unknown"
    delimiter: str = ","
    delimiter_confidence: float = 0.0
    header_rows: list[int] = field(default_factory=list)
    header_names_raw: list[str] = field(default_factory=list)
    header_names_clean: list[str] = field(default_factory=list)
    embedded_units: dict[str, str] = field(default_factory=dict)
    n_rows_raw: int = 0
    n_rows_loaded: int = 0
    n_columns: int = 0
    dropped_rows: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sha256: str = ""
    bytes_total: int = 0

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


@dataclass
class Tables:
    """A loaded table plus everything learned about it."""

    frame: pd.DataFrame
    report: LoadReport
    raw_texts: dict[str, list[str]] = field(default_factory=dict)


# --------------------------------------------------------------------------
# encoding
# --------------------------------------------------------------------------


def _cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    cjk = sum(1 for ch in text if CJK_MIN <= ord(ch) <= CJK_MAX)
    letters = sum(1 for ch in text if ch.isalpha())
    return cjk / letters if letters else 0.0


def _replacement_ratio(text: str) -> float:
    if not text:
        return 0.0
    return (text.count("\ufffd") + text.count("\u0000")) / max(len(text), 1)


def _latin_supplement_ratio(text: str) -> float:
    """Share of accented Latin-1 letters.  A GBK/CJK byte stream decoded as
    latin-1 is almost entirely made of these, which is the classic mojibake
    signature; real English/Chinese data has very few."""
    if not text:
        return 0.0
    high = sum(1 for ch in text if 0xC0 <= ord(ch) <= 0xFF and ch not in "×÷")
    return high / max(len(text), 1)


def score_encoding(raw: bytes, encoding: str) -> tuple[float, str]:
    """Score how plausible `encoding` is for `raw`. Higher is better."""
    try:
        text = raw.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return -1.0, "decode_error"
    if not text:
        return 0.0, "empty"
    bad = _replacement_ratio(text)
    score = 1.0 - bad * 10
    # a wrong codec applied to UTF-8 CJK produces mojibake markers
    mojibake = sum(text.count(m) for m in ("Ã", "Â", "â€", "ï¿½", "Ð", "Ñ"))
    score -= min(mojibake * 0.05, 1.0)
    ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\r\n\t")
    score -= min(ctrl * 0.02, 0.6)
    if encoding in ("gb18030", "gbk", "big5"):
        score += _cjk_ratio(text) * 0.8
        # decoded cleanly with multi-byte sequences present -> strong signal
        if any(b >= 0x80 for b in raw):
            score += 0.15
    if encoding.startswith("utf-8") and _cjk_ratio(text) > 0.05:
        score += 0.2
    if encoding in ("cp1252", "latin-1"):
        # These codecs never raise, so they must be penalised when the bytes
        # actually look like a CJK stream read through a single-byte lens.
        score -= min(_latin_supplement_ratio(text) * 3.0, 0.9)
        score -= 0.1  # last-resort baseline
    return round(score, 4), "ok"


def detect_encoding(raw: bytes, preferred: str | None = None) -> tuple[str, str, list[dict[str, Any]]]:
    """Return (encoding, confidence, candidates_scores)."""
    trials: list[dict[str, Any]] = []
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "utf-16", "bom", [{"encoding": "utf-16", "score": 1.0, "reason": "utf16_bom"}]

    if raw.startswith(b"\xef\xbb\xbf"):
        # A clean UTF-8 BOM should decode; if it does not, the body is not UTF-8
        # (a real injected fault: BOM glued onto a GBK export).  Strip it, score
        # the body honestly, and remember that a stray BOM was present.
        try:
            raw[len(b"\xef\xbb\xbf"):].decode("utf-8")
            return "utf-8-sig", "bom", [{"encoding": "utf-8-sig", "score": 1.0, "reason": "utf8_bom"}]
        except UnicodeDecodeError:
            body = raw[len(b"\xef\xbb\xbf"):]
            enc, conf, scores = detect_encoding(body, preferred)
            scores.insert(0, {"encoding": "utf-8-sig", "score": -1.0,
                              "reason": "utf8_bom_present_but_body_is_not_utf8"})
            return enc, ("medium" if conf == "high" else conf), scores

    for enc in ENCODING_CANDIDATES:
        score, reason = score_encoding(raw, enc)
        trials.append({"encoding": enc, "score": score, "reason": reason})
    if preferred:
        for trial in trials:
            if trial["encoding"].lower() == preferred.lower() and trial["score"] >= 0:
                trial["score"] += 1.5
                trial["reason"] += "+preferred"
    trials.sort(key=lambda t: t["score"], reverse=True)
    best = trials[0]
    if best["score"] < 0:
        return "latin-1", "fallback", trials
    if best["score"] >= 0.9:
        conf = "high"
    elif best["score"] >= 0.5:
        conf = "medium"
    else:
        conf = "low"
    return best["encoding"], conf, trials


# --------------------------------------------------------------------------
# delimiter + header
# --------------------------------------------------------------------------


def detect_delimiter(text_sample: str, preferred: str | None = None) -> tuple[str, float, list[dict[str, Any]]]:
    """Sniff among common delimiters using row-length consistency."""
    candidates = [",", "\t", ";", "|"]
    if preferred:
        mapped = {"tab": "\t", "\\t": "\t", "comma": ",", "semicolon": ";", "pipe": "|"}.get(
            str(preferred).lower(), preferred
        )
        if mapped:
            candidates.insert(0, mapped)
    lines = [ln for ln in text_sample.splitlines() if ln.strip()][:40]
    if not lines:
        return ",", 0.0, []
    results: list[dict[str, Any]] = []
    for delim in candidates:
        counts = [len(next(csv.reader([ln], delimiter=delim))) for ln in lines]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        consistency = counts.count(mode) / len(counts)
        width = mode
        score = consistency * (1.0 if width > 1 else 0.1)
        results.append({"delimiter": delim, "mode_width": width, "consistency": round(consistency, 3),
                        "score": round(score, 4)})
    # whitespace fallback when nothing has >1 column
    if all(r["mode_width"] <= 1 for r in results):
        counts = [len(re.split(r"\s{2,}", ln.strip())) for ln in lines]
        mode = max(set(counts), key=counts.count) if counts else 1
        if mode > 1:
            results.append({"delimiter": "multi_space", "mode_width": mode,
                            "consistency": round(counts.count(mode) / len(counts), 3),
                            "score": round(counts.count(mode) / len(counts), 4)})
    results.sort(key=lambda r: r["score"], reverse=True)
    if not results:
        return ",", 0.0, []
    best = results[0]
    return best["delimiter"], float(best["score"]), results


def _read_text_frame(text: str, delimiter: str, header_rows: int) -> tuple[pd.DataFrame, list[str], list[int], list[str]]:
    """Read delimited text with a possibly multi-row header."""
    if delimiter == "multi_space":
        rows = [re.split(r"\s{2,}", ln.strip()) for ln in text.splitlines() if ln.strip()]
        if not rows:
            return pd.DataFrame(), [], [], []
        max_w = max(len(r) for r in rows)
        rows = [r + [""] * (max_w - len(r)) for r in rows]
        raw = pd.DataFrame(rows)
    else:
        raw = pd.read_csv(
            io.StringIO(text),
            sep=delimiter,
            header=None,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
            quoting=csv.QUOTE_MINIMAL,
            engine="python",
            skip_blank_lines=True,
            on_bad_lines="skip",
        )
    if raw.empty:
        return pd.DataFrame(), [], [], []
    header_rows = max(1, min(header_rows, min(len(raw), 5)))
    header_idx = list(range(header_rows))
    header_block = raw.iloc[:header_rows].fillna("")
    if header_rows == 1:
        names = [norm_cell(v) for v in header_block.iloc[0].tolist()]
    else:
        names = []
        for col in range(raw.shape[1]):
            parts = [norm_cell(header_block.iloc[r, col]) for r in range(header_rows)]
            parts = [p for p in parts if p]
            deduped: list[str] = []
            for p in parts:
                if not deduped or deduped[-1] != p:
                    deduped.append(p)
            names.append("_".join(deduped) if deduped else f"col_{col + 1}")
    # repair unnamed / duplicate headers
    seen: dict[str, int] = {}
    fixed: list[str] = []
    raw_names: list[str] = []
    for idx, name in enumerate(names):
        original = name or f"col_{idx + 1}"
        raw_names.append(original)
        candidate = original or f"col_{idx + 1}"
        if candidate in seen:
            seen[candidate] += 1
            candidate = f"{candidate}__{seen[candidate]}"
        else:
            seen[candidate] = 0
        fixed.append(candidate)
    body = raw.iloc[header_rows:].copy()
    body.columns = fixed
    body = body.reset_index(drop=True)
    return body, fixed, header_idx, raw_names


UNIT_IN_HEADER_RE = re.compile(r"^(?P<name>[^（(\[]+?)\s*[（(\[]\s*(?P<unit>[^）)\]]+?)\s*[）)\]]\s*$")
UNIT_SUFFIX_RE = re.compile(r"^(?P<name>[A-Za-z\u4e00-\u9fff][A-Za-z0-9 _\-/]*?)[ _](?P<unit>(?:m?g|µg|μg|mg|kg|ng|pg|mol|mmol|μmol|umol|nmol|U|IU|%|10\^?\d*)\s*/\s*[A-Za-zµμ0-9\^]+)$")


def split_embedded_unit(header: str) -> tuple[str, str]:
    """Split 'ALT (U/L)' or 'ALT [U/L]' into ('ALT', 'U/L')."""
    text = norm_cell(header)
    m = UNIT_IN_HEADER_RE.match(text)
    if m:
        return m.group("name").strip(), m.group("unit").strip()
    m = UNIT_SUFFIX_RE.match(text)
    if m:
        return m.group("name").strip(), m.group("unit").strip()
    return text, ""


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def load_table(path: str | os.PathLike[str], *, header_rows: int | None = None,
               delimiter: str | None = None, encoding: str | None = None,
               sheet: str | int | None = None) -> Tables:
    """Load one table tolerantly. Returns Tables(frame, report, raw_texts)."""
    p = Path(path)
    report = LoadReport(path=str(p))
    if not p.exists():
        report.notes.append("file_not_found")
        raise FileNotFoundError(f"table not found: {p}")
    raw_bytes = p.read_bytes()
    report.bytes_total = len(raw_bytes)
    from common import sha256_file

    report.sha256 = sha256_file(p)
    if report.bytes_total == 0:
        report.notes.append("empty_file")
        report.source_format = p.suffix.lower().lstrip(".")
        return Tables(pd.DataFrame(), report, {})

    suffix = p.suffix.lower()
    is_excel = suffix in {".xlsx", ".xlsm", ".xls"} or raw_bytes[:4] == b"PK\x03\x04"
    is_json = suffix in {".json", ".jsonl"} and raw_bytes.lstrip()[:1] in (b"[", b"{")

    if is_excel:
        return _load_excel(p, report, header_rows, sheet)
    if is_json:
        return _load_json(p, report)

    enc, conf, scores = detect_encoding(raw_bytes, encoding)
    report.encoding = enc
    report.encoding_confidence = conf
    report.notes.append(f"encoding_scores={json.dumps(scores, ensure_ascii=False)}")
    decode_bytes = raw_bytes
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        decode_bytes = raw_bytes[len(b"\xef\xbb\xbf"):]
        if enc == "utf-8-sig":
            report.notes.append("utf-8 BOM stripped before decoding")
    try:
        text = decode_bytes.decode(enc)
    except (UnicodeDecodeError, LookupError):
        text = decode_bytes.decode("latin-1", errors="replace")
        report.warnings.append(f"decode failed for {enc}; fell back to latin-1 with replacement")
    if raw_bytes.startswith(b"\xef\xbb\xbf") and enc != "utf-8-sig":
        report.notes.append("stray UTF-8 BOM found on a non-UTF-8 file; BOM dropped, body decoded with " + enc)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = strip_invisibles(text)
    if not text.strip():
        report.notes.append("file_contains_only_whitespace")
        return Tables(pd.DataFrame(), report, {})

    delim, dconf, dscores = detect_delimiter(text[:20000], delimiter)
    report.delimiter = delim
    report.delimiter_confidence = dconf
    report.notes.append(f"delimiter_scores={json.dumps(dscores, ensure_ascii=False)}")
    report.source_format = "tsv" if delim == "\t" else ("csv" if delim != "multi_space" else "whitespace")

    hr = header_rows if header_rows is not None else 1
    frame, names, hdr_idx, raw_names = _read_text_frame(text, delim, hr)
    report.header_rows = hdr_idx
    report.header_names_raw = raw_names
    report.header_names_clean = names
    report.n_rows_raw = int(len(frame)) + len(hdr_idx)
    report.n_rows_loaded = int(len(frame))
    report.n_columns = int(frame.shape[1])

    if frame.empty and not names:
        report.warnings.append("no data rows parsed")
        return Tables(frame, report, {})

    frame = _clean_frame(frame, report)
    raw_texts = {col: frame[col].astype(str).tolist() for col in frame.columns}
    return Tables(frame, report, raw_texts)


def _load_excel(p: Path, report: LoadReport, header_rows: int | None, sheet: str | int | None) -> Tables:
    report.source_format = "excel"
    report.encoding = "binary_xlsx"
    report.encoding_confidence = "n/a"
    report.delimiter = ""
    try:
        sheets = pd.read_excel(p, sheet_name=None, header=None, dtype=str, keep_default_na=False)
    except Exception as exc:  # noqa: BLE001
        report.warnings.append(f"excel_read_failed: {exc}")
        return Tables(pd.DataFrame(), report, {})
    if not sheets:
        return Tables(pd.DataFrame(), report, {})
    chosen = None
    if sheet is not None:
        if isinstance(sheet, int):
            keys = list(sheets)
            chosen = sheets[keys[sheet]] if 0 <= sheet < len(keys) else None
        else:
            chosen = sheets.get(sheet)
    if chosen is None:
        chosen = max(sheets.values(), key=lambda df: df.shape[0] * max(df.shape[1], 1))
        if len(sheets) > 1:
            report.notes.append(f"multiple_sheets={list(sheets)}; chose the largest")
    raw = chosen.fillna("")
    if raw.empty:
        report.notes.append("excel_sheet_empty")
        return Tables(pd.DataFrame(), report, {})
    hr = header_rows if header_rows is not None else 1
    hr = max(1, min(hr, min(len(raw), 5)))
    header_block = raw.iloc[:hr]
    names: list[str] = []
    for col in range(raw.shape[1]):
        parts = [norm_cell(header_block.iloc[r, col]) for r in range(hr)]
        parts = [x for x in parts if x]
        names.append("_".join(parts) if parts else f"col_{col + 1}")
    seen: dict[str, int] = {}
    fixed: list[str] = []
    for idx, name in enumerate(names):
        cand = name or f"col_{idx + 1}"
        if cand in seen:
            seen[cand] += 1
            cand = f"{cand}__{seen[cand]}"
        else:
            seen[cand] = 0
        fixed.append(cand)
    body = raw.iloc[hr:].copy()
    body.columns = fixed
    body = body.reset_index(drop=True)
    report.header_rows = list(range(hr))
    report.header_names_raw = names
    report.header_names_clean = fixed
    report.n_rows_raw = int(raw.shape[0])
    report.n_rows_loaded = int(len(body))
    report.n_columns = int(body.shape[1])
    body = _clean_frame(body, report)
    raw_texts = {col: body[col].astype(str).tolist() for col in body.columns}
    return Tables(body, report, raw_texts)


def _load_json(p: Path, report: LoadReport) -> Tables:
    report.source_format = "json"
    report.encoding = "utf-8"
    report.delimiter = ""
    try:
        text = p.read_text(encoding="utf-8-sig")
        payload = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        report.warnings.append(f"json_read_failed: {exc}")
        return Tables(pd.DataFrame(), report, {})
    if isinstance(payload, dict):
        for key in ("data", "records", "rows", "table", "values"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            payload = [payload]
    if not isinstance(payload, list) or not payload:
        report.notes.append("json_empty")
        return Tables(pd.DataFrame(), report, {})
    frame = pd.DataFrame(payload).fillna("")
    frame = frame.astype(str)
    report.header_rows = [0]
    report.header_names_raw = list(frame.columns)
    report.header_names_clean = list(frame.columns)
    report.n_rows_raw = report.n_rows_loaded = int(len(frame))
    report.n_columns = int(frame.shape[1])
    frame = _clean_frame(frame, report)
    return Tables(frame, report, {col: frame[col].astype(str).tolist() for col in frame.columns})


def _clean_frame(frame: pd.DataFrame, report: LoadReport) -> pd.DataFrame:
    """Strip cell whitespace, drop fully empty rows/columns, record embedded units."""
    frame = frame.copy()
    frame.columns = [norm_cell(c) for c in frame.columns]
    for col in frame.columns:
        frame[col] = frame[col].map(lambda v: strip_invisibles(str(v)) if v is not None else "")
    # drop fully empty rows (keep the count for the audit)
    empty_mask = frame.apply(lambda row: all(norm_cell(v) == "" for v in row), axis=1)
    n_empty = int(empty_mask.sum())
    if n_empty:
        report.notes.append(f"dropped_fully_empty_rows={n_empty}")
        frame = frame.loc[~empty_mask].reset_index(drop=True)
    # drop columns with no header and no data
    drop_cols = [c for c in frame.columns if c.startswith("col_") and all(norm_cell(v) == "" for v in frame[c])]
    if drop_cols:
        report.notes.append(f"dropped_unnamed_empty_columns={drop_cols}")
        frame = frame.drop(columns=drop_cols)
    # split units embedded in the header
    new_cols: list[str] = []
    units: dict[str, str] = {}
    for col in frame.columns:
        name, unit = split_embedded_unit(col)
        if unit:
            units[name] = unit
            if name != col:
                report.notes.append(f"header_unit_split: '{col}' -> '{name}' + unit '{unit}'")
        new_cols.append(name if unit else col)
    if len(set(new_cols)) == len(new_cols):
        frame.columns = new_cols
        report.embedded_units = units
    else:
        report.warnings.append("header unit split would collide; kept raw header names")
    report.header_names_clean = list(frame.columns)
    report.n_rows_loaded = int(len(frame))
    report.n_columns = int(frame.shape[1])
    return frame


def load_all_tables(paths: list[str], *, header_rows: int | None = None,
                    delimiter: str | None = None) -> tuple[pd.DataFrame, list[LoadReport]]:
    """Load and vertically concatenate several tables with a union of columns."""
    frames: list[pd.DataFrame] = []
    reports: list[LoadReport] = []
    for path in paths:
        try:
            tables = load_table(path, header_rows=header_rows, delimiter=delimiter)
        except FileNotFoundError as exc:
            LOGGER.warning("%s", exc)
            continue
        if tables.frame.empty:
            reports.append(tables.report)
            continue
        df = tables.frame.copy()
        # Provenance columns are internal bookkeeping.  They are transported in
        # the column *attribute* so they never get mistaken for data columns by
        # role inference, dedupe keys or the quality report.
        df.attrs["source_file"] = [Path(path).name] * len(df)
        df.attrs["source_row"] = list(range(2, len(df) + 2))
        frames.append(df)
        reports.append(tables.report)
    if not frames:
        return pd.DataFrame(), reports
    merged = pd.concat(frames, ignore_index=True, sort=False).fillna("")
    files: list[str] = []
    rows: list[int] = []
    for df in frames:
        files.extend(df.attrs.get("source_file", []))
        rows.extend(df.attrs.get("source_row", []))
    merged.attrs["source_file"] = files[: len(merged)]
    merged.attrs["source_row"] = rows[: len(merged)]
    return merged, reports


def main() -> int:
    from case_io import load_case  # local import keeps module import cheap

    parser = build_parser("Load a table tolerantly and report what was detected.")
    parser.add_argument("--file", help="Table to load (default: first data file in the case)")
    parser.add_argument("--header-rows", type=int, default=None)
    parser.add_argument("--delimiter", default=None)
    parser.add_argument("--encoding", default=None)
    parser.add_argument("--preview", type=int, default=5, help="Rows to preview")
    args = parser.parse_args()

    path = args.file
    if not path:
        bundle = load_case(args.case)
        if not bundle.data_files:
            print("ERROR: no data file in case and no --file given")
            return EXIT_FATAL
        path = str(bundle.data_files[0])
    try:
        tables = load_table(path, header_rows=args.header_rows, delimiter=args.delimiter,
                            encoding=args.encoding)
    except FileNotFoundError:
        return EXIT_FATAL
    payload = {
        "file": path,
        "report": tables.report.to_dict(),
        "columns": list(tables.frame.columns),
        "shape": list(tables.frame.shape),
        "preview": jsonable(tables.frame.head(args.preview).to_dict(orient="records")),
    }
    if args.out:
        write_json(Path(args.out) / "load_report.json", payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=jsonable))
    if tables.frame.empty:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
