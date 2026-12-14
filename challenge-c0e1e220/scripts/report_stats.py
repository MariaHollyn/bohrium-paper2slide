# -*- coding: utf-8 -*-
"""report_stats.py - descriptive statistics, cautious interpretation, Markdown report.

Every number printed by ``build_report`` is read from the result objects built by
the earlier stages; no statistic is recomputed for the prose.  The interpretation
block deliberately separates *statistical significance* from *practical
importance* and states the CI meaning (uncertainty of the estimate, not the range
of individuals).

CLI:
    python scripts/report_stats.py --case /input/case.json --out /app/output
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
from select_test import choose_test, run_test, run_posthoc  # noqa: E402
from effect_size import compute_effects  # noqa: E402


def _num(v, digits=4):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "NA"
    if not np.isfinite(f):
        return "NA"
    if f == 0:
        return "0"
    if abs(f) >= 1e5 or abs(f) < 1e-4:
        return "%.*e" % (max(1, digits - 1), f)
    return ("%." + str(digits) + "f") % f


def _p(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "NA"
    if not np.isfinite(f):
        return "NA"
    if f < 0.001:
        return "< 0.001"
    return "%.4f" % f


def _p_phrase(v, symbol="p"):
    """Render a p-value as a complete phrase ('p < 0.001' or 'p = 0.0325')."""
    s = _p(v)
    if s == "NA":
        return "%s 不可用" % symbol
    if s.startswith("<"):
        return "%s < 0.001" % symbol
    return "%s = %s" % (symbol, s)


def _ci(ci, digits=4):
    try:
        lo, hi = float(ci[0]), float(ci[1])
    except (TypeError, IndexError, ValueError):
        return "NA"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "NA"
    return "[%s, %s]" % (_num(lo, digits), _num(hi, digits))


def unit_of(meta, column):
    for col in meta.get("columns", []):
        if col.get("name") == column:
            return col.get("unit_from_dictionary") or "unknown"
    return "unknown"


def _trimmed_mean(arr, proportion=0.1):
    a = np.sort(np.asarray(arr, dtype=float))
    n = a.size
    if n < 4:
        return float("nan")
    k = int(np.floor(n * proportion))
    if n - 2 * k < 1:
        return float("nan")
    return float(np.mean(a[k:n - k]))


def describe_numeric(frame, meta, columns=None):
    """Per-variable descriptive statistics with explicit definitions and units."""
    out = []
    cols = columns or [c for c in frame.columns
                       if pd.api.types.is_numeric_dtype(frame[c])]
    for col in cols:
        if col not in frame.columns:
            continue
        s = pd.to_numeric(frame[col], errors="coerce")
        arr = s.dropna().to_numpy(dtype=float)
        n = int(arr.size)
        miss = int(s.isna().sum())
        entry = {
            "variable": str(col),
            "unit": unit_of(meta, col),
            "n": n,
            "n_missing": miss,
            "missing_rate": round(miss / (n + miss), 6) if (n + miss) else None,
        }
        if n == 0:
            entry.update({"mean": None, "note": "全部为缺失值"})
            out.append(entry)
            continue
        mci = sk.mean_ci(arr) if n >= 2 else {"mean": float(arr.mean()),
                                             "ci": [None, None]}
        q1, q3 = (np.quantile(arr, [0.25, 0.75]) if n >= 2
                  else (float(arr[0]), float(arr[0])))
        sd = float(np.std(arr, ddof=1)) if n > 1 else None
        entry.update({
            "mean": float(arr.mean()),
            "mean_ci_95": [None if mci["ci"][0] is None else float(mci["ci"][0]),
                           None if mci["ci"][1] is None else float(mci["ci"][1])],
            "sd": sd,
            "se": (sd / math.sqrt(n)) if sd is not None else None,
            "cv": (sd / float(arr.mean())) if (sd and arr.mean() != 0) else None,
            "median": float(np.median(arr)),
            "q1": float(q1), "q3": float(q3),
            "iqr": float(q3 - q1),
            "min": float(arr.min()), "max": float(arr.max()),
            "range": float(arr.max() - arr.min()),
            "skewness": sk.skewness(arr),
            "excess_kurtosis": sk.kurtosis(arr),
            "trimmed_mean_10pct": _trimmed_mean(arr, 0.10),
            "definitions": {
                "sd": "样本标准差 (ddof=1)",
                "se": "标准误 = sd/sqrt(n)",
                "mean_ci_95": "均值的 95% t 区间（估计精度，不是个体取值范围）",
                "median": "第 50 百分位；对异常值稳健",
                "iqr": "四分位距 Q3-Q1",
                "trimmed_mean_10pct": "去掉上下各 10% 后的均值（异常值敏感性诊断）",
            },
        })
        out.append(entry)
    return out


def describe_groups(frame, design, meta):
    """Per-group descriptives for the outcome variable."""
    out = {"outcome": design.get("outcome_column"),
           "group_column": design.get("group_column"),
           "levels": [], "groups": []}
    if not design.get("group_column"):
        return out
    levels, arrays = group_arrays(frame, design)
    out["levels"] = levels
    for level, arr in zip(levels, arrays):
        n = int(arr.size)
        sd = float(np.std(arr, ddof=1)) if n > 1 else None
        mci = sk.mean_ci(arr) if n >= 2 else {"ci": [None, None]}
        q1, q3 = (np.quantile(arr, [0.25, 0.75]) if n >= 2
                  else (float(arr[0]), float(arr[0])))
        out["groups"].append({
            "level": level, "n": n,
            "mean": float(arr.mean()),
            "mean_ci_95": [None if mci["ci"][0] is None else float(mci["ci"][0]),
                           None if mci["ci"][1] is None else float(mci["ci"][1])],
            "sd": sd,
            "se": (sd / math.sqrt(n)) if sd else None,
            "median": float(np.median(arr)),
            "iqr": float(q3 - q1), "q1": float(q1), "q3": float(q3),
            "min": float(arr.min()), "max": float(arr.max()),
            "missing": int(df_size_missing(frame, design, level)),
        })
    return out


def describe_categoricals(frame, design, max_levels=15):
    """Frequency tables for grouping / categorical columns (counts + share)."""
    out = []
    for col in frame.columns:
        s = frame[col]
        nun = int(s.nunique(dropna=True))
        if nun < 2 or nun > max_levels:
            continue
        if pd.api.types.is_numeric_dtype(s) and nun > max_levels:
            continue
        vc = s.value_counts(dropna=False)
        total = int(vc.sum())
        out.append({
            "variable": str(col),
            "n_levels": nun,
            "n_missing": int(s.isna().sum()),
            "counts": {str(k): int(v) for k, v in vc.items()},
            "shares": {str(k): round(float(v) / total, 4) for k, v in vc.items()},
        })
    return out


def df_size_missing(frame, design, level):
    col = design.get("group_column")
    if not col or col not in frame.columns:
        return 0
    sub = frame.loc[frame[col].astype(str) == str(level)]
    return int(len(sub) - len(sub.dropna(subset=[design["outcome_column"]])))


def build_interpretation(meta, design, assumptions, plan, test, effects, posthoc,
                         alpha=0.05):
    """Cautious, number-anchored interpretation. Never claims 'proof'."""
    out = {"statements": [], "statistical_vs_practical": [], "not_applicable": [],
           "needs_human_confirmation": [], "alpha": alpha}
    p = test.get("p_value")
    sig = bool(p is not None and np.isfinite(float(p)) and float(p) < alpha)
    primary = (effects or {}).get("primary") or {}
    eff_val = primary.get("value")
    eff_ci = primary.get("ci") or [None, None]
    eff_name = primary.get("name") or ("效应量" if primary else "效应量不可用")
    band = (primary.get("band") or {}).get("label", "unknown")

    if test.get("status") != "ok":
        out["statements"].append(
            "检验未能执行（%s），本报告不给显著性结论。" % test.get("error", "未知原因"))
        return out

    key = plan.get("test_key")
    if key in ("student_t", "welch_t", "mann_whitney", "paired_t", "wilcoxon"):
        groups = test.get("group_labels") or test.get("pair_labels") or []
        out["statements"].append(
            "检验方法：%s；统计量 = %s，%s（双侧，α = %s）。"
            % (test.get("test"), _num(test.get("statistic")),
               _p_phrase(p), _num(alpha, 2)))
        if sig:
            out["statements"].append(
                "在 α = %s 的显著性水平下**拒绝**“%s 之间无差异”的原假设："
                "观察到的差异（或更大的差异）在无差异假设下出现的概率为 %s。"
                "这表示数据与“无差异”不相容，**不等于证明某处理“有效”**，"
                "结论仍受抽样设计、测量误差与样本代表性的限制。"
                % (_num(alpha, 2), " / ".join(map(str, groups)), _p_phrase(p)))
        else:
            out["statements"].append(
                "在 α = %s 的显著性水平下**不拒绝**“%s 之间无差异”的原假设（%s）。"
                "这不能理解为“证明两组相同”；区间估计显示差异方向与精度，见下。"
                % (_num(alpha, 2), " / ".join(map(str, groups)), _p_phrase(p)))
        if test.get("mean_diff") is not None and test.get("ci_diff"):
            out["statements"].append(
                "均值差 = %s，95%% 置信区间 %s（单位：%s）。"
                % (_num(test["mean_diff"]), _ci(test["ci_diff"]),
                   unit_of(meta, design.get("outcome_column"))))
    elif key in ("anova", "welch_anova", "kruskal"):
        labels = test.get("group_labels") or []
        out["statements"].append(
            "整体检验：%s，统计量 = %s，%s（α = %s）；比较 %d 组。"
            % (test.get("test"), _num(test.get("statistic")), _p_phrase(p),
               _num(alpha, 2), len(labels)))
        if sig:
            out["statements"].append(
                "在 α = %s 下拒绝“%d 组之间无差异”的原假设（%s）；"
                "该结论只说明至少有一组与其他不同，具体哪几组不同必须看事后两两比较"
                "（已做多重比较校正）。" % (_num(alpha, 2), len(labels), _p_phrase(p)))
        else:
            out["statements"].append(
                "在 α = %s 下不拒绝“%d 组之间无差异”的原假设（%s）；"
                "不做“所有组完全相同”的断言。"
                % (_num(alpha, 2), len(labels), _p_phrase(p)))
    elif key in ("pearson", "spearman"):
        out["statements"].append(
            "关联检验：%s，%s = %s，%s（n = %s）。"
            % (test.get("test"), "r" if key == "pearson" else "rho",
               _num(test.get("r", test.get("rho"))), _p_phrase(p), test.get("n")))
        if sig:
            out["statements"].append(
                "在 α = %s 下拒绝“总体相关系数为 0”的原假设；相关不等于因果，"
                "且线性/单调关系之外的结构不会被该系数捕捉。" % _num(alpha, 2))
        else:
            out["statements"].append(
                "在 α = %s 下不拒绝“总体相关系数为 0”；区间上限/下限说明"
                "即使存在关联也可能很弱。" % _num(alpha, 2))

    # statistical vs practical
    out["statistical_vs_practical"].append(
        "统计显著性回答“差异是否可能仅由抽样波动解释”。")
    out["statistical_vs_practical"].append(
        "实际意义取决于效应量 %s = %s，95%% 置信区间 %s，"
        "按 Cohen (1988) 惯例属于“%s”。惯例阈值不是领域判据，"
        "应结合最小实际重要差异（工程公差/临床阈值/业务阈值）判断。"
        % (eff_name, _num(eff_val), _ci(eff_ci), band))
    try:
        lo, hi = float(eff_ci[0]), float(eff_ci[1])
        if np.isfinite(lo) and np.isfinite(hi):
            if lo <= 0 <= hi and key in ("student_t", "welch_t", "paired_t"):
                out["statistical_vs_practical"].append(
                    "效应量的 95% 区间跨越 0（%s），方向仍不确定；"
                    "不应报告“谁更大”的单向结论。" % _ci(eff_ci))
            span = hi - lo
            if span > 1.0:
                out["statistical_vs_practical"].append(
                    "效应量区间宽度达 %s，估计精度有限，样本量可能不足。" % _num(span))
    except (TypeError, ValueError):
        pass
    if sig and abs(float(eff_val or 0)) < 0.2:
        out["statistical_vs_practical"].append(
            "虽然检验显著，但效应量很小（%s），实际意义有限；"
            "大样本下“微小但真实”的差异很容易达到显著。" % _num(eff_val))

    # CI meaning
    out["not_applicable"].append(
        "置信区间的含义：重复抽样下约 95% 的区间会覆盖真实参数；"
        "它描述**估计的不确定性**，不是个体观测的取值范围。"
        "个体波动看标准差（SD）与分位数，而非均值的可信区间。")
    out["not_applicable"].append(
        "本报告只覆盖描述统计、假设检验、效应量与区间；"
        "不做样本量估算、实验方案设计或因果推断。")
    for item in (plan.get("not_valid_when") or []):
        out["not_applicable"].append("当前方法不适用于：%s。" % item)
    if key == "mann_whitney":
        out["not_applicable"].append(
            "Mann-Whitney U 检验比较的是秩分布/随机优势，不是均值；"
            "两组分布形状差异很大时，“中位数差异”的解释也需谨慎。")
    if key == "kruskal":
        out["not_applicable"].append(
            "Kruskal-Wallis 检验不检验均值相等；显著后只能说明至少一组秩分布不同。")
    if key == "wilcoxon":
        out["not_applicable"].append(
            "Wilcoxon 符号秩依赖差值分布对称；不对称时效应量只解释为随机优势。")

    # human confirmation list
    out["needs_human_confirmation"] = [
        "分组变量 %r 的语义与稳定性（是否为实验条件、是否存在混杂）"
        % design.get("group_column"),
        "变量单位与量纲：%r 的单位为 %r（来自数据字典=%s），需由数据提供方确认。"
        % (design.get("outcome_column"), unit_of(meta, design.get("outcome_column")),
           unit_of(meta, design.get("outcome_column")) != "unknown"),
        "缺失机制是否随机（MCAR/MAR）：本流程只做整行删除，未做插补。",
        "异常值是否代表真实极端观测：当前只标记未删除，删除与否需领域判断。",
        "重复记录是数据录入重复还是真实的相同测量：当前按完全重复去重。",
        "多重比较家族是否应包含本报告之外的其他比较。",
    ]
    return out


def _md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines)


CHART_RULES = {
    "group_comparison_multi": [
        ("箱线图（每组一箱，叠加原始散点）",
         "展示组内分布、离散度与异常值，弥补只看均值/CI 的信息缺失",
         "组数 ≥3 且各组 n ≥5"),
        ("均值 ± 95% CI 误差棒图",
         "与检验结论同源：区间不重叠即提示差异方向，和报告第 2 节数字一致",
         "报告已给出组均值与 CI"),
        ("经验分布/直方图（每组一色，透明度叠加）",
         "暴露偏态与多峰，解释为何用非参数方法",
         "形状差异是方法选择的依据"),
    ],
    "group_comparison_two": [
        ("箱线图 + 抖动散点（两组并排）",
         "两样本比较的标准呈现，直接对应 Mann-Whitney/ t 检验的分布假设",
         "每组 n ≥8"),
        ("均值差 + 95% CI（森林图式单行）",
         "把效应量与区间画在一行，避免只读 p 值",
         "报告已给出 mean_diff 与 ci_diff"),
    ],
    "paired": [
        ("配对连线图（每对一条线）",
         "显示个体内变化方向，是配对设计不可替代的呈现",
         "每个 id 恰有两个条件"),
        ("差值分布直方图/QQ 图",
         "直接检验配对差值正态性假设的可视化依据",
         "报告已算差值正态性"),
    ],
    "correlation": [
        ("散点图 + 拟合趋势线",
         "检查线性/单调关系与离群点，防止相关系数被个别点主导",
         "两变量均为数值"),
        ("按分类变量分色的散点图（若有）",
         "检查 Simpson 悖论：整体相关与分组相关可能方向相反",
         "存在可用的分类变量"),
    ],
    "quality": [
        ("缺失模式图（变量 × 缺失比例条形图）",
         "把删除行数的代价可视化，呼应第 3 节清洗记录",
         "存在缺失"),
        ("异常值标记图（箱线图 + 标记点）",
         "说明被标记但未删除的观测位置",
         "IQR 规则标记到异常值"),
    ],
}


def build_chart_plan(design, quality, assumptions, test):
    """Recommend the figures that should accompany this analysis.

    The skill itself emits text artifacts only (no matplotlib in the target
    runtime, and binary figures must not enter the submission bundle), so the
    chart choices are delivered as an explicit, checkable plan instead of
    invented image files.
    """
    designs = {design.get("design_type")}
    keys = []
    if designs & {"multi_group_independent"}:
        keys.append("group_comparison_multi")
    if designs & {"two_groups_independent"}:
        keys.append("group_comparison_two")
    if designs & {"paired_two_conditions"}:
        keys.append("paired")
    if designs & {"correlation"}:
        keys.append("correlation")
    keys.append("quality")

    out = []
    for key in keys:
        for name, why, when in CHART_RULES[key]:
            out.append({"figure": name, "why": why, "applicable_when": when,
                        "status": "recommended", "generated": False,
                        "note": "本 Skill 只输出文本产物；此为该分析的图表建议，"
                                "需由可视化工具按第 2/5 节数字生成。"})
    if not (quality.get("outliers") or {}):
        out = [c for c in out if "异常值标记图" not in c["figure"]]
    if not ((quality.get("missing") or {}).get("total_missing_cells")):
        out = [c for c in out if "缺失模式图" not in c["figure"]]
    return out


def build_report(context):
    """Render the Markdown report from the assembled context (numbers only)."""
    meta = context["meta"]
    design = context["design"]
    quality = context["quality"]
    cleaning = context["cleaning"]
    desc = context["descriptives"]
    gdesc = context["group_descriptives"]
    assumptions = context["assumptions"]
    plan = context["plan"]
    test = context["test_result"]
    effects = context["effects"]
    posthoc = context["posthoc"]
    interp = context["interpretation"]
    sensitivity = context.get("sensitivity") or {}
    alpha = context.get("alpha", 0.05)
    L = []
    L.append("# 统计分析报告 — %s" % meta.get("case_id"))
    L.append("")
    L.append("> 本报告由统计 Skill 自动生成；所有数字取自同一次运行的结果对象 "
             "(`result.json`)，可复算。生成时间与运行环境见文末“复现信息”。")
    L.append("")
    L.append("## 1. 数据来源与分析口径")
    L.append("")
    L.append(_md_table(["项目", "值"], [
        ["case_id", meta.get("case_id")],
        ["数据文件", meta.get("data_path")],
        ["SHA-256", meta.get("data_sha256") or "（内嵌数据，无文件哈希）"],
        ["数据类型", (meta.get("source") or {}).get("source_kind")],
        ["原始行 × 列", "%s × %s" % (meta.get("n_rows_raw"), meta.get("n_cols_raw"))],
        ["进入分析的行数", cleaning.get("analysis_n")],
        ["分析变量", ", ".join(cleaning.get("variables_used") or [])],
        ["显著性水平 α", alpha],
        ["统计后端", (assumptions.get("backend") or {}).get("backend")],
    ]))
    L.append("")
    L.append("变量口径与单位（缺失/单位未知的变量已在表中标注）：")
    L.append("")
    rows = []
    for col in desc:
        rows.append([col["variable"], col["unit"], col["n"], col["n_missing"],
                     col["missing_rate"]])
    L.append(_md_table(["变量", "单位（数据字典）", "有效 n", "缺失 n", "缺失率"], rows))
    L.append("")
    L.append("## 2. 描述统计")
    L.append("")
    rows = []
    for col in desc:
        rows.append([
            col["variable"], col["n"],
            "%s %s" % (_num(col.get("mean")), _ci(col.get("mean_ci_95"))),
            _num(col.get("sd")), _num(col.get("median")),
            _num(col.get("iqr")), _num(col.get("min")), _num(col.get("max")),
            _num(col.get("skewness")), _num(col.get("excess_kurtosis")),
            _num(col.get("trimmed_mean_10pct")),
        ])
    L.append(_md_table(["变量", "n", "均值 [95% CI]", "SD", "中位数", "IQR",
                        "最小", "最大", "偏度", "峰度", "10% 截尾均值"], rows))
    L.append("")
    L.append("口径说明：SD 为样本标准差 (ddof=1)；均值的 95% CI 是估计区间，"
             "不是个体取值范围；偏度 0 / 峰度 0 对应正态；10% 截尾均值用于诊断异常值影响。")
    L.append("")
    if gdesc.get("groups"):
        L.append("### 2.1 分组描述（%s 按 %s）"
                 % (gdesc.get("outcome"), gdesc.get("group_column")))
        L.append("")
        rows = []
        for g in gdesc["groups"]:
            rows.append([g["level"], g["n"],
                         "%s %s" % (_num(g["mean"]), _ci(g["mean_ci_95"])),
                         _num(g["sd"]), _num(g["se"]), _num(g["median"]),
                         _num(g["iqr"]), _num(g["min"]), _num(g["max"]), g["missing"]])
        L.append(_md_table(["组", "n", "均值 [95% CI]", "SD", "SE", "中位数",
                            "IQR", "最小", "最大", "缺失"], rows))
        L.append("")
    cats = context.get("categoricals") or []
    if cats:
        L.append("### 2.2 分类变量频数")
        L.append("")
        rows = []
        for cat in cats:
            detail = "；".join("%s: %d (%.1f%%)" % (k, v, 100.0 * cat["shares"][k])
                              for k, v in cat["counts"].items())
            rows.append([cat["variable"], cat["n_levels"], cat["n_missing"], detail])
        L.append(_md_table(["变量", "水平数", "缺失", "频数（占比）"], rows))
        L.append("")
    L.append("## 3. 数据质量与清洗（含影响行数）")
    L.append("")
    dup = quality.get("duplicates") or {}
    L.append(_md_table(["检查项", "结果", "处置"], [
        ["完全重复记录", "%s 行（涉及 %s 行）" % (dup.get("n_exact_duplicate_rows"),
                                              dup.get("n_rows_involved")),
         "按 keep='first' 去重，并用未去重数据做敏感性对照"],
        ["分析变量缺失", "见第 1 节缺失率表", "整行删除（不填补、不当 0）"],
        ["异常值", "%d 个变量被标记" % len(quality.get("outliers") or {}),
         "仅标记不删除；另给中位数与截尾均值，并做剔除后敏感性分析"],
        ["常数列", ", ".join(quality.get("zero_variance_columns") or []) or "无",
         "不进入推断"],
    ]))
    L.append("")
    if cleaning.get("cleaning_log"):
        L.append("清洗日志：")
        L.append("")
        for item in cleaning["cleaning_log"]:
            L.append("- `%s`：%s；影响 %s 行（%s → %s）。"
                     % (item.get("step"), item.get("rule"),
                        item.get("rows_affected"), item.get("rows_before"),
                        item.get("rows_after")))
        L.append("")
    if quality.get("outliers"):
        L.append("异常值标记（IQR 1.5 倍与 modified z>3.5）：")
        L.append("")
        rows = [[k, v["n_by_iqr_1.5"], v["n_by_modified_z_3.5"],
                 "[%s, %s]" % (_num(v["iqr_fences"][0]), _num(v["iqr_fences"][1]))]
                for k, v in quality["outliers"].items()]
        L.append(_md_table(["变量", "IQR 法个数", "modified z 个数", "IQR 围栏"], rows))
        L.append("")
    L.append("## 4. 假设检验与检验方法选择")
    L.append("")
    if assumptions.get("per_group_normality"):
        rows = []
        for level, bundle in assumptions["per_group_normality"].items():
            t = bundle.get("test") or {}
            rows.append([level, bundle.get("n"), t.get("test"),
                         _num(t.get("statistic")), _p(t.get("p_value")),
                         _num(bundle.get("skewness")),
                         _num(bundle.get("excess_kurtosis")),
                         "是" if bundle.get("normal_at_alpha") else "否"])
        L.append("### 4.1 正态性（组内）")
        L.append("")
        L.append(_md_table(["组", "n", "检验", "统计量", "p", "偏度", "峰度",
                            "α=%.2f 下近似正态" % alpha], rows))
        L.append("")
    if assumptions.get("paired_normality"):
        t = assumptions["paired_normality"].get("test") or {}
        L.append("### 4.1 正态性（配对差值）")
        L.append("")
        L.append("- 检验：%s，统计量 %s，%s；差值 n = %s。"
                 % (t.get("test"), _num(t.get("statistic")),
                    _p_phrase(t.get("p_value")),
                    assumptions["paired_normality"].get("n")))
        L.append("")
    if assumptions.get("correlation"):
        co = assumptions["correlation"]
        L.append("### 4.1 相关分析假设")
        L.append("")
        L.append("- 目标变量正态性：%s（%s）；预测变量正态性：%s（%s）。"
                 % (_num((co["outcome_normality"].get("test") or {}).get("statistic")),
                    _p_phrase((co["outcome_normality"].get("test") or {}).get("p_value")),
                    _num((co["predictor_normality"].get("test") or {}).get("statistic")),
                    _p_phrase((co["predictor_normality"].get("test") or {}).get("p_value"))))
        L.append("")
    var = assumptions.get("variance") or {}
    if var.get("levene_brown_forsythe"):
        lev = var["levene_brown_forsythe"]
        bar = var.get("bartlett_sensitivity") or {}
        vr = var.get("variance_ratio") or {}
        L.append("### 4.2 方差齐性")
        L.append("")
        L.append(_md_table(["检验", "统计量", "p", "结论"], [
            ["Levene (Brown-Forsythe)", _num(lev.get("statistic")),
             _p(lev.get("p_value")),
             "方差齐" if var.get("equal_variance_ok") else "方差不齐"],
            ["Bartlett（敏感性）", _num(bar.get("statistic")), _p(bar.get("p_value")),
             "对非正态敏感，仅作参考"],
            ["最大/最小方差比", _num(vr.get("ratio")), "—",
             ">4 时即使检验未拒绝也应谨慎"],
        ]))
        L.append("")
    L.append("### 4.3 方法选择（先检验假设，再选方法）")
    L.append("")
    L.append("决策矩阵版本：%s；命中规则序号：%s。"
             % (plan.get("matrix_version"), plan.get("rule_index")))
    L.append("")
    L.append("- 选择：**%s**（%s 族）。理由：%s"
             % (plan.get("test_label"), plan.get("family"),
                "；".join(plan.get("rationale") or [])))
    if plan.get("alternatives"):
        L.append("- 未采用的备选方法及原因：")
        for alt in plan["alternatives"]:
            L.append("  - %s：%s" % (alt.get("label") or alt.get("test_key"),
                                    alt.get("why_not")))
    L.append("")
    L.append("## 5. 检验结果")
    L.append("")
    if test.get("status") == "ok":
        if test.get("df1") is not None:
            df_txt = "F(%s, %s)" % (_num(test.get("df1")), _num(test.get("df2")))
        else:
            df_txt = _num(test.get("df"))
        rows = [
            ["检验方法", test.get("test")],
            ["统计量", _num(test.get("statistic"), 5)],
            ["自由度 df", df_txt],
            ["p 值（双侧）", _p(test.get("p_value"))],
            ["显著性水平 α", _num(alpha, 2)],
            ["结论", "拒绝原假设" if (test.get("p_value") is not None
                                    and float(test["p_value"]) < alpha)
             else "不拒绝原假设"],
        ]
        if test.get("group_labels"):
            rows.append(["组标签", ", ".join(map(str, test["group_labels"]))])
            rows.append(["各组 n", ", ".join(map(str, test.get("group_n") or []))])
            rows.append(["各组均值", ", ".join(_num(v) for v in
                                            (test.get("group_means") or []))])
        L.append(_md_table(["项目", "值"], rows))
        L.append("")
    else:
        L.append("检验未执行：%s" % test.get("error"))
        L.append("")

    L.append("## 6. 效应量（与检验配套）")
    L.append("")
    primary = (effects or {}).get("primary") or {}
    if primary:
        rows = [
            ["效应量", primary.get("name")],
            ["点估计", _num(primary.get("value"), 5)],
            ["95% 置信区间", _ci(primary.get("ci"))],
            ["区间方法", primary.get("ci_method") or "未提供"],
            ["方向口径", primary.get("direction") or "未注明"],
            ["大小惯例分类", (primary.get("band") or {}).get("label", "unknown")],
            ["标准化/分母", primary.get("standardiser") or primary.get("standardiser") or "—"],
        ]
        L.append(_md_table(["项目", "值"], rows))
        L.append("")
    else:
        L.append("效应量不可用：%s" % "；".join((effects or {}).get("uncertainty") or [])
                 or "检验未执行")
        L.append("")
    for item in (effects or {}).get("supporting") or []:
        if item.get("name") == "均值排序":
            L.append("- 均值排序：" + "，".join(
                "%s=%s" % (x["group"], _num(x["mean"])) for x in item.get("ordered") or []))
        else:
            L.append("- 辅助：%s = %s，95%% CI %s（%s）。"
                     % (item.get("name"), _num(item.get("value")),
                        _ci(item.get("ci")), item.get("ci_method") or "—"))
    L.append("")
    if posthoc.get("performed"):
        L.append("## 7. 事后两两比较（含多重比较校正）")
        L.append("")
        L.append("校正方法：%s；比较族大小 = %d；α = %s 下显著的对数 = %d。"
                 % (posthoc.get("correction"), posthoc.get("family_size"),
                    _num(alpha, 2), posthoc.get("n_significant")))
        L.append("")
        rows = []
        for pair in posthoc.get("pairs", []):
            rows.append([ "%s vs %s" % (pair["group_a"], pair["group_b"]),
                         "%d / %d" % (pair["n_a"], pair["n_b"]),
                         _num(pair.get("statistic")), _num(pair.get("mean_a")),
                         _num(pair.get("mean_b")), _p(pair.get("p_value_raw")),
                         _p(pair.get("p_value_adjusted")),
                         "%s=%s" % (pair.get("effect_name"),
                                    _num(pair.get("effect_value"))),
                         "是" if pair.get("significant_after_correction") else "否"])
        L.append(_md_table(["比较", "n", "统计量", "均值 A", "均值 B",
                            "p（未校正）", "p（校正后）", "效应量", "校正后显著"], rows))
        L.append("")
        L.append("注意：未校正 p 值仅用于展示校正效果；任何“显著”的结论以校正后 p 值为准。")
        L.append("")
    L.append("## 8. 结果解读")
    L.append("")
    for s in interp.get("statements", []):
        L.append("- " + s)
    L.append("")
    L.append("### 8.1 统计显著 vs 实际意义")
    for s in interp.get("statistical_vs_practical", []):
        L.append("- " + s)
    L.append("")
    L.append("### 8.2 置信区间怎么读（以及不要怎么读）")
    for s in interp.get("not_applicable", []):
        L.append("- " + s)
    L.append("")
    L.append("## 9. 剩余不确定性与需要人工确认的环节")
    L.append("")
    for s in interp.get("needs_human_confirmation", []):
        L.append("- " + s)
    for s in (context.get("uncertainty") or []):
        L.append("- " + s)
    L.append("")
    if sensitivity:
        L.append("### 9.1 敏感性分析（用于判断结论是否稳健）")
        L.append("")
        shown = False
        for name, item in sensitivity.items():
            if not isinstance(item, dict):
                continue
            shown = True
            L.append("- %s：%s" % (item.get("label", name), item.get("summary", "—")))
        if not shown:
            L.append("- %s" % (sensitivity.get("note")
                               or "未触发敏感性分析（无重复记录或异常值过少）。"))
        L.append("")
    charts = context.get("chart_plan") or []
    L.append("## 10. 建议图表（本 Skill 不生成图片，仅给选图依据）")
    L.append("")
    if charts:
        rows = [[c.get("figure"), c.get("why"), c.get("applicable_when")]
                for c in charts]
        L.append(_md_table(["图", "为什么选它", "适用条件"], rows))
        L.append("")
        L.append("说明：目标运行环境无绘图库，且提交包只收文本文件，因此本 Skill "
                 "不生成图片；上表把\"该画什么、为什么\"写清楚，数值一律取自 "
                 "第 2/5/6 节，避免图与表对不上。")
    else:
        L.append("无可推荐图表（缺少数值型分析变量）。")
    L.append("")
    L.append("## 11. 复现信息")
    L.append("")
    L.append(_md_table(["项目", "值"], [
        ["数据 SHA-256", meta.get("data_sha256") or "（内嵌数据）"],
        ["统计后端", (assumptions.get("backend") or {}).get("backend")],
        ["SciPy 版本", (assumptions.get("backend") or {}).get("scipy_version")],
        ["NumPy 版本", (assumptions.get("backend") or {}).get("numpy_version")],
        ["bootstrap 次数 / 随机种子", "%d / %d" % (context.get("n_boot", 2000),
                                                context.get("seed", 20260101))],
        ["决策矩阵", plan.get("matrix_path")],
        ["运行状态", context.get("status")],
    ]))
    L.append("")
    L.append("## 12. 自查清单（常见误用对照）")
    L.append("")
    mis = context.get("misuse_check") or []
    rows = [[m.get("pattern"), m.get("status"), m.get("evidence")] for m in mis]
    L.append(_md_table(["误用模式", "本报告状态", "证据"], rows))
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成 Markdown 统计报告（数字来自结果对象）。")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--data", default=None)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json", default=None, help="已有 stage_test/effects JSON（可选）")
    args = ap.parse_args(argv)
    try:
        df, meta = load_case_data(args.case, args.data)
        quality = audit_quality(df, meta)
        design = infer_design(df, meta, quality)
        frame, info = resolve_analysis_frame(df, meta, quality, design)
        assumptions = run_assumptions(frame, info["design"], args.alpha)
        plan = choose_test(info["design"], assumptions, None, args.alpha)
        test = run_test(frame, info["design"], plan, args.alpha)
        posthoc = run_posthoc(frame, info["design"], plan, args.alpha)
        effects = compute_effects(frame, info["design"], plan, test, args.alpha)
        desc = describe_numeric(frame, meta)
        gdesc = describe_groups(frame, info["design"], meta)
        interp = build_interpretation(meta, info["design"], assumptions, plan, test,
                                      effects, posthoc, args.alpha)
        context = {"meta": meta, "design": info["design"], "quality": quality,
                   "cleaning": info, "descriptives": desc,
                   "group_descriptives": gdesc, "assumptions": assumptions,
                   "plan": plan, "test_result": test, "effects": effects,
                   "posthoc": posthoc, "interpretation": interp,
                   "alpha": args.alpha, "status": "ok",
                   "uncertainty": (meta.get("uncertainty") or [])
                   + (info.get("uncertainty") or [])
                   + (assumptions.get("uncertainty") or [])}
        md = build_report(context)
    except Exception as exc:
        os.makedirs(args.out, exist_ok=True)
        print(json.dumps({"status": "failed",
                          "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False, indent=2))
        return 2
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "report.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(md)
    print(json.dumps({"status": "ok", "report_path": path,
                      "report_chars": len(md)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
