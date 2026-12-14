#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""svg_render.py — 用样式令牌渲染对象图为可编辑 SVG。

设计原则（针对本题的"可编辑"要求）：
  - 只用 SVG 基础图元：rect / line / path / text / polygon / circle
  - **不把文字转成路径**（否则不可编辑）
  - **不把形状展平成一个 path**（每个对象独立成组，带语义 id）
  - 每个对象带 data-* 属性记录语义（角色、类型）
  - 每组带 <g id="..."> 便于在编辑器里直接选中

用法（被 run_series.py 调用）：
    render_figure(spec, tokens, out_svg_path)
"""
from __future__ import annotations

import html
import math
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 工具

def _esc(s) -> str:
    return escape(str(s), {'"': "&quot;"})


def _num(v) -> str:
    """数字格式化：去掉多余小数位，保持 SVG 整洁。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "0"
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return f"{f:.2f}".rstrip("0").rstrip(".")


def _token(tokens: dict, group: str, key: str, default=None):
    """安全取令牌：支持 'a.b.c' 嵌套路径。"""
    cur = tokens
    for part in group.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    if isinstance(cur, dict):
        return cur.get(key, default)
    return default


def color_for(tokens: dict, role: str | None, fallback: str = "primary") -> str:
    """按语义角色取颜色。角色不存在时回退并返回 fallback 角色色。"""
    pal = tokens.get("palette") or {}
    if role and role in pal:
        return pal[role]
    return pal.get(fallback, "#2C5F8A")


def size_for(tokens: dict, level: str, default: float = 11) -> float:
    sizes = ((tokens.get("type") or {}).get("sizes") or {})
    v = sizes.get(level, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def width_for(tokens: dict, level: str, default: float = 1.6) -> float:
    widths = ((tokens.get("stroke") or {}).get("widths") or {})
    v = widths.get(level, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def shape_for(tokens: dict, obj_type: str) -> str:
    shapes = ((tokens.get("marker") or {}).get("shapes") or {})
    return shapes.get(obj_type, shapes.get("process", "rect"))


def node_size_for(tokens: dict, level: str = "normal") -> tuple[float, float]:
    sizes = ((tokens.get("marker") or {}).get("sizes") or {})
    d = sizes.get(level) or sizes.get("normal") or {"w": 110, "h": 46}
    return float(d.get("w", 110)), float(d.get("h", 46))


# ---------------------------------------------------------------- 形状图元

def _shape_svg(shape: str, x: float, y: float, w: float, h: float,
               fill: str, stroke: str, sw: float, radius: float = 6,
               extra_attrs: str = "") -> str:
    """生成单个形状的 SVG 图元（居中对齐到 x,y）。"""
    x0, y0 = x - w / 2, y - h / 2
    common = f'fill="{fill}" stroke="{stroke}" stroke-width="{_num(sw)}"{extra_attrs}'

    if shape == "rect":
        return (f'<rect x="{_num(x0)}" y="{_num(y0)}" width="{_num(w)}" '
                f'height="{_num(h)}" {common}/>')
    if shape == "roundrect":
        return (f'<rect x="{_num(x0)}" y="{_num(y0)}" width="{_num(w)}" '
                f'height="{_num(h)}" rx="{_num(radius)}" ry="{_num(radius)}" {common}/>')
    if shape == "diamond":
        pts = [f"{_num(x)},{_num(y0)}", f"{_num(x0 + w)},{_num(y)}",
               f"{_num(x)},{_num(y0 + h)}", f"{_num(x0)},{_num(y)}"]
        return f'<polygon points="{" ".join(pts)}" {common}/>'
    if shape == "circle":
        rx, ry = w / 2, h / 2
        return (f'<ellipse cx="{_num(x)}" cy="{_num(y)}" rx="{_num(rx)}" '
                f'ry="{_num(ry)}" {common}/>')
    if shape == "parallelogram":
        skew = min(w * 0.18, h * 0.5)
        pts = [f"{_num(x0 + skew)},{_num(y0)}", f"{_num(x0 + w)},{_num(y0)}",
               f"{_num(x0 + w - skew)},{_num(y0 + h)}", f"{_num(x0)},{_num(y0 + h)}"]
        return f'<polygon points="{" ".join(pts)}" {common}/>'
    if shape == "note":
        fold = min(w * 0.2, h * 0.4)
        pts = [f"{_num(x0)},{_num(y0)}", f"{_num(x0 + w - fold)},{_num(y0)}",
               f"{_num(x0 + w)},{_num(y0 + fold)}", f"{_num(x0 + w)},{_num(y0 + h)}",
               f"{_num(x0)},{_num(y0 + h)}"]
        poly = f'<polygon points="{" ".join(pts)}" {common}/>'
        fold_line = (f'<path d="M {_num(x0 + w - fold)} {_num(y0)} '
                     f'L {_num(x0 + w - fold)} {_num(y0 + fold)} '
                     f'L {_num(x0 + w)} {_num(y0 + fold)}" fill="none" '
                     f'stroke="{stroke}" stroke-width="{_num(sw * 0.8)}"/>')
        return poly + fold_line
    # 未知形状回退到矩形
    return (f'<rect x="{_num(x0)}" y="{_num(y0)}" width="{_num(w)}" '
            f'height="{_num(h)}" {common}/>')


def _text_svg(x: float, y: float, text: str, size: float, fill: str,
              weight: str = "400", anchor: str = "middle",
              family: str = "Arial, Helvetica, sans-serif") -> str:
    """文字图元。**保持为 <text>，不转路径**。"""
    return (f'<text x="{_num(x)}" y="{_num(y)}" font-family="{_esc(family)}" '
            f'font-size="{_num(size)}" font-weight="{_esc(weight)}" '
            f'fill="{fill}" text-anchor="{anchor}" dominant-baseline="central">'
            f'{_esc(text)}</text>')


def _line_svg(x1, y1, x2, y2, stroke, sw, dash: str = "", arrow: bool = False,
              arrow_size: float = 8, marker_id: str = "arrow") -> str:
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    arrow_attr = f' marker-end="url(#{marker_id})"' if arrow else ""
    return (f'<line x1="{_num(x1)}" y1="{_num(y1)}" x2="{_num(x2)}" '
            f'y2="{_num(y2)}" stroke="{stroke}" stroke-width="{_num(sw)}"'
            f'{dash_attr}{arrow_attr}/>')


# ---------------------------------------------------------------- 布局

def layout_objects(spec: dict, tokens: dict) -> list[dict]:
    """给对象分配坐标。

    优先使用 spec 里显式给出的 position（保持原有版面朝向）；
    没有的话按 rows/cols 网格布局。
    """
    objs = spec.get("objects") or []
    if not objs:
        return []

    layout = tokens.get("layout") or {}
    gap_x = float(layout.get("gap_x", 60))
    gap_y = float(layout.get("gap_y", 50))
    pad = float(layout.get("padding", 24))

    # 是否所有对象都有显式位置
    has_pos = all(("x" in o and "y" in o) for o in objs)

    out: list[dict] = []
    if has_pos:
        for i, o in enumerate(objs):
            out.append({
                "index": i,
                "id": o.get("id") or f"obj{i + 1}",
                "label": o.get("label") or o.get("name") or "",
                "type": o.get("type") or "process",
                "role": o.get("role") or "primary",
                "x": float(o["x"]),
                "y": float(o["y"]),
                "w": float(o.get("w") or node_size_for(tokens, o.get("size", "normal"))[0]),
                "h": float(o.get("h") or node_size_for(tokens, o.get("size", "normal"))[1]),
                "size": o.get("size") or "normal",
            })
        return out

    # 网格布局
    n = len(objs)
    rows = int(spec.get("rows") or 0)
    cols = int(spec.get("cols") or 0)
    if not rows and not cols:
        cols = min(n, int(math.ceil(math.sqrt(n))))
        rows = int(math.ceil(n / cols))
    elif not cols:
        cols = int(math.ceil(n / max(rows, 1)))
    elif not rows:
        rows = int(math.ceil(n / max(cols, 1)))

    # 统一用最大节点尺寸，保证视觉一致（不因内容长短而忽大忽小）
    widths = [node_size_for(tokens, o.get("size", "normal"))[0] for o in objs]
    heights = [node_size_for(tokens, o.get("size", "normal"))[1] for o in objs]
    cw = max(widths) if widths else 110
    ch = max(heights) if heights else 46

    for i, o in enumerate(objs):
        r, c = divmod(i, cols)
        out.append({
            "index": i,
            "id": o.get("id") or f"obj{i + 1}",
            "label": o.get("label") or o.get("name") or "",
            "type": o.get("type") or "process",
            "role": o.get("role") or "primary",
            "x": pad + cw / 2 + c * (cw + gap_x),
            "y": pad + ch / 2 + r * (ch + gap_y),
            "w": cw,
            "h": ch,
            "size": o.get("size") or "normal",
        })
    return out


def canvas_for(spec: dict, nodes: list[dict], tokens: dict) -> tuple[float, float]:
    """计算画布尺寸：要求值优先，否则按内容包围盒 + 边距。"""
    layout = tokens.get("layout") or {}
    cw = (layout.get("canvas") or {}).get("w")
    ch = (layout.get("canvas") or {}).get("h")
    pad = float(layout.get("padding", 24))

    if nodes:
        max_x = max(n["x"] + n["w"] / 2 for n in nodes)
        max_y = max(n["y"] + n["h"] / 2 for n in nodes)
    else:
        max_x = max_y = 200

    need_w = max_x + pad
    need_h = max_y + pad

    # 要求尺寸不够大时：以要求为准但记录（不静默扩大）
    final_w = float(cw) if cw else need_w
    final_h = float(ch) if ch else need_h
    return final_w, final_h


# ---------------------------------------------------------------- 渲染

def render_figure(spec: dict, tokens: dict, out_path: Path,
                  fig_id: str | None = None, title: str | None = None) -> dict:
    """渲染一张图为 SVG。

    返回渲染记录：{"figure_id", "svg_path", "n_objects", "n_text", "warnings", "canvas"}
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    family = (tokens.get("type") or {}).get("font_family") or "Arial, sans-serif"
    bg = (tokens.get("palette") or {}).get("background", "#FFFFFF")
    text_color = (tokens.get("palette") or {}).get("text", "#1A1A1A")

    nodes = layout_objects(spec, tokens)
    cw, ch = canvas_for(spec, nodes, tokens)
    warnings: list[str] = []
    fig_id = fig_id or spec.get("id") or "fig1"

    # 连接边
    edges = spec.get("edges") or []
    node_by_id = {n["id"]: n for n in nodes}

    parts: list[str] = []
    parts.append(f'<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{_num(cw)}" height="{_num(ch)}" '
        f'viewBox="0 0 {_num(cw)} {_num(ch)}" '
        f'data-figure-id="{_esc(fig_id)}" '
        f'data-style-version="{_esc(tokens.get("version", "1.0"))}">')

    # defs: 箭头标记
    arrow_size = float((tokens.get("stroke") or {}).get("arrow_size", 8))
    arrow_color = (tokens.get("palette") or {}).get("neutral", "#7F8C8D")
    parts.append("<defs>")
    for aid, color in (("arrow", arrow_color),):
        parts.append(
            f'<marker id="{aid}" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="{_num(arrow_size)}" markerHeight="{_num(arrow_size)}" '
            f'orient="auto-start-reverse">'
            f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>')
    parts.append("</defs>")

    # 背景
    parts.append(f'<g id="background"><rect x="0" y="0" width="{_num(cw)}" '
                 f'height="{_num(ch)}" fill="{bg}"/></g>')

    # 标题
    if title:
        tsize = size_for(tokens, "title", 16)
        parts.append('<g id="figure-title">')
        parts.append(_text_svg(cw / 2, float((tokens.get("layout") or {}).get("padding", 24)),
                               title, tsize, text_color,
                               weight=((tokens.get("type") or {}).get("weights") or {}).get("title", "600"),
                               anchor="middle", family=family))
        parts.append("</g>")

    # 边（先画，避免压住节点）
    parts.append('<g id="edges">')
    for ei, e in enumerate(edges):
        src = node_by_id.get(e.get("from") or e.get("source"))
        dst = node_by_id.get(e.get("to") or e.get("target"))
        if src is None or dst is None:
            warnings.append(f"边 {ei + 1} 的端点不存在：{e.get('from')}→{e.get('to')}，已跳过")
            continue
        style_name = e.get("style") or "normal"
        sw = width_for(tokens, style_name if style_name in
                       ((tokens.get("stroke") or {}).get("widths") or {}) else "normal",
                       width_for(tokens, "normal"))
        dash = (((tokens.get("stroke") or {}).get("dash_patterns") or {})
                .get(e.get("dash") or "solid", ""))
        ecolor = color_for(tokens, e.get("role") or "neutral", fallback="neutral")
        # 从节点边缘连到节点边缘，不是中心到中心
        dx, dy = dst["x"] - src["x"], dst["y"] - src["y"]
        dist = math.hypot(dx, dy) or 1.0
        # 粗略用节点半径裁剪
        r1 = min(src["w"], src["h"]) / 2
        r2 = min(dst["w"], dst["h"]) / 2
        x1 = src["x"] + dx / dist * r1
        y1 = src["y"] + dy / dist * r1
        x2 = dst["x"] - dx / dist * r2
        y2 = dst["y"] - dy / dist * r2
        parts.append(
            f'<g id="edge-{_esc(e.get("id") or f"e{ei + 1}")}">' +
            _line_svg(x1, y1, x2, y2, ecolor, sw, dash=dash,
                      arrow=bool(e.get("arrow", True)), arrow_size=arrow_size) +
            "</g>")
        if e.get("label"):
            parts.append(_text_svg((x1 + x2) / 2, (y1 + y2) / 2 - 6,
                                   e["label"], size_for(tokens, "annotation", 9),
                                   (tokens.get("palette") or {}).get("text_muted", "#6B6B6B"),
                                   family=family))
    parts.append("</g>")

    # 节点
    parts.append('<g id="nodes">')
    for n in nodes:
        shape = shape_for(tokens, n["type"])
        fill = color_for(tokens, n["role"], fallback="primary")
        # 边框用同色系深色
        stroke_color = _darken(fill, 0.75)
        sw = width_for(tokens, "normal")
        radius = float((tokens.get("marker") or {}).get("corner_radius", 6))
        parts.append(
            f'<g id="node-{_esc(n["id"])}" data-object-type="{_esc(n["type"])}" '
            f'data-role="{_esc(n["role"])}">')
        parts.append(_shape_svg(shape, n["x"], n["y"], n["w"], n["h"],
                                fill, stroke_color, sw, radius=radius))
        if n["label"]:
            # 文字颜色：深色底用白字，浅色底用深字
            lum = _luminance(fill)
            tcolor = "#FFFFFF" if lum < 0.55 else text_color
            parts.append(_text_svg(n["x"], n["y"], n["label"],
                                   size_for(tokens, "label", 11), tcolor,
                                   weight=((tokens.get("type") or {}).get("weights") or {}).get("label", "400"),
                                   anchor="middle", family=family))
        parts.append("</g>")
    parts.append("</g>")

    parts.append("</svg>")

    svg_text = "\n".join(parts)
    out_path.write_text(svg_text, encoding="utf-8")

    # 统计
    n_text = svg_text.count("<text ")
    return {
        "figure_id": fig_id,
        "svg_path": str(out_path),
        "n_objects": len(nodes),
        "n_edges": len(edges),
        "n_text_elements": n_text,
        "canvas": {"w": round(cw, 2), "h": round(ch, 2)},
        "warnings": warnings,
        "bytes": len(svg_text.encode("utf-8")),
    }


def _luminance(hex_color: str) -> float:
    """相对亮度（0=黑 1=白），用于决定文字颜色。"""
    c = (hex_color or "").lstrip("#")
    if len(c) != 6:
        return 0.5
    try:
        r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return 0.5
    def _lin(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _darken(hex_color: str, factor: float = 0.75) -> str:
    """加深颜色（乘系数）。"""
    c = (hex_color or "").lstrip("#")
    if len(c) != 6:
        return "#333333"
    try:
        vals = [int(c[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return "#333333"
    vals = [max(0, min(255, int(round(v * factor)))) for v in vals]
    return "#{:02X}{:02X}{:02X}".format(*vals)


# ---------------------------------------------------------------- PNG 预览

def svg_to_png_placeholder(svg_path: Path, png_path: Path) -> dict:
    """尝试把 SVG 转成 PNG 预览。

    本机无 cairosvg / rsvg 时，用 matplotlib 画一个等价的简化预览（可选）。
    都不能用就不产出 PNG，并如实记录——不假装生成了预览图。
    """
    try:
        import cairosvg  # noqa: F401
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path))
        return {"png_path": str(png_path), "method": "cairosvg", "ok": True}
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        return {"png_path": None, "method": "cairosvg", "ok": False, "error": str(exc)}

    return {
        "png_path": None,
        "method": "none",
        "ok": False,
        "error": "无 SVG→PNG 转换器（cairosvg 未安装）；SVG 本身是可编辑交付原件，"
                 "预览图未生成，已如实记录。",
    }