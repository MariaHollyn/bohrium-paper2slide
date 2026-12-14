# -*- coding: utf-8 -*-
"""case_io.py - tolerant reader for /input/case.json and its materials.

The platform hands us a case bundle we have never seen.  Rather than assume a
fixed schema we accept the common shapes and always fall back to directory
scanning:

  case.json can contain any of:
    case_id / id / caseId
    title / name
    task / task_md / description
    data_files / files / inputs / materials  (list of strings or dicts)
    dictionary / data_dictionary / fields / schema
    workorder / work_order / cleaning_workorder / rules
    output_contract

If a key is absent we look for files in the same directory whose names contain
"dictionary", "workorder", "work_order", "cleaning" or "task".

The public entry point is `load_case(path) -> CaseBundle`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from common import LOG_FORMAT  # noqa: F401  (keeps import style uniform)
from common import read_json, read_text, setup_logging

LOGGER = setup_logging("case_io")

DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".json", ".jsonl", ".parquet"}
DICT_HINTS = ("dictionary", "data_dictionary", "datadict", "字段", "字典", "schema")
ORDER_HINTS = ("workorder", "work_order", "work order", "cleaning", "清洗", "工单", "rule", "规则")


@dataclass
class CaseBundle:
    """Everything the pipeline needs, resolved to absolute paths."""

    case_id: str
    case_json_path: Path
    base_dir: Path
    task_text: str = ""
    data_files: list[Path] = field(default_factory=list)
    dictionary_files: list[Path] = field(default_factory=list)
    workorder_files: list[Path] = field(default_factory=list)
    dictionary: dict[str, Any] = field(default_factory=dict)
    workorder: dict[str, Any] = field(default_factory=dict)
    output_contract: Any = field(default_factory=dict)
    raw_case: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_evidence(self) -> dict[str, Any]:
        return {
            "case_json": str(self.case_json_path),
            "base_dir": str(self.base_dir),
            "data_files": [str(p) for p in self.data_files],
            "dictionary_files": [str(p) for p in self.dictionary_files],
            "workorder_files": [str(p) for p in self.workorder_files],
            "notes": list(self.notes),
        }


def _as_path_list(value: Any) -> list[str]:
    out: list[str] = []
    if value is None:
        return out
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        for key in ("path", "file", "name", "uri", "src"):
            if isinstance(value.get(key), str):
                out.append(value[key])
                break
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_as_path_list(item))
    return out


def _resolve(base: Path, raw: str) -> Path | None:
    candidate = Path(raw)
    tries = [candidate] if candidate.is_absolute() else [base / candidate, Path.cwd() / candidate]
    for t in tries:
        if t.exists():
            return t.resolve()
    # basename fallback: platform sometimes mounts material without dirs
    for t in tries:
        alt = base / t.name
        if alt.exists():
            return alt.resolve()
    return None


def _classify(path: Path) -> str:
    name = path.name.lower()
    if any(h in name for h in ORDER_HINTS):
        return "workorder"
    if any(h in name for h in DICT_HINTS):
        return "dictionary"
    if path.suffix.lower() in DATA_SUFFIXES:
        return "data"
    return "other"


def _scan_inputs(base: Path, notes: list[str]) -> tuple[list[Path], list[Path], list[Path]]:
    """Scan the case directory (and /input) for data, dictionary and workorder files."""
    data, dictionary, workorder = [], [], []
    seen: set[Path] = set()
    roots = [base]
    for extra in (Path("/input"), Path("/app/input")):
        if extra.exists() and extra.resolve() != base.resolve():
            roots.append(extra)
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.iterdir()):
            if not p.is_file() or p.suffix.lower() in {".md", ".py", ".pyc"}:
                continue
            if p.name.lower() in {"case.json", "task.md"}:
                continue
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            kind = _classify(p)
            if kind == "data":
                data.append(rp)
            elif kind == "dictionary":
                dictionary.append(rp)
            elif kind == "workorder":
                workorder.append(rp)
    if not data:
        notes.append("No data file matched by extension; pipeline will scan all readable tabular files.")
    return data, dictionary, workorder


def _flatten_mapping(mapping: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested dictionary JSON into dotted keys, keeping lists intact."""
    flat: dict[str, Any] = {}
    for key, value in mapping.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value and not any(
            k in value for k in ("type", "unit", "dtype", "description", "semantics")
        ):
            flat.update(_flatten_mapping(value, name))
        else:
            flat[name] = value
    return flat


def _load_dictionary(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            payload = read_json(path)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("dictionary %s unreadable as JSON: %s", path, exc)
            return {}
        if isinstance(payload, dict):
            for key in ("fields", "columns", "dictionary", "data_dictionary", "variables"):
                if isinstance(payload.get(key), dict):
                    merged = dict(payload)
                    merged["_fields"] = payload[key]
                    return merged
            return payload
        return {}
    text = read_text(path)
    return {"_raw_text": text}


def _load_workorder(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            payload = read_json(path)
            return payload if isinstance(payload, dict) else {"_raw": payload}
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("workorder %s unreadable as JSON: %s", path, exc)
            return {}
    text = read_text(path)
    return {"_raw_text": text}


def _parse_contract(value: Any) -> Any:
    if isinstance(value, dict):
        # normalise {"fields": {...}} to the inner mapping
        for key in ("fields", "output_contract", "contract"):
            if isinstance(value.get(key), dict):
                return value[key]
        return value
    if isinstance(value, list):
        return value
    return {}


def load_case(case_path: str | os.PathLike[str]) -> CaseBundle:
    case_path = Path(case_path)
    base = case_path.parent

    if not case_path.exists():
        # tolerate running from the skill root during development
        for alt in (Path("input/case.json"), Path("case.json"), Path("/app/input/case.json")):
            if alt.exists():
                case_path = alt
                base = case_path.parent
                break
        else:
            raise FileNotFoundError(f"case.json not found: {case_path}")

    raw: dict[str, Any] = {}
    if case_path.suffix.lower() == ".json":
        try:
            loaded = read_json(case_path)
            if isinstance(loaded, dict):
                raw = loaded
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("case.json is not valid JSON (%s); falling back to scan", exc)

    notes: list[str] = []
    case_id = str(
        raw.get("case_id") or raw.get("id") or raw.get("caseId") or raw.get("case") or "unknown-case"
    )

    data_files: list[Path] = []
    dict_files: list[Path] = []
    order_files: list[Path] = []

    for key in ("data_files", "dataFiles", "files", "inputs", "materials", "resources", "data"):
        for token in _as_path_list(raw.get(key)):
            resolved = _resolve(base, token)
            if resolved is None:
                notes.append(f"Declared input not found: {token}")
                continue
            kind = _classify(resolved)
            if kind == "dictionary":
                dict_files.append(resolved)
            elif kind == "workorder":
                order_files.append(resolved)
            else:
                data_files.append(resolved)

    for key in ("dictionary", "data_dictionary", "dataDictionary", "schema"):
        value = raw.get(key)
        if isinstance(value, str):
            resolved = _resolve(base, value)
            if resolved and resolved.exists():
                dict_files.append(resolved)
        elif isinstance(value, dict):
            raw["_inline_dictionary"] = value

    for key in ("workorder", "work_order", "cleaning_workorder", "cleaningWorkorder", "rules"):
        value = raw.get(key)
        if isinstance(value, str):
            resolved = _resolve(base, value)
            if resolved and resolved.exists():
                order_files.append(resolved)
        elif isinstance(value, dict):
            raw["_inline_workorder"] = value

    scanned_data, scanned_dict, scanned_order = _scan_inputs(base, notes)
    for group, target in ((scanned_data, data_files), (scanned_dict, dict_files), (scanned_order, order_files)):
        for p in group:
            if p not in target:
                target.append(p)

    # de-duplicate while preserving order
    data_files = list(dict.fromkeys(data_files))
    dict_files = list(dict.fromkeys(dict_files))
    order_files = list(dict.fromkeys(order_files))

    task_text = str(raw.get("task") or raw.get("task_md") or raw.get("description") or "")
    for candidate in (base / "task.md", base / "TASK.md", base / "task.txt"):
        if candidate.exists():
            task_text = (task_text + "\n" + read_text(candidate)).strip()
            break

    dictionary: dict[str, Any] = {}
    if isinstance(raw.get("_inline_dictionary"), dict):
        dictionary.update(raw["_inline_dictionary"])
        notes.append("Dictionary supplied inline in case.json.")
    for path in dict_files:
        loaded = _load_dictionary(path)
        if loaded:
            dictionary.setdefault("_files", []).append(str(path))
            for key, value in loaded.items():
                if key == "_fields" and isinstance(value, dict):
                    dictionary.setdefault("_fields", {}).update(value)
                else:
                    dictionary.setdefault(key, value)

    workorder: dict[str, Any] = {}
    if isinstance(raw.get("_inline_workorder"), dict):
        workorder.update(raw["_inline_workorder"])
        notes.append("Workorder supplied inline in case.json.")
    for path in order_files:
        loaded = _load_workorder(path)
        if loaded:
            workorder.setdefault("_files", []).append(str(path))
            for key, value in loaded.items():
                if key == "_raw_text" and "_raw_text" in workorder:
                    workorder["_raw_text"] = workorder["_raw_text"] + "\n" + value
                else:
                    workorder.setdefault(key, value)

    if not data_files:
        notes.append("No data files resolved; the pipeline will report status=failed with an empty table.")
    if not workorder:
        notes.append("No cleaning workorder found; the pipeline will use dictionary + reference defaults and mark status=partial.")

    contract = _parse_contract(
        raw.get("output_contract") or raw.get("outputContract") or raw.get("outputs") or {}
    )

    return CaseBundle(
        case_id=case_id,
        case_json_path=case_path.resolve(),
        base_dir=base.resolve(),
        task_text=task_text,
        data_files=data_files,
        dictionary_files=dict_files,
        workorder_files=order_files,
        dictionary=dictionary,
        workorder=workorder,
        output_contract=contract,
        raw_case=raw,
        notes=notes,
    )


# --------------------------------------------------------------------------
# workorder parsing helpers
# --------------------------------------------------------------------------

FIELD_ALIASES = {
    "field": ("field", "column", "name", "字段", "字段名", "变量", "变量名", "指标"),
    "role": ("role", "role_type", "类型", "字段类型", "用途"),
    "dtype": ("dtype", "type", "数据类型", "格式"),
    "unit": ("unit", "source_unit", "单位", "原始单位", "源单位"),
    "target_unit": ("target_unit", "target", "convert_to", "目标单位", "统一单位", "输出单位"),
    "missing_tokens": ("missing_tokens", "missing", "na_values", "缺失标记", "缺失值标记"),
    "zero_semantics": ("zero_semantics", "zero_rule", "零值语义", "0值语义"),
    "physical_min": ("physical_min", "min", "lower", "物理下限", "下限", "合理下限"),
    "physical_max": ("physical_max", "max", "upper", "物理上限", "上限", "合理上限"),
    "outlier_action": ("outlier_action", "outlier", "异常处理", "异常值处理", "处置"),
    "cap_min": ("cap_min", "winsor_low", "盖帽下限"),
    "cap_max": ("cap_max", "winsor_high", "盖帽上限"),
    "lod": ("lod", "detection_limit", "检出限", "lod_value"),
    "sig_figs": ("sig_figs", "significant_figures", "有效位", "有效数字"),
    "decimal_places": ("decimal_places", "decimals", "小数位"),
    "required": ("required", "必填", "是否必填"),
    "dedupe_key": ("dedupe_key", "primary_key", "key", "主键", "去重键"),
}


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def parse_markdown_tables(text: str) -> list[dict[str, Any]]:
    """Extract pipe tables from markdown into a list of {header, rows, title}."""
    tables: list[dict[str, Any]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" in line and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:|-]+\|", lines[i + 1]):
            header = _split_row(line)
            rows: list[dict[str, str]] = []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                cells = _split_row(lines[j])
                if len(cells) < len(header):
                    cells += [""] * (len(header) - len(cells))
                rows.append({header[k]: cells[k] for k in range(len(header))})
                j += 1
            title = ""
            for back in range(i - 1, max(-1, i - 5), -1):
                if lines[back].strip():
                    title = lines[back].strip().lstrip("#").strip()
                    break
            tables.append({"header": header, "rows": rows, "title": title, "line": i + 1})
            i = j
            continue
        i += 1
    return tables


def _match_alias(header: str, aliases: tuple[str, ...]) -> bool:
    h = header.strip().lower().replace(" ", "_")
    return any(h == a.lower().replace(" ", "_") or a.lower() in h for a in aliases)


def _coerce_value(raw: str) -> Any:
    s = str(raw).strip()
    if s == "":
        return None
    low = s.lower()
    if low in {"true", "yes", "y", "是"}:
        return True
    if low in {"false", "no", "n", "否"}:
        return False
    if low in {"none", "null", "na", "-", "n/a"}:
        return None
    if re.fullmatch(r"[+-]?\d+", s):
        try:
            return int(s)
        except ValueError:
            pass
    if re.fullmatch(r"[+-]?\d*\.\d+(?:[eE][+-]?\d+)?", s):
        try:
            return float(s)
        except ValueError:
            pass
    if s.startswith("[") or s.startswith("{"):
        try:
            return json.loads(s)
        except Exception:  # noqa: BLE001
            pass
    if "," in s and " " not in s and not re.search(r"[a-zA-Z\u4e00-\u9fff]", s):
        return [part.strip() for part in s.split(",") if part.strip()]
    return s


def extract_field_rules(workorder: dict[str, Any], dictionary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Merge field rules from structured JSON workorders and markdown tables."""
    rules: dict[str, dict[str, Any]] = {}

    def _merge(name: str, payload: dict[str, Any], source: str) -> None:
        name = str(name).strip()
        if not name:
            return
        entry = rules.setdefault(name, {"field": name, "_sources": []})
        for key, value in payload.items():
            if value is None:
                continue
            if key in entry and entry[key] not in (None, "", [], {}) and key != "_sources":
                # first definition wins for scalars, but keep provenance
                entry.setdefault("_conflicts", []).append({"key": key, "kept": entry[key], "ignored": value})
                continue
            entry[key] = value
        entry["_sources"].append(source)

    # 1. structured workorder: {"fields": {name: {...}}} or {"field_rules": [...]}
    for key in ("fields", "field_rules", "columns", "variables"):
        block = workorder.get(key)
        if isinstance(block, dict):
            for name, payload in block.items():
                if isinstance(payload, dict):
                    _merge(name, payload, f"workorder.{key}")
                else:
                    _merge(name, {"note": payload}, f"workorder.{key}")
        elif isinstance(block, list):
            for item in block:
                if isinstance(item, dict):
                    name = item.get("field") or item.get("name") or item.get("column")
                    if name:
                        _merge(name, item, f"workorder.{key}")

    # 2. markdown workorder tables
    raw_text = workorder.get("_raw_text")
    if isinstance(raw_text, str) and "|" in raw_text:
        for table in parse_markdown_tables(raw_text):
            header = table["header"]
            if not header:
                continue
            field_col = None
            for idx, h in enumerate(header):
                if _match_alias(h, FIELD_ALIASES["field"]):
                    field_col = h
                    break
            if field_col is None and len(header) >= 2:
                field_col = header[0]
            if field_col is None:
                continue
            for row in table["rows"]:
                name = row.get(field_col, "").strip()
                if not name or name.lower() in {"field", "字段", "column", "合计", "total"}:
                    continue
                payload: dict[str, Any] = {}
                for h, cell in row.items():
                    for key, aliases in FIELD_ALIASES.items():
                        if h == field_col:
                            continue
                        if _match_alias(h, aliases):
                            payload[key] = _coerce_value(cell)
                            break
                _merge(name, payload, f"workorder.md_table:{table['title'] or table['line']}")

    # 3. dictionary fields act as defaults with lower priority
    dict_fields = dictionary.get("_fields") if isinstance(dictionary.get("_fields"), dict) else None
    if dict_fields is None:
        for key in ("fields", "columns", "variables"):
            if isinstance(dictionary.get(key), dict):
                dict_fields = dictionary[key]
                break
    if isinstance(dict_fields, dict):
        for name, payload in dict_fields.items():
            if isinstance(payload, dict):
                _merge(name, payload, "dictionary")
            else:
                _merge(name, {"description": payload}, "dictionary")

    return rules


def extract_global_settings(workorder: dict[str, Any], dictionary: dict[str, Any],
                            task_text: str = "") -> dict[str, Any]:
    """Pull dataset-level settings (keys, timezone, dedupe policy, imputation ban)."""
    settings: dict[str, Any] = {
        "allow_imputation": False,
        "impute_method": "none",
        "dedupe_keys": [],
        "dedupe_key_groups": [],
        "timezone": None,
        "date_formats": [],
        "output_table_name": "cleaned_table",
        "similarity_threshold": 0.9,
        "duplicate_keep": "most_complete",
    }
    for key in ("settings", "options", "defaults", "config", "global"):
        block = workorder.get(key)
        if isinstance(block, dict):
            for k, v in block.items():
                settings[str(k)] = v

    direct = {
        "timezone": ("timezone", "tz", "时区"),
        "allow_imputation": ("allow_imputation", "impute", "allow_impute", "是否允许插补"),
        "impute_method": ("impute_method", "imputation", "插补方法"),
        "output_table_name": ("output_table_name", "output_name", "输出表名"),
        "similarity_threshold": ("similarity_threshold", "fuzzy_threshold", "相似度阈值"),
        "duplicate_keep": ("duplicate_keep", "keep_rule", "保留规则"),
    }
    for target, aliases in direct.items():
        for alias in aliases:
            if alias in workorder:
                settings[target] = workorder[alias]
                break
            if alias in dictionary:
                settings[target] = dictionary[alias]
                break

    key_specs = workorder.get("dedupe_keys") or workorder.get("primary_key") or workorder.get("keys")
    if isinstance(key_specs, str):
        settings["dedupe_keys"] = [key_specs]
    elif isinstance(key_specs, list):
        if key_specs and all(isinstance(x, str) for x in key_specs):
            settings["dedupe_keys"] = list(key_specs)
        elif key_specs:
            settings["dedupe_key_groups"] = [list(x) if isinstance(x, (list, tuple)) else [str(x)] for x in key_specs]

    # markdown table named "primary key" / "去重键": take the *values* row, not
    # the column header row (header cells like "primary key | columns" are labels)
    raw_text = workorder.get("_raw_text")
    if isinstance(raw_text, str):
        for table in parse_markdown_tables(raw_text):
            title = (table.get("title") or "").lower()
            if not any(t in title for t in ("primary key", "dedupe", "去重", "主键")):
                continue
            header = [str(h).strip().lower() for h in table["header"]]
            for row in table["rows"]:
                cells: list[str] = []
                for h, value in row.items():
                    text = str(value).strip()
                    if not text:
                        continue
                    # skip a cell that merely repeats its own column label
                    if text.lower().replace(" ", "_") == str(h).strip().lower().replace(" ", "_"):
                        continue
                    if text.lower() in {"level", "层级", "key", "keys", "键", "columns", "列"}:
                        continue
                    for part in re.split(r"[,;、+|]", text):
                        part = part.strip()
                        if part and part not in cells:
                            cells.append(part)
                if cells:
                    settings["dedupe_key_groups"].append(cells)
        if re.search(r"(不允许|禁止|不得).{0,6}(插补|填补|imput)", raw_text):
            settings["allow_imputation"] = False
        if re.search(r"(do not|never|must not)\s+(impute|infer)", raw_text, re.I):
            settings["allow_imputation"] = False
        m = re.search(r"(?:timezone|时区)[:：\s]+([A-Za-z_/]+)", raw_text)
        if m and not settings.get("timezone"):
            settings["timezone"] = m.group(1)

    if re.search(r"(不允许|禁止|不得).{0,8}(插补|填补)", task_text) or re.search(
        r"(do not|never)\s+(impute|infer)", task_text, re.I
    ):
        settings["allow_imputation"] = False
    return settings


def main() -> int:  # pragma: no cover - convenience CLI
    import argparse
    from common import build_parser, jsonable

    parser = build_parser("Inspect a case bundle and print the resolved inputs.")
    args = parser.parse_args()
    bundle = load_case(args.case)
    payload = {
        "case_id": bundle.case_id,
        "data_files": [str(p) for p in bundle.data_files],
        "dictionary_files": [str(p) for p in bundle.dictionary_files],
        "workorder_files": [str(p) for p in bundle.workorder_files],
        "output_contract": jsonable(bundle.output_contract),
        "notes": bundle.notes,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
