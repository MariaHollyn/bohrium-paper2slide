# -*- coding: utf-8 -*-
"""test_assumptions.py - run the assumption checks that gate method selection.

Rules encoded here (and referenced by ``reference/test_selection_matrix.json``):

* Independent groups: normality of the outcome **within each group**
  (Shapiro-Wilk, or the documented fallback), homogeneity of variance
  (Levene/Brown-Forsythe; Bartlett reported as a sensitivity), variance ratio,
  minimum group size, zero-variance groups.
* Paired designs: normality of the **paired differences** (the quantity the
  paired t-test assumes), plus per-condition normality for reporting.
* Correlation: normality of both variables (for the Pearson/Fisher-z interval),
  linearity proxy through the rank correlation gap.

Nothing is "passed" silently: every unknown is an explicit ``None`` with a note,
and ``select_test.py`` treats ``None`` as "cannot assume" (nonparametric route).

CLI:
    python scripts/test_assumptions.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statkit as sk  # noqa: E402
from load_data import load_case_data  # noqa: E402
from check_design import (audit_quality, infer_design, resolve_analysis_frame,  # noqa: E402
                          group_arrays)

ALPHA = 0.05
MIN_N_FOR_NORMALITY = 4


def _per_group_normality(df, design):
    levels, arrays = group_arrays(df, design)
    per_group = {}
    issues = []
    for level, arr in zip(levels, arrays):
        bundle = sk.normality_bundle(arr, ALPHA)
        per_group[level] = bundle
        if bundle["n"] < MIN_N_FOR_NORMALITY:
            issues.append("组 %r 只有 n=%d，正态性检验不可靠。" % (level, bundle["n"]))
        flag = bundle["normal_at_alpha"]
        if flag is False:
            issues.append("组 %r 的正态性检验在 α=%.2f 下被拒绝（p=%s）。"
                          % (level, ALPHA,
                             _fmt(bundle["test"].get("p_value"))))
        if flag is None:
            issues.append("组 %r 的正态性无法判定（检验不可用），按不能假设正态处理。"
                          % level)
    flags = [b["normal_at_alpha"] for b in per_group.values()]
    if not flags:
        normality_ok = None
    elif any(f is False or f is None for f in flags):
        normality_ok = False
    else:
        normality_ok = True
    return per_group, levels, arrays, normality_ok, issues


def _variance_checks(levels, arrays):
    issues, unc = [], []
    levene = sk.levene(arrays, center="median")
    bartlett = sk.bartlett(arrays) if len(arrays) >= 2 else {"p_value": float("nan")}
    ratio = sk.variance_ratio(arrays)
    ok = None
    if len(arrays) >= 2:
        p_lev = levene.get("p_value", float("nan"))
        if np.isfinite(p_lev):
            ok = bool(p_lev > ALPHA)
            if not ok:
                issues.append("Levene/Brown-Forsythe 检验拒绝方差齐性（p=%.4g），"
                              "方差不齐，参数检验需用 Welch 校正或改非参数。" % p_lev)
        else:
            issues.append("方差齐性检验不可用（%s），按方差不齐处理。"
                          % levene.get("note", "未知原因"))
        vr = ratio.get("ratio")
        if vr is not None and np.isfinite(vr) and vr > 4.0:
            unc.append("最大/最小方差比达 %.2f（>4），即使 Levene 未拒绝也应谨慎，"
                       "小样本下方差检验功效低。" % vr)
            if ok:
                issues.append("Levene 未拒绝但方差比 %.2f 偏大，采用 Welch 校正更稳妥。" % vr)
        for level, arr in zip(levels, arrays):
            v = float(np.var(arr, ddof=1)) if arr.size > 1 else 0.0
            if v <= 0:
                issues.append("组 %r 的方差为 0（所有观测相同），参数检验不可用。" % level)
    return {
        "levene_brown_forsythe": levene,
        "bartlett_sensitivity": bartlett,
        "variance_ratio": ratio,
        "equal_variance_ok": ok,
        "issues": issues,
        "uncertainty": unc,
    }


def _fmt(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "NA"
    return "NA" if not np.isfinite(f) else "%.4g" % f


def _paired_normality(df, design):
    pairing = design.get("paired") or {}
    out = design.get("outcome_column")
    issues, unc = [], []
    if pairing.get("format") == "long":
        icol, ccol = pairing["id_column"], pairing["condition_column"]
        wide = df.pivot_table(index=icol, columns=ccol, values=out, aggfunc="mean")
        if wide.shape[1] < 2:
            return None, {"issues": ["配对结构无法转换为宽表（条件不足 2 列）。"]}
        cols = list(wide.columns)[:2]
        diffs = (wide[cols[0]] - wide[cols[1]]).dropna().to_numpy(dtype=float)
        per_cond = {str(c): sk.normality_bundle(wide[c].dropna().to_numpy(dtype=float), ALPHA)
                    for c in cols}
        label = "differences[%s - %s]" % (cols[0], cols[1])
    elif pairing.get("format") == "wide" and pairing.get("pairs"):
        a, b = pairing["pairs"][0]
        diffs = (df[a] - df[b]).dropna().to_numpy(dtype=float)
        per_cond = {a: sk.normality_bundle(df[a].dropna().to_numpy(dtype=float), ALPHA),
                    b: sk.normality_bundle(df[b].dropna().to_numpy(dtype=float), ALPHA)}
        label = "differences[%s - %s]" % (a, b)
    else:
        return None, {"issues": ["配对结构未识别，无法做配对假设检验。"]}
    bundle = sk.normality_bundle(diffs, ALPHA)
    if diffs.size < MIN_N_FOR_NORMALITY:
        issues.append("配对差值只有 n=%d，正态性不可靠。" % diffs.size)
    if bundle["normal_at_alpha"] is False:
        issues.append("配对差值的正态性检验被拒绝（p=%s），应使用 Wilcoxon 符号秩。"
                      % _fmt(bundle["test"].get("p_value")))
    if bundle["normal_at_alpha"] is None:
        issues.append("配对差值正态性无法判定，按不能假设正态处理。")
    if float(np.std(diffs, ddof=1)) <= 0 if diffs.size > 1 else True:
        issues.append("配对差值方差为 0，配对 t 检验不可用。")
    return bundle, {"label": label, "n_pairs": int(diffs.size),
                    "per_condition": per_cond, "differences": {
                        "mean": float(np.mean(diffs)),
                        "sd": float(np.std(diffs, ddof=1)) if diffs.size > 1 else None},
                    "issues": issues, "uncertainty": unc}


def _correlation_assumptions(df, design):
    out = design.get("outcome_column")
    pred = design.get("predictor_column")
    issues, unc = [], []
    if not pred:
        return None
    a = pd.to_numeric(df[out], errors="coerce").dropna().to_numpy(dtype=float)
    b = pd.to_numeric(df[pred], errors="coerce").dropna().to_numpy(dtype=float)
    pair = df[[out, pred]].dropna()
    if len(pair) < 4:
        return None
    nb_a = sk.normality_bundle(pair[out].to_numpy(dtype=float), ALPHA)
    nb_b = sk.normality_bundle(pair[pred].to_numpy(dtype=float), ALPHA)
    pear = sk.pearsonr(pair[out], pair[pred])
    spear = sk.spearmanr(pair[out], pair[pred])
    gap = abs(pear.get("r", float("nan")) - spear.get("rho", float("nan")))
    if not (nb_a["normal_at_alpha"] and nb_b["normal_at_alpha"]):
        issues.append("至少一个变量不满足正态性，Pearson r 的 p 值与 Fisher z 区间不可靠，"
                      "以 Spearman ρ 为主。")
    if np.isfinite(gap) and gap > 0.15:
        unc.append("Pearson r 与 Spearman ρ 相差 %.3f，提示关系非线性或受异常值影响；"
                   "区间与显著性应同时参考两种方法。" % gap)
    return {
        "outcome_normality": nb_a,
        "predictor_normality": nb_b,
        "pearson": pear,
        "spearman": spear,
        "rank_gap": float(gap) if np.isfinite(gap) else None,
        "issues": issues,
        "uncertainty": unc,
    }


def run_assumptions(df, design, alpha=ALPHA):
    """Run the assumption battery for the detected design."""
    sk.reset_notes()
    out = {
        "alpha": alpha,
        "design_type": design.get("design_type"),
        "checks": [],
        "issues": [],
        "uncertainty": [],
        "backend": sk.backend_info(),
        "normality_ok": None,
        "equal_variance_ok": None,
        "min_group_n": None,
    }
    dt = design.get("design_type")
    if dt in ("two_groups_independent", "multi_group_independent"):
        per_group, levels, arrays, normality_ok, issues = _per_group_normality(df, design)
        var = _variance_checks(levels, arrays)
        out.update({
            "per_group_normality": per_group,
            "group_levels": levels,
            "group_n": {lv: int(a.size) for lv, a in zip(levels, arrays)},
            "min_group_n": int(min(a.size for a in arrays)) if arrays else None,
            "normality_ok": normality_ok,
            "equal_variance_ok": var["equal_variance_ok"],
            "variance": {k: v for k, v in var.items() if k not in ("issues", "uncertainty")},
            "checks": [
                {"check": "within-group normality", "passed": normality_ok,
                 "method": "Shapiro-Wilk / D'Agostino-Pearson" if sk.HAS_SCIPY
                           else "Shapiro-Francia(sim)/D'Agostino-Pearson fallback"},
                {"check": "homogeneity of variance", "passed": var["equal_variance_ok"],
                 "method": "Levene (Brown-Forsythe median-centering)"},
            ],
            "issues": issues + var["issues"],
            "uncertainty": var["uncertainty"],
        })
        if out["min_group_n"] is not None and out["min_group_n"] < 10:
            out["issues"].append("最小组样本量 n=%d（<10），检验功效低，非参数方法更稳妥。"
                                 % out["min_group_n"])
        ng = len(arrays)
        out["independence_notes"] = [
            "设计为 %d 组独立样本比较；假设组间观测相互独立（设计层面的假设，"
            "无法由数据检验，需结合采集方式确认）。" % ng,
            "同一受试/样本的重复测量会使独立性失效；本数据未检出重复 id 配对结构。"
            if not (design.get("paired") or {}).get("is_paired") else
            "已检出配对结构，选择配对方法。",
        ]
        if design.get("paired", {}).get("is_paired"):
            paired, pinfo = _paired_normality(df, design)
            out["paired"] = pinfo
            out["paired_normality"] = paired
    elif dt == "paired_two_conditions":
        paired, pinfo = _paired_normality(df, design)
        out["paired_normality"] = paired
        out["paired"] = pinfo
        out["min_group_n"] = pinfo.get("n_pairs") if pinfo else None
        out["normality_ok"] = paired["normal_at_alpha"] if paired else None
        out["equal_variance_ok"] = None
        out["checks"] = [{"check": "normality of paired differences",
                          "passed": out["normality_ok"],
                          "method": "Shapiro-Wilk on differences"}]
        out["issues"] = (pinfo or {}).get("issues", [])
        out["independence_notes"] = ["配对设计：同一 id 的两个条件不独立，必须使用配对方法。"]
    elif dt == "correlation":
        corr = _correlation_assumptions(df, design)
        out["correlation"] = corr
        if corr:
            out["normality_ok"] = bool(corr["outcome_normality"]["normal_at_alpha"]
                                       and corr["predictor_normality"]["normal_at_alpha"])
            out["checks"] = [
                {"check": "normality of outcome", "passed":
                 corr["outcome_normality"]["normal_at_alpha"]},
                {"check": "normality of predictor", "passed":
                 corr["predictor_normality"]["normal_at_alpha"]},
            ]
            out["issues"] = corr["issues"]
            out["uncertainty"] = corr["uncertainty"]
        out["min_group_n"] = None
        out["independence_notes"] = ["相关分析假设观测独立；时间序列/重复测量数据不满足。"]
    else:
        out["issues"] = ["设计类型为 %r，无法进入推断检验。" % dt]
    out["uncertainty"] = out.get("uncertainty", []) + sk.degraded_notes()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="假设检验门禁：正态性、方差齐性、独立性提示（供 select_test 消费）。")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--data", default=None)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    try:
        df, meta = load_case_data(args.case, args.data)
        quality = audit_quality(df, meta)
        design = infer_design(df, meta, quality)
        frame, info = resolve_analysis_frame(df, meta, quality, design)
        res = run_assumptions(frame, info["design"], alpha=args.alpha)
        result = {"status": "ok", "case_id": meta["case_id"],
                  "design": info["design"], "assumptions": res}
    except Exception as exc:
        result = {"status": "failed", "error": "%s: %s" % (type(exc).__name__, exc)}
        os.makedirs(args.out, exist_ok=True)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 2
    os.makedirs(args.out, exist_ok=True)
    json_path = args.json_out or os.path.join(args.out, "stage_assumptions.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, default=str)
    result["json_out"] = json_path
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
