#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""verify_inheritance.py — "模板真的被套用"的硬核验（可执行、可 import）。

与 verify_template.py（6ad 版）的区别：
  那份核验**只能证明 deck 的母版/主题与模板一致**——如果 deck 是从模板另存出来
  再手工画文本框，它也照样通过。本题（模板与格式适配）恰恰要防这个。
  因此这里额外核验**逐页的继承链**：

  对每一页：
    P1 该页的 slideLayout part 能在模板的 layout part 集合里按 partname 找到
       （不是"名字碰巧一样"，而是同一条 OPC 关系链）
    P2 该页版式上的占位符 idx 集合，与模板同名版式的占位符 idx 集合一致
    P3 该页实际使用的**文本占位符**（有文字的）里，至少标题落在 TITLE/CENTER_TITLE 上
    P4 该页没有"版式外新增的正文文本框"顶替正文（除非 build_report 里登记为降级）
    P5 主题部件字节级一致（sha256）——不是只看主题名
    P6 画布尺寸一致
    P7 母版部件 partname 一致且数量一致

  P4 是本题的关键：模板套用最常见的作弊形态是"套个模板壳，内容全用文本框画"。
  这份核验把它抓出来。

用法：
    python scripts/verify_inheritance.py --template tpl.pptx --deck deck.pptx \
        --build-report build_report.json --out inheritance.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    PH_BODY, PH_CENTER_TITLE, PH_OBJECT, PH_TITLE, ensure_utf8_stdio,
    layout_partname, now_iso, read_json, write_json,
)

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def _theme_part(prs):
    if not prs.slide_masters:
        return None
    for rel in prs.slide_masters[0].part.rels.values():
        try:
            if "theme" in str(rel.reltype).lower():
                return rel.target_part
        except Exception:  # noqa: BLE001
            continue
    return None


def _theme_sha(prs) -> str | None:
    part = _theme_part(prs)
    if part is None:
        return None
    try:
        return hashlib.sha256(part.blob).hexdigest()
    except Exception:  # noqa: BLE001
        return None


def _theme_facts(prs) -> dict:
    part = _theme_part(prs)
    xml = part.blob.decode("utf-8", errors="replace") if part is not None else ""
    name = re.search(r'<a:theme [^>]*name="([^"]*)"', xml)
    minor = re.search(r'<a:minorFont>.*?<a:latin typeface="([^"]*)"', xml, re.DOTALL)
    major = re.search(r'<a:majorFont>.*?<a:latin typeface="([^"]*)"', xml, re.DOTALL)
    accents = {}
    for i in range(1, 7):
        m = re.search(rf'<a:accent{i}>\s*<a:srgbClr val="([0-9A-Fa-f]{{6}})"', xml)
        accents[f"accent{i}"] = m.group(1).upper() if m else None
    return {
        "theme_name": name.group(1) if name else None,
        "minor_font": minor.group(1) if minor else None,
        "major_font": major.group(1) if major else None,
        "accents": accents,
    }


def _layout_sig(layout) -> dict:
    idxs = []
    for shp in layout.placeholders:
        try:
            idxs.append(int(shp.placeholder_format.idx))
        except Exception:  # noqa: BLE001
            continue
    return {"name": layout.name or "", "partname": layout_partname(layout),
            "idx": sorted(idxs)}


def _template_layouts(prs) -> list[dict]:
    out = []
    for master in prs.slide_masters:
        for ly in master.slide_layouts:
            out.append(_layout_sig(ly))
    return out


def _text_shapes(slide) -> list[dict]:
    out = []
    for shp in slide.shapes:
        try:
            txt = (shp.text_frame.text or "").strip()
        except Exception:  # noqa: BLE001
            continue
        is_ph = False
        tid = None
        try:
            tid = int(shp.placeholder_format.type)
            is_ph = True
        except Exception:  # noqa: BLE001
            is_ph = False
        if txt:
            out.append({"name": shp.name, "is_placeholder": is_ph,
                        "type_id": tid, "text": txt[:80]})
    return out


def compare(template: Path, deck: Path, build_report: dict | None = None) -> dict:
    """核心核验。返回 {status, checks[], pages[], findings[]}。"""
    from pptx import Presentation

    tpl = Presentation(str(template))
    dk = Presentation(str(deck))

    tpl_layouts = _template_layouts(tpl)
    tpl_layout_parts = {x["partname"] for x in tpl_layouts if x["partname"]}
    tpl_layout_by_name = {x["name"]: x for x in tpl_layouts}

    tf, df = _theme_facts(tpl), _theme_facts(dk)
    checks: list[dict] = []
    findings: list[str] = []

    def chk(code: str, name: str, ok: bool, detail: str = "") -> None:
        checks.append({"code": code, "name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            findings.append(f"{code} {name}：{detail}" if detail else f"{code} {name}")

    chk("P5a", "主题名一致", tf["theme_name"] == df["theme_name"],
        f"tpl={tf['theme_name']!r} deck={df['theme_name']!r}")
    chk("P5b", "主题 major 字体一致", tf["major_font"] == df["major_font"],
        f"tpl={tf['major_font']!r} deck={df['major_font']!r}")
    chk("P5c", "主题 minor 字体一致", tf["minor_font"] == df["minor_font"],
        f"tpl={tf['minor_font']!r} deck={df['minor_font']!r}")
    bad_accent = [k for k in tf["accents"]
                  if (tf["accents"][k] or "") != (df["accents"].get(k) or "")]
    chk("P5d", "主题色板一致", not bad_accent, f"不一致：{bad_accent}" if bad_accent else "6/6")

    tsha, dsha = _theme_sha(tpl), _theme_sha(dk)
    chk("P5e", "主题部件字节级一致", bool(tsha) and tsha == dsha,
        f"tpl={str(tsha)[:12]} deck={str(dsha)[:12]}")

    chk("P6", "画布尺寸一致",
        (int(tpl.slide_width), int(tpl.slide_height)) ==
        (int(dk.slide_width), int(dk.slide_height)),
        f"tpl={int(tpl.slide_width)}x{int(tpl.slide_height)} "
        f"deck={int(dk.slide_width)}x{int(dk.slide_height)}")

    tpl_masters = [str(m.part.partname) for m in tpl.slide_masters]
    dk_masters = [str(m.part.partname) for m in dk.slide_masters]
    chk("P7", "母版部件与数量一致", tpl_masters == dk_masters,
        f"tpl={tpl_masters} deck={dk_masters}")

    # ---- 逐页 ----
    pages: list[dict] = []
    degraded_pages = set()
    if build_report:
        for p in build_report.get("pages") or []:
            if p.get("fallbacks"):
                degraded_pages.add(int(p.get("page") or 0))

    for i, slide in enumerate(dk.slides, start=1):
        lay = slide.slide_layout
        lp = layout_partname(lay)
        name = lay.name or ""
        p = {"page": i, "layout_name": name, "layout_partname": lp, "ok": True,
             "issues": []}

        # P1 partname 在模板版式集合里
        if lp and tpl_layout_parts and lp not in tpl_layout_parts:
            p["issues"].append(f"P1 版式部件 {lp!r} 不在模板版式集合里")
        # P2 占位符 idx 集合与同名模板版式一致
        tpl_sig = tpl_layout_by_name.get(name)
        if tpl_sig is not None:
            got = set(_layout_sig(lay)["idx"])
            want = set(tpl_sig["idx"])
            if got != want:
                p["issues"].append(f"P2 占位符 idx 不一致：模板={sorted(want)} 实际={sorted(got)}")
        elif tpl_layout_parts:
            p["issues"].append(f"P2 版式名 {name!r} 不在模板里")

        # P3 有文字的标题必须落在 TITLE/CENTER_TITLE
        texts = _text_shapes(slide)
        ph_texts = [t for t in texts if t["is_placeholder"]]
        title_ph = [t for t in ph_texts if t["type_id"] in (PH_TITLE, PH_CENTER_TITLE)]
        if not title_ph:
            p["issues"].append("P3 该页没有已写入内容的标题占位符")

        # P4 正文不能全用文本框（除非登记为降级）
        body_ph = [t for t in ph_texts if t["type_id"] in (PH_BODY, PH_OBJECT)]
        tb_texts = [t for t in texts if not t["is_placeholder"] and len(t["text"]) > 40]
        if tb_texts and not body_ph and i not in degraded_pages:
            p["issues"].append(
                f"P4 正文用 {len(tb_texts)} 个文本框顶替占位符，且未登记降级")
        if body_ph and tb_texts:
            # 有占位符也有长文本框：可能是图注/补充框，记录但不判 fail
            p["note"] = f"另有 {len(tb_texts)} 个长文本框（未判失败）"

        p["n_text_placeholders"] = len(ph_texts)
        p["n_textboxes"] = len([t for t in texts if not t["is_placeholder"]])
        p["ok"] = not p["issues"]
        if not p["ok"]:
            findings.extend([f"第 {i} 页 {x}" for x in p["issues"]])
        pages.append(p)

    n_bad = sum(1 for p in pages if not p["ok"])
    chk("P1", "逐页版式部件来自模板", all("P1" not in " ".join(p["issues"]) for p in pages),
        f"{len(pages)} 页检查完毕" if n_bad == 0 else f"{n_bad} 页有问题")
    chk("P3", "每页标题落在标题占位符", all("P3" not in " ".join(p["issues"]) for p in pages),
        f"{len(pages)} 页")
    chk("P4", "正文使用占位符而非文本框顶替", all("P4" not in " ".join(p["issues"]) for p in pages),
        f"登记降级页={sorted(degraded_pages)}" if degraded_pages else "无降级页")

    ok = not findings
    return {
        "template": str(Path(template).resolve()),
        "deck": str(Path(deck).resolve()),
        "generated_at": now_iso(),
        "status": "pass" if ok else "fail",
        "checks": checks,
        "pages": pages,
        "findings": findings,
        "n_pages": len(pages),
        "n_pages_bad": n_bad,
        "theme_sha256": {"template": tsha, "deck": dsha},
    }


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="verify_inheritance.py",
                                 description="模板继承关系的硬核验")
    ap.add_argument("--template", required=True)
    ap.add_argument("--deck", required=True)
    ap.add_argument("--build-report", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    tpl, deck = Path(args.template), Path(args.deck)
    for p in (tpl, deck):
        if not p.exists():
            print(f"错误：文件不存在 {p}", file=sys.stderr)
            return EXIT_FATAL
    br = read_json(Path(args.build_report)) if args.build_report else None
    try:
        rep = compare(tpl, deck, br if isinstance(br, dict) else None)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：核验失败 {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FATAL

    for c in rep["checks"]:
        print(("[PASS] " if c["ok"] else "[FAIL] ") + f'{c["code"]} {c["name"]}'
              + (f"  {c['detail']}" if c["detail"] else ""))
    print()
    if rep["findings"]:
        print("结果：FAIL")
        for f in rep["findings"][:20]:
            print("   -", f)
    else:
        print(f'结果：PASS  {rep["n_pages"]} 页继承链完好')
    if args.out:
        write_json(Path(args.out), rep)
        print(f"报告：{args.out}")
    return EXIT_OK if rep["status"] == "pass" else EXIT_PARTIAL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
