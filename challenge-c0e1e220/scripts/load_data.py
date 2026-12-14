# -*- coding: utf-8 -*-
"""load_data.py - resolve the case input and load it into a DataFrame.

The platform supplies ``/input/case.json`` plus ``task.md``; the actual table can
be CSV, Excel or a SQLite database, and its path/table name is not fixed.  This
module therefore *discovers* sources instead of assuming them:

1. read ``case.json`` (tolerant: missing/broken JSON becomes a warning);
2. collect path-like strings from the payload (any key, any nesting depth);
3. also scan ``/input`` (or the case directory) for csv/xlsx/xls/db/sqlite;
4. rank candidates by task-text mentions and file size, then load the winner;
5. attach a data dictionary and the ``output_contract`` when the payload has one.

Output is a JSON-serialisable metadata dict plus the DataFrame; every fallback,
skip or guess is recorded in ``notes`` / ``uncertainty``.

CLI:
    python scripts/load_data.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import traceback

import numpy as np
import pandas as pd

TABLE_EXT = (".csv", ".tsv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3", ".json")
EXCEL_EXT = (".xlsx", ".xls")
SQLITE_EXT = (".db", ".sqlite", ".sqlite3")

_ID_NAME_RE = re.compile(r"(^|_)(id|index|idx|no|编号|序号)($|_)", re.IGNORECASE)


def _read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _find_paths_in_obj(obj, out, depth=0):
    """Collect strings that look like data files from a nested payload."""
    if depth > 8:
        return
    if isinstance(obj, dict):
        for key, val in obj.items():
            if isinstance(val, str):
                s = val.strip()
                low = s.lower()
                if low.endswith(TABLE_EXT) and len(s) < 500 and "\n" not in s:
                    out.append((str(key), s))
            else:
                _find_paths_in_obj(val, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _find_paths_in_obj(item, out, depth + 1)


def _find_dict_by_keys(obj, names, depth=0):
    """Find the first nested dict whose key matches one of *names*."""
    if depth > 8:
        return None
    if isinstance(obj, dict):
        for key, val in obj.items():
            if str(key).lower() in names and isinstance(val, (dict, list)):
                return val
        for val in obj.values():
            got = _find_dict_by_keys(val, names, depth + 1)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for item in obj:
            got = _find_dict_by_keys(item, names, depth + 1)
            if got is not None:
                return got
    return None


def _find_scalar_by_keys(obj, names, depth=0):
    if depth > 8:
        return None
    if isinstance(obj, dict):
        for key, val in obj.items():
            if str(key).lower() in names and isinstance(val, (str, int, float)):
                return val
        for val in obj.values():
            got = _find_scalar_by_keys(val, names, depth + 1)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for item in obj:
            got = _find_scalar_by_keys(item, names, depth + 1)
            if got is not None:
                return got
    return None


def load_case_payload(case_path):
    """Read case.json; return (payload, notes, uncertainty)."""
    notes, unc = [], []
    payload = {}
    if not case_path:
        unc.append("未提供 case.json 路径，改为扫描目录发现数据文件。")
        return payload, notes, unc
    if not os.path.isfile(case_path):
        unc.append("case.json 不存在：%s；改为扫描目录发现数据文件。" % case_path)
        return payload, notes, unc
    try:
        payload = _read_json(case_path)
        notes.append("已读取 case.json（%d 字节）。" % os.path.getsize(case_path))
    except Exception as exc:
        unc.append("case.json 无法解析（%s: %s），改为扫描目录发现数据文件。"
                   % (type(exc).__name__, exc))
        payload = {}
    return payload, notes, unc


def _resolve(candidate, roots):
    if os.path.isabs(candidate) and os.path.isfile(candidate):
        return candidate
    for root in roots:
        p = os.path.join(root, candidate)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def collect_candidates(payload, case_dir, extra_roots, scan_roots=None):
    """Return ordered unique candidate data files with their discovery origin.

    Declared paths are resolved against *extra_roots* (case dir, /input, cwd...).
    Recursive directory discovery only walks *scan_roots* — dedicated input
    locations — so an unrelated table elsewhere in the working tree can never be
    mistaken for the case data.
    """
    found = []
    raw = []
    _find_paths_in_obj(payload, raw)
    roots = [case_dir] + [r for r in extra_roots if r]
    seen = set()
    for key, cand in raw:
        p = _resolve(cand, roots)
        if p and p not in seen:
            seen.add(p)
            found.append({"path": p, "origin": "case.json:%s" % key,
                          "declared_name": os.path.basename(cand)})
    declared_missing = [{"key": key, "name": cand}
                        for key, cand in raw if _resolve(cand, roots) is None]
    for root in (scan_roots if scan_roots is not None else roots):
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                low = fn.lower()
                if not low.endswith(TABLE_EXT):
                    continue
                p = os.path.abspath(os.path.join(dirpath, fn))
                if p in seen or fn.lower() in ("case.json", "task.json"):
                    continue
                seen.add(p)
                found.append({"path": p, "origin": "directory-scan",
                              "declared_name": fn})
    # Prefer declared files, then tables over json, then larger files.
    order = {".csv": 0, ".tsv": 0, ".xlsx": 1, ".xls": 1, ".db": 1,
             ".sqlite": 1, ".sqlite3": 1, ".json": 2}

    def rank(item):
        declared = 0 if item["origin"].startswith("case.json") else 1
        ext = os.path.splitext(item["path"])[1].lower()
        try:
            size = os.path.getsize(item["path"])
        except OSError:
            size = 0
        return (declared, order.get(ext, 3), -size)

    found.sort(key=rank)
    return found, declared_missing


#: Declared path strings that are plausibly *deliverables* rather than inputs;
#: their absence must not abort a run (the task tells us to create them).
_OUTPUT_NAME_RE = re.compile(
    r"(output|result|answer|report|submission|deliverable|out_|_out|"
    r"答案|结果|报告|成果)", re.IGNORECASE)


def _looks_like_output_declaration(item):
    key = str(item.get("key") or "").lower()
    name = str(item.get("name") or "")
    if _OUTPUT_NAME_RE.search(os.path.basename(name)):
        return True
    return bool(re.search(r"(output|result|answer|report|submission|deliverable)",
                          key))


#: Keys that name the case's *primary* input table; if one of these points at a
#: file that does not exist we must stop rather than analyse a neighbour.
_PRIMARY_KEY_RE = re.compile(
    r"(^(data|dataset|table|input|file|csv|xlsx|source|src)$|"
    r"(data|dataset|table|input)[-_]?(file|path)|"
    r"^(data_file|datafile|file_path|filepath|path|relative_path|"
    r"数据|数据文件|文件|文件名|路径))", re.IGNORECASE)


def _looks_like_primary_input(item):
    return bool(_PRIMARY_KEY_RE.search(str(item.get("key") or "").strip()))


def _sniff_delimiter(sample, default=","):
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except Exception:
        counts = {sep: sample.count(sep) for sep in (",", ";", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else default


def read_csv_any(path):
    """Read a delimited text table with encoding/delimiter fallbacks."""
    notes, unc = [], []
    with open(path, "rb") as fh:
        raw = fh.read()
    encoding = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            text = raw.decode(enc)
            encoding = enc
            break
        except UnicodeDecodeError:
            continue
    if encoding is None:
        encoding = "latin-1"
        text = raw.decode("latin-1", errors="replace")
        unc.append("CSV 编码无法确定，按 latin-1 容错解码，非 ASCII 字符可能失真。")
    delimiter = _sniff_delimiter(text[:8192])
    notes.append("CSV 编码=%s，分隔符=%r。" % (encoding, delimiter))
    try:
        df = pd.read_csv(io.StringIO(text), sep=delimiter)
    except Exception:
        notes.append("按检测分隔符读取失败，回退到默认逗号分隔。")
        df = pd.read_csv(io.StringIO(text))
    return df, {"source_kind": "csv", "encoding": encoding,
                "delimiter": delimiter, "notes": notes, "uncertainty": unc}


def read_excel_any(path):
    notes, unc = [], []
    try:
        sheets = pd.read_excel(path, sheet_name=None, engine="openpyxl")
    except Exception as exc:
        raise RuntimeError("Excel 读取失败（%s: %s）；请确认文件未损坏且 openpyxl 可用。"
                           % (type(exc).__name__, exc))
    if not sheets:
        raise RuntimeError("Excel 文件没有工作表。")
    best_name, best_df = None, None
    for name, sdf in sheets.items():
        if best_df is None or sdf.shape[0] > best_df.shape[0]:
            best_name, best_df = name, sdf
    unc.append("Excel 含 %d 个工作表，选择行数最多的 '%s'（未合并其他工作表）。"
               % (len(sheets), best_name))
    notes.append("Excel 工作表=%r，全部工作表=%s。" % (best_name, list(sheets)))
    return best_df, {"source_kind": "excel", "sheet": best_name,
                     "sheets": list(sheets), "notes": notes, "uncertainty": unc}


def list_sqlite_tables(conn):
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                       "AND name NOT LIKE 'sqlite_%' ORDER BY name")
    return [row[0] for row in cur.fetchall()]


def read_sqlite_any(path, task_text="", hints=None):
    """Read a SQLite database: choose table/query from hints, task text, or size."""
    notes, unc = [], []
    hints = hints or {}
    uri = "file:%s?mode=ro" % path.replace("\\", "/")
    try:
        conn = sqlite3.connect(uri, uri=True)
    except Exception as exc:
        raise RuntimeError("SQLite 无法以只读方式打开（%s: %s）。" % (type(exc).__name__, exc))
    try:
        tables = list_sqlite_tables(conn)
        if not tables:
            raise RuntimeError("SQLite 数据库中没有用户表。")
        query = None
        for key in ("query", "sql", "sql_query"):
            if isinstance(hints.get(key), str) and hints[key].strip():
                query = hints[key].strip()
                break
        table = None
        if not query:
            for key in ("table", "table_name", "relation"):
                if isinstance(hints.get(key), str) and hints[key] in tables:
                    table = hints[key]
                    break
        if not query and not table:
            low_task = (task_text or "").lower()
            mentioned = [t for t in tables if t.lower() in low_task]
            if mentioned:
                table = mentioned[0]
                notes.append("按任务文本提到表名选择 '%s'。" % table)
        if not query and not table:
            sized = []
            for t in tables:
                try:
                    cnt = conn.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
                except Exception:
                    cnt = -1
                sized.append((cnt, t))
            sized.sort(reverse=True)
            table = sized[0][1]
            others = [t for _c, t in sized[1:]]
            unc.append("未指定表名，选择行数最多的表 '%s'（其他表：%s）。"
                       % (table, others if others else "无"))
        if query:
            df = pd.read_sql_query(query, conn)
            notes.append("SQLite 自定义查询：%s" % query)
        else:
            df = pd.read_sql_query('SELECT * FROM "%s"' % table.replace('"', '""'), conn)
            notes.append("SQLite 读取表 %r。" % table)
        n_total = len(df)
        notes.append("SQLite 表数=%d，读取行数=%d。" % (len(tables), n_total))
        return df, {"source_kind": "sqlite", "table": table, "query": query,
                    "tables": tables, "notes": notes, "uncertainty": unc}
    finally:
        conn.close()


def read_inline_table(payload):
    """Support payloads that embed records directly."""
    candidates = []
    _collect_inline(payload, candidates)
    for data in candidates:
        try:
            df = pd.DataFrame(data)
            if not df.empty:
                return df, {"source_kind": "inline", "notes": ["使用 case.json 内嵌表格。"],
                            "uncertainty": ["内嵌表格可能已被截断，请与原始材料核对。"]}
        except Exception:
            continue
    return None, None


def _collect_inline(obj, out, depth=0):
    if depth > 6 or len(out) >= 1:
        return
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and len(obj) >= 3:
        out.append(obj)
        return
    if isinstance(obj, dict):
        for val in obj.values():
            _collect_inline(val, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _collect_inline(item, out, depth + 1)


def _parse_dictionary(raw):
    """Normalise several plausible data-dictionary shapes into {column: info}."""
    info = {}
    if not raw:
        return info
    if isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, dict):
                info[str(key)] = {
                    "unit": val.get("unit") or val.get("units") or val.get("uom"),
                    "description": val.get("description") or val.get("desc")
                    or val.get("meaning") or val.get("label"),
                    "type": val.get("type") or val.get("dtype"),
                }
            elif isinstance(val, str):
                info[str(key)] = {"description": val, "unit": None, "type": None}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = item.get("name") or item.get("column") or item.get("field")
                if name:
                    info[str(name)] = {
                        "unit": item.get("unit") or item.get("units"),
                        "description": item.get("description") or item.get("desc"),
                        "type": item.get("type"),
                    }
    return info


def _coerce_types(df, notes):
    """Best-effort dtype clean-up; never silently overwrites values."""
    out = df.copy()
    for col in out.columns:
        s = out[col]
        if s.dtype == object:
            stripped = s.astype(str).str.strip()
            conv = pd.to_numeric(stripped.replace({"": None, "NA": None, "NaN": None,
                                                   "nan": None, "-": None}),
                                 errors="coerce")
            non_null = s.notna().sum()
            converted = conv.notna().sum()
            if non_null > 0 and converted >= max(1, int(0.9 * non_null)):
                if converted < non_null:
                    notes.append("列 %r：%d/%d 个非空值可解析为数值，其余置为缺失。"
                                 % (col, converted, non_null))
                out[col] = conv
    return out


def describe_columns(df, dictionary):
    cols = []
    n = len(df)
    for col in df.columns:
        s = df[col]
        non_null = int(s.notna().sum())
        missing = int(n - non_null)
        entry = {
            "name": str(col),
            "dtype": str(s.dtype),
            "non_null": non_null,
            "missing": missing,
            "missing_rate": float(missing / n) if n else None,
            "unique": int(s.nunique(dropna=True)),
            "is_numeric": bool(pd.api.types.is_numeric_dtype(s)),
            "is_datetime": bool(pd.api.types.is_datetime64_any_dtype(s)),
            "unit_from_dictionary": None,
            "description_from_dictionary": None,
            "unit_status": "unknown",
            "looks_like_id": bool(_ID_NAME_RE.search(str(col))),
        }
        info = dictionary.get(str(col)) or {}
        if info.get("unit"):
            entry["unit_from_dictionary"] = info["unit"]
            entry["unit_status"] = "from-data-dictionary"
        if info.get("description"):
            entry["description_from_dictionary"] = info["description"]
        cols.append(entry)
    return cols


def load_case_data(case_path=None, data_path=None, extra_roots=None,
                   max_rows=None, seed_hint=None, strict_case=False):
    """Load the case table. Returns (df, meta). Raises RuntimeError if nothing loads."""
    notes, unc = [], []
    case_path = os.path.abspath(case_path) if case_path else None
    case_dir = os.path.dirname(case_path) if case_path else os.getcwd()
    roots = [case_dir, "/input", os.path.join(os.getcwd(), "input"),
             os.path.join(os.getcwd(), "work")]
    roots += [os.path.abspath(r) for r in (extra_roots or [])]
    if strict_case and case_path and not os.path.isfile(case_path):
        # An explicitly supplied --case that does not exist is a typo or a
        # stale path.  Scanning its directory would silently analyse whatever
        # table happens to sit next to it, so refuse instead.
        raise RuntimeError(
            "指定的 case.json 不存在：%s；未改用目录扫描，避免分析错对象。" % case_path)
    payload, p_notes, p_unc = load_case_payload(case_path)
    notes += p_notes
    unc += p_unc
    task_text = str(_find_scalar_by_keys(
        payload, {"task", "task_md", "task_text", "question", "prompt",
                  "instructions", "requirement", "goal", "description"}) or "")
    for name in ("task.md", "task.txt", "TASK.md"):
        for root in roots:
            p = os.path.join(root, name) if root else None
            if p and os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                    if len(text) > len(task_text):
                        task_text = text
                        notes.append("任务文本取自 %s（%d 字符）。" % (p, len(text)))
                except OSError:
                    pass

    dictionary = _parse_dictionary(_find_dict_by_keys(
        payload, {"data_dictionary", "datadictionary", "dictionary", "fields",
                  "schema", "columns", "column_meta"}))
    output_contract = _find_dict_by_keys(
        payload, {"output_contract", "outputcontract", "output_required"})
    case_id = _find_scalar_by_keys(payload, {"case_id", "caseid", "id", "case"})
    if case_id is None:
        case_id = os.path.basename(case_dir) or "unknown-case"
    case_id = str(case_id)

    df, src_meta = None, {}
    used_path = None
    scan_roots = [case_dir, "/input", os.path.join(os.getcwd(), "input")]
    if data_path:
        used_path = os.path.abspath(data_path)
        if not os.path.isfile(used_path):
            raise RuntimeError("指定的数据文件不存在：%s" % used_path)
        candidates = [{"path": used_path, "origin": "cli:--data"}]
    else:
        candidates, declared_missing = collect_candidates(
            payload, case_dir, roots, scan_roots)
        if declared_missing:
            # An *input* declaration that cannot be resolved is a hard error: a
            # nearby table with a different origin must never be silently
            # analysed in its place.  Declarations that name deliverables are
            # expected to be absent before the run, so they are only noted.
            soft = [d for d in declared_missing
                    if _looks_like_output_declaration(d)]
            rest = [d for d in declared_missing
                    if not _looks_like_output_declaration(d)]
            hard = [d for d in rest if _looks_like_primary_input(d)]
            other = [d for d in rest if not _looks_like_primary_input(d)]
            for d in soft:
                unc.append("case.json 声明的输出文件尚不存在（预期由本次任务生成）：%s"
                           % d["name"])
            declared_found = [c for c in candidates
                              if str(c.get("origin", "")).startswith("case.json")]
            if hard and not declared_found:
                # No declared input resolved at all: refuse to fall back to a
                # directory scan, which could pick up an unrelated neighbour.
                raise RuntimeError(
                    "case.json 声明的数据文件不存在：%s（已检查目录：%s）；"
                    "未改用其他文件，避免分析错对象。"
                    % ("、".join("%s [%s]" % (d["name"], d["key"]) for d in hard),
                       "、".join([r for r in roots if r and os.path.isdir(r)])))
            if hard and declared_found:
                for d in hard:
                    unc.append("case.json 声明的数据文件未找到（%s [%s]），"
                               "改用其他已声明且存在的文件，请核对是否同一对象。"
                               % (d["name"], d["key"]))
            for d in other:
                unc.append("case.json 声明的路径未找到（%s [%s]），已忽略该声明。"
                           % (d["name"], d["key"]))
    last_err = None
    for cand in candidates:
        path = cand["path"]
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".csv", ".tsv"):
                df, src_meta = read_csv_any(path)
            elif ext in EXCEL_EXT:
                df, src_meta = read_excel_any(path)
            elif ext in SQLITE_EXT:
                df, src_meta = read_sqlite_any(path, task_text, payload if isinstance(payload, dict) else {})
            elif ext == ".json":
                with open(path, "r", encoding="utf-8-sig") as fh:
                    obj = json.load(fh)
                inline, inline_meta = read_inline_table(obj)
                if inline is None:
                    last_err = "JSON 中未找到表格结构：%s" % path
                    continue
                df, src_meta = inline, inline_meta
            else:
                continue
            used_path = path
            if df is not None and len(df) > 0:
                notes.append("数据文件=%s（来源 %s）。" % (path, cand["origin"]))
                break
            df = None
        except Exception as exc:
            last_err = "%s: %s" % (type(exc).__name__, exc)
            notes.append("候选文件读取失败：%s（%s）" % (path, last_err))
            df = None
    if df is None:
        inline, inline_meta = read_inline_table(payload)
        if inline is not None:
            df, src_meta = inline, inline_meta
            used_path = "<case.json inline>"
        else:
            raise RuntimeError("未能定位可读取的数据表。候选=%s；最后错误=%s"
                               % ([c["path"] for c in candidates][:10], last_err))
    if len(df) == 0:
        raise RuntimeError("数据表为空（0 行），无法进行统计分析。")

    if max_rows and len(df) > max_rows:
        step = max(1, len(df) // max_rows)
        df = df.iloc[::step].head(max_rows).reset_index(drop=True)
        unc.append("按 --max-rows=%d 做等距抽样以控制运行时间；结果为抽样近似。" % max_rows)

    src_unc = src_meta.pop("uncertainty", []) or []
    src_notes = src_meta.pop("notes", []) or []
    notes += src_notes
    unc += src_unc
    df = _coerce_types(df, notes)
    if used_path and used_path != "<case.json inline>":
        with open(used_path, "rb") as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
        size = os.path.getsize(used_path)
    else:
        sha, size = None, None

    meta = {
        "case_id": case_id,
        "task_text": task_text,
        "case_path": case_path,
        "data_path": used_path,
        "data_sha256": sha,
        "data_size_bytes": size,
        "n_rows_raw": int(len(df)),
        "n_cols_raw": int(df.shape[1]),
        "columns_raw": [str(c) for c in df.columns],
        "columns": describe_columns(df, dictionary),
        "data_dictionary": dictionary,
        "output_contract": output_contract if isinstance(output_contract, dict) else None,
        "source": src_meta,
        "notes": notes,
        "uncertainty": unc,
    }
    return df, meta


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="读取 case.json 并加载其中的数据表（CSV/Excel/SQLite/JSON）。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--case", default="/input/case.json", help="case.json 路径")
    ap.add_argument("--data", default=None, help="直接指定数据文件，跳过发现流程")
    ap.add_argument("--out", default="/app/output", help="输出目录")
    ap.add_argument("--max-rows", type=int, default=None, help="最多读取行数（0 表示不限）")
    ap.add_argument("--json-out", default=None, help="元数据 JSON 输出路径")
    args = ap.parse_args(argv)

    try:
        df, meta = load_case_data(args.case, args.data,
                                  max_rows=args.max_rows or None)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": "%s: %s" % (type(exc).__name__, exc),
                          "trace": traceback.format_exc(limit=3)},
                         ensure_ascii=False, indent=2))
        return 2
    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)
    json_path = args.json_out or os.path.join(out_dir, "stage_load.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    preview = df.head(5).to_dict(orient="records")
    print(json.dumps({
        "status": "ok",
        "case_id": meta["case_id"],
        "data_path": meta["data_path"],
        "shape": [meta["n_rows_raw"], meta["n_cols_raw"]],
        "columns": meta["columns_raw"][:30],
        "preview": preview,
        "dictionary_columns": list(meta["data_dictionary"].keys())[:30],
        "has_output_contract": bool(meta["output_contract"]),
        "json_out": json_path,
        "notes": meta["notes"][-6:],
        "uncertainty": meta["uncertainty"],
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
