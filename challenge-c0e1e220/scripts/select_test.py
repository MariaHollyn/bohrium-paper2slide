# -*- coding: utf-8 -*-
"""select_test.py - turn assumption results into a defensible test choice, run it.

The decision logic lives in ``reference/test_selection_matrix.json``: this module
only evaluates the matrix conditions against the *actual* assumptions output.
If the matrix file cannot be read, a built-in minimal copy is used and the fallback
is recorded as uncertainty (the method choice itself is never silent).

Responsibilities
----------------
* ``choose_test(design, assumptions)`` -> plan (test, rationale, alternatives)
* ``run_test(frame, design, plan)``    -> test statistics (the "results table")
* ``run_posthoc(frame, design, plan)`` -> pairwise comparisons + Holm correction
* ``welch_anova(groups)``              -> Welch (1951) F test with corrected df

CLI:
    python scripts/select_test.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statkit as sk  # noqa: E402
from load_data import load_case_data  # noqa: E402
from check_design import (audit_quality, infer_design, resolve_analysis_frame,  # noqa: E402
                          group_arrays)
from test_assumptions import run_assumptions  # noqa: E402

DEFAULT_MATRIX_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reference", "test_selection_matrix.json")

FALLBACK_MATRIX = {
    "version": "builtin-0.1",
    "designs": {
        "two_groups_independent": {"rules": [
            {"requires": {"normality_ok": True, "equal_variance_ok": True},
             "test": "student_t"},
            {"requires": {"normality_ok": True}, "test": "welch_t"},
            {"requires": {}, "test": "mann_whitney"}]},
        "multi_group_independent": {"rules": [
            {"requires": {"normality_ok": True, "equal_variance_ok": True}, "test": "anova"},
            {"requires": {"normality_ok": True}, "test": "welch_anova"},
            {"requires": {}, "test": "kruskal"}]},
        "paired_two_conditions": {"rules": [
            {"requires": {"normality_ok": True}, "test": "paired_t"},
            {"requires": {}, "test": "wilcoxon"}]},
        "correlation": {"rules": [
            {"requires": {"normality_ok": True}, "test": "pearson"},
            {"requires": {}, "test": "spearman"}]},
    },
    "tests": {},
    "posthoc": {},
}


def load_matrix(path=None):
    path = path or DEFAULT_MATRIX_PATH
    try:
        with open(path, "r", encoding="utf-8") as fh:
            matrix = json.load(fh)
        return matrix, path, []
    except Exception as exc:
        return FALLBACK_MATRIX, path, [
            "决策矩阵 %s 无法读取（%s: %s），使用内置最小矩阵；方法选择理由仍写入结果。"
            % (path, type(exc).__name__, exc)
        ]


def _assumption_value(key, design, assumptions):
    """Map a condition key to a comparable value."""
    if key == "normality_ok":
        return assumptions.get("normality_ok")
    if key == "equal_variance_ok":
        return assumptions.get("equal_variance_ok")
    if key == "min_group_n_ge":
        return assumptions.get("min_group_n")
    if key == "min_group_n_le":
        return assumptions.get("min_group_n")
    if key == "n_groups_ge":
        return design.get("n_groups")
    if key == "n_pairs_ge":
        return assumptions.get("min_group_n")
    if key == "variance_ratio_le":
        var = assumptions.get("variance") or {}
        ratio = (var.get("variance_ratio") or {}).get("ratio")
        return ratio
    return None


def _rule_matches(requires, design, assumptions):
    for key, want in (requires or {}).items():
        got = _assumption_value(key, design, assumptions)
        if key.endswith("_ge"):
            if got is None or not (float(got) >= float(want)):
                return False
        elif key.endswith("_le"):
            if got is None or not (float(got) <= float(want)):
                return False
        else:
            if got is None:
                return False
            if got is not want:
                return False
    return True


def choose_test(design, assumptions, matrix_path=None, alpha=0.05):
    """Evaluate the matrix and return the plan (never raises for missing matrix)."""
    matrix, used_path, unc = load_matrix(matrix_path)
    design_key = design.get("design_type")
    block = (matrix.get("designs") or {}).get(design_key)
    if not block:
        return {"status": "failed",
                "error": "决策矩阵中没有设计类型 %r 的规则。" % design_key,
                "uncertainty": unc}
    tests_meta = matrix.get("tests") or {}
    posthoc_meta = matrix.get("posthoc") or {}
    chosen, rule_idx = None, None
    for idx, rule in enumerate(block.get("rules") or []):
        if _rule_matches(rule.get("requires"), design, assumptions):
            chosen, rule_idx = rule, idx
            break
    if chosen is None:
        return {"status": "failed",
                "error": "所有规则都不匹配（设计=%r），请检查假设结果字段。" % design_key,
                "uncertainty": unc}
    key = chosen["test"]
    meta = tests_meta.get(key) or {}
    ph = posthoc_meta.get(key) or {}
    n_groups = design.get("n_groups") or 0
    needs_posthoc = bool(ph.get("method") and ph.get("method") != "none")
    n_pairs = n_groups * (n_groups - 1) // 2 if needs_posthoc else 0
    # alternatives = remaining rules with their unmet conditions explained
    alternatives = []
    for idx, rule in enumerate(block.get("rules") or []):
        if idx == rule_idx:
            continue
        unmet = []
        for ckey, want in (rule.get("requires") or {}).items():
            got = _assumption_value(ckey, design, assumptions)
            unmet.append("%s（要求 %s，实际 %s）" % (ckey, want, got))
        alternatives.append({
            "test_key": rule.get("test"),
            "label": (tests_meta.get(rule.get("test")) or {}).get("label"),
            "why_not": "；".join(unmet) if unmet else "优先级更低",
        })
    plan = {
        "status": "ok",
        "matrix_version": matrix.get("version"),
        "matrix_path": used_path,
        "design_type": design_key,
        "test_key": key,
        "test_label": meta.get("label") or key,
        "family": meta.get("family") or "unknown",
        "rationale": [chosen.get("why") or "匹配决策矩阵规则 %d" % rule_idx],
        "rule_index": rule_idx,
        "requires": chosen.get("requires") or {},
        "assumes": meta.get("assumes") or [],
        "not_valid_when": meta.get("not_valid_when") or [],
        "effect_sizes": meta.get("effect_sizes") or [],
        "posthoc": {
            "needed": needs_posthoc,
            "method": ph.get("method"),
            "correction": ph.get("correction", "holm"),
            "n_pairs": n_pairs,
            "family_size_basis": "k*(k-1)/2 两两比较",
        },
        "alpha": alpha,
        "alternatives": alternatives,
        "assumptions_snapshot": {
            "normality_ok": assumptions.get("normality_ok"),
            "equal_variance_ok": assumptions.get("equal_variance_ok"),
            "min_group_n": assumptions.get("min_group_n"),
            "n_groups": n_groups,
            "variance_ratio": ((assumptions.get("variance") or {}).get("variance_ratio")
                               or {}).get("ratio"),
        },
        "uncertainty": unc,
    }
    if design_key in ("two_groups_independent",) and n_groups > 2:
        plan["uncertainty"].append("两样本设计却检出 %d 组：已按矩阵要求改走多组流程。" % n_groups)
    return plan


def welch_anova(groups):
    """Welch (1951) one-way ANOVA, robust to unequal variances."""
    arrs = [np.asarray(g, dtype=float) for g in groups if len(g) >= 2]
    k = len(arrs)
    if k < 2:
        return {"test": "Welch ANOVA", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires >=2 groups with n>=2"}
    ns = np.array([a.size for a in arrs], dtype=float)
    means = np.array([a.mean() for a in arrs], dtype=float)
    vars_ = np.array([np.var(a, ddof=1) for a in arrs], dtype=float)
    if np.any(vars_ <= 0):
        return {"test": "Welch ANOVA", "statistic": float("nan"),
                "p_value": float("nan"), "note": "at least one group has zero variance"}
    w = ns / vars_
    wsum = float(w.sum())
    grand = float(np.sum(w * means) / wsum)
    a_term = float(np.sum(w * (means - grand) ** 2)) / (k - 1)
    tmp = float(np.sum((1.0 - w / wsum) ** 2 / (ns - 1.0)))
    b_term = 1.0 + 2.0 * (k - 2.0) / (k * k - 1.0) * tmp
    f = a_term / b_term
    df1 = k - 1.0
    df2 = (k * k - 1.0) / (3.0 * tmp)
    ss_b = float(np.sum(ns * (means - float(np.concatenate(arrs).mean())) ** 2))
    ss_w = float(sum(np.sum((g - g.mean()) ** 2) for g in arrs))
    ss_t = ss_b + ss_w
    return {"test": "Welch ANOVA", "statistic": float(f),
            "p_value": float(sk.f_sf(f, df1, df2)),
            "df1": int(round(df1)), "df2": float(df2),
            "ss_between": ss_b, "ss_within": ss_w, "ss_total": ss_t,
            "weights": [float(v) for v in w],
            "backend": "scipy" if sk.HAS_SCIPY else "numpy-fallback"}


def _extract_groups(frame, design):
    levels, arrays = group_arrays(frame, design)
    return levels, arrays


def _extract_paired(frame, design):
    pairing = design.get("paired") or {}
    out = design.get("outcome_column")
    if pairing.get("format") == "long":
        icol, ccol = pairing["id_column"], pairing["condition_column"]
        wide = frame.pivot_table(index=icol, columns=ccol, values=out, aggfunc="mean")
        if wide.shape[1] < 2:
            return None, None, None
        cols = list(wide.columns)[:2]
        wide = wide[[cols[0], cols[1]]].dropna()
        return (wide[cols[0]].to_numpy(dtype=float),
                wide[cols[1]].to_numpy(dtype=float),
                [str(cols[0]), str(cols[1])])
    if pairing.get("format") == "wide" and pairing.get("pairs"):
        a, b = pairing["pairs"][0]
        sub = frame[[a, b]].dropna()
        return (sub[a].to_numpy(dtype=float), sub[b].to_numpy(dtype=float), [a, b])
    return None, None, None


def run_test(frame, design, plan, alpha=0.05):
    """Execute the planned test; returns a JSON-serialisable result dict."""
    key = plan.get("test_key")
    out = {"test_key": key, "alpha": alpha, "family": plan.get("family")}
    if key in ("student_t", "welch_t", "mann_whitney"):
        levels, arrays = _extract_groups(frame, design)
        if len(arrays) != 2:
            return {"status": "failed",
                    "error": "两样本检验需要恰好 2 组，实际 %d 组。" % len(arrays)}
        if key == "student_t":
            res = sk.ttest_ind(arrays[0], arrays[1], equal_var=True)
        elif key == "welch_t":
            res = sk.ttest_ind(arrays[0], arrays[1], equal_var=False)
        else:
            res = sk.mannwhitneyu(arrays[0], arrays[1])
        res.update({"group_labels": levels,
                    "group_n": [int(a.size) for a in arrays],
                    "group_means": [float(a.mean()) for a in arrays],
                    "group_medians": [float(np.median(a)) for a in arrays]})
        out.update(res)
    elif key in ("anova", "welch_anova", "kruskal"):
        levels, arrays = _extract_groups(frame, design)
        if len(arrays) < 3:
            return {"status": "failed",
                    "error": "多组检验需要 >=3 组，实际 %d 组。" % len(arrays)}
        if key == "anova":
            res = sk.f_oneway(arrays)
        elif key == "welch_anova":
            res = welch_anova(arrays)
        else:
            res = sk.kruskal(arrays)
        res.update({"group_labels": levels,
                    "group_n": [int(a.size) for a in arrays],
                    "group_means": [float(a.mean()) for a in arrays],
                    "group_medians": [float(np.median(a)) for a in arrays],
                    "group_sds": [float(np.std(a, ddof=1)) if a.size > 1 else None
                                  for a in arrays]})
        out.update(res)
    elif key in ("paired_t", "wilcoxon"):
        a, b, labels = _extract_paired(frame, design)
        if a is None:
            return {"status": "failed", "error": "无法从数据构造配对样本。"}
        if key == "paired_t":
            res = sk.ttest_rel(a, b)
        else:
            res = sk.wilcoxon_signed_rank(a, b)
        res.update({"pair_labels": labels, "n_pairs": int(a.size),
                    "mean_first": float(a.mean()), "mean_second": float(b.mean())})
        out.update(res)
    elif key in ("pearson", "spearman"):
        out_col = design.get("outcome_column")
        pred = design.get("predictor_column")
        if not pred or pred not in frame.columns:
            return {"status": "failed", "error": "相关性分析缺少预测变量列。"}
        sub = frame[[out_col, pred]].dropna()
        if key == "pearson":
            res = sk.pearsonr(sub[out_col], sub[pred])
        else:
            res = sk.spearmanr(sub[out_col], sub[pred])
        res["statistic"] = res.get("r", res.get("rho"))
        res.update({"variables": [out_col, pred], "n": int(len(sub)),
                    "x": out_col, "y": pred})
        out.update(res)
    else:
        return {"status": "failed", "error": "未知检验 %r。" % key}
    out["status"] = "ok"
    out.setdefault("backend", "scipy" if sk.HAS_SCIPY else "numpy-fallback")
    return out


def run_posthoc(frame, design, plan, alpha=0.05):
    """Pairwise comparisons after a global multi-group test, with correction."""
    ph = plan.get("posthoc") or {}
    if not ph.get("needed"):
        return {"performed": False,
                "reason": "两两比较不适用（检验仅涉及 2 组或为相关/配对设计）。"}
    levels, arrays = _extract_groups(frame, design)
    if len(arrays) < 3:
        return {"performed": False, "reason": "组数 <3，无需事后两两比较。"}
    pairs = list(itertools.combinations(range(len(arrays)), 2))
    if len(pairs) > 45:
        pairs = pairs[:45]
    family = plan.get("family")
    rows, p_raw = [], []
    for i, j in pairs:
        a, b = arrays[i], arrays[j]
        if family == "parametric":
            res = sk.ttest_ind(a, b, equal_var=(plan["test_key"] != "welch_anova"))
            effect = sk.cohen_d(a, b)
            eff_val = effect.get("value")
            eff_name = "Cohen's d"
        else:
            res = sk.mannwhitneyu(a, b)
            effect = sk.rank_biserial(a, b)
            eff_val = effect.get("value")
            eff_name = "rank-biserial r"
        p_raw.append(res.get("p_value", float("nan")))
        rows.append({
            "group_a": levels[i], "group_b": levels[j],
            "n_a": int(a.size), "n_b": int(b.size),
            "test": res.get("test"),
            "statistic": res.get("statistic", res.get("U1")),
            "p_value_raw": res.get("p_value"),
            "effect_name": eff_name,
            "effect_value": eff_val,
            "mean_a": float(a.mean()), "mean_b": float(b.mean()),
            "median_a": float(np.median(a)), "median_b": float(np.median(b)),
        })
    try:
        adj = sk.adjust_pvalues(p_raw, ph.get("correction", "holm"))
        adjusted = adj["adjusted"]
        corr_name = adj["method"]
    except ValueError as exc:
        adjusted, corr_name = list(p_raw), "none(%s)" % exc
        plan.setdefault("uncertainty", []).append(str(exc))
    for row, pa in zip(rows, adjusted):
        row["p_value_adjusted"] = pa
        row["significant_after_correction"] = bool(
            pa is not None and np.isfinite(pa) and pa < alpha)
    n_sig = int(sum(1 for r in rows if r["significant_after_correction"]))
    return {"performed": True,
            "method": ph.get("method"),
            "correction": corr_name,
            "family_size": len(rows),
            "alpha": alpha,
            "n_pairs": len(rows),
            "n_significant": n_sig,
            "note": "两两比较的 p 值已按 %s 校正；未校正的 p 值仅作参考。" % corr_name,
            "pairs": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="按设计结构与假设检验结果选择检验方法并执行（含事后多重比较校正）。")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--data", default=None)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--matrix", default=None, help="决策矩阵 JSON 路径")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    try:
        df, meta = load_case_data(args.case, args.data)
        quality = audit_quality(df, meta)
        design = infer_design(df, meta, quality)
        frame, info = resolve_analysis_frame(df, meta, quality, design)
        assumptions = run_assumptions(frame, info["design"], alpha=args.alpha)
        plan = choose_test(info["design"], assumptions, args.matrix, args.alpha)
        if plan.get("status") != "ok":
            result = {"status": "failed", "case_id": meta["case_id"], "plan": plan}
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return 2
        test = run_test(frame, info["design"], plan, args.alpha)
        posthoc = run_posthoc(frame, info["design"], plan, args.alpha) \
            if test.get("status") == "ok" else {"performed": False}
        result = {"status": "ok" if test.get("status") == "ok" else "failed",
                  "case_id": meta["case_id"], "design": info["design"],
                  "assumptions": assumptions, "plan": plan,
                  "test_result": test, "posthoc": posthoc}
    except Exception as exc:
        result = {"status": "failed", "error": "%s: %s" % (type(exc).__name__, exc)}
        os.makedirs(args.out, exist_ok=True)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 2
    os.makedirs(args.out, exist_ok=True)
    json_path = args.json_out or os.path.join(args.out, "stage_test.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, default=str)
    result["json_out"] = json_path
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
