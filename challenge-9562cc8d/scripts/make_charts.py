#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""make_charts.py — 实际绘图（matplotlib）。

无 matplotlib 时：不崩溃，返回图表规格 + 底层数据表，status=degraded。

被 run_viz.py 调用，也可单独使用：
    python scripts/make_charts.py --data data.csv --out out/ [--chart box]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

HAS_MPL = False
try:
    import matplotlib
    matplotlib.use("Agg")  # 无显示环境
    import matplotlib.pyplot as plt
    HAS_MPL = True
    MPL_VERSION = matplotlib.__version__
except Exception:  # noqa: BLE001
    MPL_VERSION = None

# 统一风格
STYLE = {
    "figure.dpi": 150,
    "savefig.dpi": 300,
    "font.size": 10,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.autolayout": True,
}

# 中文字体候选（按可用性）
CJK_FONTS = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC",
             "WenQuanYi Zen Hei", "Arial Unicode MS"]


def _setup_fonts() -> str | None:
    """尝试配置中文字体，返回实际使用的字体名。"""
    if not HAS_MPL:
        return None
    try:
        from matplotlib import font_manager
        available = {f.name for f in font_manager.fontManager.ttflist}
        for name in CJK_FONTS:
            if name in available:
                plt.rcParams["font.sans-serif"] = [name] + list(
                    plt.rcParams.get("font.sans-serif", []))
                plt.rcParams["axes.unicode_minus"] = False
                return name
    except Exception:  # noqa: BLE001
        pass
    return None


def _aggregate(series, how: str):
    """按指定方式聚合。"""
    if how == "mean":
        return series.mean()
    if how == "median":
        return series.median()
    if how == "sum":
        return series.sum()
    if how == "count":
        return series.count()
    return series.mean()


def make_chart(frame, chart: str, spec: dict, out_dir: Path, fig_id: str = "fig1") -> dict:
    """生成一张图或（无 matplotlib 时）图表规格。

    返回：
        {"figure_id": ..., "chart": ..., "status": "ok|degraded",
         "file": "...", "spec": {...}, "data": {...}, "notes": [...]}
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    x = spec.get("x")
    y = spec.get("y")
    group = spec.get("group")
    agg = spec.get("aggregation") or "mean"

    notes: list[str] = []
    fig_spec = {
        "figure_id": fig_id,
        "chart": chart,
        "x": x,
        "y": y,
        "group": group,
        "aggregation": agg if chart not in {"scatter", "strip", "line"} else None,
        "x_label": spec.get("x_label") or (x or ""),
        "y_label": spec.get("y_label") or (y or ""),
        "x_type": spec.get("x_type"),
        "unit_x": spec.get("unit_x"),
        "unit_y": spec.get("unit_y"),
        "error_bars": spec.get("error_bars", False),
        "error_type": spec.get("error_type"),
        "n_per_group": None,
        "category_order": spec.get("category_order"),
        "is_proportion": spec.get("is_proportion", False),
        "denominator": spec.get("denominator"),
        "axis_scale": spec.get("axis_scale") or {},
        "log_scale_annotated": spec.get("log_scale_annotated", False),
        "y_range": spec.get("y_range"),
        "smoothed": spec.get("smoothed", False),
        "smoothing_annotated": spec.get("smoothing_annotated", False),
        "x_equal_spacing": spec.get("x_equal_spacing"),
        "x_intervals_unequal": spec.get("x_intervals_unequal"),
        "source_rows": int(len(frame)),
    }

    # ---------- 无 matplotlib：产出规格 + 数据表 ----------
    if not HAS_MPL:
        data_dump = {}
        try:
            if chart in {"box", "violin"} and y and group:
                g = frame.groupby(group)[y]
                fig_spec["n_per_group"] = {str(k): int(v) for k, v in g.count().items()}
                data_dump = {
                    "groups": {
                        str(k): {
                            "n": int(s.count()),
                            "mean": float(s.mean()) if s.count() else None,
                            "median": float(s.median()) if s.count() else None,
                            "q1": float(s.quantile(0.25)) if s.count() else None,
                            "q3": float(s.quantile(0.75)) if s.count() else None,
                            "min": float(s.min()) if s.count() else None,
                            "max": float(s.max()) if s.count() else None,
                        }
                        for k, s in g
                    }
                }
            elif chart in {"bar", "grouped_bar", "stacked_bar"} and x:
                if y:
                    agg_series = frame.groupby(x)[y].agg(agg)
                    fig_spec["aggregation"] = agg
                else:
                    agg_series = frame[x].value_counts()
                    fig_spec["aggregation"] = "count"
                fig_spec["y_range"] = [0, float(agg_series.max())] if len(agg_series) else None
                data_dump = {"categories": {str(k): float(v) for k, v in agg_series.items()}}
            elif chart in {"scatter", "line"} and x and y:
                cols = [c for c in (x, y, group) if c]
                sub = frame[cols].dropna()
                fig_spec["n_points"] = int(len(sub))
                data_dump = {
                    "n_points": int(len(sub)),
                    "preview": sub.head(50).to_dict(orient="records"),
                    "note": "完整数据见 data_table.csv",
                }
                sub.to_csv(out_dir / f"{fig_id}_data.csv", index=False, encoding="utf-8-sig")
            elif chart in {"histogram", "density"} and (y or x):
                col = y or x
                s = frame[col].dropna()
                fig_spec["n_points"] = int(len(s))
                data_dump = {
                    "column": col,
                    "n": int(len(s)),
                    "mean": float(s.mean()) if len(s) else None,
                    "sd": float(s.std()) if len(s) > 1 else None,
                    "min": float(s.min()) if len(s) else None,
                    "max": float(s.max()) if len(s) else None,
                    "q25": float(s.quantile(0.25)) if len(s) else None,
                    "q50": float(s.quantile(0.50)) if len(s) else None,
                    "q75": float(s.quantile(0.75)) if len(s) else None,
                }
            elif chart == "heatmap":
                try:
                    corr = frame.select_dtypes(include="number").corr()
                    fig_spec["n_vars"] = int(len(corr))
                    data_dump = {"correlation_matrix": corr.round(4).to_dict()}
                except Exception:  # noqa: BLE001
                    data_dump = {}
        except Exception as exc:  # noqa: BLE001
            notes.append(f"数据摘要计算失败：{exc}")

        spec_path = out_dir / f"{fig_id}_spec.json"
        spec_path.write_text(
            json.dumps({"figure_spec": fig_spec, "data": data_dump}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        notes.append("matplotlib 不可用：已输出图表规格 + 底层数据，可在有绘图库的环境重绘。")
        return {
            "figure_id": fig_id,
            "chart": chart,
            "status": "degraded",
            "reason": "matplotlib_unavailable",
            "file": None,
            "spec_file": str(spec_path),
            "spec": fig_spec,
            "data": data_dump,
            "notes": notes,
            "backend": "none",
            "matplotlib_version": None,
        }

    # ---------- 有 matplotlib：真实绘图 ----------
    cjk_font = _setup_fonts()
    if cjk_font:
        notes.append(f"中文字体：{cjk_font}")
    else:
        notes.append("未找到中文字体，中文标签可能显示为方框；已保留英文标签作为回退。")

    try:
        with plt.rc_context(STYLE):
            fig, ax = plt.subplots(figsize=spec.get("figsize") or (6.4, 4.2))

            if chart in {"box", "violin"}:
                if not (y and group):
                    raise ValueError(f"{chart} 需要 y 与 group 字段")
                groups = list(frame[group].dropna().unique())
                groups.sort()
                data = [frame.loc[frame[group] == g, y].dropna() for g in groups]
                labels = [str(g) for g in groups]
                fig_spec["n_per_group"] = {str(g): int(len(d)) for g, d in zip(groups, data)}
                if chart == "box":
                    # 注意：Axes.boxplot 没有 ticklabels 参数（旧版叫 labels，3.9+ 改名
                    # tick_labels）。这里与 violin 分支保持一致，画完图再用 set_xticklabels
                    # 标注，跨 matplotlib 版本都能跑。
                    ax.boxplot(data, showmeans=False)
                    ax.set_xticks(range(1, len(labels) + 1))
                    ax.set_xticklabels(labels)
                else:
                    parts = ax.violinplot(data, showmeans=False, showmedians=True)
                    ax.set_xticks(range(1, len(labels) + 1))
                    ax.set_xticklabels(labels)
                ax.set_xlabel(fig_spec["x_label"])
                ax.set_ylabel(fig_spec["y_label"])
                if fig_spec["y_range"]:
                    ax.set_ylim(*fig_spec["y_range"])

            elif chart in {"bar", "grouped_bar", "stacked_bar"}:
                if not x:
                    raise ValueError(f"{chart} 需要 x 字段")
                if y:
                    agg_series = frame.groupby(x)[y].agg(agg)
                else:
                    agg_series = frame[x].value_counts()
                    fig_spec["aggregation"] = "count"
                if fig_spec.get("category_order") in {"by_value", "value_sorted", "sorted"}:
                    agg_series = agg_series.sort_values(ascending=False)
                ax.bar([str(k) for k in agg_series.index], agg_series.values,
                       color=spec.get("color") or "#4C78A8")
                ax.set_xlabel(fig_spec["x_label"])
                ax.set_ylabel(fig_spec["y_label"] or
                              ("count" if not y else f"{agg}({y})"))
                if fig_spec["y_range"]:
                    ax.set_ylim(*fig_spec["y_range"])
                else:
                    ax.set_ylim(bottom=0)  # 强制 0 基线
                fig_spec["y_range"] = [0, float(agg_series.max()) if len(agg_series) else None]

            elif chart == "scatter":
                if not (x and y):
                    raise ValueError("scatter 需要 x 与 y 字段")
                sub = frame[[c for c in (x, y, group) if c]].dropna()
                fig_spec["n_points"] = int(len(sub))
                if group:
                    for g in sorted(sub[group].unique()):
                        sd = sub[sub[group] == g]
                        ax.scatter(sd[x], sd[y], label=str(g), alpha=0.7, s=28)
                    ax.legend(title=str(group), fontsize=8)
                else:
                    ax.scatter(sub[x], sub[y], alpha=0.7, s=28, color="#4C78A8")
                ax.set_xlabel(fig_spec["x_label"])
                ax.set_ylabel(fig_spec["y_label"])

            elif chart == "line":
                if not (x and y):
                    raise ValueError("line 需要 x 与 y 字段")
                sub = frame[[c for c in (x, y, group) if c]].dropna()
                if group:
                    for g in sorted(sub[group].unique()):
                        sd = sub[sub[group] == g]
                        try:
                            sd = sd.sort_values(x)
                        except Exception:  # noqa: BLE001
                            pass
                        ax.plot(sd[x], sd[y], marker="o", label=str(g), linewidth=1.6, markersize=4)
                    ax.legend(title=str(group), fontsize=8)
                else:
                    sd = sub.sort_values(x)
                    ax.plot(sd[x], sd[y], marker="o", linewidth=1.6, markersize=4, color="#4C78A8")
                ax.set_xlabel(fig_spec["x_label"])
                ax.set_ylabel(fig_spec["y_label"])

            elif chart in {"histogram", "density"}:
                col = y or x
                if not col:
                    raise ValueError(f"{chart} 需要 y 或 x 字段")
                s = frame[col].dropna()
                if chart == "histogram":
                    bins = spec.get("bins") or "auto"
                    ax.hist(s, bins=bins, color="#4C78A8", edgecolor="white")
                    fig_spec["bins"] = bins
                    fig_spec["aggregation"] = "count"
                else:
                    try:
                        s.plot.kde(ax=ax, color="#4C78A8", linewidth=1.8)
                        fig_spec["aggregation"] = "density (kde)"
                    except Exception:  # noqa: BLE001
                        ax.hist(s, bins="auto", density=True, color="#4C78A8", edgecolor="white")
                        fig_spec["aggregation"] = "density (hist fallback)"
                ax.set_xlabel(fig_spec["x_label"] or col)
                ax.set_ylabel(fig_spec["y_label"] or "density")

            elif chart == "strip":
                if not (y and group):
                    raise ValueError("strip 需要 y 与 group 字段")
                import numpy as np
                groups = sorted(frame[group].dropna().unique())
                labels = [str(g) for g in groups]
                rng = np.random.default_rng(20241214)
                for i, g in enumerate(groups, start=1):
                    vals = frame.loc[frame[group] == g, y].dropna()
                    jitter = rng.normal(0, 0.04, size=len(vals))
                    ax.scatter(np.full(len(vals), i) + jitter, vals, s=22, alpha=0.65)
                ax.set_xticks(range(1, len(labels) + 1))
                ax.set_xticklabels(labels)
                ax.set_xlabel(fig_spec["x_label"])
                ax.set_ylabel(fig_spec["y_label"])
                fig_spec["n_per_group"] = {
                    str(g): int(frame.loc[frame[group] == g, y].dropna().shape[0])
                    for g in groups}

            elif chart == "heatmap":
                num = frame.select_dtypes(include="number")
                if num.shape[1] < 2:
                    raise ValueError("heatmap 需要 ≥2 个数值列")
                corr = num.corr()
                im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)
                ax.set_xticks(range(len(corr.columns)))
                ax.set_xticklabels([str(c) for c in corr.columns], rotation=45, ha="right", fontsize=8)
                ax.set_yticks(range(len(corr.index)))
                ax.set_yticklabels([str(i) for i in corr.index], fontsize=8)
                fig.colorbar(im, ax=ax, label="Pearson r", shrink=0.8)
                fig_spec["n_vars"] = int(len(corr))
                fig_spec["aggregation"] = "pearson r"

            else:
                raise ValueError(f"不支持的图型：{chart}")

            # 轴刻度处理
            if fig_spec.get("axis_scale"):
                sc = fig_spec["axis_scale"]
                if sc.get("x") == "log":
                    ax.set_xscale("log")
                if sc.get("y") == "log":
                    ax.set_yscale("log")

            # 误差棒（若提供）
            if spec.get("error_bars"):
                etype = spec.get("error_type")
                ax.text(0.02, 0.98, f"error bars: {etype}", transform=ax.transAxes,
                        fontsize=7, va="top", color="#555")

            # 样本量标注（箱线/小提琴/条形）
            if fig_spec.get("n_per_group") and chart in {"box", "violin", "grouped_bar"}:
                txt = "n: " + ", ".join(f"{k}={v}" for k, v in list(fig_spec["n_per_group"].items())[:8])
                ax.text(0.02, 0.96, txt, transform=ax.transAxes, fontsize=7, va="top", color="#555")

            fig.suptitle(spec.get("title") or f"{chart}: {y or x}", fontsize=11)
            png_path = out_dir / f"{fig_id}.png"
            pdf_path = out_dir / f"{fig_id}.pdf"
            fig.savefig(png_path, bbox_inches="tight")
            try:
                fig.savefig(pdf_path, bbox_inches="tight")
            except Exception:  # noqa: BLE001
                pdf_path = None
            plt.close(fig)

    except Exception as exc:  # noqa: BLE001
        notes.append(f"绘图失败：{exc}")
        spec_path = out_dir / f"{fig_id}_spec.json"
        spec_path.write_text(
            json.dumps({"figure_spec": fig_spec, "error": str(exc)}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        return {
            "figure_id": fig_id,
            "chart": chart,
            "status": "degraded",
            "reason": f"render_failed: {exc}",
            "file": None,
            "spec_file": str(spec_path),
            "spec": fig_spec,
            "data": {},
            "notes": notes,
            "backend": "matplotlib",
            "matplotlib_version": MPL_VERSION,
        }

    return {
        "figure_id": fig_id,
        "chart": chart,
        "status": "ok",
        "file": str(png_path),
        "pdf_file": str(pdf_path) if pdf_path else None,
        "spec": fig_spec,
        "data": {},
        "notes": notes,
        "backend": "matplotlib",
        "matplotlib_version": MPL_VERSION,
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="make_charts.py", description="绘图（含无 matplotlib 降级）")
    ap.add_argument("--data", required=True, help="数据文件")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--chart", required=True, help="图型")
    ap.add_argument("--spec", default="{}", help="额外 spec（JSON）")
    ap.add_argument("--fig-id", default="fig1")
    args = ap.parse_args()

    import pandas as pd
    df = pd.read_csv(args.data)
    spec = json.loads(args.spec)
    res = make_chart(df, args.chart, spec, Path(args.out), fig_id=args.fig_id)
    print(json.dumps({k: res[k] for k in ("figure_id", "chart", "status", "file", "reason")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())