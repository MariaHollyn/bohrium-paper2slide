#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""style_engine.py — 系列图样式令牌系统（style tokens）。

核心思想：把"同一系列图必须看起来一致"这件事，从"每张图各自调参数"变成
"所有图共用一套显式令牌"。令牌有名字、有值、有来源，可以被复用、被审计、
被逐项比对。

令牌分五组：
  palette  —— 对象角色的配色（不是任意颜色，而是"角色 → 颜色"的映射）
  type     —— 字体族、字号层级、字重
  stroke   —— 线宽层级、箭头大小、虚线样式
  marker   —— 节点形状与其尺寸
  layout   —— 边距、节点间距、画布尺寸

用法：
    python scripts/style_engine.py --case case.json --out style_config.json
    python scripts/style_engine.py --load style_config.json   # 复用已有配置
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# ---------------------------------------------------------------- 默认令牌

DEFAULT_TOKENS = {
    "version": "1.0",
    # 配色：角色 → 十六进制。角色名来自对象语义，不来自颜色本身。
    "palette": {
        "primary": "#2C5F8A",      # 主对象 / 核心处理步骤
        "secondary": "#5B9BD5",    # 次级对象 / 中间产物
        "accent": "#E8743B",       # 强调 / 需要注意的分支
        "neutral": "#7F8C8D",      # 背景对象 / 辅助元素
        "success": "#4A9E5C",      # 成功 / 已完成
        "warning": "#D9A21B",      # 警告 / 待确认
        "error": "#C0392B",        # 错误 / 失败分支
        "text": "#1A1A1A",         # 文字主色
        "text_muted": "#6B6B6B",   # 次要文字
        "background": "#FFFFFF",   # 画布底色
        "grid": "#D8DEE4",         # 网格/参考线
    },
    # 字体：族 + 字号层级（层级名固定，值可变）
    "type": {
        "font_family": "Arial, Helvetica, sans-serif",
        "font_family_cjk": "Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif",
        "sizes": {
            "title": 16,
            "subtitle": 13,
            "label": 11,
            "annotation": 9,
            "caption": 8,
        },
        "weights": {
            "title": "600",
            "label": "400",
            "annotation": "400",
        },
    },
    # 线宽：层级名固定
    "stroke": {
        "widths": {
            "hairline": 0.6,
            "thin": 1.0,
            "normal": 1.6,
            "thick": 2.4,
            "emphasis": 3.2,
        },
        "arrow_size": 8,
        "dash_patterns": {
            "solid": "",
            "dashed": "6,4",
            "dotted": "2,3",
            "dashdot": "8,3,2,3",
        },
    },
    # 节点形状与尺寸
    "marker": {
        "shapes": {
            "process": "rect",
            "decision": "diamond",
            "terminal": "roundrect",
            "data": "parallelogram",
            "entity": "circle",
            "note": "note",
        },
        "sizes": {
            "small": {"w": 70, "h": 34},
            "normal": {"w": 110, "h": 46},
            "large": {"w": 150, "h": 58},
        },
        "corner_radius": 6,
    },
    # 版面
    "layout": {
        "canvas": {"w": 640, "h": 400},
        "padding": 24,
        "gap_x": 60,
        "gap_y": 50,
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    """递归合并：override 覆盖 base，未提供的键保留 base 值。"""
    out = json.loads(json.dumps(base))  # 深拷贝
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = json.loads(json.dumps(v))
    return out


# ---------------------------------------------------------------- 从 case.json 提取样式要求

# 常见样式字段别名
STYLE_KEY_ALIASES = {
    "palette": ["palette", "colors", "colour_scheme", "color_scheme", "colors_palette"],
    "font_family": ["font_family", "font", "fontFamily", "fonts", "typeface"],
    "font_size": ["font_size", "fontSize", "base_font_size", "text_size"],
    "line_width": ["line_width", "lineWidth", "stroke_width", "strokeWidth"],
    "background": ["background", "background_color", "bg", "canvas_color"],
    "canvas": ["canvas", "canvas_size", "figure_size", "size"],
}


def _first(d: dict, names: list):
    for n in names:
        if n in d and d[n] is not None:
            return d[n], n
    return None, None


def normalize_color(value) -> str | None:
    """把各种颜色写法归一化为 #RRGGBB。"""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        try:
            r, g, b = (float(x) for x in value[:3])
            # 判断是否 0-1 还是 0-255
            if max(r, g, b) <= 1.0:
                r, g, b = r * 255, g * 255, b * 255
            return "#{:02X}{:02X}{:02X}".format(int(round(r)), int(round(g)), int(round(b)))
        except (TypeError, ValueError):
            return None
    text = str(value).strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", text):
        return text.upper()
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", text):
        return "#" + "".join(c * 2 for c in text[1:]).upper()
    NAMED = {
        "black": "#000000", "white": "#FFFFFF", "red": "#FF0000",
        "green": "#008000", "blue": "#0000FF", "gray": "#808080",
        "grey": "#808080", "orange": "#FFA500", "yellow": "#FFFF00",
        "purple": "#800080", "navy": "#000080",
    }
    low = text.lower()
    if low in NAMED:
        return NAMED[low]
    # rgb(...) 形式
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", text)
    if m:
        r, g, b = (int(x) for x in m.groups())
        return "#{:02X}{:02X}{:02X}".format(r, g, b)
    return None


def build_style(case: dict) -> dict:
    """从 case.json 提取样式要求并合并到默认令牌上。"""
    style_req = case.get("style") or case.get("style_requirements") or case.get("visual_style") or {}
    if not isinstance(style_req, dict):
        style_req = {}

    override: dict = {}
    sources: dict = {}
    warnings: list[str] = []

    # --- 配色 ---
    palette_raw, pkey = _first(style_req, STYLE_KEY_ALIASES["palette"])
    if palette_raw:
        if isinstance(palette_raw, dict):
            pal = {}
            for role, color in palette_raw.items():
                norm = normalize_color(color)
                if norm:
                    pal[str(role)] = norm
                    sources[f"palette.{role}"] = f"style.{pkey}.{role}"
                else:
                    warnings.append(f"颜色无法解析：{role}={color!r}")
            override["palette"] = pal
        elif isinstance(palette_raw, list):
            # 列表形式：按角色顺序分配
            roles = ["primary", "secondary", "accent", "neutral", "success", "warning", "error"]
            pal = {}
            for i, color in enumerate(palette_raw[:len(roles)]):
                norm = normalize_color(color)
                if norm:
                    pal[roles[i]] = norm
                    sources[f"palette.{roles[i]}"] = f"style.{pkey}[{i}]"
            override["palette"] = pal
            warnings.append(
                f"配色以列表形式给出，按固定角色序 [{', '.join(roles[:len(pal)])}] 映射；"
                f"若案例对角色另有命名，请改用字典形式。")

    # --- 字体 ---
    font_raw, fkey = _first(style_req, STYLE_KEY_ALIASES["font_family"])
    if font_raw:
        fam = font_raw if isinstance(font_raw, str) else ", ".join(str(x) for x in font_raw)
        override["type"] = {"font_family": fam}
        sources["type.font_family"] = f"style.{fkey}"

    size_raw, skey = _first(style_req, STYLE_KEY_ALIASES["font_size"])
    if size_raw is not None:
        try:
            base = float(size_raw)
            override.setdefault("type", {})["sizes"] = {
                "title": round(base * 1.45, 1),
                "subtitle": round(base * 1.18, 1),
                "label": round(base, 1),
                "annotation": round(base * 0.82, 1),
                "caption": round(base * 0.73, 1),
            }
            sources["type.sizes"] = f"style.{skey}（按比例派生 5 级字号）"
        except (TypeError, ValueError):
            warnings.append(f"字号无法解析：{size_raw!r}")

    # --- 线宽 ---
    lw_raw, lwkey = _first(style_req, STYLE_KEY_ALIASES["line_width"])
    if lw_raw is not None:
        try:
            base = float(lw_raw)
            override.setdefault("stroke", {})["widths"] = {
                "hairline": round(base * 0.4, 2),
                "thin": round(base * 0.65, 2),
                "normal": round(base, 2),
                "thick": round(base * 1.5, 2),
                "emphasis": round(base * 2.0, 2),
            }
            sources["stroke.widths"] = f"style.{lwkey}（按比例派生 5 级线宽）"
        except (TypeError, ValueError):
            warnings.append(f"线宽无法解析：{lw_raw!r}")

    # --- 背景 ---
    bg_raw, bkey = _first(style_req, STYLE_KEY_ALIASES["background"])
    if bg_raw:
        norm = normalize_color(bg_raw)
        if norm:
            override.setdefault("palette", {})["background"] = norm
            sources["palette.background"] = f"style.{bkey}"

    # --- 画布 ---
    canvas_raw, ckey = _first(style_req, STYLE_KEY_ALIASES["canvas"])
    if isinstance(canvas_raw, dict):
        cw = canvas_raw.get("w") or canvas_raw.get("width")
        ch = canvas_raw.get("h") or canvas_raw.get("height")
        if cw and ch:
            try:
                override.setdefault("layout", {})["canvas"] = {"w": int(cw), "h": int(ch)}
                sources["layout.canvas"] = f"style.{ckey}"
            except (TypeError, ValueError):
                warnings.append(f"画布尺寸无法解析：{canvas_raw!r}")

    tokens = deep_merge(DEFAULT_TOKENS, override)
    if not sources:
        warnings.append("case.json 未提供样式要求，使用内置默认令牌（需在输出中说明）")

    return {
        "tokens": tokens,
        "sources": sources,
        "warnings": warnings,
        "provided_by_case": bool(sources),
    }


# ---------------------------------------------------------------- 令牌校验

def validate_tokens(tokens: dict) -> dict:
    """校验令牌完整性：缺项、类型错误、非法值。"""
    issues: list[str] = []
    warnings: list[str] = []

    # palette
    pal = tokens.get("palette") or {}
    required_roles = ["primary", "secondary", "accent", "neutral", "text", "background"]
    for role in required_roles:
        if role not in pal:
            issues.append(f"palette 缺少必需角色：{role}")
    for role, color in pal.items():
        if normalize_color(color) is None:
            issues.append(f"palette.{role} 颜色非法：{color!r}")

    # 配色需可区分（不能两个角色同色）
    seen: dict[str, str] = {}
    for role, color in pal.items():
        norm = normalize_color(color)
        if not norm:
            continue
        if norm in seen and role not in {"text_muted"}:
            warnings.append(
                f"角色 {seen[norm]} 与 {role} 使用同一颜色 {norm}，"
                f"语义区分可能失效")
        else:
            seen[norm] = role

    # type
    tp = tokens.get("type") or {}
    if not tp.get("font_family"):
        issues.append("type.font_family 为空")
    sizes = tp.get("sizes") or {}
    for lvl in ["title", "label", "annotation"]:
        if lvl not in sizes:
            issues.append(f"type.sizes 缺少层级：{lvl}")
        elif not isinstance(sizes[lvl], (int, float)) or sizes[lvl] <= 0:
            issues.append(f"type.sizes.{lvl} 非法：{sizes[lvl]!r}")
    if len(sizes) >= 2:
        vals = [sizes[k] for k in ["title", "subtitle", "label", "annotation", "caption"]
                if k in sizes and isinstance(sizes[k], (int, float))]
        if vals != sorted(vals, reverse=True):
            warnings.append("字号层级不是从大到小（title>subtitle>label>annotation>caption）")

    # stroke
    st = tokens.get("stroke") or {}
    widths = st.get("widths") or {}
    for lvl in ["thin", "normal", "thick"]:
        if lvl not in widths:
            issues.append(f"stroke.widths 缺少层级：{lvl}")
        elif not isinstance(widths[lvl], (int, float)) or widths[lvl] <= 0:
            issues.append(f"stroke.widths.{lvl} 非法：{widths[lvl]!r}")

    # marker
    mk = tokens.get("marker") or {}
    if not (mk.get("shapes") or {}):
        issues.append("marker.shapes 为空")
    if not (mk.get("sizes") or {}):
        issues.append("marker.sizes 为空")

    return {"ok": not issues, "issues": issues, "warnings": warnings}


# ---------------------------------------------------------------- 复用

def save_config(tokens: dict, sources: dict, path: Path, case_id: str | None = None) -> dict:
    """把令牌落盘为可复用配置。"""
    payload = {
        "config_version": tokens.get("version", "1.0"),
        "created_from_case": case_id,
        "tokens": tokens,
        "token_sources": sources,
        "usage": {
            "palette": "角色名 → 颜色。渲染时按对象语义取角色，不直接写颜色值。",
            "type.sizes": "字号层级名 → pt。新增文字必须用层级名，不写死字号。",
            "stroke.widths": "线宽层级名 → px。新增连线必须用层级名。",
            "marker.shapes": "对象类型 → 形状名。新增节点必须用类型名。",
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def load_config(path: Path) -> dict:
    """载入已保存的样式配置（用于新增/替换图稿时继续沿用）。"""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    tokens = data.get("tokens")
    if not tokens:
        raise ValueError(f"{path} 中没有 tokens 字段，不是有效的样式配置")
    return {
        "tokens": deep_merge(DEFAULT_TOKENS, tokens),
        "sources": data.get("token_sources") or {},
        "warnings": [],
        "provided_by_case": True,
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="style_engine.py", description="系列图样式令牌")
    ap.add_argument("--case", help="case.json 路径")
    ap.add_argument("--load", help="载入已保存的样式配置以复用")
    ap.add_argument("--out", help="输出样式配置路径")
    args = ap.parse_args()

    if args.load:
        result = load_config(Path(args.load))
        result["reused_from"] = str(Path(args.load).resolve())
    elif args.case:
        raw = Path(args.case).read_text(encoding="utf-8-sig")
        case = json.loads(raw)
        result = build_style(case)
    else:
        ap.error("必须提供 --case 或 --load")
        return 2

    result["validation"] = validate_tokens(result["tokens"])

    if args.out:
        save_config(result["tokens"], result["sources"], Path(args.out),
                    case_id=(json.loads(Path(args.case).read_text(encoding="utf-8-sig")).get("case_id")
                             if args.case else None))

    print(json.dumps({
        "validation": result["validation"],
        "sources": result["sources"],
        "warnings": result["warnings"],
        "n_palette_roles": len(result["tokens"].get("palette") or {}),
        "font_family": result["tokens"]["type"]["font_family"],
        "size_levels": list((result["tokens"]["type"]["sizes"] or {}).keys()),
        "width_levels": list((result["tokens"]["stroke"]["widths"] or {}).keys()),
    }, ensure_ascii=False, indent=1))

    return 0 if result["validation"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())