# -*- coding: utf-8 -*-
"""check_design.py - audit the data and detect the study design.

Two responsibilities, deliberately separated:

1. **Quality audit** (``audit_quality``): duplicate records, missing values,
   outliers, zero-variance and id-like columns.  Every rule is logged with the
   number of affected rows; nothing is modified silently.
2. **Design detection** (``infer_design``): is this a two/multi-group comparison,
   a paired comparison, or a correlation problem?  Which column is the outcome,
   which is the grouping factor, and what is the evidence for that choice?

``resolve_analysis_frame`` applies the (logged) cleaning rules and returns the
frame used for inference, plus the raw frame kept for sensitivity analysis.

The design object is the only input ``test_assumptions.py`` needs besides data.

CLI:
    python scripts/check_design.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from load_data import load_case_data  # noqa: E402

GROUP_HINT_RE = re.compile(
    r"(group|class|species|treatment|condition|category|label|type|sex|gender|site|"
    r"batch|cohort|arm|dose|level|grade|cluster|region|variety|"
    r"分组|组别|类别|类型|处理|性别|产地|等级|品种|组)", re.IGNORECASE)
ID_HINT_RE = re.compile(r"(^|_)(id|index|idx|no|code|编号|序号|样本号)($|_)", re.IGNORECASE)
OUTCOME_HINT_RE = re.compile(
    r"(strength|score|value|measure|result|response|outcome|yield|concentration|"
    r"time|duration|latency|event|age|weight|height|rate|ratio|"
    r"质量|强度|得分|数值|测量|结果|响应|产量|浓度|含量|时间|时长|潜伏|年龄|体重|"
    r"身高|速率|比率)", re.IGNORECASE)

PAIR_PRE_RE = re.compile(r"(pre|before|baseline|day0|week0|基线|治疗前|干预前|前)", re.IGNORECASE)
PAIR_POST_RE = re.compile(r"(post|after|followup|follow_up|day7|week4|随访|治疗后|干预后|后)",
                          re.IGNORECASE)
GROUP_TASK_RE = re.compile(
    r"(组间|组别|各组|比较|差异|是否不同|between[- ]group|compar|differ|group)"
    r"|(\bt[- ]?test\b)|(anova)|(kruskal)", re.IGNORECASE)
CORR_TASK_RE = re.compile(
    r"(相关|关联|关系|影响|预测|correlat|associat|relationship|relate|predict)", re.IGNORECASE)
PAIRED_TASK_RE = re.compile(
    r"(配对|paired|前后|before[- ]after|重复测量|pre[- ]?post|干预前后)", re.IGNORECASE)


def _fmt(v, digits=4):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return round(f, digits)


def audit_quality(df, meta):
    """Audit duplicates / missingness / outliers / degenerate columns."""
    notes, unc = [], []
    n = len(df)
    n_cols = df.shape[1]
    # --- duplicate rows (exact, on all original columns) ---
    dup_mask = df.duplicated(keep="first")
    n_dup = int(dup_mask.sum())
    dup_groups = int(df.duplicated(keep=False).sum())
    if n_dup:
        notes.append("检出完全重复记录 %d 行（涉及 %d 行），分析时按 keep='first' 去重，"
                     "原始数据保留快照用于敏感性分析。" % (n_dup, dup_groups))
        if n_dup / n > 0.2:
            unc.append("重复记录占比 %.1f%% 偏高，去重可能改变总体分布，已同时给出未去重结果的"
                       "敏感性对照。" % (100.0 * n_dup / n))
    # --- missingness ---
    missing = {}
    for col in df.columns:
        miss = int(df[col].isna().sum())
        missing[str(col)] = {"n_missing": miss,
                             "rate": round(miss / n, 6) if n else None}
    worst = max(missing.items(), key=lambda kv: kv[1]["n_missing"]) if missing else (None, {"rate": 0})
    if worst[0] and worst[1]["n_missing"]:
        notes.append("缺失值最多的列 %r：%d/%d（%.1f%%）。未做任何填补，"
                     "推断前对涉及变量按行删除并在结果中报告删除行数。"
                     % (worst[0], worst[1]["n_missing"], n,
                        100.0 * worst[1]["rate"]))
    # --- degenerate / id-like columns ---
    zero_var, id_like, non_numeric_numericish = [], [], []
    for col in df.columns:
        s = df[col]
        if s.notna().sum() == 0:
            zero_var.append(str(col))
            continue
        if s.nunique(dropna=True) == 1:
            zero_var.append(str(col))
        if ID_HINT_RE.search(str(col)):
            id_like.append(str(col))
        if s.dtype == object:
            conv = pd.to_numeric(s.astype(str).str.strip(), errors="coerce")
            if s.notna().sum() and conv.notna().sum() >= 0.9 * s.notna().sum():
                non_numeric_numericish.append(str(col))
    if zero_var:
        notes.append("常数列（方差为 0，不能用于推断）：%s。" % zero_var[:10])
    if non_numeric_numericish:
        unc.append("列 %s 以文本形式存储但可解析为数值，已尝试转换；请核对原始单位。"
                   % non_numeric_numericish[:10])
    # --- outliers per numeric column (IQR and modified z-score) ---
    outliers = {}
    for col in df.columns:
        if not pd.api.types.is_numeric_dtype(df[col]):
            continue
        v = pd.to_numeric(df[col], errors="coerce").dropna().to_numpy(dtype=float)
        if v.size < 8:
            continue
        q1, q3 = np.quantile(v, [0.25, 0.75])
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        n_iqr = int(np.sum((v < lo) | (v > hi)))
        med = np.median(v)
        mad = np.median(np.abs(v - med))
        if mad > 0:
            mz = 0.6745 * (v - med) / mad
            n_mz = int(np.sum(np.abs(mz) > 3.5))
        else:
            mz = np.zeros_like(v)
            n_mz = 0
        if n_iqr or n_mz:
            outliers[str(col)] = {
                "n_by_iqr_1.5": n_iqr,
                "n_by_modified_z_3.5": n_mz,
                "iqr_fences": [round(float(lo), 6), round(float(hi), 6)],
                "note": "仅标记，不删除；均值对异常值敏感，另给中位数与截尾均值",
            }
    if outliers:
        notes.append("异常值仅标记未删除：%s。"
                     % ", ".join("%s(IQR=%d)" % (k, v["n_by_iqr_1.5"])
                                 for k, v in list(outliers.items())[:6]))
    return {
        "n_rows_raw": int(n),
        "n_cols_raw": int(n_cols),
        "duplicates": {"n_exact_duplicate_rows": n_dup,
                       "n_rows_involved": dup_groups,
                       "rule": "完全重复行按 keep='first' 去重；原始数值另存快照"},
        "missing": missing,
        "all_missing_columns": [c for c, v in missing.items() if v["rate"] == 1.0],
        "zero_variance_columns": zero_var,
        "id_like_columns": id_like,
        "numeric_text_columns": non_numeric_numericish,
        "outliers": outliers,
        "notes": notes,
        "uncertainty": unc,
    }


def _task_kind(task_text):
    t = task_text or ""
    group_hits = len(GROUP_TASK_RE.findall(t))
    corr_hits = len(CORR_TASK_RE.findall(t))
    paired = bool(PAIRED_TASK_RE.search(t))
    if group_hits == 0 and corr_hits == 0:
        return "auto", group_hits, corr_hits, paired
    if corr_hits > group_hits:
        return "correlation", group_hits, corr_hits, paired
    return "group_comparison", group_hits, corr_hits, paired


def _mentioned(text, token):
    if not token:
        return False
    t = (text or "").lower()
    tok = str(token).lower()
    variants = {tok, tok.replace("_", " "), tok.replace(" ", "_")}
    return any(v and v in t for v in variants)


def _numeric_candidates(df, quality):
    res = []
    n = len(df)
    for col in df.columns:
        s = df[col]
        if not pd.api.types.is_numeric_dtype(s):
            continue
        v = s.dropna().to_numpy(dtype=float)
        if v.size < 3:
            continue
        if np.nanstd(v, ddof=1) <= 0:
            continue
        res.append(str(col))
    return res


def _group_candidates(df, meta, task_text, outcome=None):
    n = len(df)
    cands = []
    for col in df.columns:
        name = str(col)
        if outcome is not None and name == outcome:
            continue
        s = df[col]
        if s.notna().sum() < 4:
            continue
        nun = int(s.nunique(dropna=True))
        if not (2 <= nun <= 15):
            continue
        is_num = pd.api.types.is_numeric_dtype(s)
        integral = False
        if is_num:
            v = s.dropna().to_numpy(dtype=float)
            integral = bool(np.allclose(v, np.round(v)))
            if nun > 8:
                continue
        if ID_HINT_RE.search(name):
            continue
        counts = s.value_counts(dropna=True)
        if len(counts) < 2 or counts.min() < 2:
            continue
        score = 6.0 if is_num else 10.0
        if 2 <= nun <= 5:
            score += 2.0
        if GROUP_HINT_RE.search(name):
            score += 3.0
        if _mentioned(task_text, name):
            score += 6.0
        for level in list(counts.index)[:8]:
            if _mentioned(task_text, level):
                score += 4.0
                break
        max_share = counts.max() / counts.sum()
        if max_share > 0.85:
            score -= 4.0
        groups = {str(k): int(v) for k, v in counts.items()}
        cands.append({
            "column": name,
            "n_levels": nun,
            "level_counts": groups,
            "min_group_n": int(counts.min()),
            "score": round(score, 2),
            "evidence": {
                "numeric_column": bool(is_num),
                "integral_values": integral if is_num else False,
                "name_hint": bool(GROUP_HINT_RE.search(name)),
                "mentioned_in_task": _mentioned(task_text, name),
                "max_level_share": round(float(max_share), 4),
            },
        })
    cands.sort(key=lambda c: (-c["score"], c["n_levels"], -c["min_group_n"]))
    return cands


def _detect_pairing(df, task_text, group_cands):
    """Detect paired structure: long format with subject id + 2 conditions, or wide pre/post."""
    n = len(df)
    id_cols = [str(c) for c in df.columns
               if ID_HINT_RE.search(str(c)) and df[c].duplicated().any()]
    # wide format: pairs of numeric columns whose names differ by a pre/post token
    nums = [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    wide_pairs = []
    for a in nums:
        for b in nums:
            if a >= b:
                continue
            if PAIR_PRE_RE.search(a) and PAIR_POST_RE.search(b) and \
                    PAIR_PRE_RE.sub("", a).lower() == PAIR_POST_RE.sub("", b).lower():
                wide_pairs.append([a, b])
    if wide_pairs:
        return {"is_paired": True, "format": "wide",
                "pairs": wide_pairs,
                "reason": "列名含前后/基线词缀且去除词缀后同名：%s" % wide_pairs[:3],
                "task_mentions_pairing": bool(PAIRED_TASK_RE.search(task_text or ""))}
    # long format: id duplicated + a condition-like column with exactly 2 levels
    for icol in id_cols:
        counts = df[icol].value_counts()
        repeat_ids = counts[counts >= 2]
        if repeat_ids.empty:
            continue
        for cand in group_cands:
            cond = cand["column"]
            if cond == icol:
                continue
            sub = df[[icol, cond]].dropna()
            per_id = sub.groupby(icol)[cond].nunique()
            if len(per_id) >= 5 and float((per_id == 2).mean()) >= 0.9 and cand["n_levels"] == 2:
                levels = [str(v) for v in df[cond].dropna().unique()[:8]]
                prepost = (any(PAIR_PRE_RE.search(v) for v in levels)
                           and any(PAIR_POST_RE.search(v) for v in levels))
                return {"is_paired": True, "format": "long",
                        "id_column": icol, "condition_column": cond,
                        "n_pairs": int(len(per_id)),
                        "condition_levels": levels,
                        "condition_values_prepost": prepost,
                        "reason": "id 列 %r 存在重复且每个 id 对应 %r 的两个水平" % (icol, cond),
                        "task_mentions_pairing": bool(PAIRED_TASK_RE.search(task_text or ""))}
    return {"is_paired": False, "format": None, "pairs": [],
            "condition_values_prepost": False,
            "reason": "未发现重复 id 或前后配对列",
            "task_mentions_pairing": bool(PAIRED_TASK_RE.search(task_text or ""))}


def infer_design(df, meta, quality):
    """Infer design type, outcome and grouping column with recorded evidence."""
    task_text = meta.get("task_text") or ""
    notes, unc = [], []
    numeric_cols = _numeric_candidates(df, quality)
    task_kind, group_hits, corr_hits, paired_hint = _task_kind(task_text)
    notes.append("任务文本关键词：组间/比较类 %d 次，相关/关联类 %d 次，配对提示=%s；"
                 "初判任务类型=%s。" % (group_hits, corr_hits, paired_hint, task_kind))

    # --- outcome selection (before group selection so it can be excluded) ---
    if not numeric_cols:
        raise ValueError("数据中没有可分析的数值列（连续变量），无法进行均值推断。")
    scored = []
    for col in numeric_cols:
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        v = s.to_numpy(dtype=float)
        score = 0.0
        if _mentioned(task_text, col):
            score += 8.0
        if OUTCOME_HINT_RE.search(str(col)):
            score += 2.0
        if int(pd.Series(v).nunique()) > max(5, 0.5 * v.size):
            score += 1.0
        scored.append({"column": col, "score": score,
                       "n": int(v.size), "mean": float(np.mean(v)),
                       "sd": float(np.std(v, ddof=1)) if v.size > 1 else None,
                       "mentions_task": _mentioned(task_text, col)})
    scored.sort(key=lambda c: (-c["score"], -c["n"]))
    outcome = scored[0]["column"]
    if scored[0]["score"] == 0:
        notes.append("任务文本未点明目标变量，按数值列的完整性与方差自动选择 %r（可调整）。"
                     % outcome)

    group_cands = _group_candidates(df, meta, task_text, outcome=outcome)
    pairing = _detect_pairing(df, task_text, group_cands)
    design = {
        "design_type": None,
        "task_kind": task_kind,
        "outcome_column": outcome,
        "outcome_candidates": scored,
        "group_column": None,
        "group_levels": [],
        "group_sizes": {},
        "n_groups": 0,
        "group_candidates": group_cands,
        "grouping_evidence": None,
        "paired": pairing,
        "analysis_variables": [outcome],
        "dropped_rows_for_design": 0,
        "notes": notes,
        "uncertainty": unc,
    }

    want_groups = task_kind in ("group_comparison", "auto")
    if want_groups and group_cands:
        best = group_cands[0]
        design["group_column"] = best["column"]
        design["group_levels"] = list(best["level_counts"].keys())
        design["group_sizes"] = best["level_counts"]
        design["n_groups"] = best["n_levels"]
        design["grouping_evidence"] = {
            "source": "numeric_low_cardinality" if best["evidence"]["numeric_column"]
                      else "categorical_column",
            "score": best["score"],
            "evidence": best["evidence"],
            "alternatives": group_cands[1:4],
        }
        if best["evidence"]["numeric_column"] and not best["evidence"]["name_hint"]:
            unc.append("分组变量 %r 是取值较少的数值列，已按原值当作组别处理；"
                       "请确认其语义（是否为实验条件而非测量结果）。" % best["column"])
        pairing_strong = bool(
            pairing.get("is_paired") and (
                pairing.get("format") == "wide"
                or pairing.get("condition_values_prepost")
                or pairing.get("task_mentions_pairing")
            )
        )
        pairing["confirmed"] = pairing_strong
        if pairing.get("is_paired") and not pairing_strong:
            pairing["is_paired"] = False
            unc.append("数据存在重复 id/两水平结构，疑似配对，但任务未声明配对、条件值也不含"
                       "前后语义：按独立样本处理。若确为配对设计，请改用配对方法重跑。")
            notes.append("配对结构未确认，按独立组处理（见 uncertainty）。")
        if pairing_strong:
            design["design_type"] = "paired_two_conditions"
            design["analysis_variables"] = [outcome]
            if pairing.get("condition_column") and pairing["condition_column"] != best["column"]:
                design["group_column"] = pairing["condition_column"]
                sc = df[pairing["condition_column"]].value_counts(dropna=True)
                design["group_levels"] = [str(k) for k in sc.index]
                design["group_sizes"] = {str(k): int(v) for k, v in sc.items()}
                design["n_groups"] = int(len(sc))
        elif best["n_levels"] == 2:
            design["design_type"] = "two_groups_independent"
        else:
            design["design_type"] = "multi_group_independent"
    elif task_kind == "correlation" or not group_cands:
        design["design_type"] = "correlation"
        design["task_kind"] = "correlation" if task_kind == "correlation" else "auto"
    else:
        design["design_type"] = "descriptive_only"

    if design["design_type"] == "correlation":
        # pick the strongest numeric partner for the outcome as the predictor
        best_pred, best_val = None, 0.0
        for col in numeric_cols:
            if col == outcome:
                continue
            pair = df[[outcome, col]].dropna()
            if len(pair) < 4:
                continue
            r = float(np.corrcoef(pair[outcome].to_numpy(dtype=float),
                                  pair[col].to_numpy(dtype=float))[0, 1])
            score = abs(r) + (4.0 if _mentioned(task_text, col) else 0.0)
            if score > best_val:
                best_val, best_pred = score, col
        design["predictor_columns"] = [c for c in numeric_cols if c != outcome]
        design["predictor_column"] = best_pred
        if best_pred:
            design["analysis_variables"] = [outcome, best_pred]
            notes.append("相关性分析：目标=%r，主要预测变量=%r（按任务提及与 |r| 最大选择）。"
                         % (outcome, best_pred))
        else:
            unc.append("没有第二个数值变量可用于相关分析。")
            design["design_type"] = "descriptive_only"

    # completeness warning for the variables the design will actually use
    for var in [v for v in (design.get("outcome_column"),
                            design.get("predictor_column")) if v]:
        s = df[var]
        rate = float(s.isna().mean()) if len(df) else 0.0
        if rate > 0.5:
            unc.append("变量 %r 的缺失率为 %.1f%%（>50%%），推断前将删除大量行，"
                       "剩余样本可能不代表原总体。" % (var, 100.0 * rate))

    if design["design_type"] == "two_groups_independent" and design["group_column"] is None:
        design["design_type"] = "descriptive_only"

    # dataset-level hints from the payload (e.g. known UCI snapshots)
    source = meta.get("source") or {}
    if source.get("table"):
        notes.append("数据来自 SQLite 表 %r。" % source["table"])
    return design


def resolve_analysis_frame(df, meta, quality, design):
    """Apply logged cleaning rules; return (analysis_df, info)."""
    log = []
    unc = []
    work = df.copy()
    dropped = []
    # 1) exact duplicate rows
    n_dup = quality["duplicates"]["n_exact_duplicate_rows"]
    if n_dup:
        before = len(work)
        work = work.drop_duplicates(keep="first").reset_index(drop=True)
        log.append({"step": "drop_exact_duplicates", "rule": "所有列完全相同的行保留首行",
                    "rows_before": before, "rows_after": len(work),
                    "rows_affected": before - len(work)})
        dropped.append(before - len(work))
    # 2) listwise deletion on the variables that the analysis actually uses
    vars_used = []
    if design.get("group_column"):
        vars_used.append(design["group_column"])
    if design.get("paired", {}).get("id_column"):
        vars_used.append(design["paired"]["id_column"])
    if design.get("paired", {}).get("condition_column"):
        vars_used.append(design["paired"]["condition_column"])
    if design.get("outcome_column"):
        vars_used.append(design["outcome_column"])
    if design.get("predictor_column"):
        vars_used.append(design["predictor_column"])
    vars_used = [v for v in dict.fromkeys(vars_used) if v in work.columns]
    before = len(work)
    if vars_used:
        work = work.dropna(subset=vars_used).reset_index(drop=True)
        removed = before - len(work)
        if removed:
            log.append({"step": "listwise_deletion", "rule": "在分析变量上整行删除（不填补）",
                        "columns": vars_used, "rows_before": before,
                        "rows_after": len(work), "rows_affected": removed})
            dropped.append(removed)
        miss_rate = removed / before if before else 0.0
        if miss_rate > 0.5:
            unc.append("分析变量 %s 的缺失导致删除 %.1f%% 的行，剩余样本可能不代表原总体。"
                       % (vars_used, 100.0 * miss_rate))
        elif removed:
            unc.append("因分析变量 %s 缺失删除 %d 行（%.1f%%）；原始行数 %d。"
                       % (vars_used, removed, 100.0 * miss_rate, before))
    # 3) cast grouping/factor columns to str, ensure >=2 usable levels
    if design.get("group_column") and design["group_column"] in work.columns:
        col = design["group_column"]
        work[col] = work[col].astype(str).where(work[col].notna())
        counts = work[col].value_counts()
        counts = counts[counts >= 1]
        if len(counts) < 2:
            unc.append("分组变量 %r 在清洗后只剩 %d 个水平，无法做组间比较。"
                       % (col, len(counts)))
        design = dict(design)
        design["group_levels"] = [str(k) for k in counts.index]
        design["group_sizes"] = {str(k): int(v) for k, v in counts.items()}
        design["n_groups"] = int(len(counts))
        # drop singleton levels only if they cannot contribute to any test
        if len(counts) >= 3:
            singleton = counts[counts < 2]
            if len(singleton):
                unc.append("组 %s 只有 1 个观测，无法估计组内方差；已在检验前剔除并记录。"
                           % list(singleton.index))
                work = work[~work[col].isin(singleton.index)].reset_index(drop=True)
                log.append({"step": "drop_singleton_levels", "columns": [col],
                            "levels": [str(x) for x in singleton.index],
                            "rows_affected": int(singleton.sum())})
                counts = work[col].value_counts()
                design["group_levels"] = [str(k) for k in counts.index]
                design["group_sizes"] = {str(k): int(v) for k, v in counts.items()}
                design["n_groups"] = int(len(counts))
    return work, {"cleaning_log": log, "rows_dropped_total": int(sum(dropped)),
                  "analysis_n": int(len(work)), "variables_used": vars_used,
                  "uncertainty": unc, "design": design}


def group_arrays(df, design):
    """Return (levels, arrays) for the grouping design, empty arrays dropped."""
    col = design.get("group_column")
    out = design.get("outcome_column")
    if not col or not out or col not in df.columns or out not in df.columns:
        return [], []
    levels = []
    arrays = []
    for level in design.get("group_levels") or []:
        sub = df.loc[df[col].astype(str) == str(level), out]
        arr = pd.to_numeric(sub, errors="coerce").dropna().to_numpy(dtype=float)
        if arr.size >= 1:
            levels.append(str(level))
            arrays.append(arr)
    return levels, arrays


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="数据质量核查与设计结构识别（独立/配对、组数、缺失、重复、异常）。")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--data", default=None)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    try:
        df, meta = load_case_data(args.case, args.data)
        quality = audit_quality(df, meta)
        design = infer_design(df, meta, quality)
        frame, info = resolve_analysis_frame(df, meta, quality, design)
        result = {"status": "ok", "case_id": meta["case_id"],
                  "quality": quality, "design": info["design"],
                  "cleaning": {k: v for k, v in info.items() if k != "design"}}
    except Exception as exc:
        result = {"status": "failed", "error": "%s: %s" % (type(exc).__name__, exc)}
        os.makedirs(args.out, exist_ok=True)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 2
    os.makedirs(args.out, exist_ok=True)
    json_path = args.json_out or os.path.join(args.out, "stage_design.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, default=str)
    result["json_out"] = json_path
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
