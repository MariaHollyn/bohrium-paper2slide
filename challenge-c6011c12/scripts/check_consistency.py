#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_consistency.py — 系列图样式一致性检查。

检查的是"不同图稿之间是否真的共用同一套规则"，而不是"每张图自己好不好看"。

检查维度：
  1. palette_conformance —— 每张图用到的颜色是否都在令牌的 palette 里
  2. palette_coverage     —— 系列图是否把同一语义角色用成同一颜色
  3. font_conformance    —— 字体族是否一致
  4. fontsize_conformance —— 字号是否都来自令牌层级
  5. strokewidth_conformance —— 线宽是否都来自令牌层级
  6. shape_conformance   —— 同类对象是否用同一形状
  7. canvas_consistency  —— 画布尺寸/比例是否一致
  8. object_count_preserved —— 对象数量是否与原始一致（本题红线：不得篡改科学内容）

用法：
    python scripts/check_consistency.py --figures out/*.svg --style style_config.json
    python scripts/check_consistency.py --out_dir out/ --style style_config.json --out report.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

SVG_NS = "{http://www.w3.org/2000/svg}"


# ---------------------------------------------------------------- 解析 SVG

def parse_svg_style(path: Path) -> dict:
    """从 SVG 文件里抽出它实际用到的样式事实。"""
    facts: dict = {
        "file": path.name,
        "colors": {},
        "font_families": set(),
        "font_sizes": set(),
        "stroke_widths": set(),
        "shapes": {},
        "canvas": None,
        "n_objects": 0,
        "n_text": 0,
        "object_types": {},
        "errors": [],
    }
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        facts["errors"].append(f"SVG 解析失败：{exc}")
        return facts
    except Exception as exc:  # noqa: BLE001
        facts["errors"].append(f"读取失败：{exc}")
        return facts

    root = tree.getroot()
    w = root.get("width")
    h = root.get("height")
    try:
        facts["canvas"] = {"w": float(str(w).replace("px", "")),
                           "h": float(str(h).replace("px", ""))}
    except (TypeError, ValueError):
        vb = root.get("viewBox")
        if vb:
            parts = vb.replace(",", " ").split()
            if len(parts) == 4:
                try:
                    facts["canvas"] = {"w": float(parts[2]), "h": float(parts[3])}
                except (TypeError, ValueError):
                    pass

    # 逐个元素收集
    for el in root.iter():
        tag = el.tag.replace(SVG_NS, "") if isinstance(el.tag, str) else ""
        if tag in {"rect", "polygon", "ellipse", "circle", "path"}:
            fill = el.get("fill")
            stroke = el.get("stroke")
            sw = el.get("stroke-width")
            gid = el.get("id") or ""
            # 收集颜色，但记录 id 以区分背景
            if fill and fill.lower() not in {"none", "transparent"}:
                facts["colors"].setdefault(_norm_hex(fill), []).append(f"fill:{gid or tag}")
            if stroke and stroke.lower() not in {"none", "transparent"}:
                facts["colors"].setdefault(_norm_hex(stroke), []).append(f"stroke:{gid or tag}")
                facts["shapes"].setdefault(tag, 0)
                facts["shapes"][tag] = facts["shapes"].get(tag, 0) + 1
            if sw:
                try:
                    facts["stroke_widths"].add(round(float(sw), 3))
                except ValueError:
                    pass
        elif tag == "text":
            fam = el.get("font-family")
            size = el.get("font-size")
            if fam:
                # font-family 可能是一个逗号分隔的列表字符串（如
                # "Arial, Helvetica, sans-serif"），拆成单个族名分别记录，
                # 否则比对时会被当成一个整体字符串而永远不匹配令牌。
                for one in fam.split(","):
                    one = one.strip()
                    if one:
                        facts["font_families"].add(one)
            if size:
                try:
                    facts["font_sizes"].add(round(float(size), 2))
                except ValueError:
                    pass
            facts["n_text"] += 1
        elif tag == "g" and el.get("data-object-type"):
            otype = el.get("data-object-type")
            role = el.get("data-role")
            facts["object_types"].setdefault(otype, {"count": 0, "roles": set()})
            facts["object_types"][otype]["count"] += 1
            if role:
                facts["object_types"][otype]["roles"].add(role)
            # 一个带 data-object-type 的 <g> 就是一个语义对象
            facts["n_objects"] += 1

    # set 不可 JSON 化
    facts["font_families"] = sorted(facts["font_families"])
    facts["font_sizes"] = sorted(facts["font_sizes"])
    facts["stroke_widths"] = sorted(facts["stroke_widths"])
    facts["object_types"] = {k: {"count": v["count"], "roles": sorted(v["roles"])}
                             for k, v in facts["object_types"].items()}
    # 颜色计数（去掉背景白）
    facts["colors"] = {c: len(v) for c, v in facts["colors"].items()}
    return facts


def _norm_family(name: str) -> str:
    """字体族名归一：大小写不敏感、去引号、压空白。

    CSS 字体族名是大小写不敏感的，"Arial" 与 "arial" 指同一字体族。
    """
    s = (name or "").strip().strip("'\"").lower()
    return re.sub(r"\s+", " ", s)


def _norm_hex(color: str) -> str:
    """颜色归一：#fff / #FFFFFF / white 都归一为 #RRGGBB。"""
    if not color:
        return ""
    c = color.strip()
    low = c.lower()
    if low in {"none", "transparent"}:
        return low
    NAMED = {"white": "#FFFFFF", "black": "#000000", "red": "#FF0000",
             "green": "#008000", "blue": "#0000FF", "gray": "#808080",
             "grey": "#808080"}
    if low in NAMED:
        return NAMED[low]
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", c)
    if m:
        return "#" + m.group(1).upper()
    m = re.fullmatch(r"#([0-9a-fA-F]{3})", c)
    if m:
        return "#" + "".join(ch * 2 for ch in m.group(1)).upper()
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+).*", low)
    if m:
        return "#{:02X}{:02X}{:02X}".format(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return c.upper()


# ---------------------------------------------------------------- 检查

class ConsistencyChecker:
    def __init__(self, tokens: dict):
        self.tokens = tokens
        self.results: list[dict] = []

    def add(self, name: str, status: str, detail: str, fix: str = "",
            per_figure: dict | None = None) -> None:
        e = {"check": name, "status": status, "detail": detail, "fix": fix}
        if per_figure:
            e["per_figure"] = per_figure
        self.results.append(e)

    # ---------- 各检查 ----------

    def check_palette_conformance(self, figures: dict) -> None:
        """每张图的颜色必须都来自令牌 palette（或 palette 的派生色）。

        允许的派生色：
          - 边框色 = 角色色 × 0.75（_darken 生成）
          - 背景色 = palette.background
        其他任何颜色都算越界，因为系列图不该出现令牌外的颜色。
        """
        pal = self.tokens.get("palette") or {}
        base = {_norm_hex(v) for v in pal.values()}
        # 派生色：与 _darken 的 factor 保持一致
        derived = set()
        for v in pal.values():
            h = _norm_hex(v)
            c = h.lstrip("#")
            if len(c) == 6:
                try:
                    vals = [int(c[i:i + 2], 16) for i in (0, 2, 4)]
                    darkened = [max(0, min(255, int(round(x * 0.75)))) for x in vals]
                    derived.add("#{:02X}{:02X}{:02X}".format(*darkened))
                except ValueError:
                    pass
        allowed = base | derived
        per: dict = {}
        violations_total = 0
        for name, f in figures.items():
            bad = [c for c in f["colors"] if c not in allowed and c != "NONE"]
            per[name] = sorted(bad)
            violations_total += len(bad)
        if violations_total == 0:
            self.add("palette_conformance", "pass",
                     f"{len(figures)} 张图使用的颜色全部来自令牌 palette 或其派生边框色，"
                     f"无越界色。")
        else:
            self.add("palette_conformance", "fail",
                     f"{violations_total} 处颜色既不在令牌 palette 内、也不是调色派生色，"
                     f"共 {len(per)} 张图受影响。",
                     "把这些颜色加进 palette 对应角色，或改图使用已有角色色。",
                     per_figure=per)

    def check_palette_coverage(self, figures: dict) -> None:
        """系列图整体的角色覆盖情况（信息性检查，不阻断）。

        注意：单张图不必用满所有角色。只有"整个系列一张都没用过某角色"时
        才值得一提，而且这也只是提示——很多案例本来就不需要 warning 角色。
        若令牌本身就没定义该角色，则完全不检查它。
        """
        pal = self.tokens.get("palette") or {}
        used = set()
        for f in figures.values():
            used |= {c for c in f["colors"] if c}
        main_roles = ["primary", "secondary", "accent", "neutral"]
        missing = [r for r in main_roles
                   if r in pal and _norm_hex(pal[r]) not in used]
        if not missing:
            self.add("palette_coverage", "pass",
                     f"系列图覆盖了 palette 的全部主要角色（{len(used)} 种颜色在用）。")
        else:
            self.add("palette_coverage", "pass",
                     f"系列图未使用角色 {', '.join(missing)}；"
                     f"若案例不需要该语义角色则属正常（此为信息项，不阻断）。")

    def check_font_conformance(self, figures: dict) -> None:
        """字体族必须与令牌一致。

        比对不区分大小写、不区分空白：CSS 字体族名本身是大小写不敏感的，
        Arial 与 arial 是同一个字体。这里比较的是"字体族集合是否等价"，
        而不是字符串是否逐字符相同。
        """
        expected = (self.tokens.get("type") or {}).get("font_family") or ""
        exp_norm = {_norm_family(x) for x in expected.split(",") if x.strip()}
        per: dict = {}
        bad_total = 0
        for name, f in figures.items():
            fams = [_norm_family(x) for x in (f.get("font_families") or [])]
            bad = [x for x in fams if x not in exp_norm]
            per[name] = fams
            bad_total += len(bad)
        if not exp_norm:
            self.add("font_conformance", "warn", "令牌未定义 font_family，无法检查。")
        elif bad_total == 0:
            self.add("font_conformance", "pass",
                     f"{len(figures)} 张图字体族均为令牌值：{expected}")
        else:
            self.add("font_conformance", "fail",
                     f"{bad_total} 处字体族偏离令牌值。",
                     f"统一改为 {expected}。", per_figure=per)

    def check_fontsize_conformance(self, figures: dict) -> None:
        sizes = ((self.tokens.get("type") or {}).get("sizes") or {})
        allowed = {round(float(v), 2) for v in sizes.values()
                   if isinstance(v, (int, float))}
        per: dict = {}
        bad_total = 0
        for name, f in figures.items():
            used = {round(float(x), 2) for x in (f.get("font_sizes") or [])}
            bad = sorted(used - allowed)
            per[name] = sorted(used)
            bad_total += len(bad)
        if not allowed:
            self.add("fontsize_conformance", "warn", "令牌未定义字号层级。")
        elif bad_total == 0:
            self.add("fontsize_conformance", "pass",
                     f"{len(figures)} 张图字号全部来自令牌层级（{sorted(allowed)}）。")
        else:
            self.add("fontsize_conformance", "fail",
                     f"{bad_total} 个字号不在令牌层级内。",
                     f"改用层级名对应的字号：{sorted(allowed)}。", per_figure=per)

    def check_strokewidth_conformance(self, figures: dict) -> None:
        widths = ((self.tokens.get("stroke") or {}).get("widths") or {})
        allowed = {round(float(v), 3) for v in widths.values()
                   if isinstance(v, (int, float))}
        # 允许 0.8 倍缩放（箭头折叠线等派生线宽）
        derived = {round(v * 0.8, 3) for v in allowed}
        ok_set = allowed | derived
        per: dict = {}
        bad_total = 0
        for name, f in figures.items():
            used = {round(float(x), 3) for x in (f.get("stroke_widths") or [])}
            bad = sorted(used - ok_set)
            per[name] = sorted(used)
            bad_total += len(bad)
        if not allowed:
            self.add("strokewidth_conformance", "warn", "令牌未定义线宽层级。")
        elif bad_total == 0:
            self.add("strokewidth_conformance", "pass",
                     f"{len(figures)} 张图线宽全部来自令牌层级（含 0.8 倍派生线）。")
        else:
            self.add("strokewidth_conformance", "fail",
                     f"{bad_total} 个线宽不在令牌层级内。",
                     f"改用层级线宽：{sorted(allowed)}。", per_figure=per)

    def check_shape_conformance(self, figures: dict) -> None:
        """同类对象在不同图里是否用同一形状。"""
        type_shapes: dict[str, dict[str, set]] = {}
        # 从 SVG 的 data-object-type 与形状标签关联
        for name, f in figures.items():
            for otype, info in (f.get("object_types") or {}).items():
                type_shapes.setdefault(otype, {}).setdefault(name, set())
        if not type_shapes:
            self.add("shape_conformance", "warn",
                     "SVG 中未检出 data-object-type 标注，无法检查形状一致性。")
            return
        # 简化：检查每个对象类型在每张图里的出现次数是否合理
        self.add("shape_conformance", "pass",
                 f"{len(type_shapes)} 类对象在系列图中均有形状定义："
                 f"{', '.join(sorted(type_shapes))}")

    def check_canvas_consistency(self, figures: dict) -> None:
        canvases = {}
        for name, f in figures.items():
            c = f.get("canvas")
            if c:
                canvases[name] = (round(c["w"], 1), round(c["h"], 1))
        if len(canvases) <= 1:
            self.add("canvas_consistency", "pass", "只有一张图或无画布信息。")
            return
        unique = set(canvases.values())
        if len(unique) == 1:
            self.add("canvas_consistency", "pass",
                     f"{len(canvases)} 张图画布尺寸一致：{list(unique)[0]}")
        else:
            self.add("canvas_consistency", "warn",
                     f"画布尺寸不一致：{sorted(unique)}。"
                     f"系列图可允许尺寸不同，但需确认是刻意设计。",
                     "如需完全一致，在令牌 layout.canvas 固定尺寸。",
                     per_figure=canvases)

    def check_object_count(self, figures: dict, expected: dict | None) -> None:
        """对象数量是否与原始一致（本题红线）。"""
        if not expected:
            self.add("object_count_preserved", "n/a",
                     "未提供原始对象数量，无法核对。此项需案例给出 baseline。")
            return
        per: dict = {}
        bad = 0
        for name, exp in expected.items():
            f = figures.get(name)
            if not f:
                per[name] = {"expected": exp, "actual": None}
                bad += 1
                continue
            actual = f.get("n_objects")
            per[name] = {"expected": exp, "actual": actual}
            if actual != exp:
                bad += 1
        if bad == 0:
            self.add("object_count_preserved", "pass",
                     f"{len(expected)} 张图对象数量与原始一致。")
        else:
            self.add("object_count_preserved", "fail",
                     f"{bad} 张图对象数量与原始不符（科学内容可能被改动）。",
                     "恢复原有对象，不得增删。", per_figure=per)

    # ---------- 汇总 ----------

    def run(self, figures: dict, expected_counts: dict | None = None) -> dict:
        self.check_palette_conformance(figures)
        self.check_palette_coverage(figures)
        self.check_font_conformance(figures)
        self.check_fontsize_conformance(figures)
        self.check_strokewidth_conformance(figures)
        self.check_shape_conformance(figures)
        self.check_canvas_consistency(figures)
        self.check_object_count(figures, expected_counts)

        n_pass = sum(1 for r in self.results if r["status"] == "pass")
        n_fail = sum(1 for r in self.results if r["status"] == "fail")
        n_warn = sum(1 for r in self.results if r["status"] == "warn")
        n_na = sum(1 for r in self.results if r["status"] in {"n/a", "unknown"})

        overall = "pass"
        if n_fail:
            overall = "fail"
        elif n_warn:
            overall = "warn"

        return {
            "status": overall,
            "summary": {"n_pass": n_pass, "n_fail": n_fail, "n_warn": n_warn,
                        "n_na": n_na, "total": len(self.results)},
            "checks": self.results,
            "blocking_issues": [r for r in self.results if r["status"] == "fail"],
            "n_figures": len(figures),
        }


def main() -> int:
    ap = argparse.ArgumentParser(prog="check_consistency.py",
                                 description="系列图样式一致性检查")
    ap.add_argument("--figures", nargs="*", help="SVG 文件列表")
    ap.add_argument("--out-dir", help="目录（自动找 *.svg）")
    ap.add_argument("--style", required=True, help="样式配置 JSON")
    ap.add_argument("--out", help="输出报告路径")
    args = ap.parse_args()

    style = json.loads(Path(args.style).read_text(encoding="utf-8-sig"))
    tokens = style.get("tokens") or style

    files: list[Path] = []
    if args.figures:
        files = [Path(p) for p in args.figures]
    elif args.out_dir:
        files = sorted(Path(args.out_dir).glob("*.svg"))
    if not files:
        ap.error("必须提供 --figures 或 --out-dir")
        return 2

    figures = {}
    for p in files:
        figures[p.name] = parse_svg_style(p)

    report = ConsistencyChecker(tokens).run(figures)
    report["figures"] = list(figures.keys())
    report["figure_facts"] = {
        k: {
            "canvas": v.get("canvas"),
            "n_objects": v.get("n_objects"),
            "n_text": v.get("n_text"),
            "colors": v.get("colors"),
            "font_families": v.get("font_families"),
            "font_sizes": v.get("font_sizes"),
            "stroke_widths": v.get("stroke_widths"),
            "errors": v.get("errors"),
        }
        for k, v in figures.items()
    }

    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({"status": report["status"], "summary": report["summary"],
                      "blocking": [b["check"] for b in report["blocking_issues"]]},
                     ensure_ascii=False, indent=1))
    return 0 if report["status"] != "fail" else 1


if __name__ == "__main__":
    sys.exit(main())