#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""verify_template.py — 验证"模板真的被套用"，而不是只看起来像。

**本模块既可执行也可被 import。** import 时不会跑任何 CLI 逻辑——
早年写成顶层直跑脚本，导致 check_deck 一 import 就拿 sys.argv 当路径，
核验项永远 SKIP，等于把真缺陷藏起来。现在 CLI 逻辑全在 main() 里。

检查六项硬证据（任一项不符即 FAIL）：
  1. 主题名与模板一致
  2. 主题字体（minor/major latin）与模板一致
  3. 主题色板 accent1..6 与模板一致
  4. 每页的 layout 名都在模板的版式清单里（真实继承）
  5. slide master 数量一致，且主题部件来自同一套
  6. 画布尺寸沿用模板

用法：
    python scripts/verify_template.py --template tpl.pptx --deck deck.pptx
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def find_theme_part(prs):
    """主题 XML 不在 slideMaster 里，而在 master 的 theme 关系目标部件。

    直接读 slideMaster 的 blob 会永远匹配不到 theme 正则（得到 None），
    这曾让整个核验形同虚设。
    """
    master = prs.slide_masters[0]
    for rel in master.part.rels.values():
        try:
            if "theme" in str(rel.reltype).lower():
                return rel.target_part
        except Exception:  # noqa: BLE001
            continue
    for rel in master.part.rels.values():
        pn = str(getattr(rel.target_part, "partname", ""))
        if "/theme/" in pn:
            return rel.target_part
    return None


def theme_facts(p_path: Path) -> dict:
    """提取可用于比对的主题事实。不抛异常给调用方添麻烦，缺项返回 None。"""
    from pptx import Presentation
    prs = Presentation(str(p_path))
    part = find_theme_part(prs)
    xml = part.blob.decode("utf-8", errors="replace") if part is not None else ""
    theme = re.search(r'<a:theme [^>]*name="([^"]*)"', xml)
    minor = re.search(r'<a:minorFont>.*?<a:latin typeface="([^"]*)"', xml, re.DOTALL)
    major = re.search(r'<a:majorFont>.*?<a:latin typeface="([^"]*)"', xml, re.DOTALL)
    accents = {}
    for i in range(1, 7):
        m = re.search(rf'<a:accent{i}>\s*<a:srgbClr val="([0-9A-Fa-f]{{6}})"', xml)
        accents[f"accent{i}"] = (m.group(1).upper() if m else None)
    return {
        "theme_name": theme.group(1) if theme else None,
        "minor_font": minor.group(1) if minor else None,
        "major_font": major.group(1) if major else None,
        "accents": accents,
        "slide_size": (int(prs.slide_width), int(prs.slide_height)),
        "layout_names": [ly.name for ly in prs.slide_layouts],
        "n_masters": len(prs.slide_masters),
    }


def deck_layouts(p_path: Path) -> list[str]:
    from pptx import Presentation
    prs = Presentation(str(p_path))
    return [s.slide_layout.name for s in prs.slides]


def compare(tpl_path: Path, deck_path: Path) -> dict:
    """核心比对。返回 {status, checks[], finds[]}。

    这是给 check_deck 复用的入口——**只有这一个函数会被 import 调用**，
    它不碰 sys.argv，不打印，不 sys.exit。
    """
    t = theme_facts(tpl_path)
    d = theme_facts(deck_path)
    checks: list[dict] = []
    finds: list[str] = []

    def chk(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            finds.append(f"{name}：{detail}" if detail else name)

    chk("主题名一致", t["theme_name"] == d["theme_name"],
        f"tpl={t['theme_name']!r} deck={d['theme_name']!r}")
    chk("minor 字体一致", t["minor_font"] == d["minor_font"],
        f"tpl={t['minor_font']!r} deck={d['minor_font']!r}")
    chk("major 字体一致", t["major_font"] == d["major_font"],
        f"tpl={t['major_font']!r} deck={d['major_font']!r}")
    for k in (t.get("accents") or {}):
        chk(f"主题色 {k} 一致",
            (t["accents"].get(k) or "").upper() == (d["accents"].get(k) or "").upper(),
            f"tpl={t['accents'].get(k)} deck={d['accents'].get(k)}")
    chk("画布尺寸沿用模板", tuple(t["slide_size"]) == tuple(d["slide_size"]),
        f"tpl={t['slide_size']} deck={d['slide_size']}")
    chk("版式清单完整继承", t["layout_names"] == d["layout_names"],
        f"n_tpl={len(t['layout_names'])} n_deck={len(d['layout_names'])}")
    chk("母版数量一致", t["n_masters"] == d["n_masters"],
        f"tpl={t['n_masters']} deck={d['n_masters']}")

    used = deck_layouts(deck_path)
    bad = [nm for nm in used if nm not in t["layout_names"]]
    chk("所有页的版式都来自模板", not bad,
        f"不在模板清单里的版式：{bad}" if bad else f"{len(used)} 页")

    return {
        "status": "pass" if not finds else "fail",
        "checks": checks,
        "finds": finds,
        "tpl_theme": t["theme_name"],
        "deck_theme": d["theme_name"],
        "n_layouts": len(d["layout_names"]),
        "n_slides_checked": len(used),
        "generated_at": now_iso(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="verify_template.py",
                                 description="验证模板继承关系")
    ap.add_argument("--template", required=True)
    ap.add_argument("--deck", required=True)
    ap.add_argument("--out", default=None, help="可选：把报告写成 JSON")
    args = ap.parse_args()

    tpl, deck = Path(args.template).resolve(), Path(args.deck).resolve()
    for p in (tpl, deck):
        if not p.exists():
            print(f"错误：文件不存在 {p}", file=sys.stderr)
            return EXIT_FATAL

    rep = compare(tpl, deck)
    for c in rep["checks"]:
        print(("[PASS] " if c["ok"] else "[FAIL] ") + c["name"]
              + (f"  {c['detail']}" if c["detail"] else ""))
    print()
    if rep["finds"]:
        print("结果：FAIL  ->", "; ".join(rep["finds"]))
    else:
        print("结果：PASS  模板继承关系已验证")

    if args.out:
        import json
        Path(args.out).write_text(
            json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"报告：{args.out}")

    return EXIT_OK if rep["status"] == "pass" else EXIT_PARTIAL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)