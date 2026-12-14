#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""preview_png.py — 用 matplotlib 把排版结果画成 PNG，用于肉眼核对。

为什么需要它：SVG 是交付原件（可编辑），但要判断"文字有没有挤在一起、
有没有压住图形"，最直接的方式还是看一眼。本模块把同一份排版结果
（placements）用 matplotlib 重画一遍，输出 PNG 预览。

**这是预览，不是交付原件**。交付原件是 SVG。PNG 只用于自检与说明。
预览与 SVG 用同一份 placements 数据，所以排版位置完全一致。

依赖：matplotlib（可选）。不可用时不产出 PNG 并如实说明。

用法（被 run_textfix.py 调用）：
    render_preview(figures, placements, out_dir) -> [{"png": ..., "ok": ...}]
"""
from __future__ import annotations

import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def _try_mpl():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import FancyBboxPatch
        return plt, FancyBboxPatch, None
    except Exception as exc:  # noqa: BLE001
        return None, None, f"{type(exc).__name__}: {exc}"


def render_preview(figures: list[dict], placements: dict,
                   out_dir: Path, dpi: int = 110) -> list[dict]:
    """把每张图的图元与文字画成 PNG。

    返回 [{"figure_id", "png_path", "ok", "error"}]。
    """
    plt, FancyBboxPatch, err = _try_mpl()
    if plt is None:
        return [{
            "figure_id": f.get("id") or "fig1",
            "png_path": None,
            "ok": False,
            "error": f"matplotlib 不可用（{err}），未产出 PNG 预览",
        } for f in figures]

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []

    for fig in figures:
        fid = fig.get("id") or "fig1"
        canvas = fig.get("canvas") or {}
        cw = float(canvas.get("w") or fig.get("width") or 640)
        ch = float(canvas.get("h") or fig.get("height") or 400)

        try:
            # 用像素坐标当数据坐标：1 数据单位 = 1 px
            fig_mpl = plt.figure(figsize=(cw / 100.0, ch / 100.0), dpi=dpi)
            ax = fig_mpl.add_axes([0, 0, 1, 1])
            ax.set_xlim(0, cw)
            ax.set_ylim(ch, 0)          # y 轴向下（与 SVG 一致）
            ax.axis("off")
            ax.set_facecolor("#FFFFFF")
            fig_mpl.patch.set_facecolor("#FFFFFF")

            # 图形元素
            for i, ob in enumerate(fig.get("objects") or []):
                x = float(ob.get("x") or 40 + (i % 3) * 180)
                y = float(ob.get("y") or 60 + (i // 3) * 120)
                w = float(ob.get("w") or 140)
                h = float(ob.get("h") or 70)
                patch = FancyBboxPatch(
                    (x, y), w, h,
                    boxstyle="round,pad=0,rounding_size=4",
                    linewidth=1.4,
                    edgecolor=ob.get("stroke") or "#2C5F8A",
                    facecolor=ob.get("fill") or "#EAF2FA",
                )
                ax.add_patch(patch)

            # 文字：逐行画，位置与 SVG 完全一致（行距取自排版结果）
            for pl in placements.get(fid, []):
                size = pl["font_size_pt"]
                lines = pl["lines"]
                lh = size * pl.get("line_height_ratio", 1.25)
                total_h = len(lines) * lh
                y0 = pl["y"] - total_h / 2 + lh / 2
                for li, ln in enumerate(lines):
                    ax.text(
                        pl["x"], y0 + li * lh, ln,
                        fontsize=size,
                        ha="center", va="center",
                        color="#1A1A1A",
                        family=["DejaVu Sans", "Microsoft YaHei", "SimHei"],
                    )

            png_path = out_dir / f"{fid}.png"
            fig_mpl.savefig(png_path, dpi=dpi, facecolor="#FFFFFF",
                            bbox_inches=None, pad_inches=0)
            plt.close(fig_mpl)
            results.append({
                "figure_id": fid,
                "png_path": str(png_path),
                "ok": True,
                "size_px": [int(round(cw / 100 * dpi)), int(round(ch / 100 * dpi))],
            })
        except Exception as exc:  # noqa: BLE001
            try:
                plt.close("all")
            except Exception:  # noqa: BLE001
                pass
            results.append({
                "figure_id": fid,
                "png_path": None,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })

    return results


def status() -> dict:
    plt, _, err = _try_mpl()
    return {
        "available": plt is not None,
        "backend": "matplotlib-Agg" if plt is not None else "none",
        "error": err or "",
    }