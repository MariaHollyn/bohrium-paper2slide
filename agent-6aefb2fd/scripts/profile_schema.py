# -*- coding: utf-8 -*-
"""profile_schema.py — 字段画像：类型、缺失率、唯一值、量纲猜测、异常候选。

输出 `work/02_profile.json`，并给下游提供：
* 每一列的类型判定与依据（不是简单 dtype，而是"实际值能否解析成数字/日期"）
* 量纲/单位候选（列名后缀、数据字典、量级常识三条线索，全部标注来源与置信度）
* 异常候选（IQR / MAD / z-score 三种判据的交集与并集，明确"仅是候选"）
* 角色推断（分组列 / 结果列 / ID 列 / 时间列），给 analyze 用，可被 case.json 覆盖
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

import common

# 数值列名里的常见单位后缀（只做"候选"，不硬套）
UNIT_SUFFIXES = {
    "kg/m3": "kg/m^3", "kg/m^3": "kg/m^3", "kgm3": "kg/m^3", "mpa": "MPa", "gpa": "GPa",
    "kpa": "kPa", "pa": "Pa", "n/mm2": "N/mm^2", "n/mm^2": "N/mm^2", "psi": "psi",
    "cm": "cm", "mm": "mm", "m": "m", "um": "um", "nm": "nm",
    "g": "g", "kg": "kg", "mg": "mg", "ug": "ug",
    "s": "s", "ms": "ms", "min": "min", "h": "h",
    "c": "degC", "degc": "degC", "k": "K",
    "l": "L", "ml": "mL", "ul": "uL",
    "mol": "mol", "mmol": "mmol", "umol": "umol",
    "mgl": "mg/L", "mg/l": "mg/L", "gl": "g/L", "g/l": "g/L", "%": "%",
    "ppm": "ppm", "ppb": "ppb", "ph": "pH",
    "rpm": "rpm", "hz": "Hz", "khz": "kHz", "v": "V", "mv": "mV", "a": "A", "ma": "mA",
    "w": "W", "kw": "kW", "j": "J", "kj": "kJ", "mol/l": "mol/L",
}
NUM_HINT = re.compile(r"(age|year|time|temp|press|strength|weight|mass|length|width|height|depth|"
                      r"diam|area|volume|conc|rate|speed|dose|value|score|index|ratio|percent|"
                      r"count|number|amount|size|thick|dens|modul|slump|flow|hard|poros|"
                      r"absorb|intens|flux|yield|error|resid|coef|mean|avg|std|var)$", re.I)
ID_HINT = re.compile(r"(^id$|_id$|id$|uuid|index$|no$|num$|code$|key$|sample|specimen|record)", re.I)
GROUP_HINT = re.compile(r"(class|group|category|type|label|species|cultivar|variety|grade|"
                        r"treat|condition|batch|site|region|sex|gender|stage|level|status)$", re.I)
TIME_HINT = re.compile(r"(date|time|timestamp|year|month|day|hour|date_?time)", re.I)


def _to_float(value) -> float | None:
    """把单元格尽量解析为 float；失败返回 None。处理千分位/百分号/全角负号。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        return None if (f != f or math.isinf(f)) else f
    text = str(value).strip()
    if not text or text.lower() in {"na", "n/a", "nan", "null", "none", "-", "--", "?", ""}:
        return None
    t = text.replace("\u2212", "-").replace("−", "-").replace("\u00a0", " ")
    t = t.replace(",", "")
    pct = False
    if t.endswith("%"):
        pct = True
        t = t[:-1].strip()
    # 去除常见单位后缀/前缀（仅当去掉后能解析）
    m = re.match(r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([A-Za-z%°μ/^0-9\.\-]+)$", t)
    if m:
        try:
            f = float(m.group(1))
            return f / 100.0 if pct else f
        except ValueError:
            pass
    try:
        f = float(t)
    except ValueError:
        return None
    return f / 100.0 if pct else f


def _looks_like_date(value) -> bool:
    text = str(value).strip()
    if not re.search(r"\d{4}[-/年]\d{1,2}", text) and not re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", text):
        return False
    import datetime as _dt

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y", "%m/%d/%Y", "%Y年%m月%d日", "%Y-%m"):
        try:
            _dt.datetime.strptime(text[:len(fmt) + 4].strip(), fmt)
            return True
        except ValueError:
            continue
    return False


def infer_type(series, sample_limit: int = 400) -> dict:
    """判定列的实际类型，返回 {type, ratio_numeric, ratio_date, ratio_bool, evidence}。"""
    import pandas as pd

    vals = [v for v in series.head(sample_limit).tolist() if v is not None and not (isinstance(v, float) and v != v)]
    vals = [v for v in vals if str(v).strip() != ""]
    if not vals:
        return {"type": "empty", "ratio_numeric": 0.0, "ratio_date": 0.0, "ratio_bool": 0.0,
                "evidence": "该列全部为空或无法取样"}
    n = len(vals)
    num = sum(1 for v in vals if _to_float(v) is not None)
    date = sum(1 for v in vals if _looks_like_date(v))
    bool_like = sum(1 for v in vals if str(v).strip().lower() in
                    {"true", "false", "yes", "no", "y", "n", "是", "否", "t", "f", "0", "1"})
    # pandas 原生 datetime dtype
    if pd.api.types.is_datetime64_any_dtype(series):
        return {"type": "datetime", "ratio_numeric": 0.0, "ratio_date": 1.0, "ratio_bool": 0.0,
                "evidence": "pandas 推断为 datetime64"}
    if num / n >= 0.9:
        # 整数还是浮点
        ints = 0
        for v in vals:
            f = _to_float(v)
            if f is not None and abs(f - round(f)) < 1e-9:
                ints += 1
        kind = "integer" if ints / n >= 0.95 else "float"
        return {"type": kind, "ratio_numeric": num / n, "ratio_date": date / n,
                "ratio_bool": 0.0, "evidence": "%d/%d 个样本可解析为数值" % (num, n)}
    if date / n >= 0.8:
        return {"type": "datetime", "ratio_numeric": num / n, "ratio_date": date / n,
                "ratio_bool": 0.0, "evidence": "%d/%d 个样本可解析为日期" % (date, n)}
    if bool_like / n >= 0.95 and len({str(v).strip().lower() for v in vals}) <= 2:
        return {"type": "boolean", "ratio_numeric": num / n, "ratio_date": date / n,
                "ratio_bool": bool_like / n, "evidence": "仅两种取值且为布尔词表"}
    uniq = len({str(v).strip() for v in vals})
    kind = "categorical" if uniq <= max(20, n * 0.05) else "text"
    return {"type": kind, "ratio_numeric": num / n, "ratio_date": date / n,
            "ratio_bool": bool_like / n, "evidence": "%d 个唯一值 / %d 个样本" % (uniq, n)}


def guess_unit(column: str, meta: dict | None, values: list[float]) -> dict:
    """猜测量纲：数据字典 > 列名后缀 > 量级启发。返回带来源与置信度的候选。"""
    meta = meta or {}
    for key in ("unit", "units", "unit_hint", "uom"):
        if isinstance(meta.get(key), str) and meta[key].strip():
            return {"unit": meta[key].strip(), "source": "data_dictionary.%s" % key, "confidence": "high"}
    name = str(column)
    low = name.lower()
    # 列名括号里的单位，如 "Strength (MPa)"
    m = re.search(r"[\(\[]\s*([^\)\]]{1,16})\s*[\)\]]", name)
    if m:
        cand = m.group(1).strip()
        if cand.lower() in UNIT_SUFFIXES or len(cand) <= 8:
            return {"unit": UNIT_SUFFIXES.get(cand.lower(), cand), "source": "column_name_bracket",
                    "confidence": "high"}
    # 下划线后缀，如 strength_mpa
    tail = re.split(r"[_\-\s]+", low)[-1] if re.split(r"[_\-\s]+", low) else ""
    if tail in UNIT_SUFFIXES:
        return {"unit": UNIT_SUFFIXES[tail], "source": "column_name_suffix", "confidence": "medium"}
    # 量级启发（仅作低置信提示，不写进结果表的单位）
    if values:
        mx = max(abs(v) for v in values if v is not None) if any(v is not None for v in values) else 0
        if 0 < mx <= 1.5:
            guess = "比例/无量纲（0–1 量级）"
        elif 1.5 < mx <= 100:
            guess = "常规量级（1–100）"
        elif 100 < mx <= 1e4:
            guess = "中等量级（1e2–1e4）"
        else:
            guess = "大量级（>1e4）"
    else:
        guess = "无数据"
    return {"unit": "", "source": "magnitude_heuristic", "confidence": "low", "magnitude_note": guess}


def outlier_candidates(values: list[float]) -> dict:
    """IQR / z-score / MAD 三种判据的异常候选（仅候选，不自动删除）。"""
    if len(values) < 4:
        return {"n": len(values), "note": "样本量<4，不做异常判定"}
    data = sorted(values)
    q1 = _quantile(data, 0.25)
    q3 = _quantile(data, 0.75)
    iqr = q3 - q1
    lo_iqr, hi_iqr = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    lo_ext, hi_ext = q1 - 3.0 * iqr, q3 + 3.0 * iqr
    mean = sum(data) / len(data)
    sd = math.sqrt(sum((x - mean) ** 2 for x in data) / (len(data) - 1)) if len(data) > 1 else 0.0
    med = _quantile(data, 0.5)
    mad = _quantile(sorted(abs(x - med) for x in data), 0.5)
    n_iqr = sum(1 for x in data if x < lo_iqr or x > hi_iqr)
    n_ext = sum(1 for x in data if x < lo_ext or x > hi_ext)
    n_z = sum(1 for x in data if sd > 0 and abs((x - mean) / sd) > 3)
    n_mad = sum(1 for x in data if mad > 0 and abs(x - med) / (1.4826 * mad) > 3.5)
    return {
        "n": len(data),
        "q1": q1, "q3": q3, "iqr": iqr, "median": med, "mean": mean, "sd": sd, "mad": mad,
        "bounds_iqr_1_5": [lo_iqr, hi_iqr],
        "bounds_iqr_3_0": [lo_ext, hi_ext],
        "n_outlier_iqr_1_5": n_iqr,
        "n_extreme_iqr_3_0": n_ext,
        "n_outlier_z3": n_z,
        "n_outlier_mad_3_5": n_mad,
        "agreement": ("三种判据一致" if n_iqr == n_z == n_mad else
                      "判据不完全一致（IQR=%d, z3=%d, MAD=%d），采用 IQR 为主判据" % (n_iqr, n_z, n_mad)),
    }


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] * (1 - (pos - lo)) + sorted_vals[hi] * (pos - lo)


def infer_roles(df, dictionary: dict, hints: dict) -> dict:
    """推断列角色：分组列 / 结果列 / ID 列 / 时间列 / 数值列 / 分类列。"""
    roles = {"group_column": "", "group_reason": "", "outcome_columns": [], "outcome_reason": "",
             "id_columns": [], "numeric_columns": [], "categorical_columns": [],
             "datetime_columns": [], "text_columns": [], "boolean_columns": [], "empty_columns": [],
             "constant_columns": [], "high_cardinality_columns": [], "unit_candidates": {}}
    n = len(df)
    numeric_cols, cat_cols, dt_cols, text_cols, bool_cols, empty_cols = [], [], [], [], [], []
    profiles = {}
    for c in df.columns:
        series = df[c]
        meta = {}
        if isinstance(dictionary, dict) and str(c) in dictionary:
            meta = dictionary[str(c)] if isinstance(dictionary[str(c)], dict) else {"description": str(dictionary[str(c)])}
        it = infer_type(series)
        profiles[str(c)] = it
        if it["type"] in ("integer", "float"):
            numeric_cols.append(str(c))
        elif it["type"] == "datetime":
            dt_cols.append(str(c))
        elif it["type"] == "boolean":
            bool_cols.append(str(c))
        elif it["type"] == "categorical":
            cat_cols.append(str(c))
        elif it["type"] == "empty":
            empty_cols.append(str(c))
        else:
            text_cols.append(str(c))
        nunique = int(series.nunique(dropna=True))
        nonnull = int(series.notna().sum())
        if nonnull > 0 and nunique == 1:
            roles["constant_columns"].append(str(c))
        if nunique > max(50, n * 0.5) and it["type"] in ("categorical", "text"):
            roles["high_cardinality_columns"].append(str(c))
        if ID_HINT.search(str(c)) or (n > 20 and nunique == nonnull and nunique > 0.9 * n and it["type"] in ("integer", "text")):
            roles["id_columns"].append(str(c))

    roles["numeric_columns"] = numeric_cols
    roles["categorical_columns"] = cat_cols
    roles["datetime_columns"] = dt_cols
    roles["text_columns"] = text_cols
    roles["boolean_columns"] = bool_cols
    roles["empty_columns"] = empty_cols

    # ---- 分组列：显式 hint > 低基数列名匹配 > 唯一值 2..12 的分类列
    if hints.get("group_column") and hints["group_column"] in df.columns:
        roles["group_column"] = hints["group_column"]
        roles["group_reason"] = "来自 case.json/task 显式提示（%s）" % ("; ".join(hints.get("basis") or []))
    else:
        scored = []
        for c in cat_cols + bool_cols:
            nun = df[c].nunique(dropna=True)
            if 2 <= nun <= 12:
                score = 0.0
                if GROUP_HINT.search(str(c)):
                    score += 3.0
                if 2 <= nun <= 5:
                    score += 1.5
                score += (1.0 - nun / max(13, n))
                if str(c) in roles["id_columns"]:
                    score -= 5
                scored.append((score, str(c), nun))
        scored.sort(reverse=True)
        if scored:
            roles["group_column"] = scored[0][1]
            roles["group_reason"] = "自动推断：低基数分类列中得分最高（唯一值=%d，候选=%s）" % (
                scored[0][2], [s[1] for s in scored[:3]])

    # ---- 结果列：显式 hint > 数值列（排除 ID、常数、时间）
    explicit = [c for c in hints.get("outcome_columns") or [] if c in df.columns]
    if explicit:
        roles["outcome_columns"] = explicit
        roles["outcome_reason"] = "来自 case.json 显式指标列"
    else:
        cand = [c for c in numeric_cols if c not in roles["id_columns"] and c not in roles["constant_columns"]]
        roles["outcome_columns"] = cand
        roles["outcome_reason"] = ("自动推断：全部非常数数值列（%d 个）作为候选结果变量" % len(cand)) if cand else "未找到数值列"

    # ---- 单位候选
    for c in numeric_cols:
        vals = [v for v in (_to_float(x) for x in df[c].head(800).tolist()) if v is not None]
        meta = dictionary.get(str(c), {}) if isinstance(dictionary, dict) else {}
        roles["unit_candidates"][str(c)] = guess_unit(str(c), meta, vals)
    return roles


def build_profile(df, table_name: str, dictionary: dict, hints: dict) -> dict:
    """生成完整字段画像（含每列的统计摘要与异常候选）。"""
    import pandas as pd

    roles = infer_roles(df, dictionary, hints)
    columns = {}
    for c in df.columns:
        s = df[c]
        typ = infer_type(s)
        entry = {
            "name": str(c),
            "dtype": str(s.dtype),
            "inferred_type": typ["type"],
            "inference_evidence": typ["evidence"],
            "n_rows": int(len(s)),
            "n_nonnull": int(s.notna().sum()),
            "n_missing": int(s.isna().sum()),
            "missing_rate": round(float(s.isna().mean()) if len(s) else 0.0, 6),
            "n_unique": int(s.nunique(dropna=True)),
            "role": _role_of(str(c), roles),
        }
        if typ["type"] in ("integer", "float"):
            vals = [v for v in (_to_float(x) for x in s.dropna().tolist()) if v is not None]
            if vals:
                entry["numeric_summary"] = {
                    "min": min(vals), "max": max(vals),
                    "mean": round(sum(vals) / len(vals), 6),
                    "median": _quantile(sorted(vals), 0.5),
                    "q1": _quantile(sorted(vals), 0.25),
                    "q3": _quantile(sorted(vals), 0.75),
                    "sd": round(math.sqrt(sum((v - sum(vals) / len(vals)) ** 2 for v in vals) / (len(vals) - 1)), 6)
                    if len(vals) > 1 else None,
                    "n_parsed": len(vals),
                    "n_unparsed_nonnull": int(s.notna().sum()) - len(vals),
                }
                entry["outlier_candidates"] = outlier_candidates(vals)
                entry["unit_candidate"] = roles["unit_candidates"].get(str(c))
        else:
            vc = s.astype(str).value_counts(dropna=True).head(8)
            entry["top_values"] = [{"value": str(k), "count": int(v)} for k, v in vc.items()]
        columns[str(c)] = entry

    return {
        "table": table_name,
        "n_rows": int(df.shape[0]),
        "n_cols": int(df.shape[1]),
        "columns": columns,
        "roles": roles,
        "warnings": _profile_warnings(df, roles),
    }


def _role_of(col: str, roles: dict) -> list[str]:
    out = []
    if roles["group_column"] == col:
        out.append("group")
    if col in roles["outcome_columns"]:
        out.append("outcome")
    if col in roles["id_columns"]:
        out.append("id")
    if col in roles["constant_columns"]:
        out.append("constant")
    if col in roles["empty_columns"]:
        out.append("empty")
    if not out:
        out.append("feature")
    return out


def _profile_warnings(df, roles: dict) -> list[str]:
    warns = []
    if df.shape[0] == 0:
        warns.append("表为空（0 行）：无法做统计推断。")
    if df.shape[1] == 0:
        warns.append("表没有列：请检查分隔符或文件是否损坏。")
    for c in roles["constant_columns"]:
        warns.append("列 %r 为常量（唯一值=1），不参与相关/回归类分析。" % c)
    if roles["high_cardinality_columns"]:
        warns.append("高基数列 %s：如作为分组变量会产生过多组，已排除在分组候选之外。"
                     % roles["high_cardinality_columns"][:5])
    if not roles["numeric_columns"]:
        warns.append("没有可识别的数值列：描述统计与推断统计将跳过，仅输出分类频数。")
    return warns


def run(load_payload: dict, frames: dict, out_dir: str, work_dir: str = "") -> dict:
    work = common.resolve_work(out_dir, work_dir)
    primary = load_payload.get("primary_table", "")
    df = frames.get(primary)
    result = {"stage": "profile", "status": "ok", "primary_table": primary, "profiles": {},
              "roles": {}, "uncertainty": [], "notes": []}
    if df is None:
        result["status"] = "failed"
        result["uncertainty"].append("没有主表可画像：上游导入阶段未得到任何可用数据表。")
        common.safe_write_json(os.path.join(work, "02_profile.json"), result)
        return result
    try:
        prof = build_profile(df, primary, load_payload.get("data_dictionary") or {},
                             load_payload.get("hints") or {})
    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"
        result["uncertainty"].append("字段画像失败：%s" % exc)
        common.safe_write_json(os.path.join(work, "02_profile.json"), result)
        return result
    result["profiles"][primary] = prof
    result["roles"] = prof["roles"]
    result["warnings"] = prof["warnings"]
    for name, f in frames.items():
        if name == primary or f is None:
            continue
        result["profiles"][name] = build_profile(f, name, load_payload.get("data_dictionary") or {},
                                                 load_payload.get("hints") or {})
    if not prof["roles"]["outcome_columns"]:
        result["uncertainty"].append("未能推断出结果变量：所有数值列均为常量或缺失。")
    if not prof["roles"]["group_column"]:
        result["notes"].append("未找到合适分组列：将只做单变量描述与相关分析，不做组间比较。")
    ok, msg = common.safe_write_json(os.path.join(work, "02_profile.json"), result)
    if not ok:
        result["uncertainty"].append("02_profile.json 写入失败：%s" % msg)
    common.log("profile_done", stage="profile", status=result["status"],
               rows=prof["n_rows"], cols=prof["n_cols"],
               group=prof["roles"]["group_column"], outcomes=len(prof["roles"]["outcome_columns"]))
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成字段画像（类型/缺失/唯一值/量纲/异常候选）")
    common.add_common_args(parser)
    args = parser.parse_args(argv)
    common.init_log(args.out, "profile_schema")
    try:
        loaded = load_data_run(args.case, args.out, args.work, args.task)
    except Exception as exc:  # noqa: BLE001
        common.log("profile_fatal", level="error", detail=str(exc))
        print(json.dumps(common.summarize_exit("profile", "failed", {"error": str(exc)}), ensure_ascii=False))
        return 2
    res = run(loaded["report"], loaded["frames"], args.out, args.work)
    print(json.dumps(common.summarize_exit("profile", res["status"], {
        "primary_table": res["primary_table"],
        "columns": len(res.get("roles", {}).get("numeric_columns", [])) +
                   len(res.get("roles", {}).get("categorical_columns", [])),
        "group_column": res.get("roles", {}).get("group_column"),
        "outcome_columns": res.get("roles", {}).get("outcome_columns"),
    }), ensure_ascii=False))
    return 0 if res["status"] == "ok" else 1


def load_data_run(case_path, out_dir, work_dir, task_path):
    import load_data

    return load_data.run(case_path, out_dir, work_dir, task_path=task_path)


if __name__ == "__main__":
    sys.exit(main())
