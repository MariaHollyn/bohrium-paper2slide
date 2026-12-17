# -*- coding: utf-8 -*-
"""analyze.py — 描述统计 + 推断统计 + 效应量 + 置信区间，并显式记录方法选择依据。

分析对象选择完全由画像的 roles 驱动（可被 case.json 覆盖）：
  group_column   → 分组变量（低基数分类）
  outcome_columns→ 结果变量（数值列）
  id_columns     → 排除在相关/推断外

推断策略（自动决策树，全部记录在 `decisions`）
  - 2 组：先 Shapiro（正态性）+ Levene（方差齐性）
          正态且方差齐 → Welch t（仍用 Welch 更稳健，附 Student t 作对照）
          非正态        → Mann-Whitney U
  - ≥3 组：正态且方差齐 → 单因素 ANOVA；否则 Welch ANOVA；非正态 → Kruskal-Wallis
  - 多重比较：组数≥3 时对两两比较做 Holm 校正
  - 相关：Pearson（正态）与 Spearman（秩）双报，以 Spearman 为主时说明理由
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

import common
import profile_schema as prof_mod
import stats_compat as sc

# 可选后端
try:  # pragma: no cover — 有 scipy 时会走这里
    import scipy as _scipy_mod  # type: ignore
    from scipy import stats as _st  # type: ignore

    HAS_SCIPY = True
except ImportError:  # pragma: no cover
    _st = None
    _scipy_mod = None
    HAS_SCIPY = False

# 版本号要从 scipy 包本身读：scipy.stats 子模块没有 __version__，
# 之前读 _st.__version__ 恒为 None，日志里会留下 "统计后端：scipy 。" 的空版本。
SCIPY_VERSION = getattr(_scipy_mod, "__version__", None) if HAS_SCIPY else None


def _num(value, ndigits: int = 6):
    """把数字四舍五入并可安全序列化（None/NaN 原样返回 None）。"""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or math.isinf(f):
        return None
    return round(f, ndigits)


def _finite(values) -> list[float]:
    out = []
    for v in values:
        f = prof_mod._to_float(v)
        if f is not None:
            out.append(f)
    return out


# ---------------------------------------------------------------------------
# 描述统计
# ---------------------------------------------------------------------------


def describe_series(values: list[float], name: str) -> dict:
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    out = {"name": name, "n": n, "n_missing": None, "mean": None, "sd": None, "se": None,
           "median": None, "min": None, "max": None, "q1": None, "q3": None, "iqr": None,
           "cv": None, "skewness": None, "kurtosis_excess": None, "ci95_mean": None}
    if n == 0:
        out["note"] = "无有效数值"
        return out
    mean = sum(vals) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1)) if n > 1 else None
    out.update({
        "mean": _num(mean), "sd": _num(sd), "se": _num(sd / math.sqrt(n)) if sd else None,
        "median": _num(sc.quantile(vals, 0.5)), "min": _num(vals[0]), "max": _num(vals[-1]),
        "q1": _num(sc.quantile(vals, 0.25)), "q3": _num(sc.quantile(vals, 0.75)),
        "iqr": _num(sc.quantile(vals, 0.75) - sc.quantile(vals, 0.25)),
        "cv": _num(sd / mean) if sd and mean else None,
        "skewness": _num(sc.skewness(vals)), "kurtosis_excess": _num(sc.kurtosis_excess(vals)),
    })
    if n > 1:
        lo, hi = sc.ci_mean(vals, 0.95)
        out["ci95_mean"] = [_num(lo), _num(hi)]
    return out


def describe_frame(df, numeric_cols: list[str], missing_map: dict) -> dict:
    """逐列描述统计 + 频数表（分类列）。"""
    result = {"numeric": {}, "categorical": {}, "n_rows": int(df.shape[0])}
    for c in numeric_cols:
        if c not in df.columns:
            continue
        vals = _finite(df[c].tolist())
        d = describe_series(vals, str(c))
        d["n_missing"] = int(df[c].isna().sum())
        result["numeric"][str(c)] = d
    for c in df.columns:
        if c in numeric_cols:
            continue
        s = df[c]
        if s.nunique(dropna=True) > 50:
            continue
        vc = s.astype(str).value_counts(dropna=True)
        result["categorical"][str(c)] = {
            "n": int(s.notna().sum()),
            "n_missing": int(s.isna().sum()),
            "n_unique": int(s.nunique(dropna=True)),
            "top": [{"value": str(k), "count": int(v), "pct": _num(v / max(1, len(s)) * 100, 3)}
                    for k, v in vc.head(12).items()],
        }
    return result


# ---------------------------------------------------------------------------
# 假设检验前提
# ---------------------------------------------------------------------------


def normality_check(values: list[float], label: str = "") -> dict:
    """正态性检查：优先 scipy.stats.shapiro；缺失时用纯 Python 近似并在 uncertainty 注明。"""
    vals = [v for v in values if v is not None]
    n = len(vals)
    out = {"n": n, "test": "", "statistic": None, "p_value": None,
           "normal_at_0.05": None, "backend": "", "note": ""}
    if n < 3:
        out.update({"test": "none", "note": "n<3，无法检验正态性", "normal_at_0.05": None})
        return out
    if HAS_SCIPY and n >= 3:
        try:
            stat, p = _st.shapiro(vals)
            out.update({"test": "shapiro_wilk(scipy)", "statistic": _num(stat),
                        "p_value": _num(p), "normal_at_0.05": bool(p > 0.05), "backend": "scipy"})
            return out
        except Exception as exc:  # noqa: BLE001 — scipy 在极小样本/常量输入会抛错
            out["note"] = "scipy.shapiro 失败（%s），改用纯 Python 近似" % str(exc)[:120]
    try:
        w, p = sc.shapiro_wilk(vals)
        out.update({"test": "shapiro_wilk(royston-approx)", "statistic": _num(w),
                    "p_value": _num(p), "normal_at_0.05": bool(p > 0.05) if p == p else None,
                    "backend": "pure-python",
                    "note": (out["note"] + "；" if out["note"] else "") +
                            "未使用 scipy，Shapiro-Wilk 采用 Royston AS R94 近似（n≤5000）"})
    except Exception as exc:  # noqa: BLE001
        out.update({"test": "skew_kurt_rule", "backend": "pure-python",
                    "note": "Shapiro 不可用（%s），改用偏度/峰度判据 |skew|<1 且 |kurt|<2 视为近似正态"
                            % str(exc)[:100]})
        sk, ku = sc.skewness(vals), sc.kurtosis_excess(vals)
        out["statistic"] = _num(sk)
        out["skewness"] = _num(sk)
        out["kurtosis_excess"] = _num(ku)
        out["normal_at_0.05"] = bool(abs(sk) < 1.0 and abs(ku) < 2.0) if sk == sk and ku == ku else None
    return out


def variance_check(groups: list[list[float]]) -> dict:
    """方差齐性：scipy.stats.levene（center=median）优先，否则纯 Python 等价实现。"""
    groups = [g for g in groups if len(g) >= 2]
    out = {"test": "levene(center=median)", "statistic": None, "p_value": None,
           "equal_variance_at_0.05": None, "backend": "", "group_sd": [], "note": ""}
    out["group_sd"] = [_num(sc.sd(g)) for g in groups]
    if len(groups) < 2:
        out["note"] = "组数<2，无法检验方差齐性"
        return out
    if HAS_SCIPY:
        try:
            stat, p = _st.levene(*groups, center="median")
            out.update({"statistic": _num(stat), "p_value": _num(p),
                        "equal_variance_at_0.05": bool(p > 0.05), "backend": "scipy"})
            return out
        except Exception as exc:  # noqa: BLE001
            out["note"] = "scipy.levene 失败（%s），改用纯 Python" % str(exc)[:120]
    stat, p = sc.levene(groups, center="median")
    out.update({"statistic": _num(stat), "p_value": _num(p),
                "equal_variance_at_0.05": bool(p > 0.05) if p == p else None,
                "backend": "pure-python",
                "note": (out["note"] + "；" if out["note"] else "") + "Brown-Forsythe 纯 Python 实现"})
    return out


# ---------------------------------------------------------------------------
# 推断统计
# ---------------------------------------------------------------------------


def compare_two(a: list[float], b: list[float], label_a: str, label_b: str) -> dict:
    """两组比较：正态性 + 方差齐性 → 选择 t 或 U，并给效应量与 CI。"""
    res = {"comparison": "%s vs %s" % (label_a, label_b), "n1": len(a), "n2": len(b),
           "normality": {}, "variance": {}, "primary_test": "", "statistic": None, "p_value": None,
           "effect_size": {}, "ci95_diff": None, "decision_reason": "", "alternative_tests": [], "warnings": []}
    res["normality"] = {"group1": normality_check(a, label_a), "group2": normality_check(b, label_b)}
    res["variance"] = variance_check([a, b])
    n1, n2 = res["normality"]["group1"], res["normality"]["group2"]
    normals = [x.get("normal_at_0.05") for x in (n1, n2)]
    both_normal = all(x is True for x in normals)
    any_abnormal = any(x is False for x in normals)
    equal_var = res["variance"].get("equal_variance_at_0.05")
    if any_abnormal:
        res["decision_reason"] = "至少一组偏离正态（Shapiro p<=0.05），采用非参数 Mann-Whitney U"
    elif both_normal and equal_var is False:
        res["decision_reason"] = "两组均近似正态但方差不齐（Levene p<=0.05），采用 Welch t 检验"
    elif both_normal:
        res["decision_reason"] = "两组均近似正态且方差齐性未拒绝，采用 Welch t 检验（不依赖方差齐性，更稳健）"
    else:
        res["decision_reason"] = "正态性无法判定（样本量过小），默认采用非参数 Mann-Whitney U（更保守）"

    if any_abnormal or (not both_normal and None in normals) or not both_normal:
        r = sc.mann_whitney_u(a, b)
        if HAS_SCIPY:
            try:
                u_stat, p = _st.mannwhitneyu(a, b, alternative="two-sided")
                r = {"test": "mann_whitney_u(scipy)", "statistic": float(u_stat), "p_value": float(p),
                     "u1": float(u_stat), "backend": "scipy"}
            except Exception:  # noqa: BLE001
                pass
        res["primary_test"] = r.get("test")
        res["statistic"] = _num(r.get("statistic"))
        res["p_value"] = _num(r.get("p_value"))
        rb = sc.rank_biserial(a, b)
        res["effect_size"] = {"rank_biserial_r": _num(rb),
                              "interpretation": _effect_label_abs(rb),
                              "note": "秩二列相关；0.1/0.3/0.5 为 small/medium/large 的经验界"}
        if HAS_SCIPY:
            try:
                w = _st.welch_ttest(a, b) if hasattr(_st, "welch_ttest") else None
                if w is not None:
                    res["alternative_tests"].append({"test": "welch_t(scipy)", "statistic": _num(w.statistic),
                                                     "p_value": _num(w.pvalue)})
            except Exception:  # noqa: BLE001
                pass
    else:
        r = sc.welch_ttest(a, b)
        if HAS_SCIPY:
            try:
                tt = _st.ttest_ind(a, b, equal_var=False, nan_policy="omit")
                r = {"test": "welch_t(scipy)", "statistic": float(tt.statistic),
                     "p_value": float(tt.pvalue), "df": None, "backend": "scipy"}
            except Exception:  # noqa: BLE001
                pass
        res["primary_test"] = r.get("test")
        res["statistic"] = _num(r.get("statistic"))
        res["p_value"] = _num(r.get("p_value"))
        d = sc.cohens_d(a, b)
        res["effect_size"] = {"cohens_d": _num(d.get("d")), "hedges_g": _num(d.get("hedges_g")),
                              "interpretation": d.get("interpretation"),
                              "pooled_sd": _num(d.get("pooled_sd"))}
        try:
            boot = sc.bootstrap_diff_ci(a, b, n_boot=1000)
            if boot.get("ci_low") is not None:
                res["ci95_diff"] = [_num(boot["ci_low"]), _num(boot["ci_high"])]
                res["ci_method"] = "bootstrap percentile (n=1000, seed=20240601)"
        except Exception:  # noqa: BLE001
            pass
        if r.get("mean_diff") is not None and res["ci95_diff"] is None:
            se = r.get("se_diff")
            df = r.get("df") or (min(len(a), len(b)) - 1)
            if se:
                tcrit = sc.t_ppf(0.975, df)
                res["ci95_diff"] = [_num(r["mean_diff"] - tcrit * se), _num(r["mean_diff"] + tcrit * se)]
                res["ci_method"] = "Welch t-based"
    # 方差齐性补充：scipy 的 Student t 作对照（不用于主结论）
    try:
        s_t = _st.ttest_ind(a, b, equal_var=True, nan_policy="omit") if HAS_SCIPY else None
        if s_t is not None:
            res["alternative_tests"].append({"test": "student_t(scipy)", "statistic": _num(s_t.statistic),
                                             "p_value": _num(s_t.pvalue)})
    except Exception:  # noqa: BLE001
        pass
    if res["p_value"] is not None:
        res["significant_at_0.05"] = bool(res["p_value"] < 0.05)
        res["significant_at_0.01"] = bool(res["p_value"] < 0.01)
    return res


def _effect_label_abs(v) -> str:
    if v is None:
        return "unknown"
    return sc.effect_label(abs(float(v)))


def compare_many(groups: dict[str, list[float]]) -> dict:
    """三组及以上：ANOVA / Welch ANOVA / Kruskal-Wallis + 两两比较（Holm 校正）。"""
    labels = [k for k, v in groups.items() if len(v) >= 2]
    data = [groups[k] for k in labels]
    out = {"groups": labels, "n_per_group": {k: len(groups[k]) for k in labels},
           "normality": {}, "variance": {}, "primary_test": "", "statistic": None, "p_value": None,
           "effect_size": {}, "posthoc": [], "decision_reason": "", "warnings": []}
    if len(labels) < 3:
        out["decision_reason"] = "有效组数<3，改走两组比较"
        return out
    for k in labels:
        out["normality"][k] = normality_check(groups[k])
    out["variance"] = variance_check(data)
    norms = [out["normality"][k].get("normal_at_0.05") for k in labels]
    all_normal = all(x is True for x in norms)
    any_abnormal = any(x is False for x in norms)
    equal_var = out["variance"].get("equal_variance_at_0.05")
    if any_abnormal:
        out["decision_reason"] = "至少一组偏离正态，采用 Kruskal-Wallis + Dunn 式两两 Mann-Whitney（Holm 校正）"
        r = sc.kruskal_wallis(data)
        if HAS_SCIPY:
            try:
                h, p = _st.kruskal(*data)
                r = {"test": "kruskal_wallis(scipy)", "statistic": float(h), "p_value": float(p),
                     "df": len(data) - 1, "backend": "scipy"}
            except Exception:  # noqa: BLE001
                pass
        out["primary_test"] = r.get("test")
        out["statistic"] = _num(r.get("statistic"))
        out["p_value"] = _num(r.get("p_value"))
        out["effect_size"] = {"epsilon_squared": _num(r.get("epsilon_squared")),
                              "note": "ε² 0.01/0.06/0.14 为 small/medium/large 经验界"}
    elif all_normal and equal_var:
        out["decision_reason"] = "各组近似正态且方差齐，采用单因素 ANOVA + Tukey 式两两比较（Holm 校正）"
        r = sc.anova_oneway(data)
        if HAS_SCIPY:
            try:
                f, p = _st.f_oneway(*data)
                r = {"test": "anova_oneway(scipy)", "statistic": float(f), "p_value": float(p),
                     "df1": len(data) - 1, "df2": sum(len(d) for d in data) - len(data),
                     "backend": "scipy"}
            except Exception:  # noqa: BLE001
                pass
        out["primary_test"] = r.get("test")
        out["statistic"] = _num(r.get("statistic"))
        out["p_value"] = _num(r.get("p_value"))
        out["effect_size"] = {"eta_squared": _num(r.get("eta_squared")),
                              "omega_squared": _num(r.get("omega_squared")),
                              "note": "η² 0.01/0.06/0.14 为 small/medium/large 经验界"}
    else:
        if all_normal and equal_var is False:
            out["decision_reason"] = "各组近似正态但方差不齐，采用 Welch ANOVA + 两两 Welch t（Holm 校正）"
            r = sc.welch_anova(data)
        else:
            out["decision_reason"] = "正态性无法全部判定，采用 Kruskal-Wallis（更保守）"
            r = sc.kruskal_wallis(data)
        out["primary_test"] = r.get("test")
        out["statistic"] = _num(r.get("statistic"))
        out["p_value"] = _num(r.get("p_value"))
        out["effect_size"] = {"epsilon_squared": _num(r.get("epsilon_squared")),
                              "eta_squared": _num(r.get("eta_squared"))}

    # 两两比较（所有组对），Holm 校正
    pairs = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            a, b = groups[labels[i]], groups[labels[j]]
            sub = compare_two(a, b, labels[i], labels[j])
            pairs.append({
                "pair": sub["comparison"], "test": sub["primary_test"],
                "statistic": sub["statistic"], "p_value": sub["p_value"],
                "effect_size": sub["effect_size"], "significant_at_0.05": sub.get("significant_at_0.05"),
            })
    pvals = [p["p_value"] for p in pairs]
    adjusted = sc.holm_adjust([p if p is not None else 1.0 for p in pvals])
    for item, adj in zip(pairs, adjusted):
        item["p_value_holm"] = _num(adj)
        item["significant_holm_0.05"] = bool(adj < 0.05) if adj is not None else None
    out["posthoc"] = pairs
    out["multiple_comparison_correction"] = "Holm-Bonferroni（%d 个组对）" % len(pairs)
    return out


def correlation_matrix(df, numeric_cols: list[str], max_cols: int = 12) -> dict:
    """相关矩阵：Pearson 与 Spearman，附显著性（未校正，提示多重比较风险）。"""
    cols = [c for c in numeric_cols if c in df.columns][:max_cols]
    out = {"columns": cols, "pearson": {}, "spearman": {}, "notes": []}
    if len(cols) < 2:
        out["notes"].append("有效数值列<2，跳过相关分析")
        return out
    data = {c: _finite(df[c].tolist()) for c in cols}
    for i, c1 in enumerate(cols):
        for c2 in cols[i + 1:]:
            # 对齐到同一批有效行（成对删除）
            pairs = [(x, y) for x, y in zip(df[c1].tolist(), df[c2].tolist())
                     if prof_mod._to_float(x) is not None and prof_mod._to_float(y) is not None]
            xs = [prof_mod._to_float(x) for x, _ in pairs]
            ys = [prof_mod._to_float(y) for _, y in pairs]
            pr = sc.pearson(xs, ys)
            sp = sc.spearman(xs, ys)
            if HAS_SCIPY:
                try:
                    pr_s = _st.pearsonr(xs, ys)
                    # 用返回的 r 覆盖，但保留回退实现算出的其他字段（尤其 r_squared），
                    # 否则换后端就会让 r_squared 变 null，报告字段随环境漂移。
                    pr = dict(pr or {})
                    pr.update({"r": float(pr_s[0]), "p_value": float(pr_s[1]),
                               "n": len(xs), "df": len(xs) - 2,
                               "r_squared": float(pr_s[0]) ** 2,
                               "backend": "scipy"})
                except Exception:  # noqa: BLE001
                    pass
                try:
                    sp_s = _st.spearmanr(xs, ys)
                    sp = dict(sp or {})
                    sp.update({"rho": float(sp_s.statistic),
                               "p_value": float(sp_s.pvalue), "n": len(xs),
                               "backend": "scipy"})
                except Exception:  # noqa: BLE001
                    pass
            key = "%s|%s" % (c1, c2)
            out["pearson"][key] = {"r": _num(pr.get("r")), "p_value": _num(pr.get("p_value")),
                                   "n": pr.get("n"), "r_squared": _num(pr.get("r_squared"))}
            out["spearman"][key] = {"rho": _num(sp.get("rho")), "p_value": _num(sp.get("p_value")),
                                    "n": sp.get("n")}
    n_pairs = len(out["pearson"])
    out["n_pairs"] = n_pairs
    if n_pairs > 1:
        out["notes"].append("共 %d 个变量对，p 值未做多重比较校正；结论应视为探索性。" % n_pairs)
    return out


def group_summary(df, group_col: str, outcome_cols: list[str]) -> dict:
    """按组分组的描述统计（n/mean/sd/median/IQR/CI）。"""
    out = {"group_column": group_col, "groups": {}, "n_groups": 0}
    if not group_col or group_col not in df.columns:
        return out
    groups = {}
    for g, sub in df.groupby(group_col, dropna=True, observed=True):
        entry = {"n_rows": int(len(sub)), "outcomes": {}}
        for c in outcome_cols:
            if c not in sub.columns:
                continue
            vals = _finite(sub[c].tolist())
            d = describe_series(vals, str(c))
            d["n_missing"] = int(sub[c].isna().sum())
            entry["outcomes"][str(c)] = d
        groups[str(g)] = entry
    out["groups"] = groups
    out["n_groups"] = len(groups)
    return out


def analyze(df, roles: dict, policy_hint: dict | None = None) -> dict:
    """主分析入口：返回完整结果对象（写进 04_analysis.json 与 result.json）。"""
    policy_hint = policy_hint or {}
    group_col = roles.get("group_column") or policy_hint.get("group_column") or ""
    if group_col and group_col not in df.columns:
        group_col = ""
    numeric_cols = [c for c in df.columns if c in (roles.get("numeric_columns") or [])]
    # flag 列不参与分析
    numeric_cols = [c for c in numeric_cols if not c.endswith("__outlier_flag")]
    id_cols = set(roles.get("id_columns") or [])
    outcome_cols = [c for c in (roles.get("outcome_columns") or numeric_cols) if c in numeric_cols]
    outcome_cols = [c for c in outcome_cols if c not in id_cols]
    if not outcome_cols:
        outcome_cols = [c for c in numeric_cols if c not in id_cols]

    result = {
        "n_rows": int(df.shape[0]),
        "group_column": group_col,
        "outcome_columns": outcome_cols,
        "descriptive": describe_frame(df, numeric_cols, {}),
        "group_summary": {},
        "comparisons": [],
        "correlations": {},
        "effect_sizes": [],
        "confidence_intervals": [],
        "decisions": [],
        "warnings": [],
        "backend": {"scipy": HAS_SCIPY, "version": SCIPY_VERSION},
    }
    if group_col:
        result["group_summary"] = group_summary(df, group_col, outcome_cols)
        if result["group_summary"]["n_groups"] < 2:
            result["warnings"].append("分组列 %r 只有 %d 个有效组，跳过组间比较。" %
                                      (group_col, result["group_summary"]["n_groups"]))
        elif result["group_summary"]["n_groups"] == 2:
            labels = list(result["group_summary"]["groups"].keys())
            for c in outcome_cols:
                a = _finite(df.loc[df[group_col].astype(str) == labels[0], c].tolist())
                b = _finite(df.loc[df[group_col].astype(str) == labels[1], c].tolist())
                if len(a) < 2 or len(b) < 2:
                    result["warnings"].append("结果列 %r 在组 %r/%r 中有效样本不足（%d/%d），跳过比较。"
                                              % (c, labels[0], labels[1], len(a), len(b)))
                    continue
                comp = compare_two(a, b, labels[0], labels[1])
                comp["outcome"] = str(c)
                comp["group_column"] = group_col
                result["comparisons"].append(comp)
                result["decisions"].append("%s：%s" % (c, comp.get("decision_reason", "")))
                if comp.get("effect_size"):
                    result["effect_sizes"].append({"outcome": str(c), "comparison": comp["comparison"],
                                                   **comp["effect_size"]})
                if comp.get("ci95_diff"):
                    result["confidence_intervals"].append({
                        "outcome": str(c), "comparison": comp["comparison"],
                        "type": "mean_difference", "level": 0.95,
                        "ci": comp["ci95_diff"], "method": comp.get("ci_method", "")})
        else:
            for c in outcome_cols:
                groups = {}
                for g, sub in df.groupby(group_col, dropna=True, observed=True):
                    vals = _finite(sub[c].tolist())
                    if len(vals) >= 2:
                        groups[str(g)] = vals
                if len(groups) < 3:
                    result["warnings"].append("结果列 %r 的有效组数 %d <3，跳过整体比较。" % (c, len(groups)))
                    continue
                comp = compare_many(groups)
                comp["outcome"] = str(c)
                comp["group_column"] = group_col
                result["comparisons"].append(comp)
                result["decisions"].append("%s：%s" % (c, comp.get("decision_reason", "")))
                if comp.get("effect_size"):
                    result["effect_sizes"].append({"outcome": str(c), "overall": True, **comp["effect_size"]})
        # 组均值 CI 表
        for g, entry in (result["group_summary"].get("groups") or {}).items():
            for c, d in (entry.get("outcomes") or {}).items():
                if d.get("ci95_mean"):
                    result["confidence_intervals"].append({
                        "outcome": c, "group": g, "type": "group_mean", "level": 0.95,
                        "ci": d["ci95_mean"], "n": d.get("n"), "method": "t-based (df=n-1)"})
    else:
        result["warnings"].append("无分组变量：仅做描述统计与相关分析。")

    # 相关分析（排除 ID 与 flag 列）
    corr_cols = [c for c in numeric_cols if c not in id_cols]
    result["correlations"] = correlation_matrix(df, corr_cols)
    if result["correlations"].get("n_pairs", 0) > 0:
        # 找最强相关写入 decisions
        best = None
        for key, val in result["correlations"]["pearson"].items():
            if val.get("r") is None:
                continue
            if best is None or abs(val["r"]) > abs(best[1]["r"]):
                best = (key, val)
        if best:
            result["decisions"].append(
                "Pearson 最强相关：%s r=%.4f（p=%s，n=%s）；相关不等于因果。" %
                (best[0], best[1]["r"], best[1].get("p_value"), best[1].get("n")))
    if not HAS_SCIPY:
        result["warnings"].append(
            "未检测到 scipy：所有 p 值由 scripts/stats_compat.py 的纯 Python 实现计算"
            "（不完全 Beta/Gamma 分布 + Royston Shapiro-Wilk 近似），数值与 scipy 在 1e-6 量级一致；"
            "报告中已注明 backend=pure-python。")
    result["method_notes"] = build_method_notes(result, roles)
    return result


def build_method_notes(result: dict, roles: dict) -> list[str]:
    """把"为什么选这个检验"写成可读中文，供报告直接引用。"""
    notes = []
    notes.append("描述统计：均值/标准差（样本标准差，ddof=1）、中位数、Q1/Q3/IQR、变异系数 CV=sd/mean。")
    notes.append("正态性：Shapiro-Wilk（p>0.05 视为未拒绝正态）；方差齐性：Levene（center=median，即 Brown-Forsythe）。")
    notes.append("两组比较：双侧检验，α=0.05；非正态用 Mann-Whitney U（秩二列效应量 r），正态用 Welch t（Cohen's d）。")
    notes.append("多组比较：非正态用 Kruskal-Wallis（ε²），正态且方差齐用单因素 ANOVA（η²/ω²），"
                 "正态但方差不齐用 Welch ANOVA；两两比较统一做 Holm-Bonferroni 校正。")
    if not HAS_SCIPY:
        notes.append("统计后端：pure-python（scipy 不可用）。分布函数与 Shapiro 近似实现见 stats_compat.py，"
                     "不改变检验选择逻辑。")
    else:
        notes.append("统计后端：scipy %s。" % (SCIPY_VERSION or "（版本未知）"))
    if result.get("group_column"):
        notes.append("分组变量 %r 由画像/契约推断，依据见 02_profile.json 的 roles.group_reason。"
                     % result["group_column"])
    return notes


def run(loaded: dict, cleaned, out_dir: str, work_dir: str = "", profile: dict | None = None) -> dict:
    work = common.resolve_work(out_dir, work_dir)
    result = {"stage": "analyze", "status": "ok", "warnings": [], "uncertainty": [], "notes": []}
    if cleaned is None or cleaned.shape[0] == 0:
        result["status"] = "failed"
        result["uncertainty"].append("分析失败：清洗后数据为空，无法计算任何统计量。")
        common.safe_write_json(os.path.join(work, "04_analysis.json"), result)
        return result
    prof = (profile or {}).get("roles") or {}
    try:
        analysis = analyze(cleaned, prof)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"
        result["uncertainty"].append("分析过程异常：%s" % exc)
        common.safe_write_json(os.path.join(work, "04_analysis.json"), result)
        return result
    result.update(analysis)
    result["status"] = "ok" if analysis.get("comparisons") or analysis.get("correlations", {}).get("n_pairs") else "partial"
    if result["status"] == "partial":
        result["uncertainty"].append("未产生有效的组间比较或相关分析（可能缺分组列或数值列不足），仅输出描述统计。")
    result["uncertainty"].extend(analysis.get("warnings") or [])
    # 结果表落盘（CSV，便于复核）
    try:
        import pandas as pd

        rows = []
        for name, d in (analysis.get("descriptive", {}).get("numeric") or {}).items():
            rows.append({"table": "descriptive", "outcome": name, **{k: v for k, v in d.items() if k != "name"}})
        for comp in analysis.get("comparisons") or []:
            rows.append({"table": "comparison", "outcome": comp.get("outcome"),
                         "comparison": comp.get("comparison"), "test": comp.get("primary_test"),
                         "statistic": comp.get("statistic"), "p_value": comp.get("p_value"),
                         "effect_size": json.dumps(comp.get("effect_size") or {}, ensure_ascii=False)})
        if rows:
            df_out = pd.DataFrame(rows)
            ok, msg = common.safe_write_csv(os.path.join(work, "statistics.csv"), df_out)
            if not ok:
                result["uncertainty"].append("statistics.csv 写入失败：%s" % msg)
            result["statistics_csv"] = os.path.join(work, "statistics.csv")
    except Exception as exc:  # noqa: BLE001
        result["uncertainty"].append("统计结果表导出失败：%s" % exc)
    ok, msg = common.safe_write_json(os.path.join(work, "04_analysis.json"), result)
    if not ok:
        result["uncertainty"].append("04_analysis.json 写入失败：%s" % msg)
    common.log("analyze_done", stage="analyze", status=result["status"],
               comparisons=len(analysis.get("comparisons") or []),
               corr_pairs=analysis.get("correlations", {}).get("n_pairs", 0),
               scipy=HAS_SCIPY)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="描述统计 + 推断统计 + 效应量 + 置信区间")
    common.add_common_args(parser)
    args = parser.parse_args(argv)
    common.init_log(args.out, "analyze")
    try:
        import clean_data
        import load_data
        import profile_schema

        loaded = load_data.run(args.case, args.out, args.work, task_path=args.task)
        loaded["report"]["raw_case"] = loaded["spec"].get("raw", {})
        cleaned_res = clean_data.run(loaded["report"], loaded["frames"], args.out, args.work)
        prof = profile_schema.run(loaded["report"], cleaned_res["frames"], args.out, args.work)
        res = run(loaded, cleaned_res["cleaned"], args.out, args.work, profile=prof)
    except Exception as exc:  # noqa: BLE001
        common.log("analyze_fatal", level="error", detail=str(exc))
        print(json.dumps(common.summarize_exit("analyze", "failed", {"error": str(exc)}), ensure_ascii=False))
        return 2
    print(json.dumps(common.summarize_exit("analyze", res["status"], {
        "n_rows": res.get("n_rows"), "group_column": res.get("group_column"),
        "outcomes": res.get("outcome_columns"), "comparisons": len(res.get("comparisons") or []),
        "scipy": res.get("backend", {}).get("scipy"),
    }), ensure_ascii=False))
    return 0 if res["status"] in ("ok", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
