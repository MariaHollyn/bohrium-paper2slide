# -*- coding: utf-8 -*-
"""effect_size.py - effect sizes matched to the executed test, always with a CI.

Mapping enforced here (and refused if it does not hold):

=====================  ==========================================  ==========================
test                   primary effect size                          CI method
=====================  ==========================================  ==========================
Student / Welch t      Hedges' g (Cohen's d reported alongside)    large-sample normal approx
Mann-Whitney U         rank-biserial r                              bootstrap percentile
one-way ANOVA          eta squared + omega squared                  noncentral F inversion
Welch ANOVA            eta squared + omega squared (descriptive)    noncentral F inversion
Kruskal-Wallis         epsilon squared                              bootstrap of H
paired t               Cohen's dz                                   normal approx on dz
Wilcoxon signed-rank   matched-pairs rank-biserial r                bootstrap of differences
Pearson r              r (Fisher z CI)                              Fisher z
Spearman rho           rho                                          bootstrap percentile
categorical tables     Cramer's V                                   bootstrap percentile
=====================  ==========================================  ==========================

Effect sizes are *not* swapped between designs: a Kruskal-Wallis result never
gets Cohen's d, and a t-test never gets eta squared.  The CI is always attached
to the same estimand as the point estimate.

CLI:
    python scripts/effect_size.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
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
from select_test import choose_test, run_test, _extract_paired  # noqa: E402

SEED = 20260101
N_BOOT = 2000

D_BANDS = [(0.2, "negligible", "|d|<0.2"), (0.5, "small", "0.2<=|d|<0.5"),
           (0.8, "medium", "0.5<=|d|<0.8"), (float("inf"), "large", "|d|>=0.8")]
ETA_BANDS = [(0.01, "negligible", "eta2<0.01"), (0.06, "small", "0.01<=eta2<0.06"),
             (0.14, "medium", "0.06<=eta2<0.14"), (float("inf"), "large", "eta2>=0.14")]
R_BANDS = [(0.1, "negligible", "|r|<0.1"), (0.3, "small", "0.1<=|r|<0.3"),
           (0.5, "medium", "0.3<=|r|<0.5"), (float("inf"), "large", "|r|>=0.5")]


def _band(value, bands):
    if value is None or not np.isfinite(float(value)):
        return {"label": "unknown", "value": None,
                "note": "效应量无法计算，不能给出大小判断"}
    v = abs(float(value))
    for limit, label, rule in bands:
        if v < limit:
            return {"label": label, "value": float(value), "rule": rule,
                    "note": "按 Cohen (1988) 惯例的粗分类，领域内阈值可能不同"}
    return {"label": "large", "value": float(value),
            "note": "按 Cohen (1988) 惯例的粗分类"}


def _ci_or_nan(effect):
    ci = effect.get("ci") or [float("nan"), float("nan")]
    try:
        return [float(ci[0]), float(ci[1])]
    except (IndexError, TypeError, ValueError):
        return [float("nan"), float("nan")]


def _median_diff_bootstrap(a, b, n_boot=N_BOOT, seed=SEED, alpha=0.05):
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        ra = a[rng.integers(0, a.size, a.size)]
        rb = b[rng.integers(0, b.size, b.size)]
        vals.append(float(np.median(ra) - np.median(rb)))
    arr = np.asarray(vals)
    return [float(np.quantile(arr, alpha / 2)), float(np.quantile(arr, 1 - alpha / 2))]


def _hodges_lehmann(a, b, max_pairs=300000):
    """Hodges-Lehmann shift estimate = median of all pairwise differences."""
    n1, n2 = a.size, b.size
    if n1 * n2 <= max_pairs:
        diffs = (a[:, None] - b[None, :]).ravel()
        return float(np.median(diffs))
    rng = np.random.default_rng(SEED)
    i = rng.integers(0, n1, max_pairs)
    j = rng.integers(0, n2, max_pairs)
    return float(np.median(a[i] - b[j]))


def _eta2_point_from_anova(test):
    ss_b = test.get("ss_between")
    ss_t = test.get("ss_total")
    if ss_b is None or not ss_t:
        return None, None
    eta2 = float(ss_b) / float(ss_t)
    df1 = test.get("df1") or 0
    df2 = test.get("df2") or 0
    msw = (test.get("ss_within") or 0) / df2 if df2 else None
    omega2 = ((float(ss_b) - df1 * msw) / (float(ss_t) + msw)) if msw else None
    return eta2, omega2


def _epsilon_squared_kw(test, design):
    h = test.get("statistic")
    k = design.get("n_groups") or 0
    n = test.get("n_total")
    if h is None or n is None or k < 2 or n <= k:
        return None
    return float((h - k + 1.0) / (n - k))


def _paired_rank_biserial(a, b):
    d = a - b
    nz = d[d != 0]
    if nz.size < 2:
        return float("nan")
    ranks = sk._rankdata(np.abs(nz))
    t_plus = float(ranks[nz > 0].sum())
    t_minus = float(ranks[nz < 0].sum())
    total = t_plus + t_minus
    if total <= 0:
        return float("nan")
    return (t_plus - t_minus) / total


def cramers_v_with_ci(table, n_boot=N_BOOT, seed=SEED, alpha=0.05):
    """Cramer's V for a contingency table plus bootstrap percentile CI."""
    point = sk.cramers_v(table)
    t = np.asarray(table, dtype=float)
    if not math.isfinite(point.get("value", float("nan"))):
        return point
    rng = np.random.default_rng(seed)
    rows, cols = t.shape
    labels_r = np.repeat(np.arange(rows), t.sum(axis=1).astype(int))
    labels_c = np.concatenate([np.repeat(np.arange(cols), t[i].astype(int))
                               for i in range(rows)])
    n = int(t.sum())
    vals = []
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        tab = np.zeros((rows, cols), dtype=float)
        np.add.at(tab, (labels_r[idx], labels_c[idx]), 1.0)
        if (tab.sum(axis=0) == 0).any() or (tab.sum(axis=1) == 0).any():
            continue
        v = sk.cramers_v(tab).get("value")
        if v is not None and math.isfinite(v):
            vals.append(v)
    if len(vals) >= 50:
        arr = np.asarray(vals)
        point["ci"] = [float(np.quantile(arr, alpha / 2)),
                       float(np.quantile(arr, 1 - alpha / 2))]
        point["ci_method"] = "bootstrap percentile (B=%d, seed=%d)" % (n_boot, seed)
    return point


def compute_effects(frame, design, plan, test, alpha=0.05):
    """Return the effect-size block for the executed test."""
    key = plan.get("test_key")
    out = {"test_key": key, "primary": None, "supporting": [],
           "notes": [], "uncertainty": []}
    dt = design.get("design_type")

    if key in ("student_t", "welch_t") and test.get("status") == "ok":
        levels, arrays = group_arrays(frame, design)
        a, b = arrays[0], arrays[1]
        g = sk.hedges_g(a, b)
        d = sk.cohen_d(a, b)
        g["band"] = _band(g.get("value"), D_BANDS)
        g["direction"] = "正值表示 %r 均值高于 %r" % (levels[0], levels[1])
        g["comparison"] = [levels[0], levels[1]]
        out["primary"] = g
        d["band"] = _band(d.get("value"), D_BANDS)
        d["role"] = "同一 estimand 的未校正版本，便于与文献中的 Cohen's d 对照"
        out["supporting"].append(d)
        if test.get("mean_diff") is not None and test.get("ci_diff"):
            out["supporting"].append({
                "name": "mean difference (%r - %r)" % (levels[0], levels[1]),
                "value": float(test["mean_diff"]),
                "ci": [float(v) for v in test["ci_diff"]],
                "ci_method": "t interval with the test's df",
                "unit": "同原始变量单位（数据字典未提供单位时记为 unknown）",
            })

    elif key == "mann_whitney" and test.get("status") == "ok":
        levels, arrays = group_arrays(frame, design)
        a, b = arrays[0], arrays[1]
        rb = sk.rank_biserial(a, b)
        rb["ci"] = sk.bootstrap_ci(
            lambda x, y: 2.0 * sk.mannwhitneyu(x, y)["U1"] / (x.size * y.size) - 1.0,
            [a, b], n_boot=N_BOOT, seed=SEED)
        rb["ci_method"] = "bootstrap percentile (B=%d, seed=%d)" % (N_BOOT, SEED)
        rb["band"] = _band(rb.get("value"), R_BANDS)
        rb["direction"] = "正值表示 %r 倾向于更大" % " vs ".join(levels)
        rb["comparison"] = levels
        out["primary"] = rb
        hl = _hodges_lehmann(a, b)
        out["supporting"].append({
            "name": "Hodges-Lehmann 中位数差 (%r - %r)" % (levels[0], levels[1]),
            "value": float(hl),
            "ci": _median_diff_bootstrap(a, b),
            "ci_method": "bootstrap percentile of the median difference (B=%d)" % N_BOOT,
            "note": "非参数检验对应的位置差异估计；不是均值差",
        })
        if abs(a.size - b.size) > 0 or True:
            out["notes"].append("秩双列相关的区间由 bootstrap 得到，依赖重抽样，"
                                "小样本时区间可能偏窄。")

    elif key in ("anova", "welch_anova") and test.get("status") == "ok":
        eta = sk.eta_squared(test)
        omega = sk.omega_squared(test)
        eta["band"] = _band(eta.get("value"), ETA_BANDS)
        eta["ci_method"] = ("noncentral F inversion (eta2 -> population proportion); "
                            "the interval is not an interval for individual values")
        out["primary"] = eta
        omega["band"] = _band(omega.get("value"), ETA_BANDS)
        out["supporting"].append(omega)
        if key == "welch_anova":
            out["notes"].append("Welch ANOVA 下 eta²/omega² 基于 SS 计算，"
                                "在方差不齐时属于描述性指标，解释时以 group 均值的实际差异为主。")
        groups_means = test.get("group_means") or []
        if groups_means and test.get("group_labels"):
            best_i = int(np.argmax(groups_means))
            worst_i = int(np.argmin(groups_means))
            out["supporting"].append({
                "name": "均值排序",
                "value": None,
                "ordered": [{"group": test["group_labels"][i], "mean": groups_means[i]}
                            for i in sorted(range(len(groups_means)),
                                            key=lambda i: -groups_means[i])],
                "note": "极值组 %r vs %r" % (test["group_labels"][best_i],
                                            test["group_labels"][worst_i]),
            })

    elif key == "kruskal" and test.get("status") == "ok":
        eps = _epsilon_squared_kw(test, design)
        levels, arrays = group_arrays(frame, design)
        entry = {"name": "epsilon squared (Kruskal-Wallis)",
                 "value": None if eps is None else float(eps),
                 "ci": [float("nan"), float("nan")],
                 "ci_method": "bootstrap of H recomputed on resampled groups",
                 "direction": "多组秩分布的整体差异比例 (0~1)",
                 "band": _band(eps, ETA_BANDS)}
        if eps is not None:
            def _eps_from_groups(*gs):
                h = sk.kruskal(list(gs)).get("statistic")
                n = sum(len(g) for g in gs)
                k = len(gs)
                return (h - k + 1.0) / (n - k) if h is not None and n > k else np.nan
            entry["ci"] = sk.bootstrap_ci(_eps_from_groups, arrays,
                                          n_boot=N_BOOT, seed=SEED)
        out["primary"] = entry
        out["notes"].append("Kruskal-Wallis 的效应量用 epsilon squared（基于 H 的秩"
                            "效应量），不与 eta² 混用；两两比较的 rank-biserial 见 posthoc。")

    elif key == "paired_t" and test.get("status") == "ok":
        a, b, labels = _extract_paired(frame, design)
        d = a - b
        sd = float(np.std(d, ddof=1)) if d.size > 1 else float("nan")
        if sd and np.isfinite(sd) and sd > 0:
            dz = float(np.mean(d) / sd)
            n = d.size
            se = math.sqrt(1.0 / n + dz * dz / (2.0 * n))
            entry = {"name": "Cohen's dz (paired)",
                     "value": dz,
                     "se": se,
                     "ci": [dz - 1.959963984540054 * se,
                            dz + 1.959963984540054 * se],
                     "ci_method": "large-sample normal approximation on dz",
                     "direction": "正值表示 %r 高于 %r" % (labels[0], labels[1]),
                     "comparison": labels,
                     "n_pairs": int(n),
                     "band": _band(dz, D_BANDS)}
        else:
            entry = {"name": "Cohen's dz (paired)", "value": float("nan"),
                     "note": "配对差值方差为 0，无法标准化"}
        out["primary"] = entry
        out["supporting"].append({
            "name": "mean paired difference (%s - %s)" % (labels[0], labels[1]),
            "value": float(np.mean(d)) if d.size else None,
            "ci": [float(v) for v in (test.get("ci_diff") or [float("nan")] * 2)],
            "ci_method": "paired t interval",
        })

    elif key == "wilcoxon" and test.get("status") == "ok":
        a, b, labels = _extract_paired(frame, design)
        rb = _paired_rank_biserial(a, b)
        entry = {"name": "matched-pairs rank-biserial r",
                 "value": float(rb) if np.isfinite(rb) else float("nan"),
                 "ci": sk.bootstrap_ci(_paired_rank_biserial, [a, b],
                                       n_boot=N_BOOT, seed=SEED),
                 "ci_method": "bootstrap percentile over resampled pairs (B=%d)" % N_BOOT,
                 "direction": "正值表示 %r 倾向于高于 %r" % (labels[0], labels[1]),
                 "comparison": labels,
                 "band": _band(rb, R_BANDS)}
        out["primary"] = entry
        out["supporting"].append({
            "name": "配对中位数差 (%s - %s)" % (labels[0], labels[1]),
            "value": float(np.median(a - b)),
            "ci": _median_diff_bootstrap(a[:, None], b[:, None]),
            "ci_method": "bootstrap percentile of the paired median difference",
        })

    elif key in ("pearson", "spearman") and test.get("status") == "ok":
        name = "Pearson r" if key == "pearson" else "Spearman rho"
        val = test.get("r", test.get("rho"))
        if key == "pearson" and test.get("ci_fisher_z"):
            ci = [float(v) for v in test["ci_fisher_z"]]
            ci_method = "Fisher z interval"
        else:
            a = pd.to_numeric(frame[design["outcome_column"]], errors="coerce")
            b = pd.to_numeric(frame[design["predictor_column"]], errors="coerce")
            pair = pd.DataFrame({"a": a, "b": b}).dropna()
            arr_a = pair["a"].to_numpy(dtype=float)
            arr_b = pair["b"].to_numpy(dtype=float)
            ci = sk.bootstrap_ci(
                lambda x, y: sk.spearmanr(x, y)["rho"], [arr_a, arr_b],
                n_boot=N_BOOT, seed=SEED)
            ci_method = "bootstrap percentile (B=%d, seed=%d)" % (N_BOOT, SEED)
        entry = {"name": name, "value": float(val) if val is not None else float("nan"),
                 "ci": ci, "ci_method": ci_method,
                 "direction": "正值表示 %r 与 %r 同向变化"
                              % (test.get("variables", ["", ""])[0],
                                 test.get("variables", ["", ""])[1]),
                 "comparison": test.get("variables"),
                 "n": test.get("n"),
                 "band": _band(val, R_BANDS)}
        out["primary"] = entry
        if key == "pearson" and test.get("p_value") is not None:
            out["notes"].append("Pearson r 的显著性与 Fisher z 区间都依赖二元正态近似；"
                                "若存在异常值，解释应回退到 Spearman ρ。")

    else:
        out["uncertainty"].append("检验 %r 没有对应的效应量映射，未强行给出数值。" % key)
    if out["primary"] and not out["primary"].get("name"):
        out["primary"]["name"] = out["primary"].get("measure") or "unlabelled effect"
    for item in out["supporting"]:
        if item and not item.get("name"):
            item["name"] = item.get("measure") or "supporting quantity"
    out["effect_alpha"] = alpha
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="计算与检验配套的效应量及其置信区间（d/g、eta²/omega²、rank-biserial、Cramér's V）。")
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
        assumptions = run_assumptions(frame, info["design"], args.alpha)
        plan = choose_test(info["design"], assumptions, None, args.alpha)
        test = run_test(frame, info["design"], plan, args.alpha)
        effects = compute_effects(frame, info["design"], plan, test, args.alpha)
        result = {"status": "ok", "case_id": meta["case_id"],
                  "plan": plan, "test_result": test, "effects": effects}
    except Exception as exc:
        result = {"status": "failed", "error": "%s: %s" % (type(exc).__name__, exc)}
        os.makedirs(args.out, exist_ok=True)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 2
    os.makedirs(args.out, exist_ok=True)
    json_path = args.json_out or os.path.join(args.out, "stage_effects.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, default=str)
    result["json_out"] = json_path
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
