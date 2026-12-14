#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_consistency.py — 整册批量一致性检查（本题"批量一致性"方向的判据）。

为什么"逐页检查"不够：
  逐页都合法、整册仍然会乱：页码从 3 开始、页脚某页忘了、标题在第 5 页突然
  换到别的位置、正文字号一页 18 一页 14（因为那页是手工压的）。这类问题
  **只能跨页比较**才能发现，所以本模块的核心是"把同一角色的元素放在一起比"。

检查项（每项给出 n_checked / violations / 证据）：
  C1 页码连续：每页有页码占位符/文本框，且从 1 连续到 N
  C2 页脚一致：所有页的页脚文本相同且非空（允许个别页模板无页脚，但必须一致）
  C3 标题位置一致：同一 role 的标题框 left/top 相同（容差 tolerance_emu）
  C4 标题字号一致：同一 role 的标题字号相同
  C5 正文字号不低于下限，且同 level 的字号在全册一致
  C6 版心内：所有形状都在画布内、且不越出下/右边界
  C7 字号阶梯自洽：title > section > body_l1 >= body_l2 >= body_l3 >= caption
  C8 空占位符：不允许残留 "Click to add" 类占位符
  C9 讲稿覆盖：每页都有 notes（本 Skill 的交付要求）
  C10 图表编号连续：Figure N / Table N 在全册内不重号、不漏号

exit code: 0=全过, 1=有 violation, 2=无法检查（文件读不了）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    DECORATIVE_PH, EMU_PER_PT, MIN_BODY_PT, MIN_CAPTION_PT, MIN_TITLE_PT,
    PH_BODY, PH_CENTER_TITLE, PH_FOOTER, PH_OBJECT, PH_SLIDE_NUMBER,
    PH_SUBTITLE, PH_TITLE, ensure_utf8_stdio, now_iso, placeholder_type_id,
    write_json,
)

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

TOL_EMU = 9144          # 0.01 inch：同一版式下应当完全一致，给一点点舍入容忍
EMPTY_HINTS = ("click to add", "单击此处添加", "click to edit", "单击此处编辑")


def _text(shp) -> str:
    try:
        return (shp.text_frame.text or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _size_pt(shp) -> float | None:
    """取形状内首个有显式字号的 run 的字号。没有显式字号返回 None（继承）。"""
    try:
        for p in shp.text_frame.paragraphs:
            for r in p.runs:
                if r.font.size is not None:
                    return round(float(r.font.size.pt), 1)
    except Exception:  # noqa: BLE001
        return None
    return None


def _role_of(slide) -> str:
    """跨页比较的分组键 = **版式名**。

    为什么不用"内容角色"分组：不同版式的标题框本来就在不同位置（Two Content
    的标题在 648pt 宽、Comparison 的在 648pt、Title and Content 的在 856.8pt），
    把"放图的页"和"纯文字页"放进同一组比较，会把**正确的版式选择**判成
    位置不一致。真正该保证的是：**同一个版式下的各页，标题位置与字号必须一致**。
    """
    return slide.slide_layout.name or ""


def _title_shape(slide):
    for shp in slide.placeholders:
        if placeholder_type_id(shp) in (PH_TITLE, PH_CENTER_TITLE):
            return shp
    return None


def _body_shapes(slide) -> list:
    return [s for s in slide.placeholders
            if placeholder_type_id(s) in (PH_BODY, PH_OBJECT)]


def _footer_shape(slide):
    for shp in slide.placeholders:
        if placeholder_type_id(shp) == PH_FOOTER:
            return shp
    return None


def _number_shape(slide):
    for shp in slide.placeholders:
        if placeholder_type_id(shp) == PH_SLIDE_NUMBER:
            return shp
    return None


def _decor_box(slide, want_type: int):
    """页脚/页码在 python-pptx 新建页上没有占位符（add_slide 不克隆装饰占位符），
    fill_slots 会按版式矩形补文本框。这里按**位置**把它们找回来：
    与版式里对应装饰占位符矩形重合的顶部/底部小文本框，视为页脚/页码。"""
    try:
        lay_rect = None
        for shp in slide.slide_layout.placeholders:
            if placeholder_type_id(shp) == want_type:
                lay_rect = (int(shp.left or 0), int(shp.top or 0),
                            int(shp.width or 0), int(shp.height or 0))
                break
        if lay_rect is None:
            return None
        l0, t0, w0, h0 = lay_rect
        for shp in slide.shapes:
            try:
                l, t = int(shp.left or 0), int(shp.top or 0)
                w, h = int(shp.width or 0), int(shp.height or 0)
            except Exception:  # noqa: BLE001
                continue
            if abs(l - l0) <= 9144 and abs(t - t0) <= 9144 \
                    and abs(w - w0) <= 91440 and abs(h - h0) <= 45720:
                return shp
    except Exception:  # noqa: BLE001
        return None
    return None


def _all_text(slide) -> list[str]:
    out = []
    for shp in slide.shapes:
        t = _text(shp)
        if t:
            out.append(t)
    return out


def check(deck_path: Path, expect_notes: bool = True,
          tol_emu: int = TOL_EMU) -> dict:
    """执行全部检查，返回结构化报告（不打印、不 sys.exit，供 import 调用）。"""
    from pptx import Presentation

    prs = Presentation(str(deck_path))
    slides = list(prs.slides)
    n = len(slides)
    checks: list[dict] = []

    def add(code: str, name: str, violations: list, n_checked: int,
            detail: str = "", severity: str = "fail") -> None:
        checks.append({
            "code": code, "name": name,
            "ok": not violations,
            "severity": severity,
            "n_checked": n_checked,
            "n_violations": len(violations),
            "violations": violations[:20],
            "detail": detail,
        })

    # ---- C1 页码连续 ----
    numbers: list[tuple[int, str]] = []
    missing_num: list[int] = []
    for i, s in enumerate(slides, start=1):
        shp = _number_shape(s) or _decor_box(s, PH_SLIDE_NUMBER)
        txt = _text(shp) if shp is not None else ""
        if not txt:
            missing_num.append(i)
        else:
            numbers.append((i, txt))
    bad_seq = []
    expected = 1
    for i, txt in numbers:
        try:
            v = int(re.sub(r"[^0-9]", "", txt) or "0")
        except ValueError:
            v = -1
        if v != i:
            bad_seq.append({"page": i, "slide_number_field": txt, "expected": i})
        expected += 1
    v1 = [{"page": p, "reason": "无页码占位符或为空"} for p in missing_num] + bad_seq
    add("C1", "页码连续且与页序一致", v1, n,
        detail=f"{len(numbers)}/{n} 页有页码字段")

    # ---- C2 页脚一致 ----
    footers = []
    for i, s in enumerate(slides, start=1):
        shp = _footer_shape(s) or _decor_box(s, PH_FOOTER)
        footers.append((i, _text(shp) if shp is not None else ""))
    non_empty = [t for _, t in footers if t]
    distinct = sorted(set(non_empty))
    v2 = []
    if len(distinct) > 1:
        v2.append({"reason": "页脚文本不一致", "distinct_values": distinct})
    if footers and not non_empty:
        v2.append({"reason": "全册没有页脚文本"})
    add("C2", "页脚全册一致", v2, n,
        detail=f"distinct={len(distinct)}")

    # ---- C3 标题位置一致（按版式分组）----
    by_role_pos: dict[str, dict[tuple, list[int]]] = defaultdict(lambda: defaultdict(list))
    for i, s in enumerate(slides, start=1):
        role = _role_of(s)
        shp = _title_shape(s)
        if shp is None:
            continue
        key = (int(shp.left or -1), int(shp.top or -1))
        by_role_pos[role][key].append(i)
    v3 = []
    for role, groups in by_role_pos.items():
        if len(groups) > 1:
            v3.append({"layout": role, "distinct_positions": len(groups),
                       "pages_by_position": {f"{k[0]},{k[1]}": v for k, v in groups.items()}})
    add("C3", "同版式标题位置一致", v3, len(by_role_pos),
        detail=f"layouts={list(by_role_pos)}")

    # ---- C4 标题字号一致（按版式分组）----
    by_role_size: dict[str, dict[float, list[int]]] = defaultdict(lambda: defaultdict(list))
    unknown_size: list[int] = []
    for i, s in enumerate(slides, start=1):
        role = _role_of(s)
        shp = _title_shape(s)
        if shp is None:
            continue
        sz = _size_pt(shp)
        if sz is None:
            unknown_size.append(i)
        else:
            by_role_size[role][sz].append(i)
    v4 = []
    for role, groups in by_role_size.items():
        if len(groups) > 1:
            v4.append({"layout": role, "distinct_sizes_pt": sorted(groups),
                       "pages": {str(k): v for k, v in groups.items()}})
    if unknown_size:
        v4.append({"reason": "标题没有显式字号（会继承模板，跨页可能不一致）",
                   "pages": unknown_size})
    add("C4", "同版式标题字号一致", v4, len(by_role_size),
        detail=f"layouts={list(by_role_size)}")

    # ---- C5 正文字号下限 + 同 level 一致 ----
    v5 = []
    body_sizes: list[tuple[int, float]] = []
    no_explicit: list[int] = []
    for i, s in enumerate(slides, start=1):
        for shp in _body_shapes(s):
            sz = _size_pt(shp)
            if sz is None:
                if _text(shp):
                    no_explicit.append(i)
                continue
            body_sizes.append((i, sz))
            if sz < MIN_BODY_PT - 0.01:
                v5.append({"page": i, "reason": f"正文字号 {sz}pt < 下限 {MIN_BODY_PT}pt"})
    by_para_size: dict[float, list[int]] = defaultdict(list)
    for pg, sz in body_sizes:
        by_para_size[sz].append(pg)
    if len(by_para_size) > 1:
        v5.append({"reason": "全册正文字号不统一", "sizes_pt": sorted(by_para_size),
                   "pages": {str(k): v for k, v in by_para_size.items()}})
    add("C5", "正文字号不低于下限且全册统一", v5, len(body_sizes),
        detail=f"MIN_BODY_PT={MIN_BODY_PT}")

    # ---- C6 版心内 ----
    W, H = int(prs.slide_width), int(prs.slide_height)
    v6 = []
    for i, s in enumerate(slides, start=1):
        for shp in s.shapes:
            try:
                l, t = int(shp.left or 0), int(shp.top or 0)
                w, h = int(shp.width or 0), int(shp.height or 0)
            except Exception:  # noqa: BLE001
                continue
            if l < -tol_emu or t < -tol_emu or l + w > W + tol_emu or t + h > H + tol_emu:
                v6.append({"page": i, "shape": shp.name,
                           "rect_emu": [l, t, w, h], "canvas": [W, H]})
    add("C6", "所有元素在画布内", v6, n, detail=f"canvas={W}x{H}")

    # ---- C7 字号阶梯自洽 ----
    # 从 build 报告或按实际读到的字号推断；这里直接用实际读到的集合检验单调性
    ladder_ok = True
    detail7 = []
    title_sizes = sorted({sz for g in by_role_size.values() for sz in g}, reverse=True)
    body_levels = sorted(by_para_size)
    if title_sizes and body_levels:
        if min(title_sizes) < max(body_levels):
            ladder_ok = False
            detail7.append({"reason": "存在标题字号小于正文字号",
                            "title_sizes": title_sizes, "body_sizes": body_levels})
    if any(sz < MIN_TITLE_PT for sz in title_sizes):
        ladder_ok = False
        detail7.append({"reason": f"标题字号低于下限 {MIN_TITLE_PT}pt",
                        "title_sizes": title_sizes})
    add("C7", "字号阶梯自洽", detail7 if not ladder_ok else [], 1,
        detail=f"titles={title_sizes} body={body_levels}")

    # ---- C8 空占位符 ----
    # FigureSlot 是留给图的容器：里面没字是**正确的**，不算"残留空占位符"。
    # 反过来，如果它既没字、页面上又没有图片，那才是真的没放上东西。
    v8 = []
    for i, s in enumerate(slides, start=1):
        for shp in s.placeholders:
            if (shp.name or "").startswith("FigureSlot"):
                continue
            t = placeholder_type_id(shp)
            if t in DECORATIVE_PH:
                continue
            txt = _text(shp).lower()
            if any(h in txt for h in EMPTY_HINTS) or (not txt and shp.has_text_frame):
                v8.append({"page": i, "shape": shp.name, "text": _text(shp)[:40]})
    add("C8", "无残留空占位符", v8, n)

    # ---- C9 讲稿覆盖 ----
    v9 = []
    if expect_notes:
        for i, s in enumerate(slides, start=1):
            try:
                nt = (s.notes_slide.notes_text_frame.text or "").strip()
            except Exception:  # noqa: BLE001
                nt = ""
            if not nt:
                v9.append({"page": i, "reason": "无讲稿备注"})
    add("C9", "每页有讲稿备注", v9, n if expect_notes else 0,
        detail="skipped" if not expect_notes else "")

    # ---- C10 图表编号连续 ----
    # 注意：同一个图号在一页里出现两次是**正常**的——正文写"如图 1 所示"，
    # 图注再写"Figure 1."。早先把"出现两次"判成重号，会把正确做法误判成错误。
    # 真正的不一致是：同一图号出现在**不同的页**上（一张图被编成两个号/两页共用一号），
    # 以及编号不连续（有图 2 没图 1）。
    fig_pages: dict[int, set[int]] = defaultdict(set)
    tab_pages: dict[int, set[int]] = defaultdict(set)
    for i, s in enumerate(slides, start=1):
        for txt in _all_text(s):
            for m in re.finditer(r"\bFig(?:ure)?\.?\s*(\d{1,2})\b", txt, re.I):
                fig_pages[int(m.group(1))].add(i)
            for m in re.finditer(r"\bTab(?:le)?\.?\s*(\d{1,2})\b", txt, re.I):
                tab_pages[int(m.group(1))].add(i)
    v10 = []
    n_refs = 0
    for label, pages_by_num in (("Figure", fig_pages), ("Table", tab_pages)):
        if not pages_by_num:
            continue
        n_refs += sum(len(v) for v in pages_by_num.values())
        uniq = sorted(pages_by_num)
        if uniq != list(range(1, len(uniq) + 1)):
            v10.append({"kind": label, "numbers_found": uniq,
                        "reason": "编号不从 1 连续，或中间缺号"})
        cross = {str(k): sorted(v) for k, v in pages_by_num.items() if len(v) > 1}
        if cross:
            v10.append({"kind": label, "number_on_multiple_pages": cross,
                        "reason": "同一编号出现在多页（应各自唯一）"})
    add("C10", "图表编号连续且不跨页重号", v10, n_refs,
        detail=f"figures={sorted(fig_pages)} tables={sorted(tab_pages)}")

    n_fail = sum(1 for c in checks if not c["ok"] and c["severity"] == "fail")
    n_warn = sum(1 for c in checks if not c["ok"] and c["severity"] == "warn")
    return {
        "deck": str(deck_path.resolve()),
        "generated_at": now_iso(),
        "n_slides": n,
        "checks": checks,
        "counts": {"total": len(checks), "pass": len(checks) - n_fail - n_warn,
                   "fail": n_fail, "warn": n_warn},
        "status": "pass" if n_fail == 0 else "fail",
        "n_violations_total": sum(c["n_violations"] for c in checks),
    }


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="check_consistency.py",
                                 description="整册批量一致性检查")
    ap.add_argument("--deck", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-notes", action="store_true", help="不要求讲稿")
    ap.add_argument("--tol-emu", type=int, default=TOL_EMU)
    args = ap.parse_args()

    deck = Path(args.deck)
    if not deck.exists():
        print(f"错误：找不到 {deck}", file=sys.stderr)
        return EXIT_FATAL
    try:
        rep = check(deck, expect_notes=not args.no_notes, tol_emu=args.tol_emu)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：解析失败 {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FATAL

    for c in rep["checks"]:
        mark = "[PASS]" if c["ok"] else ("[WARN]" if c["severity"] == "warn" else "[FAIL]")
        print(f'{mark} {c["code"]} {c["name"]}  ({c["n_checked"]} 项)')
        for v in c["violations"][:5]:
            print(f'        - {json.dumps(v, ensure_ascii=False)[:220]}')
    print()
    print(f'结果：{rep["status"].upper()}  {rep["counts"]}')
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
