# -*- coding: utf-8 -*-
"""convert_units.py - reversible unit conversion with a persisted mapping table.

Design
------
Every unit in ``reference/unit_conversions.json`` is described as

    canonical = value * factor + offset

with ``factor`` and ``offset`` stored as exact rational strings.  Conversion is
therefore performed in :class:`fractions.Fraction` arithmetic and is exactly
invertible:

    value = (canonical - offset) / factor

Rounding happens only when rendering a display string; the stored canonical
value keeps full precision.  Each conversion writes a mapping row containing the
original value, the exact converted value, the inverse-check result, and the
residual.  A non-zero residual is impossible with Fraction math and is reported
as ``lossy`` if it ever occurs.

Affine units (temperature) are supported.  Refusals are explicit: molar to mass
conversion needs a molar mass, different dimensions never convert, and percent
conversions require a field-level factor.

CLI
---
    python scripts/convert_units.py --value 5.2 --from "mg/dL" --to "mg/L"
    python scripts/convert_units.py --case /input/case.json --report
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field as dc_field
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

from common import (
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_USAGE,
    build_parser,
    fraction_to_decimal_str,
    jsonable,
    norm_cell,
    parse_number,
    read_json,
    setup_logging,
    write_json,
    write_text,
)

LOGGER = setup_logging("convert_units")

DEFAULT_REFERENCE = Path(__file__).resolve().parent.parent / "reference" / "unit_conversions.json"


class UnitError(ValueError):
    """Raised when a conversion cannot be performed safely."""

    def __init__(self, message: str, code: str = "UNIT_ERROR") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class UnitRegistry:
    reference: dict[str, Any]
    index: dict[str, tuple[str, str]] = dc_field(default_factory=dict)  # alias -> (dimension, unit)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "UnitRegistry":
        target = Path(path) if path else DEFAULT_REFERENCE
        reference: dict[str, Any] = {}
        if target.exists():
            try:
                reference = read_json(target)
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("unit reference %s unreadable: %s", target, exc)
        if not reference:
            reference = {"version": "builtin", "dimensions": {}}
        registry = cls(reference=reference)
        registry._build_index()
        return registry

    def _build_index(self) -> None:
        self.index = {}
        for dim, spec in (self.reference.get("dimensions") or {}).items():
            for unit, meta in (spec.get("units") or {}).items():
                self.index[self._key(unit)] = (dim, unit)
                for alias in meta.get("aliases") or []:
                    self.index[self._key(alias)] = (dim, unit)

    @staticmethod
    def _key(unit: str) -> str:
        text = norm_cell(unit)
        text = text.replace("μ", "µ").replace("µ", "µ")
        text = text.replace(" ", "").lower()
        return text

    def resolve(self, unit: str) -> tuple[str, str]:
        key = self._key(unit)
        if key in self.index:
            return self.index[key]
        # tolerate trailing punctuation and 'per' forms
        cleaned = key.rstrip(".")
        if cleaned in self.index:
            return self.index[cleaned]
        raise UnitError(f"未知单位 / unknown unit: {unit!r}", "UNKNOWN_UNIT")

    def meta(self, dimension: str, unit: str) -> dict[str, Any]:
        return self.reference["dimensions"][dimension]["units"][unit]

    def dimensions(self) -> list[str]:
        return list((self.reference.get("dimensions") or {}).keys())

    def units_of(self, dimension: str) -> list[str]:
        return list((self.reference["dimensions"][dimension].get("units") or {}).keys())


_MOLAR_DIMS = {"amount_concentration"}
_MASS_CONC_DIMS = {"mass_concentration"}


def _to_fraction(text: Any) -> Fraction:
    if isinstance(text, Fraction):
        return text
    if isinstance(text, int):
        return Fraction(text)
    if isinstance(text, float):
        return Fraction(str(text))
    s = str(text).strip()
    if "/" in s:
        num, den = s.split("/", 1)
        return Fraction(int(num.strip()), int(den.strip()))
    return Fraction(s)


@dataclass
class ConversionResult:
    source_unit: str
    target_unit: str
    dimension: str
    source_value: str
    canonical_value: str
    converted_value: str
    converted_display: str
    factor: str
    offset: str
    inverse_value: str
    residual: str
    reversible: bool
    method: str = "linear"
    note: str = ""
    molar_mass_used: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self.__dict__)


class UnitConverter:
    def __init__(self, registry: UnitRegistry | None = None) -> None:
        self.registry = registry or UnitRegistry.load()
        self.log: list[dict[str, Any]] = []

    # -- core math ----------------------------------------------------------
    def convert(self, value: Any, source_unit: str, target_unit: str, *,
                molar_mass_g_per_mol: float | None = None,
                sig_figs: int | None = None,
                decimal_places: int | None = None) -> ConversionResult:
        if value is None or (isinstance(value, float) and value != value):
            raise UnitError("value is empty; nothing to convert", "EMPTY_VALUE")
        num, status, note = parse_number(value)
        if status not in ("ok", "unit_only") or num is None:
            raise UnitError(f"value {value!r} is not numeric ({status})", "NON_NUMERIC")

        src_dim, src_unit = self.registry.resolve(source_unit)
        tgt_dim, tgt_unit = self.registry.resolve(target_unit)

        if src_dim != tgt_dim:
            if {src_dim, tgt_dim} & _MOLAR_DIMS and {src_dim, tgt_dim} & _MASS_CONC_DIMS:
                if molar_mass_g_per_mol:
                    return self._molar_to_mass(num, src_dim, src_unit, tgt_dim, tgt_unit,
                                               float(molar_mass_g_per_mol), sig_figs, decimal_places)
                raise UnitError(
                    "摩尔浓度与质量浓度之间换算需要摩尔质量；请在字段规则中提供 "
                    "molar_mass_g_per_mol / molar-to-mass conversion requires a molar mass",
                    "MOLAR_TO_MASS_NEEDS_MOLAR_MASS",
                )
            raise UnitError(
                f"维度不一致，拒绝换算 / dimension mismatch: {src_dim}({src_unit}) -> {tgt_dim}({tgt_unit})",
                "DIMENSION_MISMATCH",
            )

        src_meta = self.registry.meta(src_dim, src_unit)
        tgt_meta = self.registry.meta(tgt_dim, tgt_unit)
        src_factor = _to_fraction(src_meta["factor"])
        src_offset = _to_fraction(src_meta.get("offset", "0"))
        tgt_factor = _to_fraction(tgt_meta["factor"])
        tgt_offset = _to_fraction(tgt_meta.get("offset", "0"))

        exact = Fraction(str(num)) if not isinstance(num, Fraction) else num
        canonical = exact * src_factor + src_offset
        converted = (canonical - tgt_offset) / tgt_factor
        inverse = converted * tgt_factor + tgt_offset
        residual = inverse - canonical

        result = ConversionResult(
            source_unit=src_unit,
            target_unit=tgt_unit,
            dimension=src_dim,
            source_value=fraction_to_decimal_str(exact),
            canonical_value=fraction_to_decimal_str(canonical),
            converted_value=fraction_to_decimal_str(converted),
            converted_display=_display(converted, sig_figs, decimal_places),
            factor=str(src_factor / tgt_factor),
            offset=str((src_offset - tgt_offset) / tgt_factor),
            inverse_value=fraction_to_decimal_str(inverse),
            residual=fraction_to_decimal_str(residual),
            reversible=(residual == 0),
            method="affine" if (src_offset or tgt_offset) else "linear",
            note=note,
        )
        self._record(result)
        return result

    def _molar_to_mass(self, num: float, src_dim: str, src_unit: str, tgt_dim: str, tgt_unit: str,
                       molar_mass: float, sig_figs: int | None, decimal_places: int | None) -> ConversionResult:
        """mol/L -> g/L via molar mass, then to the requested mass-concentration unit."""
        if molar_mass <= 0:
            raise UnitError("molar mass must be positive", "BAD_MOLAR_MASS")
        src_meta = self.registry.meta(src_dim, src_unit)
        exact = Fraction(str(num)) * _to_fraction(src_meta["factor"])  # -> mol/L
        grams_per_l = exact * Fraction(str(molar_mass))  # g/L
        # g/L -> canonical mg/L then to target
        mass_dim, mass_unit = self.registry.resolve(tgt_unit)
        tgt_meta = self.registry.meta(mass_dim, mass_unit)
        canonical_mg_l = grams_per_l * 1000  # mg/L
        converted = (canonical_mg_l - _to_fraction(tgt_meta.get("offset", "0"))) / _to_fraction(tgt_meta["factor"])
        inverse = converted * _to_fraction(tgt_meta["factor"]) + _to_fraction(tgt_meta.get("offset", "0"))
        residual = inverse - canonical_mg_l
        result = ConversionResult(
            source_unit=src_unit,
            target_unit=mass_unit,
            dimension=f"{src_dim}->{mass_dim}",
            source_value=fraction_to_decimal_str(exact),
            canonical_value=fraction_to_decimal_str(canonical_mg_l),
            converted_value=fraction_to_decimal_str(converted),
            converted_display=_display(converted, sig_figs, decimal_places),
            factor=f"molar_mass={molar_mass}",
            offset="0",
            inverse_value=fraction_to_decimal_str(inverse),
            residual=fraction_to_decimal_str(residual),
            reversible=(residual == 0),
            method="molar_mass",
            note="converted through molar mass; declared by field rule",
            molar_mass_used=str(molar_mass),
        )
        self._record(result)
        return result

    def _record(self, result: ConversionResult) -> None:
        self.log.append(result.to_dict())

    # -- batch --------------------------------------------------------------
    def convert_series(self, values: Iterable[Any], source_unit: str, target_unit: str, *,
                       molar_mass_g_per_mol: float | None = None,
                       sig_figs: int | None = None, decimal_places: int | None = None
                       ) -> tuple[list[str], list[str], list[dict[str, Any]]]:
        """Convert a column. Returns (converted_strings, display_strings, mapping_rows)."""
        converted: list[str] = []
        display: list[str] = []
        mapping: list[dict[str, Any]] = []
        for index, value in enumerate(values):
            text = norm_cell(value)
            if text == "":
                converted.append("")
                display.append("")
                continue
            try:
                result = self.convert(value, source_unit, target_unit,
                                      molar_mass_g_per_mol=molar_mass_g_per_mol,
                                      sig_figs=sig_figs, decimal_places=decimal_places)
            except UnitError as exc:
                converted.append("")
                display.append("")
                mapping.append({"row": index + 1, "raw": text, "status": "refused",
                                "code": exc.code, "reason": str(exc)})
                continue
            converted.append(result.converted_value)
            display.append(result.converted_display)
            mapping.append({
                "row": index + 1,
                "raw": text,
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
        return converted, display, mapping


def _display(value: Fraction, sig_figs: int | None, decimal_places: int | None) -> str:
    if decimal_places is not None:
        from common import format_decimal

        return format_decimal(float(value), decimal_places=decimal_places)
    if sig_figs:
        from common import format_decimal

        return format_decimal(float(value), sig_figs=sig_figs)
    return fraction_to_decimal_str(value)


def write_mapping_table(path: Path, rows: list[dict[str, Any]], *, field: str,
                        source_unit: str, target_unit: str) -> None:
    """Persist the reversible mapping as both JSON and CSV."""
    payload = {
        "field": field,
        "source_unit": source_unit,
        "target_unit": target_unit,
        "formula": {
            "forward": "canonical = value * factor + offset",
            "inverse": "value = (canonical - offset) / factor",
            "precision": "exact rational arithmetic; display rounding never feeds back",
        },
        "n_rows": len(rows),
        "n_converted": sum(1 for r in rows if r.get("status") == "ok"),
        "n_refused": sum(1 for r in rows if r.get("status") == "refused"),
        "all_reversible": all(r.get("reversible", True) for r in rows if r.get("status") == "ok"),
        "rows": rows,
    }
    write_json(path, payload)
    csv_path = path.with_suffix(".csv")
    lines = ["row,raw,source_unit,target_unit,source_value,converted_value,inverse_value,residual,reversible,status"]
    for row in rows:
        lines.append(",".join(_csv_cell(row.get(k, "")) for k in
                              ("row", "raw", "source_unit", "target_unit", "source_value",
                               "converted_value", "inverse_value", "residual", "reversible", "status")))
    write_text(csv_path, "\n".join(lines) + "\n")


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if any(ch in text for ch in [",", '"', "\n"]):
        return '"' + text.replace('"', '""') + '"'
    return text


def verify_reversibility(rows: list[dict[str, Any]], converter: UnitConverter) -> dict[str, Any]:
    """Independent re-check: convert every mapping row back to the source unit."""
    checked = 0
    failures: list[dict[str, Any]] = []
    for row in rows:
        if row.get("status") != "ok":
            continue
        try:
            back = converter.convert(row["converted_value"], row["target_unit"], row["source_unit"])
        except UnitError as exc:
            failures.append({"row": row.get("row"), "error": str(exc)})
            continue
        checked += 1
        if abs(float(back.converted_value) - float(row["source_value"])) > 1e-12:
            failures.append({"row": row.get("row"), "expected": row["source_value"],
                             "got": back.converted_value})
    return {"checked": checked, "failures": failures, "passed": not failures}


def main() -> int:
    parser = build_parser("Convert units reversibly and emit a mapping table.", needs_case=False)
    parser.add_argument("--value", type=float, help="Single value to convert")
    parser.add_argument("--from", dest="source_unit", help="Source unit")
    parser.add_argument("--to", dest="target_unit", help="Target unit")
    parser.add_argument("--molar-mass", type=float, default=None, help="g/mol, for molar<->mass")
    parser.add_argument("--sig-figs", type=int, default=None)
    parser.add_argument("--report", action="store_true", help="Print the registry")
    args = parser.parse_args()

    converter = UnitConverter()
    if args.report or args.value is None:
        payload = {
            "version": converter.registry.reference.get("version"),
            "dimensions": {d: converter.registry.units_of(d) for d in converter.registry.dimensions()},
        }
        write_json(Path(args.out) / "unit_registry.json", payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_OK

    if not args.source_unit or not args.target_unit:
        print("ERROR: --from and --to are required with --value")
        return EXIT_USAGE
    try:
        result = converter.convert(args.value, args.source_unit, args.target_unit,
                                   molar_mass_g_per_mol=args.molar_mass, sig_figs=args.sig_figs)
    except UnitError as exc:
        print(json.dumps({"status": "refused", "code": exc.code, "reason": str(exc)}, ensure_ascii=False))
        return EXIT_PARTIAL
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
