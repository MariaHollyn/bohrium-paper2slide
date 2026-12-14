#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""probe_template.py — 模板结构探测器。

把一个 .pptx 的**继承骨架**摊平成 JSON：母版数、每个母版下的版式名、每个版式的
占位符（类型/idx/名称/矩形）、画布尺寸、主题名、主题字体、主题色板。

为什么先做这一步：
  "套模板"这件事的失败模式几乎都能在结构层先看出来——版式名对不上、占位符
  类型缺失、画布尺寸不同、主题色被换掉。把模板读成一份可 diff 的结构清单，
  后面填充、一致性、继承核验都以它为对照物，而不是各自去猜。

用法：
    python scripts/probe_template.py --template tpl.pptx --out tpl_structure.json
    python scripts/probe_template.py --template tpl.pptx            # 打到标准输出
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    DECORATIVE_PH, PH_TYPE_NAMES, emu_to_pt, ensure_utf8_stdio,
    layout_partname, now_iso, ph_rect_emu, placeholder_idx,
    placeholder_type_id, write_json,
)

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def find_theme_part(prs):
    """主题 XML 挂在 master 的 theme 关系上，不在 slideMaster 本体里。

    直接读 slideMaster 的 blob 永远匹配不到 <a:theme>（本批任务踩过：
    这让整个核验形同虚设）。这里沿关系找到真正的主题部件。
    """
    if not prs.slide_masters:
        return None
    master = prs.slide_masters[0]
    for rel in master.part.rels.values():
        try:
            if "theme" in str(rel.reltype).lower():
                return rel.target_part
        except Exception:  # noqa: BLE001
            continue
    for rel in master.part.rels.values():
        try:
            pn = str(getattr(rel.target_part, "partname", ""))
        except Exception:  # noqa: BLE001
            continue
        if "/theme/" in pn:
            return rel.target_part
    return None


def theme_facts(prs) -> dict:
    part = find_theme_part(prs)
    xml = ""
    if part is not None:
        try:
            xml = part.blob.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            xml = ""
    name = re.search(r'<a:theme [^>]*name="([^"]*)"', xml)
    minor = re.search(r"<a:minorFont>.*?<a:latin typeface=\"([^\"]*)\"", xml, re.DOTALL)
    major = re.search(r"<a:majorFont>.*?<a:latin typeface=\"([^\"]*)\"", xml, re.DOTALL)
    minor_ea = re.search(r"<a:minorFont>.*?<a:ea typeface=\"([^\"]*)\"", xml, re.DOTALL)
    major_ea = re.search(r"<a:majorFont>.*?<a:ea typeface=\"([^\"]*)\"", xml, re.DOTALL)
    accents: dict[str, str | None] = {}
    for i in range(1, 7):
        m = re.search(rf"<a:accent{i}>\s*<a:srgbClr val=\"([0-9A-Fa-f]{{6}})\"", xml)
        accents[f"accent{i}"] = m.group(1).upper() if m else None
    dk = re.search(r"<a:dk1>\s*<a:srgbClr val=\"([0-9A-Fa-f]{6})\"", xml)
    lt = re.search(r"<a:lt1>\s*<a:srgbClr val=\"([0-9A-Fa-f]{6})\"", xml)
    return {
        "theme_part": str(getattr(part, "partname", "")) if part is not None else None,
        "theme_name": name.group(1) if name else None,
        "major_font": major.group(1) if major else None,
        "minor_font": minor.group(1) if minor else None,
        "major_font_east_asian": major_ea.group(1) if major_ea else None,
        "minor_font_east_asian": minor_ea.group(1) if minor_ea else None,
        "colors": {"accent1": accents.get("accent1"), **accents,
                   "dk1": dk.group(1).upper() if dk else None,
                   "lt1": lt.group(1).upper() if lt else None},
    }


def describe_placeholder(shp) -> dict:
    t = placeholder_type_id(shp)
    rect = ph_rect_emu(shp)
    return {
        "idx": placeholder_idx(shp),
        "type_id": t,
        "type_name": PH_TYPE_NAMES.get(t, f"UNKNOWN_{t}") if t is not None else "NON_PLACEHOLDER",
        "name": shp.name,
        "is_decorative": bool(t in DECORATIVE_PH) if t is not None else False,
        "left_emu": rect["left"],
        "top_emu": rect["top"],
        "width_emu": rect["width"],
        "height_emu": rect["height"],
        "left_pt": emu_to_pt(rect["left"]),
        "top_pt": emu_to_pt(rect["top"]),
        "width_pt": emu_to_pt(rect["width"]),
        "height_pt": emu_to_pt(rect["height"]),
    }


def probe(pptx_path: Path) -> dict:
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    theme = theme_facts(prs)
    masters = []
    for mi, master in enumerate(prs.slide_masters):
        layouts = []
        for layout in master.slide_layouts:
            phs = [describe_placeholder(shp) for shp in layout.placeholders]
            layouts.append({
                "name": layout.name,
                "partname": layout_partname(layout),
                "n_placeholders": len(phs),
                "placeholders": phs,
                "slot_coverage": {
                    "title": any(p["type_id"] in (1, 3) for p in phs),
                    "subtitle": any(p["type_id"] == 4 for p in phs),
                    "body": any(p["type_id"] in (2, 7) for p in phs),
                    "picture": any(p["type_id"] == 18 for p in phs),
                },
            })
        masters.append({
            "index": mi,
            "name": master.name if hasattr(master, "name") else "",
            "partname": layout_partname(master),
            "n_layouts": len(layouts),
            "layouts": layouts,
        })
    slide_size = {"width_emu": int(prs.slide_width), "height_emu": int(prs.slide_height),
                  "width_pt": emu_to_pt(int(prs.slide_width)),
                  "height_pt": emu_to_pt(int(prs.slide_height)),
                  "aspect": round(int(prs.slide_width) / int(prs.slide_height), 4)}
    return {
        "source": str(pptx_path),
        "generated_at": now_iso(),
        "n_masters": len(prs.slide_masters),
        "n_slides_existing": len(prs.slides._sldIdLst),
        "slide_size": slide_size,
        "theme": theme,
        "masters": masters,
        "layout_names": [ly["name"] for m in masters for ly in m["layouts"]],
    }


def summarize(structure: dict) -> dict:
    total_layouts = sum(m["n_layouts"] for m in structure["masters"])
    n_ph = sum(len(ly["placeholders"]) for m in structure["masters"] for ly in m["layouts"])
    return {
        "n_masters": structure["n_masters"],
        "n_layouts": total_layouts,
        "n_placeholders": n_ph,
        "slide_size_emu": [structure["slide_size"]["width_emu"],
                           structure["slide_size"]["height_emu"]],
        "theme_name": structure["theme"]["theme_name"],
        "minor_font": structure["theme"]["minor_font"],
        "major_font": structure["theme"]["major_font"],
    }


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="probe_template.py",
                                 description="解析 pptx 的母版/版式/占位符结构并输出 JSON")
    ap.add_argument("--template", required=True, help="模板或 deck 的 .pptx 路径")
    ap.add_argument("--out", default=None, help="结构清单 JSON 输出路径；省略则打到标准输出")
    args = ap.parse_args()

    tpl = Path(args.template).resolve()
    if not tpl.exists():
        print(f"错误：文件不存在 {tpl}", file=sys.stderr)
        return EXIT_FATAL
    if tpl.suffix.lower() != ".pptx":
        print(f"错误：只支持 .pptx（收到 {tpl.suffix}）", file=sys.stderr)
        return EXIT_FATAL

    try:
        structure = probe(tpl)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：解析失败 {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if args.out:
        write_json(Path(args.out), structure)
        print(f"wrote {args.out}")
        print(f"masters={structure['n_masters']} layouts={len(structure['layout_names'])} "
              f"theme={structure['theme']['theme_name']!r}")
    else:
        import json
        print(json.dumps(structure, ensure_ascii=False, indent=1))

    if not structure["layout_names"]:
        print("警告：模板没有任何版式，无法套用", file=sys.stderr)
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
