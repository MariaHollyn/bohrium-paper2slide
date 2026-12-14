# -*- coding: utf-8 -*-
"""load_data.py — 多格式数据导入与字段对齐（CSV / TSV / Excel / JSON / SQLite）。

设计要点
--------
1. **不假设列名、不假设文件名**：先读 case.json 声明的输入；声明缺失时扫描输入目录，
   并用可解释的打分规则挑选"主表"，把选择依据写进 `load.json`。
2. **编码/分隔符自动嗅探**：逐个候选（utf-8-sig → utf-8 → gb18030 → big5 → latin-1）
   × 分隔符（, ; TAB |）真实解析，按"可解析率 / 列数 / 数值列占比"打分，记录全部
   候选得分，便于复核为什么选它。
3. **永不硬崩**：文件不存在、编码不可解、Excel 缺 openpyxl、SQLite 打不开、权限不足
   都转成结构化 warning + uncertainty，返回空表而不是异常。
4. 产出 `work/01_load.json` 与 `work/field_mapping.json`，供下游和 result.json 引用。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys

import common

# 允许的数据文件类型
DATA_EXT = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".tab": "tsv",
    ".txt": "delimited",
    ".dat": "delimited",
    ".xlsx": "excel",
    ".xlsm": "excel",
    ".xls": "excel",
    ".json": "json",
    ".jsonl": "jsonl",
    ".db": "sqlite",
    ".sqlite": "sqlite",
    ".sqlite3": "sqlite",
    ".db3": "sqlite",
}

ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "big5", "latin-1", "cp1252"]
DELIMS = [",", ";", "\t", "|"]

# 声明数据源时可能出现的键名（大小写不敏感）
SOURCE_KEYS = (
    "inputs", "input", "files", "file", "data", "dataset", "datasets",
    "materials", "material", "attachments", "attachment", "resources",
    "tables", "table", "sources", "source", "data_files", "dataFiles",
)
PATH_KEYS = ("path", "file", "filepath", "file_path", "filename", "name", "uri", "url", "src")
CONTRACT_KEYS = ("output_contract", "outputContract", "contract", "outputs", "required_outputs",
                 "result_contract", "resultContract")
DICT_KEYS = ("data_dictionary", "dataDictionary", "dictionary", "schema", "fields", "columns",
             "variables", "codebook", "column_meta", "columnMeta")
CASEID_KEYS = ("case_id", "caseId", "id", "task_id", "taskId", "case", "name")


# ---------------------------------------------------------------------------
# case.json 解析
# ---------------------------------------------------------------------------


def _norm_key(k: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(k)).lower()


def deep_find(obj, wanted: tuple[str, ...], max_depth: int = 6):
    """在嵌套 dict/list 中按归一化键名查找第一个匹配的值。返回 (value, path)。"""
    wanted_norm = {_norm_key(w) for w in wanted}

    def walk(node, path, depth):
        if depth > max_depth:
            return None
        if isinstance(node, dict):
            for k, v in node.items():
                if _norm_key(k) in wanted_norm:
                    return v, path + [str(k)]
            for k, v in node.items():
                got = walk(v, path + [str(k)], depth + 1)
                if got is not None:
                    return got
        elif isinstance(node, list):
            for i, v in enumerate(node):
                got = walk(v, path + [str(i)], depth + 1)
                if got is not None:
                    return got
        return None

    return walk(obj, [], 0)


def find_all_keys(obj, wanted: tuple[str, ...], max_depth: int = 8) -> list[tuple[str, object]]:
    """返回所有匹配键的 (path, value)，用于收集多个数据源声明。"""
    wanted_norm = {_norm_key(w) for w in wanted}
    found = []

    def walk(node, path, depth):
        if depth > max_depth:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                p = path + [str(k)]
                if _norm_key(k) in wanted_norm:
                    found.append((".".join(p), v))
                walk(v, p, depth + 1)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + [str(i)], depth + 1)

    walk(obj, [], 0)
    return found


def _as_source_entries(value) -> list[dict]:
    """把任意形状的"数据源声明"规范为 [{'path': ..., 'meta': {...}}]。"""
    out = []

    def add(item, inherited=None):
        inherited = inherited or {}
        if item is None:
            return
        if isinstance(item, str):
            out.append({"path": item, "meta": dict(inherited)})
        elif isinstance(item, dict):
            path = None
            for k in PATH_KEYS:
                for kk in item:
                    if _norm_key(kk) == _norm_key(k):
                        v = item[kk]
                        if isinstance(v, str) and v.strip():
                            path = v.strip()
                            break
                if path:
                    break
            meta = {k: v for k, v in item.items() if not isinstance(v, (dict, list))}
            merged = dict(inherited)
            merged.update(meta)
            if path:
                out.append({"path": path, "meta": merged})
            else:
                # dict 可能是 {name: path} 映射
                for k, v in item.items():
                    if isinstance(v, str) and _looks_like_data_ref(v):
                        m = dict(merged)
                        m.setdefault("label", k)
                        out.append({"path": v, "meta": m})
        elif isinstance(item, (list, tuple)):
            for sub in item:
                add(sub, inherited)

    add(value)
    return out


def _looks_like_data_ref(text: str) -> bool:
    low = text.lower().strip()
    if not low:
        return False
    if os.path.splitext(low)[1] in DATA_EXT:
        return True
    return low.startswith(("sqlite:", "select ", "file:"))


def scan_data_files(root: str, max_files: int = 40) -> list[str]:
    """递归扫描目录下所有可能是数据表的文件（跳过明显无关的目录）。"""
    hits = []
    skip_dirs = {"__pycache__", ".git", "node_modules", "work", "output", "out"}
    try:
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d.lower() not in skip_dirs and not d.startswith(".")]
            for fn in sorted(files):
                ext = os.path.splitext(fn)[1].lower()
                if ext in DATA_EXT:
                    hits.append(os.path.join(base, fn))
                    if len(hits) >= max_files:
                        return hits
    except OSError:
        pass
    return hits


def load_case(case_path: str) -> dict:
    """读取 case.json 并解析出 case_id / 输出契约 / 数据字典 / 数据源 / 任务文本。"""
    spec = {
        "case_path": os.path.abspath(case_path) if case_path else "",
        "case_sha256": "",
        "raw": {},
        "case_id": "",
        "output_contract": {},
        "contract_fields": [],
        "data_dictionary": {},
        "sources": [],
        "hints": {},
        "task_text": "",
        "task_path": "",
        "notes": [],
        "uncertainty": [],
    }
    raw, err = common.read_json(case_path) if case_path else (None, "empty case path")
    if raw is None:
        spec["uncertainty"].append("case.json 读取失败：%s；将仅依赖输入目录扫描与 task.md。" % err)
        spec["raw"] = {}
    else:
        spec["raw"] = raw
        spec["case_sha256"] = common.sha256_file(case_path)
        spec["notes"].append("case.json 读取成功（sha256=%s…）" % spec["case_sha256"][:12])

    # ---- case_id
    if isinstance(raw, dict):
        for k in CASEID_KEYS:
            for kk in raw:
                if _norm_key(kk) == _norm_key(k) and isinstance(raw[kk], (str, int)):
                    spec["case_id"] = str(raw[kk])
                    break
            if spec["case_id"]:
                break
    if not spec["case_id"]:
        got = deep_find(raw, CASEID_KEYS) if raw else None
        if got:
            spec["case_id"] = str(got[0])
            spec["notes"].append("case_id 由嵌套字段 %s 取得。" % ".".join(got[1]))
    if not spec["case_id"]:
        # 最后兜底：用 case.json 所在目录名
        base = os.path.basename(os.path.dirname(os.path.abspath(case_path))) if case_path else ""
        spec["case_id"] = base or "unknown-case"
        spec["uncertainty"].append("case.json 未提供 case_id，回退用目录名 %r（需人工确认）。" % spec["case_id"])

    # ---- 输出契约
    got = deep_find(raw, CONTRACT_KEYS)
    if got:
        spec["output_contract"] = got[0] if isinstance(got[0], (dict, list)) else {"value": got[0]}
        spec["notes"].append("output_contract 位于 %s。" % ".".join(got[1]))
    else:
        spec["uncertainty"].append("case.json 未给出 output_contract；将按通用契约（cleaned_data/statistics/"
                                  "figures/report）产出，并在 result.json 中显式声明。")
    spec["contract_fields"] = contract_field_names(spec["output_contract"])

    # ---- 数据字典
    got = deep_find(raw, DICT_KEYS)
    if got and isinstance(got[0], (dict, list)):
        spec["data_dictionary"] = got[0]
        spec["notes"].append("data_dictionary 位于 %s（%d 项）。" % (".".join(got[1]), len(got[0])))

    # ---- 数据源
    entries = []
    for path, value in find_all_keys(raw, SOURCE_KEYS):
        entries.extend(_as_source_entries(value))
    # 去重（同一路径只保留一次）
    seen, uniq = set(), []
    for e in entries:
        key = os.path.normcase(os.path.abspath(e["path"])) if not e["path"].lower().startswith("select ") else e["path"]
        if key in seen:
            continue
        seen.add(key)
        uniq.append(e)
    spec["sources"] = uniq

    # ---- 任务文本
    task_path = ""
    if case_path:
        cand = os.path.join(os.path.dirname(os.path.abspath(case_path)), "task.md")
        if os.path.isfile(cand):
            task_path = cand
    for p in (task_path,):
        if p:
            try:
                with io.open(p, encoding="utf-8", errors="replace") as fh:
                    spec["task_text"] = fh.read()
                spec["task_path"] = p
                spec["notes"].append("已读取 task.md（%d 字符）。" % len(spec["task_text"]))
            except OSError as exc:
                spec["uncertainty"].append("task.md 读取失败：%s" % exc)
    if not spec["task_text"] and isinstance(raw, dict):
        for k in ("task", "instruction", "prompt", "description", "question"):
            for kk in raw:
                if _norm_key(kk) == _norm_key(k) and isinstance(raw[kk], str):
                    spec["task_text"] = raw[kk]
                    spec["notes"].append("task 文本取自 case.json 字段 %s。" % kk)
                    break
            if spec["task_text"]:
                break

    # ---- 分析提示（分组列 / 目标列 / 单位）
    spec["hints"] = extract_hints(raw, spec["data_dictionary"], spec["task_text"])
    return spec


def contract_field_names(contract) -> list[str]:
    """把 output_contract 规范为字段名列表（兼容 dict / list / str）。"""
    if isinstance(contract, dict):
        # 常见形态：{"required_fields": [...]} 或 {"字段": 说明}
        for k in contract:
            if _norm_key(k) in {"requiredfields", "fields", "required", "keys", "outputs"}:
                v = contract[k]
                if isinstance(v, list):
                    return [str(x) for x in v]
                if isinstance(v, dict):
                    return [str(x) for x in v]
        return [str(k) for k in contract.keys()]
    if isinstance(contract, list):
        out = []
        for item in contract:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                for k in ("name", "field", "key", "id"):
                    if k in item:
                        out.append(str(item[k]))
                        break
        return out
    if isinstance(contract, str):
        return [contract]
    return []


def extract_hints(raw, dictionary, task_text: str) -> dict:
    """从 case.json 与 task.md 里抽取分析提示；抽不到就留空由自动推断补齐。"""
    hints = {"group_column": "", "outcome_columns": [], "id_column": "",
             "units": {}, "query": "", "table": "", "basis": []}
    if isinstance(raw, dict):
        for k in raw:
            nk = _norm_key(k)
            v = raw[k]
            if nk in {"groupcolumn", "groupby", "group", "by", "groupingcolumn"} and isinstance(v, str):
                hints["group_column"] = v
                hints["basis"].append("case.json 字段 %s" % k)
            elif nk in {"outcomecolumns", "targetcolumns", "outcomes", "targets", "metrics"}:
                if isinstance(v, str):
                    hints["outcome_columns"] = [v]
                elif isinstance(v, list):
                    hints["outcome_columns"] = [str(x) for x in v]
                hints["basis"].append("case.json 字段 %s" % k)
            elif nk in {"idcolumn", "id", "key", "primarykey"} and isinstance(v, str):
                hints["id_column"] = v
            elif nk in {"query", "sql"} and isinstance(v, str):
                hints["query"] = v
            elif nk in {"table", "tablename"} and isinstance(v, str):
                hints["table"] = v
    # 数据字典中的单位与角色（role=group / role=id 等）
    if isinstance(dictionary, dict):
        group_from_dict, outcomes_from_dict = "", []
        for col, meta in dictionary.items():
            if not isinstance(meta, dict):
                continue
            u = meta.get("unit") or meta.get("units")
            if isinstance(u, str) and u.strip():
                hints["units"][str(col)] = u.strip()
            role = str(meta.get("role") or meta.get("semantic") or "").strip().lower()
            if role in ("group", "grouping", "category", "class", "factor"):
                group_from_dict = group_from_dict or str(col)
            elif role in ("outcome", "target", "response", "metric", "measure"):
                outcomes_from_dict.append(str(col))
            elif role in ("id", "key", "index") and not hints["id_column"]:
                hints["id_column"] = str(col)
        if group_from_dict and not hints["group_column"]:
            hints["group_column"] = group_from_dict
            hints["basis"].append("data_dictionary role=group")
        if outcomes_from_dict and not hints["outcome_columns"]:
            hints["outcome_columns"] = outcomes_from_dict
            hints["basis"].append("data_dictionary role=outcome")
    # task.md 文本线索（保守：只做提示，不强行套用）
    if task_text:
        m = re.search(r"(?:按|依据|根据)\s*[《「\"`]?\s*([^\s，。；,;、`」》\"']{1,24}?)\s*[》」\"`]?\s*(?:列)?\s*分组", task_text)
        if m and not hints["group_column"]:
            hints["group_column"] = m.group(1).strip()
            hints["basis"].append("task.md 正则：按…分组")
        m = re.search(r"group\s*by\s+[`\"']?([A-Za-z_][\w \-\.]{0,40})", task_text, re.I)
        if m and not hints["group_column"]:
            hints["group_column"] = m.group(1).strip()
            hints["basis"].append("task.md 正则：group by")
    return hints


# ---------------------------------------------------------------------------
# 各格式读取
# ---------------------------------------------------------------------------


def _score_frame(df) -> float:
    """给候选解析结果打分：列数、非空率、数值列比例。"""
    if df is None or df.shape[0] == 0 or df.shape[1] == 0:
        return -1.0
    n = len(df)
    nonnull = float(df.notna().sum().sum()) / (n * df.shape[1])
    ncol = df.shape[1]
    # 单列且列名里带分隔符 → 说明分隔符没识别对
    penalty = 0.0
    if ncol == 1:
        penalty = 1.5
    num_cols = 0
    for c in df.columns:
        vals = df[c].dropna().astype(str).head(50)
        if len(vals) == 0:
            continue
        ok = sum(1 for v in vals if _is_number(v))
        if ok / len(vals) >= 0.8:
            num_cols += 1
    return ncol * 0.5 + nonnull * 2.0 + (num_cols / max(ncol, 1)) * 1.5 - penalty


_NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:[,\s]\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?$")


def _is_number(text: str) -> bool:
    t = str(text).strip().replace("\u2212", "-")
    if not t:
        return False
    return bool(_NUM_RE.match(t))


def read_delimited(path: str, report: dict):
    """嗅探编码与分隔符后读取。返回 (DataFrame|None, note)。"""
    import pandas as pd

    errors = []
    candidates = []
    for enc in ENCODINGS:
        # 先取样本文本，判断编码能否解码
        try:
            with io.open(path, "rb") as fh:
                head = fh.read(262144)
            head.decode(enc)
        except (UnicodeDecodeError, LookupError) as exc:
            errors.append({"encoding": enc, "stage": "decode", "error": str(exc)[:160]})
            continue
        except OSError as exc:
            return None, "读取失败：%s" % exc
        for sep in DELIMS:
            try:
                df = pd.read_csv(path, encoding=enc, sep=sep, engine="python",
                                 skip_blank_lines=True, on_bad_lines="warn",
                                 na_values=[], keep_default_na=False)
            except Exception as exc:  # noqa: BLE001 — 解析异常种类多，统一记录
                errors.append({"encoding": enc, "sep": sep, "stage": "parse", "error": str(exc)[:160]})
                continue
            score = _score_frame(df)
            # 编码偏好：越靠前的候选越可能正确；latin-1/cp1252 永不报错，作为最后兜底降权
            rank_bonus = max(0.0, (len(ENCODINGS) - ENCODINGS.index(enc)) * 0.05)
            if enc in ("latin-1", "cp1252"):
                rank_bonus -= 0.35
            candidates.append({"encoding": enc, "sep": sep, "score": round(score + rank_bonus, 3),
                               "parse_score": round(score, 3),
                               "rows": int(df.shape[0]), "cols": int(df.shape[1])})
    if not candidates:
        return None, "所有编码×分隔符组合均失败：%s" % errors[:3]
    candidates.sort(key=lambda c: c["score"], reverse=True)
    best = candidates[0]
    report["encoding_candidates"] = candidates[:12]
    report["encoding"] = best["encoding"]
    report["delimiter"] = best["sep"]
    report["candidate_errors"] = errors[:8]
    if len(candidates) > 1 and abs(candidates[1]["score"] - best["score"]) < 0.5:
        report["ambiguous_parse"] = True
        report.setdefault("warnings", []).append(
            "分隔符/编码存在近似候选（%s vs %s），已选最高分并记录全部候选。" %
            (best, candidates[1]))
    try:
        df = pd.read_csv(path, encoding=best["encoding"], sep=best["sep"], engine="python",
                         skip_blank_lines=True, on_bad_lines="warn", na_values=[], keep_default_na=False)
    except Exception as exc:  # noqa: BLE001
        return None, "最终解析失败：%s" % exc
    return df, "编码=%s 分隔符=%r 行=%d 列=%d" % (best["encoding"], best["sep"], df.shape[0], df.shape[1])


def read_excel(path: str, report: dict):
    try:
        import pandas as pd
    except ImportError:
        return None, "pandas 缺失，无法读取 Excel"
    try:
        xls = pd.ExcelFile(path, engine="openpyxl" if path.lower().endswith("x") or path.lower().endswith("m") else None)
    except ImportError as exc:
        return None, "缺少 openpyxl，无法读取 Excel：%s" % exc
    except Exception as exc:  # noqa: BLE001  xlrd 缺失 / 文件损坏
        return None, "Excel 打开失败（可能缺 xlrd 或文件损坏）：%s" % exc
    sheets = []
    best = None
    for name in xls.sheet_names:
        try:
            df = xls.parse(name)
        except Exception as exc:  # noqa: BLE001
            sheets.append({"sheet": name, "error": str(exc)[:160]})
            continue
        sheets.append({"sheet": name, "rows": int(df.shape[0]), "cols": int(df.shape[1])})
        if best is None or _score_frame(df) > _score_frame(best[1]):
            best = (name, df)
    report["excel_sheets"] = sheets
    if best is None:
        return None, "Excel 无可读工作表"
    report["sheet"] = best[0]
    report["sheet_count"] = len(xls.sheet_names)
    if len(xls.sheet_names) > 1:
        report.setdefault("warnings", []).append(
            "Excel 含 %d 个工作表，已按行列数与数值列占比选择 %r。" % (len(xls.sheet_names), best[0]))
    return best[1], "工作表=%r 行=%d 列=%d" % (best[0], best[1].shape[0], best[1].shape[1])


def read_json_table(path: str, report: dict):
    import pandas as pd

    data, err = common.read_json(path)
    if data is None:
        return None, "JSON 读取失败：%s" % err
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return pd.DataFrame(data), "JSON 数组（%d 条记录）" % len(data)
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                report["json_array_key"] = k
                return pd.DataFrame(v), "JSON 对象字段 %r 内数组（%d 条）" % (k, len(v))
        # 单条记录
        try:
            return pd.DataFrame([data]), "JSON 单对象"
        except Exception as exc:  # noqa: BLE001
            return None, "JSON 结构无法转表：%s" % exc
    return None, "JSON 顶层既非记录数组也非对象"


def sqlite_connect(path: str):
    """只读打开 SQLite；返回 (conn, error)。"""
    if not os.path.isfile(path):
        return None, "文件不存在"
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=5)
        conn.execute("SELECT 1")
        return conn, ""
    except sqlite3.OperationalError as exc:
        return None, "SQLite 打开失败（可能被占用/只读挂载/权限不足）：%s" % exc
    except sqlite3.DatabaseError as exc:
        return None, "SQLite 数据库错误（可能文件损坏）：%s" % exc
    except PermissionError as exc:
        return None, "权限不足：%s" % exc


def read_sqlite(path: str, report: dict, query: str = "", prefer_table: str = ""):
    import pandas as pd

    conn, err = sqlite_connect(path)
    if conn is None:
        return None, err
    try:
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        report["sqlite_tables"] = []
        for t in tables:
            try:
                n = cur.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
                cols = [c[1] for c in cur.execute('PRAGMA table_info("%s")' % t.replace('"', '""'))]
                report["sqlite_tables"].append({"table": t, "rows": int(n), "columns": cols})
            except sqlite3.DatabaseError as exc:
                report["sqlite_tables"].append({"table": t, "error": str(exc)[:160]})
        if query:
            try:
                df = pd.read_sql_query(query, conn)
                report["sqlite_query"] = query
                return df, "SQL 查询成功（%d 行）" % df.shape[0]
            except Exception as exc:  # noqa: BLE001
                return None, "SQL 查询失败：%s" % exc
        if not tables:
            return None, "数据库内没有用户表"
        target = prefer_table if prefer_table in tables else max(
            report["sqlite_tables"], key=lambda r: r.get("rows", -1) or -1)["table"]
        try:
            df = pd.read_sql_query('SELECT * FROM "%s"' % target.replace('"', '""'), conn)
        except Exception as exc:  # noqa: BLE001
            return None, "读取表 %r 失败：%s" % (target, exc)
        report["sqlite_table"] = target
        if len(tables) > 1:
            report.setdefault("warnings", []).append(
                "数据库含 %d 张表，已选行数最多的 %r；其余表仅登记结构。" % (len(tables), target))
        return df, "表=%r 行=%d 列=%d" % (target, df.shape[0], df.shape[1])
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def read_any(path: str, declared_kind: str = "", query: str = "", prefer_table: str = "", meta: dict | None = None):
    """按扩展名分派读取。返回 (DataFrame|None, report_dict)。"""
    meta = meta or {}
    report = {
        "path": os.path.abspath(path),
        "declared_kind": declared_kind,
        "kind": "",
        "exists": os.path.isfile(path),
        "bytes": None,
        "sha256": "",
        "rows": None,
        "cols": None,
        "columns": [],
        "notes": "",
        "warnings": [],
        "meta": meta,
    }
    if not report["exists"]:
        report["notes"] = "文件不存在，已跳过"
        report["status"] = "missing"
        return None, report
    info = common.file_info(path)
    report["bytes"] = info["bytes"]
    report["sha256"] = info["sha256"]

    ext = os.path.splitext(path)[1].lower()
    kind = DATA_EXT.get(ext, "")
    if not kind:
        # 尝试按内容判断
        head = b""
        try:
            with io.open(path, "rb") as fh:
                head = fh.read(16)
        except OSError:
            pass
        if head.startswith(b"SQLite format 3"):
            kind = "sqlite"
        elif head.startswith(b"PK"):
            kind = "excel"
        else:
            kind = "delimited"
    report["kind"] = kind

    try:
        if kind in ("csv", "tsv", "delimited"):
            df, note = read_delimited(path, report)
        elif kind == "excel":
            df, note = read_excel(path, report)
        elif kind in ("json", "jsonl"):
            if kind == "jsonl":
                import pandas as pd

                rows = []
                bad = 0
                with io.open(path, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rows.append(json.loads(line))
                        except json.JSONDecodeError:
                            bad += 1
                df = pd.DataFrame(rows) if rows else None
                note = "JSONL %d 条（坏行 %d）" % (len(rows), bad)
                if bad:
                    report["warnings"].append("JSONL 有 %d 行无法解析，已跳过。" % bad)
            else:
                df, note = read_json_table(path, report)
        elif kind == "sqlite":
            df, note = read_sqlite(path, report, query=query, prefer_table=prefer_table)
        else:
            df, note = None, "未知格式"
    except MemoryError:
        return None, {**report, "status": "error", "notes": "文件过大导致内存不足（MemoryError）"}
    except Exception as exc:  # noqa: BLE001 — 兜底：任何读取异常都不应终止流水线
        return None, {**report, "status": "error", "notes": "读取异常：%s" % exc}

    report["notes"] = note
    if df is None:
        report["status"] = "error"
        return None, report
    # 清理列名中的 BOM / 首尾空白
    df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
    report["rows"] = int(df.shape[0])
    report["cols"] = int(df.shape[1])
    report["columns"] = [str(c) for c in df.columns]
    report["status"] = "ok" if df.shape[0] > 0 else "empty"
    if df.shape[0] == 0:
        report["warnings"].append("表为空（0 行），下游分析将记录为无法执行。")
    return df, report


# ---------------------------------------------------------------------------
# 字段对齐（多表合并）
# ---------------------------------------------------------------------------


def align_tables(frames: dict, reports: list[dict]) -> tuple[dict, dict]:
    """在多表之间寻找可靠主键并做左连接；找不到就如实记录"不做合并"。

    返回 (frames, alignment_report)。alignment_report 含 key 候选、重合度与决策。
    """
    import pandas as pd

    alignment = {"attempted": False, "joins": [], "decisions": [], "field_mapping": {}}
    names = [n for n, df in frames.items() if df is not None and df.shape[0] > 0]
    if len(names) < 2:
        alignment["decisions"].append("只有一张可用表，无需跨表对齐。")
        return frames, alignment
    alignment["attempted"] = True
    base_name = names[0]
    base = frames[base_name]
    merged_any = False
    for other_name in names[1:]:
        other = frames[other_name]
        best = None
        for c1 in base.columns:
            for c2 in other.columns:
                if _norm_key(c1) != _norm_key(c2):
                    continue
                a = set(base[c1].dropna().astype(str).str.strip().head(5000))
                b = set(other[c2].dropna().astype(str).str.strip().head(5000))
                if not a or not b:
                    continue
                overlap = len(a & b) / max(1, min(len(a), len(b)))
                if best is None or overlap > best["overlap"]:
                    best = {"left_column": str(c1), "right_column": str(c2), "overlap": round(overlap, 4),
                            "left_unique": len(a), "right_unique": len(b)}
        if best and best["overlap"] >= 0.5:
            before = base.shape[0]
            right = other.rename(columns={best["right_column"]: best["left_column"]})
            dup = [c for c in right.columns if c in base.columns and c != best["left_column"]]
            right = right.drop(columns=dup)
            try:
                base = base.merge(right, on=best["left_column"], how="left", suffixes=("", "_r"))
            except Exception as exc:  # noqa: BLE001
                alignment["decisions"].append("按 %s 连接 %s 失败：%s" % (best["left_column"], other_name, exc))
                continue
            alignment["joins"].append({**best, "left_table": base_name, "right_table": other_name,
                                       "rows_before": before, "rows_after": int(base.shape[0]),
                                       "dropped_right_columns": dup})
            alignment["field_mapping"][other_name] = {best["right_column"]: best["left_column"]}
            merged_any = True
        else:
            alignment["decisions"].append(
                "表 %r 与主表未找到重合度≥0.5 的同名列（最佳候选=%s），保持独立不合并。" %
                (other_name, best))
    if merged_any:
        frames[base_name] = base
        alignment["decisions"].append("已完成 %d 次左连接，主表列数变为 %d。" %
                                      (len(alignment["joins"]), base.shape[1]))
    return frames, alignment


def choose_primary(frames: dict, reports: list[dict], declared_table: str = "") -> tuple[str, str]:
    """挑选主分析表并给出理由。"""
    if declared_table:
        for name in frames:
            if _norm_key(name) == _norm_key(declared_table):
                return name, "case.json 显式指定 table=%r" % declared_table
    best, best_score, best_why = "", -1.0, ""
    for name, df in frames.items():
        if df is None or df.shape[0] == 0:
            continue
        numeric = 0
        for c in df.columns:
            vals = df[c].dropna().astype(str).head(80)
            if len(vals) and sum(1 for v in vals if _is_number(v)) / len(vals) >= 0.8:
                numeric += 1
        score = df.shape[0] * 0.01 + df.shape[1] * 1.0 + numeric * 2.0
        why = "行=%d 列=%d 数值列=%d" % (df.shape[0], df.shape[1], numeric)
        if score > best_score:
            best, best_score, best_why = name, score, why
    if not best:
        return "", "没有可用表"
    return best, "自动评分最高（%s）" % best_why


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def run(case_path: str, out_dir: str, work_dir: str = "", task_path: str = "", **opts) -> dict:
    """执行导入阶段。返回 {spec, frames, report, uncertainty, notes}。"""
    work = common.resolve_work(out_dir, work_dir)
    spec = load_case(case_path)
    if task_path:
        try:
            with io.open(task_path, encoding="utf-8", errors="replace") as fh:
                spec["task_text"] = fh.read()
            spec["task_path"] = task_path
        except OSError as exc:
            spec["uncertainty"].append("显式 --task 读取失败：%s" % exc)

    input_root = os.path.dirname(os.path.abspath(case_path)) if case_path else "/input"
    source_entries = list(spec["sources"])
    scanned = []
    if not source_entries:
        scanned = scan_data_files(input_root)
        if scanned:
            spec["notes"].append("case.json 未声明数据文件；扫描 %s 发现 %d 个候选。" % (input_root, len(scanned)))
            source_entries = [{"path": p, "meta": {"origin": "scan"}} for p in scanned]
        else:
            spec["uncertainty"].append("未在 %s 找到任何数据文件（csv/tsv/xlsx/json/sqlite）。" % input_root)

    frames: dict = {}
    reports: list[dict] = []
    query = spec["hints"].get("query", "")
    prefer_table = spec["hints"].get("table", "")
    for idx, entry in enumerate(source_entries):
        p = entry["path"]
        if not os.path.isabs(p) and not p.lower().startswith("select "):
            p = os.path.join(input_root, p)
        meta = entry.get("meta", {})
        kind = str(meta.get("kind") or meta.get("type") or "")
        df, rep = read_any(p, declared_kind=kind, query=query, prefer_table=prefer_table, meta=meta)
        rep["index"] = idx
        rep["declared_path"] = entry["path"]
        reports.append(rep)
        if df is None:
            spec["uncertainty"].append("数据源 %r 未能读取：%s" % (entry["path"], rep.get("notes", "")))
            continue
        # 命名：优先声明的 label/name，其次文件名（多表时加序号避免重名）
        label = str(meta.get("label") or meta.get("name") or os.path.basename(p))
        name = label
        if name in frames:
            name = "%s#%d" % (label, idx)
        frames[name] = df

    # 多表对齐
    alignment = {"attempted": False, "joins": [], "decisions": ["无可用表，跳过对齐。"],
                 "field_mapping": {}}
    if frames:
        primary_hint = prefer_table
        if len(frames) > 1 and not primary_hint:
            # 让行长最大的表做左连接左表
            primary_hint = max(frames, key=lambda n: frames[n].shape[1] * 0.5 + frames[n].shape[0] * 0.01)
        frames, alignment = align_tables(frames, reports)

    primary, primary_why = choose_primary(frames, reports, prefer_table)
    if not primary and frames:
        primary, primary_why = next(iter(frames)), "只有一张表"

    # 字段画像摘要（轻量，详细画像交给 profile_schema）
    field_summary = {}
    if primary:
        df = frames[primary]
        for c in df.columns:
            s = df[c]
            field_summary[str(c)] = {
                "dtype": str(s.dtype),
                "missing": int(s.isna().sum()),
                "unique": int(s.nunique(dropna=True)),
                "sample": [str(v) for v in s.dropna().head(3).tolist()],
            }

    payload = {
        "stage": "load",
        "status": "ok" if primary else "failed",
        "case_id": spec["case_id"],
        "case_path": spec["case_path"],
        "case_sha256": spec["case_sha256"],
        "task_path": spec["task_path"],
        "output_contract": spec["output_contract"],
        "contract_fields": spec["contract_fields"],
        "data_dictionary": spec["data_dictionary"],
        "hints": spec["hints"],
        "sources": reports,
        "frames": {name: {"rows": int(df.shape[0]), "cols": int(df.shape[1]),
                          "columns": [str(c) for c in df.columns]}
                   for name, df in frames.items()},
        "primary_table": primary,
        "primary_reason": primary_why,
        "alignment": alignment,
        "field_summary": field_summary,
        "notes": spec["notes"],
        "uncertainty": spec["uncertainty"],
        "env": common.env_report(),
    }
    ok, msg = common.safe_write_json(os.path.join(work, "01_load.json"), payload)
    if not ok:
        payload["uncertainty"].append("01_load.json 写入失败：%s" % msg)
    if alignment["field_mapping"]:
        common.safe_write_json(os.path.join(work, "field_mapping.json"),
                               {"primary_table": primary, "mapping": alignment["field_mapping"],
                                "joins": alignment["joins"], "decisions": alignment["decisions"]})
    common.log("load_done", stage="load", status=payload["status"],
               tables=len(frames), primary=primary, reason=primary_why)
    return {"spec": spec, "frames": frames, "report": payload, "work_dir": work}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="导入 CSV/TSV/Excel/JSON/SQLite，自动嗅探编码与分隔符，输出 load.json 与 field_mapping.json")
    common.add_common_args(parser)
    args = parser.parse_args(argv)
    common.init_log(args.out, "load_data")
    try:
        res = run(args.case, args.out, args.work, task_path=args.task)
    except Exception as exc:  # noqa: BLE001 — 顶层兜底，保证退出码语义清晰
        common.log("load_fatal", level="error", detail=str(exc))
        print(json.dumps(common.summarize_exit("load", "failed", {"error": str(exc)}), ensure_ascii=False))
        return 2
    out = common.summarize_exit("load", res["report"]["status"], {
        "case_id": res["report"]["case_id"],
        "tables": list(res["frames"]),
        "primary_table": res["report"]["primary_table"],
        "rows": res["report"]["frames"].get(res["report"]["primary_table"], {}).get("rows"),
        "uncertainty": res["report"]["uncertainty"],
    })
    print(json.dumps(out, ensure_ascii=False))
    return 0 if res["report"]["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
