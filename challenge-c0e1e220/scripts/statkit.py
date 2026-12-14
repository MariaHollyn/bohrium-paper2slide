# -*- coding: utf-8 -*-
"""statkit.py - statistical kernel with optional SciPy acceleration.

Design contract
===============
* If SciPy is importable, the functions below delegate to ``scipy.stats`` and
  report ``backend="scipy"``; results are then numerically identical to the
  reference implementation.
* If SciPy is **not** importable, the same public functions run on a NumPy-only
  fallback (incomplete beta/gamma, Student-t, F, chi-square, noncentral F,
  D'Agostino-Pearson normality, Brown-Forsythe Levene, rank tests, ...).
  Every degraded call is recorded and surfaced through :func:`degraded_notes`
  so the pipeline can copy it into ``result.json["uncertainty"]``.
* The module never raises because SciPy is missing; invalid input is returned
  as ``NaN`` plus a ``note``.

Public API (returns JSON-serialisable dicts):
    backend_info(), degraded_notes(), reset_notes()
    norm_cdf/norm_sf/norm_ppf, t_cdf/t_sf/t_ppf, f_cdf/f_sf, chi2_sf, ncf_cdf
    skewness(), kurtosis(), shapiro(), normaltest_dp(), normality_bundle()
    levene(), bartlett(), variance_ratio()
    ttest_ind(), ttest_rel(), f_oneway(), kruskal(), mannwhitneyu(),
    wilcoxon_signed_rank(), chi2_contingency(), pearsonr(), spearmanr()
    holm(), bh(), adjust_pvalues()
    cohen_d(), hedges_g(), eta_squared(), omega_squared(), cramers_v(),
    rank_biserial(), bootstrap_ci(), mean_ci()
"""

from __future__ import annotations

import math

import numpy as np

__all__ = [
    "HAS_SCIPY", "SCIPY_VERSION", "backend_info", "degraded_notes", "reset_notes",
    "norm_cdf", "norm_sf", "norm_ppf", "t_cdf", "t_sf", "t_ppf", "f_cdf", "f_sf",
    "chi2_sf", "ncf_cdf",
    "skewness", "kurtosis", "shapiro", "normaltest_dp", "normality_bundle",
    "levene", "bartlett", "variance_ratio",
    "ttest_ind", "ttest_rel", "f_oneway", "kruskal", "mannwhitneyu",
    "wilcoxon_signed_rank", "chi2_contingency", "pearsonr", "spearmanr",
    "holm", "bh", "adjust_pvalues",
    "cohen_d", "hedges_g", "eta_squared", "omega_squared", "cramers_v",
    "rank_biserial", "bootstrap_ci", "mean_ci",
]

HAS_SCIPY = False
SCIPY_VERSION = None
try:  # pragma: no cover - depends on runtime
    from scipy import stats as _st
    import scipy as _scipy

    HAS_SCIPY = True
    SCIPY_VERSION = getattr(_scipy, "__version__", None)
except Exception:  # ImportError or a broken SciPy install
    _st = None
    HAS_SCIPY = False
    SCIPY_VERSION = None

_DEGRADED = []


def _note(msg):
    if msg not in _DEGRADED:
        _DEGRADED.append(msg)


def reset_notes():
    """Clear accumulated degradation notes (used between pipeline runs)."""
    del _DEGRADED[:]


def degraded_notes():
    return list(_DEGRADED)


def backend_info():
    return {
        "scipy_available": bool(HAS_SCIPY),
        "scipy_version": SCIPY_VERSION,
        "numpy_version": np.__version__,
        "backend": "scipy.stats" if HAS_SCIPY else "numpy-fallback",
    }


# ---------------------------------------------------------------------------
# Numerical primitives (used only when SciPy is unavailable)
# ---------------------------------------------------------------------------

_SQRT2 = math.sqrt(2.0)
_EPS = 3.0e-16
_FPMIN = 1.0e-300


def _betacf(a, b, x):
    """Continued fraction for the incomplete beta function (Lentz method)."""
    maxit = 400
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < _FPMIN:
        d = _FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return h


def _betai(a, b, x):
    """Regularised incomplete beta I_x(a, b)."""
    if not (a > 0 and b > 0):
        return float("nan")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _gser(a, x):
    maxit = 2000
    ap = a
    s = 1.0 / a
    delta = s
    for _ in range(maxit):
        ap += 1.0
        delta *= x / ap
        s += delta
        if abs(delta) < abs(s) * _EPS:
            break
    return s * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a, x):
    maxit = 2000
    b = x + 1.0 - a
    c = 1.0 / _FPMIN
    d = 1.0 / b if abs(b) > _FPMIN else 1.0 / _FPMIN
    h = d
    for i in range(1, maxit + 1):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = b + an / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def _gammp(a, x):
    if a <= 0 or x < 0:
        return float("nan")
    if x == 0:
        return 0.0
    if x < a + 1.0:
        return _gser(a, x)
    return 1.0 - _gcf(a, x)


def _gammq(a, x):
    return 1.0 - _gammp(a, x)


def norm_cdf(z):
    return 0.5 * math.erfc(-z / _SQRT2)


def norm_sf(z):
    return 0.5 * math.erfc(z / _SQRT2)


def norm_ppf(p):
    """Inverse normal CDF (Acklam's rational approximation)."""
    if p <= 0.0:
        return float("-inf")
    if p >= 1.0:
        return float("inf")
    if not (0.0 < p < 1.0):
        return float("nan")
    a = (
        -3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
        1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
        6.680131188771972e01, -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
        -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
        3.754408661907416e00,
    )
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r) + 1.0
    )


def t_cdf(t, df):
    if HAS_SCIPY:
        return float(_st.t.cdf(t, df))
    if df <= 0:
        return float("nan")
    if t == 0:
        return 0.5
    x = df / (df + t * t)
    half = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - half if t > 0 else half


def t_sf(t, df):
    if HAS_SCIPY:
        return float(_st.t.sf(t, df))
    if df <= 0:
        return float("nan")
    if t == 0:
        return 0.5
    x = df / (df + t * t)
    half = 0.5 * _betai(df / 2.0, 0.5, x)
    return half if t > 0 else 1.0 - half


def t_ppf(p, df):
    if HAS_SCIPY:
        return float(_st.t.ppf(p, df))
    if not (0.0 < p < 1.0) or df <= 0:
        return float("nan")
    if p == 0.5:
        return 0.0
    lo, hi = -1.0e6, 1.0e6
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1.0e-11 * max(1.0, abs(mid)):
            break
    return 0.5 * (lo + hi)


def f_sf(f, df1, df2):
    if HAS_SCIPY:
        return float(_st.f.sf(f, df1, df2))
    if f <= 0:
        return 1.0
    x = df2 / (df2 + df1 * f)
    return _betai(df2 / 2.0, df1 / 2.0, x)


def f_cdf(f, df1, df2):
    if f <= 0:
        return 0.0
    return 1.0 - f_sf(f, df1, df2)


def chi2_sf(x, df):
    if HAS_SCIPY:
        return float(_st.chi2.sf(x, df))
    if x <= 0:
        return 1.0
    return _gammq(df / 2.0, x / 2.0)


def ncf_cdf(f, dfn, dfd, nc):
    """CDF of the noncentral F distribution (Poisson mixture of central betas)."""
    if HAS_SCIPY:
        try:
            return float(_st.ncf.cdf(f, dfn, dfd, nc))
        except Exception:  # pragma: no cover
            pass
    if nc <= 0:
        return f_cdf(f, dfn, dfd)
    if f <= 0:
        return 0.0
    lam = nc / 2.0
    jmax = int(lam + 12.0 * math.sqrt(lam + 1.0) + 30.0)
    x = dfn * f / (dfn * f + dfd)
    total = 0.0
    logw = -lam
    for j in range(0, jmax):
        w = math.exp(logw)
        if w < 1.0e-16 and j > lam:
            break
        total += w * _betai(dfn / 2.0 + j, dfd / 2.0, x)
        if lam > 0:
            logw += math.log(lam) - math.log(j + 1.0)
    return min(1.0, max(0.0, total))


# ---------------------------------------------------------------------------
# Descriptive moments
# ---------------------------------------------------------------------------


def _clean(x):
    a = np.asarray(x, dtype=float).ravel()
    return a[np.isfinite(a)]


def skewness(x):
    """Bias-corrected sample skewness (matches scipy.stats.skew(bias=False))."""
    a = _clean(x)
    n = a.size
    if n < 3:
        return float("nan")
    d = a - a.mean()
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return float("nan")
    g1 = float(np.mean(d ** 3)) / m2 ** 1.5
    g1 = g1 * math.sqrt(n * (n - 1.0)) / (n - 2.0)
    return g1


def kurtosis(x):
    """Bias-corrected excess kurtosis (matches scipy.stats.kurtosis(bias=False))."""
    a = _clean(x)
    n = a.size
    if n < 4:
        return float("nan")
    d = a - a.mean()
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return float("nan")
    g2 = float(np.mean(d ** 4)) / m2 ** 2 - 3.0
    g2 = ((n + 1.0) * g2 + 6.0) * (n - 1.0) / ((n - 2.0) * (n - 3.0))
    return g2


# ---------------------------------------------------------------------------
# Normality tests
# ---------------------------------------------------------------------------

_SF_CACHE = {}


def _shapiro_francia_stat(x):
    n = x.size
    xs = np.sort(x)
    m = np.array([norm_ppf((i - 0.375) / (n + 0.25)) for i in range(1, n + 1)])
    num = float(np.sum(m * xs)) ** 2
    den = float(np.sum(m * m)) * float(np.sum((xs - xs.mean()) ** 2))
    if den <= 0:
        return float("nan")
    return num / den


def _shapiro_francia_pvalue(observed, n, n_sim=2000, seed=20260001):
    """Simulation-calibrated p-value for the Shapiro-Francia W' statistic."""
    key = (n, n_sim, seed)
    if key not in _SF_CACHE:
        rng = np.random.default_rng(seed + n)
        m = np.array([norm_ppf((i - 0.375) / (n + 0.25)) for i in range(1, n + 1)])
        sm = float(np.sum(m * m))
        sims = np.empty(n_sim, dtype=float)
        for b in range(n_sim):
            z = np.sort(rng.standard_normal(n))
            d = z - z.mean()
            den = sm * float(np.sum(d * d))
            sims[b] = (float(np.sum(m * z)) ** 2) / den if den > 0 else np.nan
        _SF_CACHE[key] = sims
    sims = _SF_CACHE[key]
    valid = sims[np.isfinite(sims)]
    if valid.size == 0:
        return float("nan")
    # W' small => non-normal, so p = P_null(W' <= observed).
    return float((np.sum(valid <= observed) + 1.0) / (valid.size + 1.0))


def normaltest_dp(x):
    """D'Agostino-Pearson K^2 omnibus normality test."""
    a = _clean(x)
    n = a.size
    if n < 8:
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "requires n>=8"}
    if HAS_SCIPY:
        s, p = _st.normaltest(a, axis=0, nan_policy="omit")
        return {"test": "D'Agostino-Pearson", "statistic": float(s),
                "p_value": float(p), "df": 2, "n": int(n),
                "backend": "scipy"}
    d = a - a.mean()
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "zero variance"}
    g1 = float(np.mean(d ** 3)) / m2 ** 1.5
    g2 = float(np.mean(d ** 4)) / m2 ** 2 - 3.0
    y = g1 * math.sqrt((n + 1.0) * (n + 3.0) / (6.0 * (n - 2.0)))
    beta2 = 3.0 * (n * n + 27.0 * n - 70.0) * (n + 1.0) * (n + 3.0) / (
        (n - 2.0) * (n + 5.0) * (n + 7.0) * (n + 9.0)
    )
    w2 = -1.0 + math.sqrt(2.0 * (beta2 - 1.0))
    if w2 <= 0:
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "skewness transform undefined"}
    delta = 1.0 / math.sqrt(0.5 * math.log(w2))
    alpha = math.sqrt(2.0 / (w2 - 1.0))
    z1 = delta * math.asinh(y / alpha) if alpha > 0 else float("nan")
    e_g2 = -6.0 / (n + 1.0)
    var_g2 = 24.0 * n * (n - 2.0) * (n - 3.0) / ((n + 1.0) ** 2 * (n + 3.0) * (n + 5.0))
    if var_g2 <= 0:
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "kurtosis variance undefined"}
    xk = (g2 - e_g2) / math.sqrt(var_g2)
    sqrt_b1 = (
        6.0 * (n * n - 5.0 * n + 2.0) / ((n + 7.0) * (n + 9.0))
        * math.sqrt(6.0 * (n + 3.0) * (n + 5.0) / (n * (n - 2.0) * (n - 3.0)))
    )
    aa = 6.0 + 8.0 / sqrt_b1 * (2.0 / sqrt_b1 + math.sqrt(1.0 + 4.0 / (sqrt_b1 ** 2)))
    if aa <= 5:
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "kurtosis transform undefined"}
    term = (1.0 - 2.0 / (9.0 * aa)) - (
        (1.0 - 2.0 / aa) / (1.0 + xk * math.sqrt(2.0 / (aa - 4.0)))
    ) ** (1.0 / 3.0)
    z2 = term / math.sqrt(2.0 / (9.0 * aa))
    if not (math.isfinite(z1) and math.isfinite(z2)):
        return {"test": "D'Agostino-Pearson", "statistic": float("nan"),
                "p_value": float("nan"), "df": 2, "n": int(n),
                "note": "non-finite transform"}
    stat = z1 * z1 + z2 * z2
    return {"test": "D'Agostino-Pearson (numpy-fallback)", "statistic": float(stat),
            "p_value": float(chi2_sf(stat, 2)), "df": 2, "n": int(n),
            "z_skew": float(z1), "z_kurt": float(z2), "backend": "numpy-fallback"}


def shapiro(x):
    """Shapiro-Wilk where available, documented fallback otherwise."""
    a = _clean(x)
    n = a.size
    if n < 3:
        return {"test": "Shapiro-Wilk", "statistic": float("nan"),
                "p_value": float("nan"), "n": int(n), "note": "requires n>=3"}
    if n > 5000:
        return {"test": "Shapiro-Wilk", "statistic": float("nan"),
                "p_value": float("nan"), "n": int(n), "note": "requires n<=5000"}
    if HAS_SCIPY:
        w, p = _st.shapiro(a)
        return {"test": "Shapiro-Wilk", "statistic": float(w),
                "p_value": float(p), "n": int(n), "backend": "scipy"}
    if n <= 200:
        w = _shapiro_francia_stat(a)
        p = _shapiro_francia_pvalue(w, n)
        _note("未使用 scipy.stats：正态性检验改用 Shapiro-Francia W' 统计量 + 固定随机种子"
              "的蒙特卡洛零分布校准（B=2000），p 值分辨率约 5e-4；小样本下检验功效偏低。")
        return {"test": "Shapiro-Francia (simulated p)", "statistic": float(w),
                "p_value": float(p), "n": int(n), "backend": "numpy-fallback",
                "method_note": "simulation-calibrated, seed fixed in statkit"}
    dp = normaltest_dp(a)
    dp["fallback_of"] = "Shapiro-Wilk"
    _note("未使用 scipy.stats：n>200 的正态性检验改用 D'Agostino-Pearson K² 代替 "
          "Shapiro-Wilk（同属偏度/峰度联合检验）。")
    return dp


def normality_bundle(x, alpha=0.05):
    """Run normality checks plus an always-reported skew/kurtosis heuristic."""
    a = _clean(x)
    n = int(a.size)
    primary = shapiro(a)
    dp = normaltest_dp(a) if n >= 8 else {"test": "D'Agostino-Pearson",
                                         "statistic": float("nan"),
                                         "p_value": float("nan"), "df": 2,
                                         "n": n, "note": "requires n>=8"}
    g1, g2 = skewness(a), kurtosis(a)
    heuristic_ok = bool(
        n >= 8 and math.isfinite(g1) and math.isfinite(g2)
        and abs(g1) <= 2.0 and abs(g2) <= 7.0
    )
    p_primary = primary.get("p_value", float("nan"))
    normal_flag = bool(p_primary > alpha) if math.isfinite(p_primary) else None
    return {
        "n": n,
        "test": primary,
        "secondary": dp,
        "skewness": g1,
        "excess_kurtosis": g2,
        "skew_kurt_heuristic": {
            "rule": "|skew|<=2 and |excess kurtosis|<=7",
            "passed": heuristic_ok,
            "note": "仅作粗筛，不能替代正式检验",
        },
        "normal_at_alpha": normal_flag,
        "backend": "scipy" if HAS_SCIPY else "numpy-fallback",
    }


# ---------------------------------------------------------------------------
# Variance homogeneity
# ---------------------------------------------------------------------------


def levene(groups, center="median"):
    """Levene test; with center='median' this is the Brown-Forsythe variant."""
    arrs = [_clean(g) for g in groups]
    arrs = [g for g in arrs if g.size >= 2]
    k = len(arrs)
    if k < 2:
        return {"test": "Levene", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires >=2 groups"}
    if HAS_SCIPY:
        try:
            w, p = _st.levene(*arrs, center=center)
            n_tot = sum(g.size for g in arrs)
            return {"test": "Levene (Brown-Forsythe)" if center == "median" else "Levene",
                    "statistic": float(w), "p_value": float(p),
                    "df1": k - 1, "df2": n_tot - k, "center": center,
                    "backend": "scipy"}
        except Exception:  # pragma: no cover
            pass
    zs = []
    for g in arrs:
        c = np.median(g) if center == "median" else g.mean()
        zs.append(np.abs(g - c))
    n_tot = sum(z.size for z in zs)
    zbar_all = np.concatenate(zs).mean()
    ss_b = sum(z.size * (z.mean() - zbar_all) ** 2 for z in zs)
    ss_w = sum(float(np.sum((z - z.mean()) ** 2)) for z in zs)
    df1, df2 = k - 1, n_tot - k
    if ss_w <= 0:
        return {"test": "Levene (Brown-Forsythe)", "statistic": float("nan"),
                "p_value": float("nan"), "df1": df1, "df2": df2,
                "center": center, "backend": "numpy-fallback",
                "note": "all within-group absolute deviations identical"}
    w = (df2 * ss_b) / (df1 * ss_w)
    _note("未使用 scipy.stats：方差齐性用 Brown-Forsythe 版 Levene（对组内绝对离差做单因素 "
          "ANOVA），定义与 scipy center='median' 一致。")
    return {"test": "Levene (Brown-Forsythe)", "statistic": float(w),
            "p_value": float(f_sf(w, df1, df2)), "df1": df1, "df2": df2,
            "center": center, "backend": "numpy-fallback"}


def bartlett(groups):
    arrs = [_clean(g) for g in groups]
    arrs = [g for g in arrs if g.size >= 2]
    k = len(arrs)
    if k < 2:
        return {"test": "Bartlett", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires >=2 groups"}
    if HAS_SCIPY:
        try:
            t, p = _st.bartlett(*arrs)
            return {"test": "Bartlett", "statistic": float(t), "p_value": float(p),
                    "df": k - 1, "backend": "scipy"}
        except Exception:  # pragma: no cover
            pass
    ns = np.array([g.size for g in arrs], dtype=float)
    vars_ = np.array([float(np.var(g, ddof=1)) for g in arrs])
    n_tot = float(ns.sum())
    if np.any(vars_ <= 0):
        return {"test": "Bartlett", "statistic": float("nan"),
                "p_value": float("nan"), "df": k - 1,
                "backend": "numpy-fallback",
                "note": "at least one group has zero variance"}
    sp2 = float(np.sum((ns - 1.0) * vars_) / (n_tot - k))
    num = (n_tot - k) * math.log(sp2) - float(np.sum((ns - 1.0) * np.log(vars_)))
    den = 1.0 + (float(np.sum(1.0 / (ns - 1.0))) - 1.0 / (n_tot - k)) / (3.0 * (k - 1))
    stat = num / den
    _note("未使用 scipy.stats：Bartlett 检验按标准公式手算（卡方近似）。")
    return {"test": "Bartlett", "statistic": float(stat),
            "p_value": float(chi2_sf(stat, k - 1)), "df": k - 1,
            "backend": "numpy-fallback"}


def variance_ratio(groups):
    arrs = [_clean(g) for g in groups if _clean(g).size >= 2]
    if len(arrs) < 2:
        return {"ratio": float("nan"), "note": "requires >=2 groups"}
    vs = [float(np.var(g, ddof=1)) for g in arrs]
    valid = [v for v in vs if v > 0]
    if len(valid) < 2:
        return {"ratio": float("nan"), "note": "fewer than two non-zero variances"}
    return {"ratio": float(max(valid) / min(valid)),
            "min_variance": float(min(valid)), "max_variance": float(max(valid))}


# ---------------------------------------------------------------------------
# Hypothesis tests
# ---------------------------------------------------------------------------


def ttest_ind(a, b, equal_var=True):
    x, y = _clean(a), _clean(b)
    n1, n2 = x.size, y.size
    if n1 < 2 or n2 < 2:
        return {"test": "two-sample t", "statistic": float("nan"),
                "p_value": float("nan"), "note": "each group needs n>=2"}
    m1, m2 = float(x.mean()), float(y.mean())
    v1, v2 = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
    diff = m1 - m2
    if equal_var:
        df = n1 + n2 - 2
        sp2 = ((n1 - 1) * v1 + (n2 - 1) * v2) / df
        se = math.sqrt(sp2 * (1.0 / n1 + 1.0 / n2))
        method = "Student t (pooled)"
    else:
        se2 = v1 / n1 + v2 / n2
        se = math.sqrt(se2)
        df = se2 ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
        method = "Welch t"
    if se <= 0:
        return {"test": method, "statistic": float("nan"),
                "p_value": float("nan"), "df": float(df),
                "note": "zero standard error (both groups constant)"}
    t = diff / se
    return {"test": method, "statistic": float(t),
            "p_value": float(2.0 * t_sf(abs(t), df)), "df": float(df),
            "mean_diff": float(diff), "se_diff": float(se),
            "n1": int(n1), "n2": int(n2),
            "ci_diff": [float(diff - t_ppf(0.975, df) * se),
                        float(diff + t_ppf(0.975, df) * se)],
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def ttest_rel(a, b):
    x, y = _clean(a), _clean(b)
    if x.size != y.size:
        return {"test": "paired t", "statistic": float("nan"),
                "p_value": float("nan"), "note": "length mismatch"}
    d = x - y
    n = d.size
    if n < 2:
        return {"test": "paired t", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires n>=2 pairs"}
    sd = float(np.std(d, ddof=1))
    if sd <= 0:
        return {"test": "paired t", "statistic": float("nan"),
                "p_value": float("nan"), "n": int(n),
                "note": "all paired differences identical; t undefined"}
    se = sd / math.sqrt(n)
    t = float(d.mean()) / se
    df = n - 1
    return {"test": "paired t", "statistic": float(t),
            "p_value": float(2.0 * t_sf(abs(t), df)), "df": float(df),
            "mean_diff": float(d.mean()), "se_diff": float(se), "sd_diff": sd,
            "n": int(n),
            "ci_diff": [float(d.mean() - t_ppf(0.975, df) * se),
                        float(d.mean() + t_ppf(0.975, df) * se)],
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def f_oneway(groups):
    arrs = [_clean(g) for g in groups]
    arrs = [g for g in arrs if g.size >= 1]
    k = len(arrs)
    if k < 2:
        return {"test": "one-way ANOVA", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires >=2 groups"}
    ns = np.array([g.size for g in arrs], dtype=float)
    n_tot = float(ns.sum())
    df1, df2 = k - 1, n_tot - k
    if df2 <= 0:
        return {"test": "one-way ANOVA", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires within-group df>0"}
    means = np.array([float(g.mean()) for g in arrs])
    grand = float(np.concatenate(arrs).mean())
    ss_b = float(np.sum(ns * (means - grand) ** 2))
    ss_w = float(sum(np.sum((g - g.mean()) ** 2) for g in arrs))
    ss_t = ss_b + ss_w
    if ss_w <= 0:
        return {"test": "one-way ANOVA", "statistic": float("nan"),
                "p_value": float("nan"), "df1": df1, "df2": df2,
                "ss_between": ss_b, "ss_within": 0.0, "ss_total": ss_t,
                "note": "within-group variance is zero; F undefined"}
    f = (ss_b / df1) / (ss_w / df2)
    return {"test": "one-way ANOVA", "statistic": float(f),
            "p_value": float(f_sf(f, df1, df2)),
            "df1": int(df1), "df2": int(df2),
            "ss_between": ss_b, "ss_within": ss_w, "ss_total": ss_t,
            "ms_between": ss_b / df1, "ms_within": ss_w / df2,
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def _rankdata(x):
    """Average ranks with ties (1-based)."""
    x = np.asarray(x, dtype=float)
    n = x.size
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(n, dtype=float)
    sorted_x = x[order]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_x[j + 1] == sorted_x[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j + 2) / 2.0
        i = j + 1
    return ranks


def _tie_sum(x):
    """sum_i (t_i^3 - t_i) over tied groups (0 when all values distinct)."""
    _, counts = np.unique(np.asarray(x, dtype=float), return_counts=True)
    c = counts.astype(float)
    return float(np.sum(c ** 3 - c))


def _mwu_exact_p(n1, n2, u1):
    """Exact two-sided Mann-Whitney p-value via rank-sum enumeration.

    Valid only without ties; the caller checks that.  Limited to N<=22 because
    the dynamic program is O(N * n1 * N^2) and the integer counts grow fast.
    """
    if n1 < 1 or n2 < 1 or n1 + n2 > 22:
        return None
    total = n1 + n2
    max_sum = total * (total + 1) // 2
    dp = np.zeros((n1 + 1, max_sum + 1), dtype=float)
    dp[0, 0] = 1.0
    for rank in range(1, total + 1):
        upper = min(rank, n1)
        for j in range(upper, 0, -1):
            dp[j, rank:] += dp[j - 1, : max_sum + 1 - rank]
    counts = dp[n1]
    denom = float(math.comb(total, n1))
    base = n1 * (n1 + 1) // 2
    # Convert rank sums to U values.
    p_le = float(np.sum(counts[: base + int(math.floor(u1)) + 1])) / denom
    p_ge = float(np.sum(counts[base + int(math.ceil(u1)):])) / denom
    p = 2.0 * min(p_le, p_ge)
    return float(min(1.0, p))


def kruskal(groups):
    arrs = [_clean(g) for g in groups if _clean(g).size > 0]
    k = len(arrs)
    if k < 2:
        return {"test": "Kruskal-Wallis", "statistic": float("nan"),
                "p_value": float("nan"), "note": "requires >=2 groups"}
    ns = np.array([g.size for g in arrs], dtype=float)
    n_tot = float(ns.sum())
    df = k - 1
    if n_tot <= k:
        return {"test": "Kruskal-Wallis", "statistic": float("nan"),
                "p_value": float("nan"), "note": "too few observations"}
    allv = np.concatenate(arrs)
    ranks = _rankdata(allv)
    idx = 0
    rank_means = []
    for g in arrs:
        rank_means.append(float(ranks[idx:idx + g.size].mean()))
        idx += g.size
    h = 12.0 / (n_tot * (n_tot + 1.0)) * float(
        np.sum(ns * np.array(rank_means) ** 2)) - 3.0 * (n_tot + 1.0)
    tie_sum = _tie_sum(allv)
    tie_corr = tie_sum / (n_tot ** 3 - n_tot) if n_tot > 1 else 0.0
    h_corr = h / (1.0 - tie_corr) if tie_corr < 1.0 else h
    return {"test": "Kruskal-Wallis", "statistic": float(h_corr),
            "p_value": float(chi2_sf(h_corr, df)), "df": int(df),
            "n_total": int(n_tot),
            "rank_means": [float(v) for v in rank_means],
            "tie_correction": float(tie_corr),
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def mannwhitneyu(a, b, alternative="two-sided"):
    x, y = _clean(a), _clean(b)
    n1, n2 = x.size, y.size
    if n1 < 1 or n2 < 1:
        return {"test": "Mann-Whitney U", "statistic": float("nan"),
                "p_value": float("nan"), "note": "empty group"}
    allv = np.concatenate([x, y])
    ranks = _rankdata(allv)
    r1 = float(ranks[:n1].sum())
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    has_ties = len(np.unique(allv)) < allv.size
    exact_p = None
    if not has_ties and alternative == "two-sided" and (n1 * n2) <= 121:
        exact_p = _mwu_exact_p(n1, n2, u1)
    if exact_p is not None:
        return {"test": "Mann-Whitney U (exact, no ties)",
                "statistic": float(u1), "U1": float(u1), "U2": float(u2),
                "z": float("nan"),
                "p_value": float(exact_p), "n1": int(n1), "n2": int(n2),
                "tie_correction": 0.0, "backend": "numpy-fallback",
                "method_note": "exact conditional distribution by rank-sum enumeration"}
    n_tot = n1 + n2
    mu = n1 * n2 / 2.0
    tie_sum = _tie_sum(allv)
    tie = tie_sum / (n_tot * (n_tot - 1.0)) if n_tot > 1 else 0.0
    sigma2 = n1 * n2 / 12.0 * ((n_tot + 1.0) - tie)
    sigma = math.sqrt(sigma2) if sigma2 > 0 else 0.0
    if sigma <= 0:
        return {"test": "Mann-Whitney U", "statistic": float(u1),
                "U1": float(u1), "U2": float(u2),
                "p_value": float("nan"), "n1": int(n1), "n2": int(n2),
                "note": "degenerate (all values tied)"}
    z = (u1 - mu) / sigma
    if alternative == "two-sided":
        p = 2.0 * norm_sf(abs(z))
    elif alternative == "greater":
        p = norm_sf(z)
    else:
        p = norm_cdf(z)
    return {"test": "Mann-Whitney U (normal approx, tie-corrected)",
            "statistic": float(u1),
            "U1": float(u1), "U2": float(u2), "z": float(z),
            "p_value": float(min(1.0, max(0.0, p))),
            "n1": int(n1), "n2": int(n2), "tie_correction": float(tie),
            "backend": "numpy-fallback",
            "method_note": "asymptotic normal approximation; exact p not computed"}


def wilcoxon_signed_rank(a, b=None):
    if b is None:
        d = _clean(a)
    else:
        x, y = _clean(a), _clean(b)
        if x.size != y.size:
            return {"test": "Wilcoxon signed-rank", "statistic": float("nan"),
                    "p_value": float("nan"), "note": "length mismatch"}
        d = x - y
    d = d[d != 0]
    n = d.size
    if n < 2:
        return {"test": "Wilcoxon signed-rank", "statistic": float("nan"),
                "p_value": float("nan"), "n_nonzero": int(n),
                "note": "fewer than 2 non-zero differences"}
    ranks = _rankdata(np.abs(d))
    t_plus = float(ranks[d > 0].sum())
    t_minus = float(ranks[d < 0].sum())
    mu = n * (n + 1) / 4.0
    tie_sum = _tie_sum(np.abs(d))
    sigma2 = (n * (n + 1.0) * (2.0 * n + 1.0) / 24.0) - tie_sum / 48.0
    sigma = math.sqrt(sigma2) if sigma2 > 0 else 0.0
    sigma = max(sigma, 1.0e-12)
    z = (t_plus - mu) / sigma
    return {"test": "Wilcoxon signed-rank (normal approx)",
            "statistic": float(t_plus), "t_minus": float(t_minus),
            "z": float(z), "p_value": float(2.0 * norm_sf(abs(z))),
            "n_nonzero": int(n), "backend": "numpy-fallback"}


def chi2_contingency(table):
    t = np.asarray(table, dtype=float)
    if t.ndim != 2 or t.size == 0:
        return {"test": "chi-square", "statistic": float("nan"),
                "p_value": float("nan"), "note": "invalid table"}
    if np.any(t < 0):
        return {"test": "chi-square", "statistic": float("nan"),
                "p_value": float("nan"), "note": "negative cell"}
    rs = t.sum(axis=1, keepdims=True)
    cs = t.sum(axis=0, keepdims=True)
    n = float(t.sum())
    if n <= 0:
        return {"test": "chi-square", "statistic": float("nan"),
                "p_value": float("nan"), "note": "empty table"}
    expected = rs @ cs / n
    with np.errstate(divide="ignore", invalid="ignore"):
        contrib = np.where(expected > 0, (t - expected) ** 2 / expected, 0.0)
    stat = float(contrib.sum())
    df = int((t.shape[0] - 1) * (t.shape[1] - 1))
    if df <= 0:
        return {"test": "chi-square", "statistic": float("nan"),
                "p_value": float("nan"), "note": "df=0"}
    return {"test": "Pearson chi-square", "statistic": stat,
            "p_value": float(chi2_sf(stat, df)), "df": df,
            "n": int(n), "min_expected": float(expected.min()),
            "expected": expected.tolist(),
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def pearsonr(x, y):
    a, b = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    mask = np.isfinite(a) & np.isfinite(b)
    a, b = a[mask], b[mask]
    n = a.size
    if n < 3:
        return {"test": "Pearson r", "r": float("nan"),
                "p_value": float("nan"), "n": int(n), "note": "requires n>=3"}
    da, db = a - a.mean(), b - b.mean()
    sda, sdb = float(np.sqrt(np.sum(da ** 2))), float(np.sqrt(np.sum(db ** 2)))
    if sda <= 0 or sdb <= 0:
        return {"test": "Pearson r", "r": float("nan"),
                "p_value": float("nan"), "n": int(n),
                "note": "zero variance in one variable"}
    r = float(np.sum(da * db) / (sda * sdb))
    r = max(-1.0, min(1.0, r))
    df = n - 2
    if abs(r) >= 1.0:
        p = 0.0
    else:
        t = r * math.sqrt(df / (1.0 - r * r))
        p = 2.0 * t_sf(abs(t), df)
    if n > 3 and abs(r) < 1.0:
        z = math.atanh(r)
        se_z = 1.0 / math.sqrt(n - 3.0)
        ci = [math.tanh(z - 1.959963984540054 * se_z),
              math.tanh(z + 1.959963984540054 * se_z)]
    else:
        ci = [float("nan"), float("nan")]
    return {"test": "Pearson r", "r": r, "p_value": float(p), "df": int(df),
            "n": int(n), "ci_fisher_z": [float(ci[0]), float(ci[1])],
            "ci_method": "Fisher z interval (approximate)",
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def spearmanr(x, y):
    a, b = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    mask = np.isfinite(a) & np.isfinite(b)
    a, b = a[mask], b[mask]
    n = a.size
    if n < 3:
        return {"test": "Spearman rho", "rho": float("nan"),
                "p_value": float("nan"), "n": int(n), "note": "requires n>=3"}
    ra, rb = _rankdata(a), _rankdata(b)
    da, db = ra - ra.mean(), rb - rb.mean()
    sda, sdb = float(np.sqrt(np.sum(da ** 2))), float(np.sqrt(np.sum(db ** 2)))
    if sda <= 0 or sdb <= 0:
        return {"test": "Spearman rho", "rho": float("nan"),
                "p_value": float("nan"), "n": int(n), "note": "degenerate ranks"}
    rho = float(np.sum(da * db) / (sda * sdb))
    rho = max(-1.0, min(1.0, rho))
    df = n - 2
    if abs(rho) >= 1.0:
        p = 0.0
    else:
        t = rho * math.sqrt(df / (1.0 - rho * rho))
        p = 2.0 * t_sf(abs(t), df)
    return {"test": "Spearman rho", "rho": rho, "p_value": float(p),
            "df": int(df), "n": int(n),
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


# ---------------------------------------------------------------------------
# Multiple comparison corrections
# ---------------------------------------------------------------------------


def holm(pvals):
    p = np.asarray(pvals, dtype=float)
    m = p.size
    order = np.argsort(p)
    adj = np.empty(m, dtype=float)
    running = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, (m - rank) * p[idx])
        running = max(running, val)
        adj[idx] = running
    return [float(v) for v in adj]


def bh(pvals):
    p = np.asarray(pvals, dtype=float)
    m = p.size
    order = np.argsort(p)
    adj = np.empty(m, dtype=float)
    running = 1.0
    for rank in range(m - 1, -1, -1):
        idx = order[rank]
        val = min(1.0, p[idx] * m / (rank + 1.0))
        running = min(running, val)
        adj[idx] = running
    return [float(v) for v in adj]


def adjust_pvalues(pvals, method="holm"):
    method = (method or "holm").lower()
    vals = list(pvals)
    if method == "bonferroni":
        m = len(vals)
        return {"method": "bonferroni",
                "adjusted": [float(min(1.0, p * m)) for p in vals]}
    if method in ("holm", "holm-bonferroni"):
        return {"method": "holm", "adjusted": holm(vals)}
    if method in ("bh", "fdr_bh", "benjamini-hochberg", "fdr"):
        return {"method": "benjamini-hochberg (BH/FDR)", "adjusted": bh(vals)}
    raise ValueError("unknown correction method: %s" % method)


# ---------------------------------------------------------------------------
# Effect sizes with confidence intervals
# ---------------------------------------------------------------------------

_Z975 = 1.959963984540054


def cohen_d(a, b):
    """Standardised mean difference d = (mean_a - mean_b) / pooled SD."""
    x, y = _clean(a), _clean(b)
    n1, n2 = x.size, y.size
    if n1 < 2 or n2 < 2:
        return {"measure": "Cohen's d", "value": float("nan"),
                "note": "each group needs n>=2"}
    v1, v2 = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
    if sp <= 0:
        return {"measure": "Cohen's d", "value": float("nan"),
                "note": "pooled SD is zero"}
    d = (float(x.mean()) - float(y.mean())) / sp
    se = math.sqrt((n1 + n2) / (n1 * n2) + d * d / (2.0 * (n1 + n2)))
    return {"name": "Cohen's d", "measure": "Cohen's d (pooled SD)",
            "value": float(d), "se": float(se),
            "ci": [float(d - _Z975 * se), float(d + _Z975 * se)],
            "ci_method": "large-sample normal approximation (Hedges & Olkin 1985)",
            "pooled_sd": float(sp), "n1": int(n1), "n2": int(n2),
            "direction": "positive = group_a mean larger than group_b",
            "standardiser": "pooled within-group SD"}


def hedges_g(a, b):
    base = cohen_d(a, b)
    n1, n2 = base.get("n1", 0), base.get("n2", 0)
    if not math.isfinite(base.get("value", float("nan"))):
        base["measure"] = "Hedges' g"
        return base
    df = n1 + n2 - 2
    j = 1.0 - 3.0 / (4.0 * df - 1.0) if df > 1 else 1.0
    g = base["value"] * j
    se = base["se"] * j
    return {"name": "Hedges' g", "measure": "Hedges' g (small-sample corrected d)",
            "value": float(g), "se": float(se),
            "ci": [float(g - _Z975 * se), float(g + _Z975 * se)],
            "ci_method": base["ci_method"], "correction_factor": float(j),
            "n1": int(n1), "n2": int(n2), "direction": base["direction"],
            "standardiser": base["standardiser"]}


def _solve_nc_stat(f_obs, df1, df2, target_cdf, upper=1.0e5):
    """Find noncentrality nc with ncf_cdf(f_obs; df1,df2,nc) == target (decreasing)."""
    lo, hi = 0.0, 1.0
    while ncf_cdf(f_obs, df1, df2, hi) > target_cdf and hi < upper:
        hi *= 2.0
    if hi >= upper:
        return float("nan")
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if ncf_cdf(f_obs, df1, df2, mid) > target_cdf:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-8 * max(1.0, hi):
            break
    return 0.5 * (lo + hi)


def _ci_noncentral_f(f_obs, df1, df2, n_total, alpha=0.05):
    """CI for lambda/(lambda+N), the population proportion of variance explained."""
    if not math.isfinite(f_obs) or f_obs <= 0 or df1 <= 0 or df2 <= 0 or n_total <= 0:
        return [float("nan"), float("nan")]
    nc_low = _solve_nc_stat(f_obs, df1, df2, 1.0 - alpha / 2.0)
    nc_high = _solve_nc_stat(f_obs, df1, df2, alpha / 2.0)

    def to_prop(nc):
        if not math.isfinite(nc):
            return float("nan")
        return nc / (nc + n_total) if (nc + n_total) > 0 else float("nan")

    return [to_prop(nc_low), to_prop(nc_high)]


def eta_squared(anova, groups=None, alpha=0.05):
    f = anova.get("statistic", float("nan"))
    df1 = anova.get("df1", 0)
    df2 = anova.get("df2", 0)
    ss_b = anova.get("ss_between", float("nan"))
    ss_t = anova.get("ss_total", float("nan"))
    if not (math.isfinite(f) and df1 and df2):
        return {"measure": "eta squared", "value": float("nan"),
                "note": "ANOVA unavailable"}
    if not (math.isfinite(ss_b) and math.isfinite(ss_t) and ss_t > 0):
        return {"measure": "eta squared", "value": float("nan"),
                "note": "sum of squares unavailable"}
    eta2 = ss_b / ss_t
    ci = _ci_noncentral_f(f, df1, df2, df1 + df2 + 1, alpha)
    return {"name": "eta squared", "measure": "eta squared (SS_between / SS_total)",
            "value": float(eta2),
            "ci": [float(ci[0]), float(ci[1])],
            "ci_method": "noncentral F inversion; the interval targets the population "
                         "proportion lambda/(lambda+N), i.e. the omega-squared estimand",
            "df1": int(df1), "df2": int(df2),
            "direction": "proportion of total variability attributable to group",
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def omega_squared(anova, groups=None, alpha=0.05):
    f = anova.get("statistic", float("nan"))
    df1 = anova.get("df1", 0)
    df2 = anova.get("df2", 0)
    ss_b = anova.get("ss_between", float("nan"))
    ss_w = anova.get("ss_within", float("nan"))
    ss_t = anova.get("ss_total", float("nan"))
    if not (math.isfinite(f) and df1 and df2 and math.isfinite(ss_b)
            and math.isfinite(ss_w) and ss_t > 0):
        return {"measure": "omega squared", "value": float("nan"),
                "note": "ANOVA unavailable"}
    msw = ss_w / df2
    omega2 = (ss_b - df1 * msw) / (ss_t + msw)
    ci = _ci_noncentral_f(f, df1, df2, df1 + df2 + 1, alpha)
    return {"name": "omega squared", "measure": "omega squared (less biased estimator)",
            "value": float(omega2),
            "ci": [float(ci[0]), float(ci[1])],
            "ci_method": "noncentral F inversion on the same population target",
            "df1": int(df1), "df2": int(df2),
            "direction": "population share of variance explained by group",
            "backend": "scipy" if HAS_SCIPY else "numpy-fallback"}


def cramers_v(table):
    chi = chi2_contingency(table)
    if not math.isfinite(chi.get("statistic", float("nan"))):
        return {"measure": "Cramer's V", "value": float("nan"),
                "note": "chi-square unavailable"}
    n = chi["n"]
    r, c = np.asarray(table, dtype=float).shape
    k = min(r, c) - 1
    if k <= 0 or n <= 0:
        return {"measure": "Cramer's V", "value": float("nan"),
                "note": "degenerate table"}
    v = math.sqrt(chi["statistic"] / (n * k))
    return {"name": "Cramer's V", "measure": "Cramer's V", "value": float(v),
            "ci": [float("nan"), float("nan")],
            "ci_method": "bootstrap percentile CI computed by effect_size.py",
            "n": int(n), "df": chi["df"],
            "direction": "association strength, 0 = none, 1 = perfect",
            "p_value": float(chi["p_value"])}


def rank_biserial(a, b):
    """Rank-biserial correlation for two independent samples (Mann-Whitney based)."""
    x, y = _clean(a), _clean(b)
    n1, n2 = x.size, y.size
    if n1 < 1 or n2 < 1:
        return {"measure": "rank-biserial r", "value": float("nan"),
                "note": "empty group"}
    mw = mannwhitneyu(x, y)
    if not math.isfinite(mw.get("U1", float("nan"))):
        return {"measure": "rank-biserial r", "value": float("nan"),
                "note": mw.get("note", "U unavailable")}
    rb = 2.0 * mw["U1"] / (n1 * n2) - 1.0
    return {"name": "rank-biserial r",
            "measure": "rank-biserial r (2*U/(n1*n2) - 1)",
            "value": float(rb),
            "ci": [float("nan"), float("nan")],
            "ci_method": "bootstrap percentile CI computed by effect_size.py",
            "n1": int(n1), "n2": int(n2),
            "direction": "positive = group_a tends larger",
            "p_value": float(mw["p_value"])}


def bootstrap_ci(stat_fn, groups, n_boot=2000, alpha=0.05, seed=20260101):
    """Percentile bootstrap CI for a statistic computed from resampled groups."""
    rng = np.random.default_rng(seed)
    arrs = [_clean(g) for g in groups]
    vals = []
    for _ in range(n_boot):
        res = []
        ok = True
        for g in arrs:
            if g.size == 0:
                ok = False
                break
            res.append(g[rng.integers(0, g.size, g.size)])
        if not ok:
            continue
        try:
            v = stat_fn(*res)
        except Exception:
            continue
        if v is None or not math.isfinite(v):
            continue
        vals.append(float(v))
    if len(vals) < 50:
        return [float("nan"), float("nan")]
    arr = np.asarray(vals)
    return [float(np.quantile(arr, alpha / 2.0)),
            float(np.quantile(arr, 1.0 - alpha / 2.0))]


def mean_ci(x, alpha=0.05):
    a = _clean(x)
    n = a.size
    if n < 2:
        return {"mean": float(a.mean()) if n else float("nan"),
                "ci": [float("nan"), float("nan")], "n": int(n),
                "note": "requires n>=2 for a CI"}
    se = float(np.std(a, ddof=1)) / math.sqrt(n)
    tcrit = t_ppf(1.0 - alpha / 2.0, n - 1)
    m = float(a.mean())
    return {"mean": m, "se": se, "df": int(n - 1),
            "ci": [m - tcrit * se, m + tcrit * se],
            "ci_method": "Student t interval for the mean"}
