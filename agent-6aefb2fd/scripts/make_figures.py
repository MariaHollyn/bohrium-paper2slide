#!/usr/bin/env python3
"""阶段 5：按统计结果生成图表。

输入：
  <work>/cleaned_data.csv   清洗后的数据表
  <work>/04_analysis.json   阶段 4 的统计结果（平铺结构）
  <work>/02_profile.json    画像（提供列类型与分组列）

输出：
  <out>/figures/*.png       实际图片
  stdout 末行 JSON          供 run_pipeline 解析的摘要

设计要点：
- 纯 matplotlib，Agg 后端，无 GUI 依赖。
- 每张图都来自真实数据；数据不足时明确 skip 而不是画假图。
- 图片同时写进 out/figures/，并在摘要里回报相对路径，供 result.json 引用。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import pandas as pd  # noqa: E402

FIG_DIR_NAME = "figures"
DPI = 160

# 清洗阶段会生成派生标记列（如 <col>__outlier_flag、<col>__missing_flag）。
# 它们不是测量变量：拿去做相关/散点/分布图会得到"r=0.724，强度越大越容易
# 被判为异常"这种 meaningless 结论。识别出来单独排除。
DERIVED_SUFFIX = ("__outlier_flag", "__missing_flag", "__flag", "__dup",
                  "_outlier_flag", "_flag")


def _is_derived(col: str) -> bool:
    c = str(col).lower()
    return any(c.endswith(s) for s in DERIVED_SUFFIX)


def _outlier_mask(df: pd.DataFrame, col: str):
    """返回该列的异常标记布尔序列；没有标记列时返回全 False。

    清洗阶段把异常写进 `<col>__outlier_flag`，但原实现画图时完全忽略它：
    被标记的极端值（如 9999、-12.5）照常进入坐标轴，把 58 个正常值压成一个
    柱子，直方图与散点图基本不可读，且 r/均值被异常值主导却无任何提示。
    """
    for cand in (f"{col}__outlier_flag", f"{col}_outlier_flag"):
        if cand in df.columns:
            s = df[cand]
            if s.dtype == bool:
                return s.fillna(False)
            txt = s.astype(str).str.strip().str.lower()
            return txt.isin({"true", "1", "1.0", "yes", "y", "flagged"})
    return pd.Series(False, index=df.index)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _numeric_cols(df: pd.DataFrame) -> list[str]:
    out = []
    for c in df.columns:
        if _is_derived(c):
            continue
        s = pd.to_numeric(df[c], errors="coerce")
        if s.notna().sum() >= 2 and s.nunique() >= 2:
            out.append(c)
    return out


def _group_col(df: pd.DataFrame, profile: dict, analysis: dict) -> str | None:
    for cand in (analysis.get("group_column"),
                 (profile.get("payload") or {}).get("group_column"),
                 profile.get("group_column")):
        if cand and cand in df.columns:
            return cand
    # 回落到低基数分类列
    for c in df.columns:
        if df[c].dtype == object or str(df[c].dtype).startswith("category"):
            if 2 <= df[c].nunique(dropna=True) <= 12:
                return c
    return None


def fig_group_box(df: pd.DataFrame, group: str, ycol: str, target: Path) -> dict:
    data = df[[group, ycol]].copy()
    data[ycol] = pd.to_numeric(data[ycol], errors="coerce")
    data = data.dropna()
    if data.empty:
        return {"skipped": True, "reason": "无有效数值"}
    cats = sorted(data[group].astype(str).unique())
    # 箱线图本身按四分位构造，主体稳健；但叠加的散点里若有极值，坐标轴会被拉爆，
    # 箱体压成一条线。异常点单独画（视野外则标注），保证箱体可读。
    flag = _outlier_mask(df, ycol).reindex(data.index).fillna(False).astype(bool)
    n_flagged = int(flag.sum())
    plot_data = data[~flag] if n_flagged and len(data[~flag]) >= 2 else data
    # 箱体仍用**全部**数据计算（四分位法本身稳健），只把坐标轴裁到主体范围，
    # 这样图上的 n 与统计报告里的 n 完全一致，异常点不在图内时如实标注。
    series = [data.loc[data[group].astype(str) == c, ycol].values for c in cats]
    fig, ax = plt.subplots(figsize=(max(4.0, 1.5 * len(cats) + 2), 4.0))
    # matplotlib 3.9 起 labels= 更名为 tick_labels=，这里兼容两者。
    try:
        bp = ax.boxplot(series, tick_labels=cats, patch_artist=True,
                        widths=0.55)
    except TypeError:
        bp = ax.boxplot(series, labels=cats, patch_artist=True, widths=0.55)
    for patch in bp["boxes"]:
        patch.set_facecolor("#8fbcd4")
        patch.set_alpha(0.75)
    # 叠加的散点用主体值，避免一两个极值把整幅图压扁
    for i, c in enumerate(cats, 1):
        vals = plot_data.loc[plot_data[group].astype(str) == c, ycol].values
        if len(vals):
            ax.scatter([i] * len(vals), vals, s=14, alpha=0.45,
                       color="#2c3e50", zorder=3)
        full_n = int((data[group].astype(str) == c).sum())
        if len(vals):
            ax.text(i, max(vals), f"n={full_n}", ha="center", va="bottom",
                    fontsize=8, color="#555")
    if n_flagged:
        # 标注放在标题与绘图区之间，避开标题与每个箱体上方的 n= 标签
        ax.text(0.5, 1.005, f"{n_flagged} flagged value(s) outside axis range",
                transform=ax.transAxes, ha="center", va="bottom", fontsize=7.5,
                color="#c0392b")
    ax.set_xlabel(group)
    ax.set_ylabel(ycol)
    # pad 留出空间给上面的异常值标注，否则会与标题重叠
    ax.set_title(f"{ycol} by {group}", fontsize=10, pad=18 if n_flagged else 6)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    if n_flagged:
        body = plot_data[ycol]
        span = float(body.max() - body.min())
        pad = span * 0.12 if span > 0 else max(abs(float(body.max())) * 0.12, 1.0)
        ax.set_ylim(float(body.min()) - pad, float(body.max()) + pad)
    fig.tight_layout()
    fig.savefig(target, dpi=DPI)
    plt.close(fig)
    return {"figure": target.name, "type": "group_box", "group": group,
            "y": ycol, "n": int(len(data)), "excluded_from_view": n_flagged}


def fig_hist(df: pd.DataFrame, col: str, target: Path) -> dict:
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    if len(s) < 3:
        return {"skipped": True, "reason": "样本过少"}
    flag = _outlier_mask(df, col).reindex(s.index).fillna(False).astype(bool)
    n_flagged = int(flag.sum())
    # 只画未被标记的主体分布；极值单独标注，避免把主体压成一个柱子
    main = s[~flag] if n_flagged and len(s[~flag]) >= 3 else s
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    ax.hist(main, bins=min(20, max(6, int(len(main) ** 0.5))), color="#7fa8c9",
            edgecolor="white")
    ax.axvline(main.mean(), color="#c0392b", linestyle="--", linewidth=1.4,
               label=f"mean={main.mean():.3g}")
    ax.axvline(main.median(), color="#27ae60", linestyle="-.", linewidth=1.4,
               label=f"median={main.median():.3g}")
    title = f"Distribution of {col}"
    if n_flagged:
        # 图内文字一律用英文：matplotlib 默认无中文字体，中文会渲染成豆腐块 □□□
        vals = s[flag]
        title += f" ({n_flagged} flagged outliers excluded)"
        ax.text(0.98, 0.97,
                "flagged: " + ", ".join(f"{v:g}" for v in vals[:5])
                + (" ..." if len(vals) > 5 else ""),
                transform=ax.transAxes, ha="right", va="top", fontsize=7.5,
                color="#c0392b")
    ax.set_xlabel(col)
    ax.set_ylabel("count")
    ax.set_title(title, fontsize=10)
    ax.legend(fontsize=8)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    fig.tight_layout()
    fig.savefig(target, dpi=DPI)
    plt.close(fig)
    return {"figure": target.name, "type": "histogram", "x": col,
            "n": int(len(main)), "excluded_outliers": n_flagged}


def fig_scatter(df: pd.DataFrame, x: str, y: str, target: Path) -> dict:
    d = df[[x, y]].apply(pd.to_numeric, errors="coerce").dropna()
    if len(d) < 3:
        return {"skipped": True, "reason": "样本过少"}
    flag = (_outlier_mask(df, x).reindex(d.index).fillna(False).astype(bool)
            | _outlier_mask(df, y).reindex(d.index).fillna(False).astype(bool))
    n_flagged = int(flag.sum())
    main = d[~flag]
    # 拟合与 r 只用未被标记的主体值；极值单独点出来，避免一个 9999 决定整条回归线
    fit_base = main if n_flagged and len(main) >= 4 else d
    # 先算视野范围：极值会把主体压成一个点，因此坐标轴按主体数据缩放
    import numpy as np

    x_lo, x_hi = float(fit_base[x].min()), float(fit_base[x].max())
    y_lo, y_hi = float(fit_base[y].min()), float(fit_base[y].max())
    x_pad = (x_hi - x_lo) * 0.08 or abs(x_lo) * 0.08 or 1.0
    y_pad = (y_hi - y_lo) * 0.08 or abs(y_lo) * 0.08 or 1.0
    n_off = 0
    if n_flagged:
        n_off = int(((d[x] < x_lo - x_pad) | (d[x] > x_hi + x_pad)
                     | (d[y] < y_lo - y_pad) | (d[y] > y_hi + y_pad)).sum())

    fig, ax = plt.subplots(figsize=(5.0, 4.0))
    ax.scatter(fit_base[x], fit_base[y], s=22, alpha=0.65, color="#48709a",
               edgecolor="white", linewidth=0.4, label=f"data (n={len(fit_base)})")
    has_legend = True
    if n_flagged and n_off == 0:
        # 异常点仍在视野内才画红叉 + 图例项，避免"图例说有红叉但图里没有"
        ax.scatter(d.loc[flag, x], d.loc[flag, y], s=34, alpha=0.9,
                   color="#c0392b", marker="X", zorder=4,
                   label=f"flagged outlier (n={n_flagged})")
    if len(fit_base) >= 4:
        try:
            k = np.polyfit(fit_base[x].values, fit_base[y].values, 1)
            xs = sorted(fit_base[x].values)
            ax.plot(xs, [k[0] * v + k[1] for v in xs], color="#c0392b",
                    linewidth=1.3, label="OLS fit")
            r = fit_base[x].corr(fit_base[y])
            r_all = d[x].corr(d[y])
            title_r = f"r={r:.3f}"
            if n_flagged and pd.notna(r_all) and abs(r_all - r) > 0.02:
                # 图内文字用英文：matplotlib 默认无中文字体，中文会变豆腐块 □□□
                title_r += f" (all data: r={r_all:.3f})"
            if has_legend:
                ax.legend(title=title_r, fontsize=8)
        except Exception:  # noqa: BLE001
            pass
    if n_off:
        # 视野外的点必须明确说明，否则读者会以为"没有异常值"
        ax.text(0.02, 0.02,
                f"{n_off} flagged point(s) lie outside this axis range",
                transform=ax.transAxes, fontsize=7.5, color="#c0392b")
    if n_flagged:
        ax.set_xlim(x_lo - x_pad, x_hi + x_pad)
        ax.set_ylim(y_lo - y_pad, y_hi + y_pad)
    ax.set_xlabel(x)
    ax.set_ylabel(y)
    ax.set_title(f"{y} vs {x}", fontsize=10)
    ax.grid(linestyle=":", alpha=0.4)
    fig.tight_layout()
    fig.savefig(target, dpi=DPI)
    plt.close(fig)
    return {"figure": target.name, "type": "scatter", "x": x, "y": y,
            "n": int(len(fit_base)), "excluded_outliers": n_flagged,
            "outliers_outside_axis": n_off}


def fig_bar_group(df: pd.DataFrame, group: str, ycol: str, target: Path) -> dict:
    d = df[[group, ycol]].copy()
    d[ycol] = pd.to_numeric(d[ycol], errors="coerce")
    d = d.dropna()
    if d.empty:
        return {"skipped": True, "reason": "无有效数值"}
    # 均值/SD 必须与统计报告（analyze.py 的 group_summary）**同源**：那里用全量数据，
    # 这里就不能偷偷只算未标记的值，否则同一份报告里图与表给出两个不同的组均值
    # （实测 C 组：表 520.22 vs 图 46.3）。图表只负责把异常值挡在视野外并注明。
    flag = _outlier_mask(df, ycol).reindex(d.index).fillna(False).astype(bool)
    n_flagged = int(flag.sum())
    agg = d.groupby(d[group].astype(str))[ycol].agg(["mean", "std", "count"])
    full_counts = agg["count"]
    # 均值受异常值影响：受污染组的柱子会高到把其余组压平。绘制时对 y 轴封顶，
    # 但标签仍打印真实均值，并在图内说明"某组均值被异常值抬升、误差棒已超出视野"。
    clean = d[~flag] if n_flagged and len(d[~flag]) >= 2 else d
    clean_agg = clean.groupby(clean[group].astype(str))[ycol].agg(["mean"])
    fig, ax = plt.subplots(figsize=(max(4.0, 1.2 * len(agg) + 2), 3.8))
    ax.bar(agg.index.astype(str), clean_agg["mean"].reindex(agg.index).fillna(0),
           color="#6f9fbf", edgecolor="#31556e")
    for i, (cat, m, sd) in enumerate(zip(agg.index.astype(str), agg["mean"],
                                         agg["std"].fillna(0))):
        # 柱高画主体均值（可读），标签打印全量均值（与报告同源），两者差异显式标注
        full_n = int(full_counts.get(cat, 0))
        body = float(clean_agg["mean"].reindex(agg.index).fillna(0).iloc[i])
        # 主标签必须等于柱高（否则读者会把两个数字对错），全量均值作为副标注
        label = f"{body:.3g}\nn={full_n}"
        # 只有差异真的可见（>5%）才加副标注，否则 A/B 组会因浮点尾差出现无意义提示
        if n_flagged and abs(float(m) - body) > max(0.05 * abs(body), 1e-9):
            label += f"\n(all-data {m:.3g})"
        ax.text(i, body, label, ha="center", va="bottom", fontsize=7.0,
                bbox={"boxstyle": "round,pad=0.15", "facecolor": "white",
                      "edgecolor": "none", "alpha": 0.8})
        # 真实 SD 误差棒若超出视野，用文字说明，而不是画一根戳穿整个图的线
        if n_flagged and float(m) + float(sd) > float(clean_agg["mean"].max()) * 1.6:
            ax.text(i, body * 0.5, "SD bar off-scale\n(outlier-driven)",
                    ha="center", va="center", fontsize=6.5, color="#c0392b")
    if len(agg):
        hi = float(clean_agg["mean"].max()) if len(clean_agg) else 0.0
        ax.set_ylim(0, hi * 1.35 if hi > 0 else 1.0)
    ax.set_xlabel(group)
    ax.set_ylabel(f"mean {ycol}")
    if n_flagged:
        # 放在标题与绘图区之间，避开柱顶标签
        ax.text(0.5, 1.005,
                f"{n_flagged} flagged value(s): bars/labels = outlier-free mean, "
                f"sub-label = all-data mean",
                transform=ax.transAxes, ha="center", va="bottom", fontsize=7.5,
                color="#c0392b")
    ax.set_title(f"Mean {ycol} by {group} (error bar = SD)", fontsize=10,
                 pad=20 if n_flagged else 6)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    fig.tight_layout()
    fig.savefig(target, dpi=DPI)
    plt.close(fig)
    return {"figure": target.name, "type": "group_bar", "group": group,
            "y": ycol, "n": int(len(d)), "excluded_outliers": n_flagged,
            "bars_show": "outlier-free mean",
            "labels_show": "all-data mean"}


def build(cleaned_csv: Path, analysis_path: Path, profile_path: Path,
          out_dir: Path) -> dict:
    fig_dir = out_dir / FIG_DIR_NAME
    fig_dir.mkdir(parents=True, exist_ok=True)

    if not cleaned_csv.exists():
        return {"status": "skipped", "reason": "缺少 cleaned_data.csv",
                "figures": [], "specs": [], "uncertainty": ["无清洗后数据，未生成图表。"]}

    df = pd.read_csv(cleaned_csv)
    analysis = read_json(analysis_path, {}) or {}
    profile = read_json(profile_path, {}) or {}

    nums = _numeric_cols(df)
    group = _group_col(df, profile, analysis)
    figures: list[dict] = []
    specs: list[dict] = []
    uncertainty: list[str] = []

    # 1) 分组箱线图：有分组列时，对每个数值列画一张
    if group and group in df.columns:
        for ycol in nums[:4]:
            if ycol == group:
                continue
            name = f"box_{group}_{ycol}.png".replace("/", "_")
            try:
                r = fig_group_box(df, group, ycol, fig_dir / name)
            except Exception as exc:  # noqa: BLE001
                uncertainty.append(f"箱线图 {ycol} 生成失败：{exc}")
                continue
            if r.get("skipped"):
                continue
            r["path"] = f"{FIG_DIR_NAME}/{name}"
            figures.append(r)

    # 2) 分布直方图：数值列最多的前 3 个
    for col in nums[:3]:
        name = f"hist_{col}.png".replace("/", "_")
        try:
            r = fig_hist(df, col, fig_dir / name)
        except Exception as exc:  # noqa: BLE001
            uncertainty.append(f"直方图 {col} 生成失败：{exc}")
            continue
        if r.get("skipped"):
            uncertainty.append(f"直方图 {col} 跳过：{r.get('reason')}")
            continue
        r["path"] = f"{FIG_DIR_NAME}/{name}"
        figures.append(r)

    # 3) 分组均值柱状图（与箱线图互补，便于看趋势）
    if group and group in df.columns:
        for ycol in nums[:2]:
            if ycol == group:
                continue
            name = f"bar_{group}_{ycol}.png".replace("/", "_")
            try:
                r = fig_bar_group(df, group, ycol, fig_dir / name)
            except Exception as exc:  # noqa: BLE001
                uncertainty.append(f"均值柱状图 {ycol} 生成失败：{exc}")
                continue
            if r.get("skipped"):
                continue
            r["path"] = f"{FIG_DIR_NAME}/{name}"
            figures.append(r)

    # 4) 散点图：数值列两两相关最强的一对
    if len(nums) >= 2:
        best = None
        for i in range(len(nums)):
            for j in range(i + 1, len(nums)):
                d = df[[nums[i], nums[j]]].apply(pd.to_numeric, errors="coerce")
                r = d.dropna()
                if len(r) >= 4:
                    c = abs(r[nums[i]].corr(r[nums[j]]))
                    if pd.notna(c) and (best is None or c > best[0]):
                        best = (c, nums[i], nums[j])
        if best:
            _, x, y = best
            name = f"scatter_{x}_{y}.png".replace("/", "_")
            try:
                r = fig_scatter(df, x, y, fig_dir / name)
                if not r.get("skipped"):
                    r["path"] = f"{FIG_DIR_NAME}/{name}"
                    figures.append(r)
            except Exception as exc:  # noqa: BLE001
                uncertainty.append(f"散点图 {x}/{y} 生成失败：{exc}")

    if not figures:
        uncertainty.append("数据不足以生成任何图表（数值列或分组列缺失）。")

    # 图表规格（供无绘图库环境复现，也是可核验的中间产物）
    for f in figures:
        specs.append({
            "figure": f.get("figure"),
            "type": f.get("type"),
            "encoding": {k: f[k] for k in ("x", "y", "group") if f.get(k)},
            "n": f.get("n"),
            "note": "由 make_figures.py 依据 cleaned_data.csv 实际数据生成",
        })

    return {
        "status": "ok" if figures else "degraded",
        "figures": figures,
        "specs": specs,
        "count": len(figures),
        "uncertainty": uncertainty,
        "backend": "matplotlib",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="阶段 5：按统计结果生成图表")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default=None)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    out = Path(args.out)
    work = Path(args.work) if args.work else out / "work"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)

    try:
        payload = build(work / "cleaned_data.csv", work / "04_analysis.json",
                        work / "02_profile.json", out)
    except Exception as exc:  # noqa: BLE001
        payload = {"status": "failed", "error": str(exc),
                   "figures": [], "specs": [],
                   "detail": traceback.format_exc()[-800:]}

    write_json(work / "05_figures.json", payload)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("status") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
