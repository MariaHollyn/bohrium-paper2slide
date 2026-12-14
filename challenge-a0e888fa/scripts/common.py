# -*- coding: utf-8 -*-
"""common.py - shared helpers for the scientific data cleaning skill.

Every script in this package imports from here so that logging, JSON output,
text normalisation and numeric parsing behave identically everywhere.

Design rules enforced here:
  * never coerce a value silently - every parse returns a reason string;
  * every number keeps its original text;
  * all JSON is written UTF-8 without ASCII escaping (Chinese stays readable);
  * exit codes: 0 ok, 2 usage/input error, 3 partial (degraded), 4 fatal.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import decimal
import hashlib
import json
import logging
import os
import re
import sys
import unicodedata
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_PARTIAL = 3
EXIT_FATAL = 4

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s | %(message)s"

# --------------------------------------------------------------------------
# logging
# --------------------------------------------------------------------------


def setup_logging(name: str, level: str = "INFO") -> logging.Logger:
    """Create a stderr logger with a stable, machine-greppable format."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.propagate = False
    return logger


def configure_stdout() -> None:
    """Force UTF-8 on stdout/stderr so Chinese field names survive on Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover - already utf-8 or not a TextIO
            pass


# --------------------------------------------------------------------------
# files and json
# --------------------------------------------------------------------------


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path: str | os.PathLike[str], payload: Any) -> None:
    ensure_dir(Path(path).parent)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, default=jsonable)
        fh.write("\n")


def write_text(path: str | os.PathLike[str], text: str) -> None:
    ensure_dir(Path(path).parent)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read_text(path: str | os.PathLike[str]) -> str:
    """Read text trying utf-8-sig, then gb18030, then latin-1 (never fails)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sha256_file(path: str | os.PathLike[str], limit: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def jsonable(obj: Any) -> Any:
    """Convert numpy / pandas / Decimal / Path objects into JSON-safe values."""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None
        return obj
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Fraction):
        return str(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (_dt.datetime, _dt.date)):
        return obj.isoformat()
    if hasattr(obj, "item") and callable(getattr(obj, "item")):
        try:
            return jsonable(obj.item())
        except Exception:
            pass
    if hasattr(obj, "tolist") and callable(getattr(obj, "tolist")):
        try:
            return jsonable(obj.tolist())
        except Exception:
            pass
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    return str(obj)


# --------------------------------------------------------------------------
# text normalisation
# --------------------------------------------------------------------------

_MOJIBAKE_MARKERS = ("Ã", "Â", "â€", "ï¿½", "\ufffd", "Ð", "Ñ")
_ZW = "\u200b\u200c\u200d\ufeff"
_NBSP = "\u00a0\u2007\u202f"


def strip_invisibles(text: str) -> str:
    """Remove zero-width characters and normalise exotic spaces to ASCII space."""
    for ch in _ZW:
        text = text.replace(ch, "")
    for ch in _NBSP:
        text = text.replace(ch, " ")
    return text


def norm_cell(value: Any) -> str:
    """Canonical text for comparisons: NFKC, invisible chars removed, trimmed."""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    text = str(value)
    text = strip_invisibles(text)
    text = unicodedata.normalize("NFKC", text)
    return text.strip()


def has_fullwidth(text: str) -> bool:
    return any("\uff01" <= ch <= "\uff5e" or ch == "\u3000" for ch in str(text))


def has_mojibake(text: str) -> bool:
    if not isinstance(text, str):
        return False
    if "\ufffd" in text:
        return True
    return sum(text.count(m) for m in _MOJIBAKE_MARKERS) >= 1


def mojibake_score(text: str) -> int:
    """Higher score = more likely the string is mis-decoded UTF-8 bytes."""
    if not isinstance(text, str):
        return 0
    return sum(text.count(m) for m in _MOJIBAKE_MARKERS) + text.count("\ufffd") * 2


def repair_mojibake(text: str) -> tuple[str, bool]:
    """Attempt latin-1/cp1252 -> utf-8 repair. Returns (text, changed)."""
    if not isinstance(text, str) or not text:
        return text, False
    best = text
    best_score = mojibake_score(text)
    if best_score == 0:
        return text, False
    for enc in ("latin-1", "cp1252"):
        try:
            candidate = text.encode(enc, errors="strict").decode("utf-8", errors="strict")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        score = mojibake_score(candidate)
        if score < best_score:
            best, best_score = candidate, score
    return best, best != text


def normalise_key(text: Any, *, casefold: bool = True, strip_punct: bool = True) -> str:
    """Normalise a key value (sample id / subject id) for duplicate matching.

    Handles: case differences, leading/trailing and inner whitespace, full-width
    characters, dash/underscore/slash variants, and zero padding of numeric tails.
    """
    s = norm_cell(text)
    if not s:
        return ""
    if strip_punct:
        s = re.sub(r"[\s\-_/\\|.·:]+", "", s)
    else:
        s = re.sub(r"\s+", " ", s)
    if casefold:
        s = s.upper()
    # zero-pad numeric tail: S1 / S01 / S001 -> S001 (pad to 4)
    m = re.match(r"^(.*?)(\d+)$", s)
    if m and m.group(2):
        s = f"{m.group(1)}{int(m.group(2)):04d}"
    return s


# --------------------------------------------------------------------------
# numeric parsing
# --------------------------------------------------------------------------

_NUM_BODY = r"(?:\d{1,3}(?:[ ,]\d{3})+|\d+)(?:[.,]\d+)?(?:[eE][+-]?\d+)?"
NUM_RE = re.compile(rf"^[+-]?{_NUM_BODY}$")
_LEADING_NUM_RE = re.compile(rf"^[+-]?{_NUM_BODY}")


def _resolve_separators(text: str) -> tuple[str, str]:
    """Return (cleaned_number_text, note) resolving '.' ',' and space separators."""
    note = ""
    s = text.strip()
    has_comma, has_dot = "," in s, "." in s
    if has_comma and has_dot:
        if s.rfind(",") > s.rfind("."):
            # 1.234,56 -> European
            s = s.replace(".", "").replace(",", ".")
            note = "european_decimal_comma"
        else:
            s = s.replace(",", "")
            note = "thousands_comma"
    elif has_comma:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            s = s.replace(",", ".")
            note = "decimal_comma"
        elif len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3:
            # ambiguous: 1,234 is far more often a decimal comma in lab exports
            s = s.replace(",", ".")
            note = "ambiguous_comma_treated_as_decimal"
        else:
            s = s.replace(",", "")
            note = "thousands_comma"
    if " " in s:
        s = s.replace(" ", "")
        note = (note + ";space_thousands").strip(";")
    return s, note


def parse_number(value: Any) -> tuple[float | None, str, str]:
    """Parse a single numeric token.

    Returns (value, status, note) where status is one of
    "ok" | "blank" | "text" | "range" | "unit_only".
    """
    if value is None:
        return None, "blank", ""
    if isinstance(value, bool):
        return None, "text", "bool"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:
            return None, "blank", "nan"
        return float(value), "ok", ""
    text = norm_cell(value)
    if text == "":
        return None, "blank", ""
    # range expressions are not single values - never invent a midpoint
    if re.search(r"\d\s*(?:-|–|—|~|to)\s*\d", text) and not NUM_RE.match(text):
        return None, "range", "value_range_not_single_number"
    if has_fullwidth(str(value)):
        text = unicodedata.normalize("NFKC", str(value)).strip()
    text = text.replace("×10^", "e").replace("x10^", "e").replace("X10^", "e")
    text = re.sub(r"[eE]\s*[+-]?\s*(\d+)", lambda m: "e" + m.group(1), text)
    cleaned, note = _resolve_separators(text)
    if NUM_RE.match(cleaned):
        try:
            return float(cleaned), "ok", note
        except ValueError:
            return None, "text", "float_parse_failed"
    m = _LEADING_NUM_RE.match(text)
    if m and m.group(0):
        rest = text[len(m.group(0)):].strip()
        if rest and not re.match(r"^[a-zA-Zµμ%]", rest):
            return None, "text", f"trailing_garbage:{rest[:20]}"
        cleaned2, note2 = _resolve_separators(m.group(0))
        if NUM_RE.match(cleaned2):
            return float(cleaned2), "unit_only", note2 or "value_with_unit_suffix"
    return None, "text", "unparseable"


_UNIT_TAIL_RE = re.compile(
    r"^(?P<num>[+-]?(?:\d{1,3}(?:[ ,]\d{3})+|\d+)(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*"
    r"(?P<unit>[%‰a-zA-Zµμ°℃℉/·\^\-\d\u4e00-\u9fff]+(?:\s*/\s*[a-zA-Zµμ\d\^]+)?)?$"
)


def split_value_unit(value: Any) -> tuple[float | None, str, str]:
    """Split '5.2 mg/L' into (5.2, 'mg/L', note). Status embedded in note on failure."""
    if value is None:
        return None, "", "blank"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and value != value:
            return None, "", "blank"
        return float(value), "", "ok"
    text = norm_cell(value)
    if not text:
        return None, "", "blank"
    val, status, note = parse_number(text)
    if status in ("ok", "unit_only") and val is not None:
        m = _UNIT_TAIL_RE.match(text)
        unit = (m.group("unit") or "").strip() if m else ""
        return val, unit, "ok" if not note else note
    return None, "", status


def format_decimal(value: float | Decimal | None, sig_figs: int | None = None,
                   decimal_places: int | None = None) -> str:
    """Render a number with a fixed significant-figure / decimal-place policy."""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    dec = Decimal(str(value)) if not isinstance(value, Decimal) else value
    if decimal_places is not None:
        q = Decimal(1).scaleb(-int(decimal_places))
        return str(dec.quantize(q, rounding=decimal.ROUND_HALF_UP))
    if sig_figs:
        if dec == 0:
            return "0"
        exp = dec.adjusted()
        q = Decimal(1).scaleb(exp - int(sig_figs) + 1)
        return str(dec.quantize(q, rounding=decimal.ROUND_HALF_UP))
    return format(dec.normalize(), "f") if dec == dec.to_integral() else str(dec)


def fraction_to_decimal_str(fr: Fraction, max_digits: int = 15) -> str:
    """Render an exact Fraction as a decimal string with up to max_digits sig figs."""
    if fr == 0:
        return "0"
    sign = "-" if fr < 0 else ""
    fr = abs(fr)
    # integer part
    whole = fr.numerator // fr.denominator
    rem = fr - whole
    if rem == 0:
        return f"{sign}{whole}"
    digits: list[str] = []
    for _ in range(max_digits + 2):
        rem *= 10
        d = rem.numerator // rem.denominator
        digits.append(str(d))
        rem -= d
        if rem == 0:
            break
    frac = "".join(digits).rstrip("0") or "0"
    if len(frac) > max_digits:
        frac = frac[:max_digits].rstrip("0") or "0"
    return f"{sign}{whole}.{frac}" if frac else f"{sign}{whole}"


def is_blank_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    return norm_cell(value) == ""


def truncate(text: Any, limit: int = 160) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[: limit - 1] + "…"


# --------------------------------------------------------------------------
# CLI helper
# --------------------------------------------------------------------------


def build_parser(description: str, *, needs_case: bool = True) -> argparse.ArgumentParser:
    configure_stdout()
    p = argparse.ArgumentParser(
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit codes: 0=ok, 2=input/usage error, 3=partial, 4=fatal.",
    )
    if needs_case:
        p.add_argument("--case", default="/input/case.json",
                       help="Path to case.json (default: /input/case.json)")
    p.add_argument("--out", default="/app/output",
                   help="Output directory (default: /app/output)")
    p.add_argument("--work", default="/app/work",
                   help="Working directory for intermediate files (default: /app/work)")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    p.add_argument("--json", action="store_true", help="Print a JSON summary to stdout")
    return p


def emit_summary(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=jsonable))
    else:
        for key, value in payload.items():
            print(f"{key}: {jsonable(value)}")


def die(message: str, code: int = EXIT_USAGE) -> "NoReturn":  # noqa: F821
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def iter_chunks(seq: Iterable[Any], size: int) -> Iterable[list[Any]]:
    chunk: list[Any] = []
    for item in seq:
        chunk.append(item)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk
