#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fill_slots.py — 按模板骨架把内容写进**真实占位符**（而不是另画文本框）。

本模块是本题的核心动作：模板套用。判定"套上了"不看文件像不像，而看
母版/版式/占位符的继承链是否真的被使用。因此这里的每条规则都对应一种
真实失败模式：

  规则1  按**占位符类型**找槽位，不按 idx 找。
         模板换一套，idx 就变；13 是 SLIDE_NUMBER 不是 TITLE
         （本批任务真实踩过：标题写不进去，页面留下 "Click to add Title"）。
  规则2  写不进内容的**非装饰**占位符必须删除。
         留着就是渲染时的 "Click to add Text" 灰字提示框。
         装饰占位符（日期/页脚/页码/页眉）保留，它们由母版控制。
  规则3  内容放不下时**报 overflow，不降字号**。
         MIN_BODY_PT 是硬下限；宁可拆页/删要点，也不把字压到不可读。
  规则4  模板缺某个槽位时才降级：在版心内画文本框，并把降级如实记进报告。
         降级不等于失败，但**必须可见**。
  规则5  写入的每个 run 都显式设字号/字体，避免继承到模板里意外的样式。

用法：
    python scripts/fill_slots.py --template tpl.pptx --plan plan.json \
        --out deck.pptx --report build_report.json
    python scripts/fill_slots.py --template tpl.pptx --plan plan.json --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    CM, DECORATIVE_PH, EMU_PER_PT, INCH, MIN_BODY_PT, MIN_CAPTION_PT,
    MIN_TITLE_PT, PH_BODY, PH_CENTER_TITLE, PH_OBJECT, PH_SUBTITLE, PH_TITLE,
    ROLE_LAYOUT_HINTS, SLOT_TYPES, ensure_utf8_stdio, layout_partname,
    now_iso, ph_rect_emu, placeholder_idx, placeholder_type_id, read_json,
    slide_layout_name, write_json,
)
from type_scale import build_scale, char_width_em  # noqa: E402

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

MARGIN_X = int(0.55 * INCH)
MARGIN_TOP = int(0.40 * INCH)
MARGIN_BOTTOM = int(0.45 * INCH)
GUTTER = int(0.25 * INCH)

# 槽位 → 允许的占位符类型（从 common 复用，避免两处定义漂移）
SLOT_KINDS = {
    "title": {PH_TITLE, PH_CENTER_TITLE},
    "subtitle": {PH_SUBTITLE},
    "body": {PH_BODY, PH_OBJECT},
}

# 角色 → 优先版式关键词。figure/table 优先用能容纳图的版式。
ROLE_PREFS = {
    "title": ["title slide", "封面"],
    "section": ["section header", "节标题"],
    "figure": ["two content", "content with caption", "picture with caption",
               "title and content", "title only"],
    "table": ["two content", "content with caption", "title and content",
              "title only"],
    "content": ["title and content", "正文"],
    "conclusion": ["title and content", "title only"],
}
ROLE_FALLBACK = ["title and content", "title only", "blank"]

# 放图的页优先用这些版式（左右分栏，文字与图各有自己的矩形，不会互相覆盖）
FIGURE_PAGE_PREFS = ["two content", "content with caption", "picture with caption",
                     "title only"]


# ---------------------------------------------------------------- 读取骨架

def list_layouts(prs) -> list:
    out = []
    for master in prs.slide_masters:
        for ly in master.slide_layouts:
            out.append(ly)
    return out


def layout_slots(layout) -> dict:
    """把一个版式的占位符按槽位归类。返回 {slot: [placeholder, ...]}。"""
    slots: dict[str, list] = {"title": [], "subtitle": [], "body": []}
    for shp in layout.placeholders:
        t = placeholder_type_id(shp)
        if t is None or t in DECORATIVE_PH:
            continue
        for slot, kinds in SLOT_KINDS.items():
            if t in kinds:
                slots[slot].append(shp)
    return slots


def choose_layout(prs, role: str, needed: dict | None = None,
                  prefs: list[str] | None = None,
                  min_body_slots: int = 1) -> dict:
    """按角色挑选版式，返回 {layout, name, partname, reason, degraded}。

    优先级：
      1. --layout-map 显式指定（调用方给什么用什么）
      2. prefs（调用方给的偏好关键词）
      3. ROLE_PREFS 关键词命中，且**该版式确实有需要的槽位**
      4. 任意含所需槽位的版式（按模板原顺序，第一个能用的）
      5. 第一个版式（降级，并记录原因）

    min_body_slots：该页需要的正文占位符**个数**。放图的页要 2 个
    （一个写文字、一个留给图），否则图和文字会抢同一块矩形。
    """
    layouts = list_layouts(prs)
    if not layouts:
        return {"layout": None, "name": "", "partname": "", "reason": "模板无版式",
                "degraded": True}

    need = set(needed or {"title"})

    def slots_of(layout) -> dict:
        return layout_slots(layout)

    def ok_slots(layout) -> bool:
        sl = slots_of(layout)
        if not all(sl.get(s) for s in need):
            return False
        # 只有该页真的需要多个 body 槽位时才卡数量。
        # 早先无条件要求 len(body) >= min_body_slots，导致封面页（Title Slide
        # 本来就没有正文槽位）被误判成"槽位不齐备"而降级到 Title and Content。
        if "body" not in need:
            return True
        return len(sl.get("body") or []) >= min_body_slots

    for group in ([prefs] if prefs else []) + [ROLE_PREFS.get(role, ROLE_PREFS["content"])]:
        for key in group or []:
            for ly in layouts:
                name = (ly.name or "").lower()
                if key.lower() in name and ok_slots(ly):
                    return {"layout": ly, "name": ly.name,
                            "partname": layout_partname(ly),
                            "reason": f"按关键词 {key!r} 命中且槽位齐备"
                                      f"（body_slots={len(slots_of(ly)['body'])}）",
                            "degraded": False}

    for ly in layouts:
        if ok_slots(ly):
            return {"layout": ly, "name": ly.name, "partname": layout_partname(ly),
                    "reason": "关键词未命中，退到第一个槽位齐备的版式", "degraded": True}

    # 放宽到不需要多 body 槽位
    if min_body_slots > 1:
        return choose_layout(prs, role, needed, prefs, min_body_slots=1)

    ly = layouts[0]
    return {"layout": ly, "name": ly.name, "partname": layout_partname(ly),
            "reason": f"没有任何版式同时具备槽位 {sorted(need)}，整体降级", "degraded": True}


# ---------------------------------------------------------------- 文本度量

def text_width_pt(text: str, size_pt: float) -> float:
    return sum(char_width_em(c) for c in (text or "")) * size_pt


def est_lines(text: str, size_pt: float, width_pt: float) -> int:
    if not text:
        return 0
    if width_pt <= 0:
        return 1
    w = text_width_pt(text, size_pt)
    n = int(w // width_pt)
    return max(1, n + (1 if w % width_pt else 0))


def measure_blocks(blocks: list[dict], scale: dict, box_w_pt: float,
                   box_h_pt: float) -> dict:
    """估算一段内容需要多少高度，判断是否 overflow。纯函数，可复算。

    blocks: [{"text": str, "level": 1|2|3, "kind": "body"|"caption"}]
    估算偏保守（宁可报 overflow，也不要低估后真溢出）。
    """
    ladder = scale["ladder"]
    per: list[dict] = []
    total = 0.0
    for b in blocks:
        lvl = int(b.get("level") or 1)
        kind = b.get("kind") or "body"
        key = "caption" if kind == "caption" else f"body_l{lvl}"
        spec = ladder.get(key) or ladder["body_l1"]
        size = float(spec["pt"])
        ls = float(spec.get("line_spacing") or 1.2)
        sb = float(spec.get("space_before_pt") or 0.0)
        lines = est_lines(str(b.get("text") or ""), size, box_w_pt)
        h = lines * size * ls + sb
        total += h
        per.append({"text": str(b.get("text") or "")[:60], "level": lvl,
                    "size_pt": size, "lines": lines, "height_pt": round(h, 2)})
    total = round(total, 2)
    return {
        "box_width_pt": round(box_w_pt, 2),
        "box_height_pt": round(box_h_pt, 2),
        "needed_height_pt": total,
        "fits": total <= box_h_pt + 0.5,
        "overflow_pt": round(max(0.0, total - box_h_pt), 2),
        "utilization": round(total / box_h_pt, 3) if box_h_pt > 0 else None,
        "per_block": per,
    }


# ---------------------------------------------------------------- 写入

def _style_run(run, size_pt: float, bold: bool | None, theme_font: str | None) -> None:
    """显式设字号/加粗/字体，避免继承到模板之外的样式。"""
    from pptx.util import Pt
    run.font.size = Pt(size_pt)
    if bold is not None:
        run.font.bold = bold
    if theme_font:
        try:
            from pptx.oxml.ns import qn
            rPr = run._r.get_or_add_rPr()
            latin = rPr.find(qn("a:latin"))
            if latin is None:
                latin = rPr.makeelement(qn("a:latin"), {})
                rPr.append(latin)
            latin.set("typeface", theme_font)
        except Exception:  # noqa: BLE001
            pass


def fill_text_frame(tf, blocks: list[dict], scale: dict, theme_font: str | None,
                    max_level: int = 3) -> int:
    """把一个 text_frame 填成层级段落。返回写入的段落数。"""
    tf.clear()
    ladder = scale["ladder"]
    n = 0
    first = True
    for b in blocks:
        text = str(b.get("text") or "").strip()
        if not text:
            continue
        lvl = max(1, min(int(b.get("level") or 1), max_level))
        kind = b.get("kind") or "body"
        key = "caption" if kind == "caption" else f"body_l{lvl}"
        spec = ladder.get(key) or ladder["body_l1"]
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.level = min(lvl - 1, 8)
        p.text = text
        try:
            p.line_spacing = float(spec.get("line_spacing") or 1.2)
            if spec.get("space_before_pt") is not None:
                from pptx.util import Pt
                p.space_before = Pt(float(spec["space_before_pt"]))
        except Exception:  # noqa: BLE001
            pass
        for run in p.runs:
            _style_run(run, float(spec["pt"]), spec.get("bold"), theme_font)
        n += 1
    return n


def drop_empty_placeholders(slide) -> list[str]:
    """删除没有内容的非装饰占位符，避免渲染出 "Click to add ..." 提示框。

    **FigureSlot 不能被删**：它是留给 place_figures 放图的容器，
    删掉之后图就只能退到"文字右侧的狭窄空隙"里（本批 e2e 真实发生：
    三张图被塞进 890/593/143 EMU 宽的窄条，scale 掉到 119，完全不可读）。
    """
    removed: list[str] = []
    for shp in list(slide.placeholders):
        if (shp.name or "").startswith("FigureSlot"):
            continue
        t = placeholder_type_id(shp)
        if t is not None and t in DECORATIVE_PH:
            continue
        try:
            has_text = bool((shp.text_frame.text or "").strip())
        except Exception:  # noqa: BLE001
            has_text = False
        if not has_text:
            try:
                shp._element.getparent().remove(shp._element)
                removed.append(shp.name)
            except Exception:  # noqa: BLE001
                pass
    return removed


def est_lines_wordwrap(text: str, size_pt: float, box_w_pt: float,
                       slack: float = 0.85) -> int:
    """按**单词换行**估算行数（保守）。

    为什么不能直接用 总宽 // 框宽：
      文字不会从单词中间断开，所以实际行数总是**大于等于**理想均分值。
      本批 e2e 真实出现过：估算 3 行、实际渲染 4 行，标题压到正文上。
      用 slack（默认 0.85）把有效宽度打折，宁可高估一行也不要低估。
    """
    if not text:
        return 0
    eff_w = max(1.0, box_w_pt * slack)
    lines = 0
    cur = 0.0
    for word in (text or "").split():
        w = text_width_pt(word + " ", size_pt)
        if cur > 0 and cur + text_width_pt(word, size_pt) > eff_w:
            lines += 1
            cur = w
        else:
            cur += w
    return max(1, lines + (1 if cur > 0 else 0))


def fit_title_size(text: str, box_w_pt: float, box_h_pt: float, base_pt: float,
                   min_pt: float = 18.0, line_spacing: float = 1.15) -> dict:
    """把标题字号压到**装进标题占位符**（宽 × 高都要满足），但不低于 min_pt。

    题面把"标题过长"列为版式约束之一。只按宽度算不够：32pt 的标题在
    856×75.6pt 的标题框里写 70 个字符会折成 3 行，需要 111pt 高度，
    超过占位符的 75.6pt —— 多出来的部分会压到正文区（e2e 里真实出现过：
    标题叠在第一条要点上）。

    所以这里两个约束一起用：
      行数上限 = floor(box_h / (pt * line_spacing))
      宽度上限 = box_w * 行数上限
    从 base_pt 往下试，到 min_pt 为止。返回 {pt, lines, fits, note}。
    """
    size = float(base_pt)
    if box_w_pt <= 0:
        return {"pt": size, "lines": 1, "fits": True, "note": "无宽度信息"}
    if box_h_pt <= 0:
        box_h_pt = size * line_spacing * 3.0   # 无高度信息时按 3 行给

    best = None
    while size >= min_pt:
        max_lines = max(1, int(box_h_pt // (size * line_spacing)))
        lines = est_lines_wordwrap(text, size, box_w_pt)
        if lines <= max_lines:
            best = {"pt": round(size, 1), "lines": lines, "fits": True, "note": ""}
            break
        size -= 1.0
    if best is None:
        max_lines = max(1, int(box_h_pt // (min_pt * line_spacing)))
        lines = est_lines_wordwrap(text, min_pt, box_w_pt)
        best = {"pt": round(min_pt, 1), "lines": lines,
                "fits": lines <= max_lines,
                "note": f"已降到下限 {min_pt}pt 仍需 {lines} 行（上限 {max_lines} 行）；"
                        f"标题需人工缩短"}
    return best


def set_footer_and_number(slide, footer_text: str, page_no: int,
                          total: int | None = None) -> dict:
    """写页脚与页码。

    关键事实：python-pptx 的 add_slide 只克隆**非装饰**占位符
    （DATE/FOOTER/SLIDE_NUMBER 不在克隆之列）。所以在新建页上通常根本
    没有页脚/页码占位符，只能按**版式里装饰占位符的矩形**在同样位置补文本框——
    这样位置与模板设计一致，而不是随手画在角落。
    """
    from pptx.util import Emu, Pt

    out = {"footer": "none", "page_number": "none"}
    # 1) 先找页面上已有的装饰占位符
    for shp in slide.placeholders:
        t = placeholder_type_id(shp)
        if t == 15:  # FOOTER
            shp.text_frame.text = footer_text
            for p in shp.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(10)
            out["footer"] = "placeholder"
        elif t == 13:  # SLIDE_NUMBER
            shp.text_frame.text = str(page_no)
            for p in shp.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(10)
            out["page_number"] = "placeholder"

    # 2) 没有占位符：按版式里装饰占位符的矩形补文本框（位置沿用模板设计）
    lay_rects: dict[int, dict] = {}
    try:
        for shp in slide.slide_layout.placeholders:
            t = placeholder_type_id(shp)
            if t in (13, 15, 16):
                r = ph_rect_emu(shp)
                if r.get("width") and r.get("height"):
                    lay_rects[t] = r
    except Exception:  # noqa: BLE001
        pass

    def add_box(tid: int, text: str) -> bool:
        if not text:
            return False
        r = lay_rects.get(tid)
        if not r:
            return False
        box = slide.shapes.add_textbox(
            Emu(int(r["left"] or 0)), Emu(int(r["top"] or 0)),
            Emu(int(r["width"])), Emu(int(r["height"])))
        box.text_frame.text = text
        for p in box.text_frame.paragraphs:
            for run in p.runs:
                run.font.size = Pt(10)
        return True

    if out["footer"] == "none" and add_box(15, footer_text):
        out["footer"] = "textbox_fallback"
    if out["page_number"] == "none" and add_box(13, str(page_no)):
        out["page_number"] = "textbox_fallback"
    return out


def build(outline: dict, template: Path | None, out_dir: Path,
          scale: dict | None = None, theme_font: str | None = None,
          footer_text: str = "", layout_map: dict | None = None,
          figure_pages: set[int] | None = None,
          figure_counts: dict[int, int] | None = None) -> dict:
    """主构建函数。返回 build_report（同时写出 deck.pptx）。

    outline 结构（缺字段按缺省处理，绝不因一个字段缺失整册崩掉）：
      {
        "case_id": str,
        "pages": [ {page, role, assertion, bullets[], bullets_leveled?[],
                    evidence, notes} ],
        "meta": {...}
      }

    figure_pages：需要放图的页号集合。这些页会改用**双栏版式**（文字一栏、
    图一栏），否则图和文字会抢同一块矩形——图只能压在文字上或无处可放。
    """
    from pptx import Presentation

    figure_pages = set(figure_pages or ())
    figure_counts = {int(k): int(v) for k, v in (figure_counts or {}).items()}

    def slots_needed_for(pno: int, wants_fig: bool) -> int:
        """该页需要的正文槽位数 = 1（写文字）+ 1（放图区）。

        **不要按图张数加槽位**。模板里槽位多的版式（Comparison 有 4 个）
        其中两个只有 50pt 高，是标题条不是正文区——用它会得到
        "正文需要 284pt、实际只有 50pt"的溢出（本批 e2e 真实踩过）。
        正确做法：文字一栏 + 一块图区，多张图在**那一块区域内**排布。
        """
        return 2 if wants_fig else 1

    warnings: list[str] = []
    pages_report: list[dict] = []
    overflow_pages: list[int] = []
    layout_degraded: list[str] = []
    fallbacks: list[str] = []

    if template and Path(template).exists():
        prs = Presentation(str(template))
        template_used = str(Path(template).resolve())
        # 清空模板自带的示例页，保留母版/版式（这是"套模板"而非"另存"的关键）
        n_pre = len(prs.slides._sldIdLst)
        for i in range(n_pre - 1, -1, -1):
            rId = prs.slides._sldIdLst[i].rId
            prs.part.drop_rel(rId)
            del prs.slides._sldIdLst[i]
        if n_pre:
            warnings.append(f"模板自带 {n_pre} 页示例页已清空（母版与版式保留）")
    else:
        prs = Presentation()
        template_used = None
        warnings.append("未提供模板或模板不存在：改用 python-pptx 默认模板，"
                        "母版非案例指定，模板套用项应判为未达成")

    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    content_w = slide_w - 2 * MARGIN_X

    if scale is None:
        scale = build_scale(18.0)

    pages = outline.get("pages") or []
    if not pages:
        warnings.append("outline 里没有 pages，产出空册")

    # ---- 预计算每个版式统一的标题字号 ----
    # 批量一致性要求"同一版式下的标题字号全册一致"。两个坑：
    #   1) 逐页按自己标题长短收字号 → 长标题页 24.4pt、短标题页 32.4pt，
    #      整册字号忽大忽小（consistency C4 判 FAIL）。
    #   2) 按 outline 的 role 分组还不够：outline 里的 role 是内容语义
    #      （overview/method/setup...），而"一致性"看的是**版式**——
    #      多个 role 可能共用同一个版式，字号必须一致。
    # 所以这里以**版式名**为键，取该版式下所有标题里最紧的那个字号，全册统一。
    page_roles = {int(pg.get("page") or i): (pg.get("role") or "content")
                  for i, pg in enumerate(pages, start=1)}
    page_titles = {int(pg.get("page") or i): str(pg.get("assertion") or "").strip()
                   for i, pg in enumerate(pages, start=1)}
    base_title_pt = float(scale["ladder"]["title"]["pt"])
    ls = float(scale["ladder"]["title"].get("line_spacing") or 1.15)

    # 第一遍：确定每页会用哪个版式（与第二遍完全同一套规则，保证可对齐）
    plan_layout: dict[int, dict] = {}
    for i, pg in enumerate(pages, start=1):
        pno = int(pg.get("page") or i)
        role = page_roles[pno]
        need = {"title"}
        if pg.get("bullets"):
            need.add("body")
        wants_fig = pno in figure_pages
        pick = choose_layout(prs, role, need,
                             prefs=(FIGURE_PAGE_PREFS if wants_fig else None),
                             min_body_slots=slots_needed_for(pno, wants_fig))
        plan_layout[pno] = pick

    title_pt_by_layout: dict[str, float] = {}
    title_fit_by_layout: dict[str, dict] = {}
    for pno, pick in plan_layout.items():
        name = pick.get("name") or ""
        if name in title_pt_by_layout or pick.get("layout") is None:
            continue
        title_ph = None
        for shp in pick["layout"].placeholders:
            if placeholder_type_id(shp) in SLOT_KINDS["title"]:
                title_ph = shp
                break
        if title_ph is None:
            title_pt_by_layout[name] = base_title_pt
            continue
        r = ph_rect_emu(title_ph)
        bw = (r["width"] or content_w) / EMU_PER_PT
        bh = (r["height"] or int(0.8 * INCH)) / EMU_PER_PT
        worst = None
        for pno2, pick2 in plan_layout.items():
            if (pick2.get("name") or "") != name:
                continue
            fit = fit_title_size(page_titles[pno2], bw, bh, base_title_pt,
                                 min_pt=MIN_TITLE_PT, line_spacing=ls)
            if worst is None or fit["pt"] < worst["pt"]:
                worst = fit
        title_pt_by_layout[name] = (worst or {}).get("pt", base_title_pt)
        title_fit_by_layout[name] = worst or {}

    for idx, pg in enumerate(pages, start=1):
        role = pg.get("role") or "content"
        page_no = int(pg.get("page") or idx)

        need = {"title"}
        if pg.get("bullets"):
            need.add("body")
        wants_figure = page_no in figure_pages
        pick = plan_layout.get(page_no) or choose_layout(
            prs, role, need,
            prefs=(FIGURE_PAGE_PREFS if wants_figure else None),
            min_body_slots=slots_needed_for(page_no, wants_figure))
        if layout_map and role in layout_map:
            want = layout_map[role]
            for ly in list_layouts(prs):
                if (ly.name or "") == want:
                    pick = {"layout": ly, "name": ly.name,
                            "partname": layout_partname(ly),
                            "reason": "layout_map 显式指定", "degraded": False}
                    break
            else:
                warnings.append(f"第 {page_no} 页：layout_map 指定的版式 {want!r} 不存在，改用自动选择")
        if pick["layout"] is None:
            warnings.append(f"第 {page_no} 页：模板无任何版式，跳过该页")
            continue
        if pick["degraded"]:
            layout_degraded.append(f"第 {page_no} 页（role={role}）：{pick['reason']} -> {pick['name']}")

        slide = prs.slides.add_slide(pick["layout"])
        rep = {
            "page": page_no,
            "role": role,
            "layout": pick["name"],
            "layout_partname": pick["partname"],
            "layout_reason": pick["reason"],
            "layout_degraded": bool(pick["degraded"]),
            "assertion": pg.get("assertion") or "",
            "n_bullets": len(pg.get("bullets") or []),
            "has_evidence": bool(pg.get("evidence")),
            "slots_filled": {},
            "fallbacks": [],
            "overflow": None,
        }

        # ---- 标题 ----
        title_text = str(pg.get("assertion") or "").strip()
        title_ph = None
        for shp in slide.placeholders:
            if placeholder_type_id(shp) in SLOT_KINDS["title"]:
                title_ph = shp
                break
        if title_ph is not None:
            layout_key = pick["name"] or ""
            title_pt = float(title_pt_by_layout.get(layout_key, base_title_pt))
            rect = ph_rect_emu(title_ph)
            box_w_pt = (rect["width"] or content_w) / EMU_PER_PT
            box_h_pt = (rect["height"] or int(0.8 * INCH)) / EMU_PER_PT
            fit = fit_title_size(title_text, box_w_pt, box_h_pt,
                                 title_pt, min_pt=MIN_TITLE_PT,
                                 line_spacing=float(scale["ladder"]["title"].get("line_spacing")
                                                    or 1.15))
            tf = title_ph.text_frame
            tf.clear()
            try:
                tf.word_wrap = True
            except Exception:  # noqa: BLE001
                pass
            tf.text = title_text
            for p in tf.paragraphs:
                try:
                    p.line_spacing = float(scale["ladder"]["title"].get("line_spacing")
                                           or 1.15)
                except Exception:  # noqa: BLE001
                    pass
                for r in p.runs:
                    _style_run(r, title_pt, True, theme_font)
            rep["slots_filled"]["title"] = "placeholder"
            rep["title_pt"] = title_pt
            rep["title_lines_est"] = fit["lines"]
            rep["title_box_pt"] = [round(box_w_pt, 1), round(box_h_pt, 1)]
            if title_pt < base_title_pt:
                rep["title_fitted"] = (f"{base_title_pt}pt -> {title_pt}pt"
                                       f"（版式 {layout_key} 统一，{fit['lines']} 行，未低于下限）")
            if not fit["fits"]:
                warnings.append(f"第 {page_no} 页：{fit['note']}"
                                f"（标题 {title_text[:40]!r}）")
                rep["title_overflow"] = True
        elif title_text:
            from pptx.util import Emu, Pt
            box = slide.shapes.add_textbox(
                Emu(MARGIN_X), Emu(MARGIN_TOP), Emu(content_w), Emu(int(0.85 * INCH)))
            box.text_frame.text = title_text
            for p in box.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(float(title_pt_by_role.get(role, base_title_pt)))
                    r.font.bold = True
            rep["slots_filled"]["title"] = "textbox_fallback"
            rep["fallbacks"].append("title->textbox")
            fallbacks.append(f"第 {page_no} 页：版式无标题占位符，标题改用文本框")

        # ---- 正文 ----
        blocks = page_blocks(pg, scale)
        if blocks:
            body_ph = None
            for shp in slide.placeholders:
                if placeholder_type_id(shp) in SLOT_KINDS["body"]:
                    body_ph = shp
                    break
            if body_ph is not None:
                rect = ph_rect_emu(body_ph)
                bw = (rect["width"] or content_w) / EMU_PER_PT
                bh = (rect["height"] or (slide_h - MARGIN_TOP - MARGIN_BOTTOM)) / EMU_PER_PT
                meas = measure_blocks(blocks, scale, bw, bh)
                rep["overflow"] = meas if not meas["fits"] else {"fits": True,
                                                                 "utilization": meas["utilization"]}
                if not meas["fits"]:
                    overflow_pages.append(page_no)
                    warnings.append(
                        f"第 {page_no} 页正文溢出约 {meas['overflow_pt']}pt（未降字号；"
                        f"应拆页或删要点）")
                n = fill_text_frame(body_ph.text_frame, blocks, scale, theme_font)
                rep["slots_filled"]["body"] = f"placeholder({n} paras)"

                # 放图的页：把**其余**正文占位符留空，交给 place_figures 当图容器。
                # 用自定义属性标注，下游按名字找即可（不再猜哪个框给图）。
                if wants_figure:
                    others = [s for s in slide.placeholders
                              if placeholder_type_id(s) in SLOT_KINDS["body"]
                              and s.shape_id != body_ph.shape_id]
                    for k, s in enumerate(others):
                        try:
                            s.text_frame.text = ""
                            s.name = f"FigureSlot {k + 1}"
                        except Exception:  # noqa: BLE001
                            pass
                    if others:
                        rep["slots_filled"]["figure_slots"] = [s.name for s in others]
                    else:
                        warnings.append(
                            f"第 {page_no} 页：需要放图但该版式只有一个正文占位符，"
                            f"图将无处安放（不压文字）")
            else:
                # 模板没有正文占位符：版心内画文本框（降级，必须可见）
                from pptx.util import Emu
                top = MARGIN_TOP + int(0.95 * INCH)
                h = slide_h - top - MARGIN_BOTTOM
                box = slide.shapes.add_textbox(Emu(MARGIN_X), Emu(top), Emu(content_w), Emu(h))
                bw = content_w / EMU_PER_PT
                bh = h / EMU_PER_PT
                meas = measure_blocks(blocks, scale, bw, bh)
                rep["overflow"] = meas if not meas["fits"] else {"fits": True,
                                                                 "utilization": meas["utilization"]}
                if not meas["fits"]:
                    overflow_pages.append(page_no)
                n = fill_text_frame(box.text_frame, blocks, scale, theme_font)
                rep["slots_filled"]["body"] = f"textbox_fallback({n} paras)"
                rep["fallbacks"].append("body->textbox")
                fallbacks.append(f"第 {page_no} 页：版式无正文占位符，正文改用文本框")

        # ---- 副标题（封面页）----
        sub = str(pg.get("subtitle") or "").strip()
        if sub:
            sub_ph = None
            for shp in slide.placeholders:
                if placeholder_type_id(shp) in SLOT_KINDS["subtitle"]:
                    sub_ph = shp
                    break
            if sub_ph is not None:
                tf = sub_ph.text_frame
                tf.clear()
                tf.text = sub
                for p in tf.paragraphs:
                    for r in p.runs:
                        _style_run(r, float(scale["ladder"]["body_l1"]["pt"]), False, theme_font)
                rep["slots_filled"]["subtitle"] = "placeholder"
            else:
                rep["fallbacks"].append("subtitle->dropped")
                warnings.append(f"第 {page_no} 页：模板无副标题占位符，副标题未放置")

        # ---- 装饰：页脚 / 页码 ----
        fn = set_footer_and_number(slide, footer_text or (outline.get("meta") or {}).get("footer", ""),
                                   page_no, len(pages))
        rep["slots_filled"].update({k: v for k, v in fn.items() if v != "none"})

        # ---- 讲稿 ----
        notes = str(pg.get("notes") or "").strip()
        if notes:
            try:
                slide.notes_slide.notes_text_frame.text = notes
                rep["notes"] = "written"
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"第 {page_no} 页：讲稿写入失败 {type(exc).__name__}")
                rep["notes"] = "failed"

        # ---- 清空占位符 ----
        removed = drop_empty_placeholders(slide)
        if removed:
            rep["removed_empty_placeholders"] = removed

        pages_report.append(rep)

    out_dir.mkdir(parents=True, exist_ok=True)
    deck_path = out_dir / "deck.pptx"
    prs.save(str(deck_path))

    report = {
        "case_id": outline.get("case_id"),
        "generated_at": now_iso(),
        "template_used": template_used,
        "deck_path": str(deck_path.resolve()),
        "n_slides": len(pages_report),
        "n_template_slides_present": len(prs.slides),
        "slide_size": {"width_emu": slide_w, "height_emu": slide_h,
                       "width_pt": round(slide_w / EMU_PER_PT, 2),
                       "height_pt": round(slide_h / EMU_PER_PT, 2)},
        "scale": scale,
        "pages": pages_report,
        "overflow_pages": overflow_pages,
        "layout_degraded": layout_degraded,
        "fallbacks": fallbacks,
        "warnings": warnings,
        "status": "ok" if not (overflow_pages or layout_degraded or not template_used) else "partial",
    }
    write_json(out_dir / "build_report.json", report)
    return report


def page_blocks(pg: dict, scale: dict) -> list[dict]:
    """把一页的内容摊平成 blocks。支持 bullets 或 bullets_leveled 两种写法。"""
    out: list[dict] = []
    leveled = pg.get("bullets_leveled")
    if isinstance(leveled, list) and leveled:
        for b in leveled:
            if isinstance(b, dict):
                out.append({"text": b.get("text") or b.get("bullet") or "",
                            "level": b.get("level") or 1,
                            "kind": b.get("kind") or "body"})
            else:
                out.append({"text": str(b), "level": 1, "kind": "body"})
        return out
    for b in pg.get("bullets") or []:
        if isinstance(b, dict):
            out.append({"text": b.get("text") or "", "level": b.get("level") or 1,
                        "kind": b.get("kind") or "body"})
        else:
            out.append({"text": str(b), "level": 1, "kind": "body"})
    cap = pg.get("caption")
    if cap:
        out.append({"text": str(cap), "level": 1, "kind": "caption"})
    return out


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="fill_slots.py",
                                 description="把内容写进模板的真实占位符")
    ap.add_argument("--template", default=None)
    ap.add_argument("--plan", required=True, help="outline/plan JSON")
    ap.add_argument("--out", default=".", help="输出目录")
    ap.add_argument("--body-pt", type=float, default=18.0)
    ap.add_argument("--theme-font", default=None)
    ap.add_argument("--footer", default="")
    ap.add_argument("--figure-pages", default=None,
                    help="需要放图的页号，逗号分隔（如 5,6）。这些页改用多栏版式")
    ap.add_argument("--figure-counts", default=None,
                    help="每页图数量，格式 page:count,page:count（如 5:3）。"
                         "用于挑一个正文槽位够多的版式（1 栏写文字 + N 栏放图）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    fig_pages: list[int] = []
    if args.figure_pages:
        for part in str(args.figure_pages).split(","):
            part = part.strip()
            if part.isdigit():
                fig_pages.append(int(part))

    fig_counts: dict[int, int] = {}
    if args.figure_counts:
        for part in str(args.figure_counts).split(","):
            if ":" not in part:
                continue
            p, c = part.split(":", 1)
            if p.strip().isdigit() and c.strip().isdigit():
                fig_counts[int(p.strip())] = int(c.strip())

    plan = read_json(Path(args.plan))
    if not isinstance(plan, dict):
        print(f"错误：读不出计划 {args.plan}", file=sys.stderr)
        return EXIT_FATAL

    scale = build_scale(args.body_pt)
    if args.dry_run:
        pages = plan.get("pages") or []
        print(json.dumps({"n_pages": len(pages),
                          "roles": [p.get("role") for p in pages],
                          "body_pt": args.body_pt,
                          "ladder": scale["ladder"]}, ensure_ascii=False, indent=1))
        return EXIT_OK

    rep = build(plan, Path(args.template) if args.template else None,
                Path(args.out), scale=scale, theme_font=args.theme_font,
                footer_text=args.footer,
                figure_pages=set(fig_pages), figure_counts=fig_counts)
    print(json.dumps({k: rep[k] for k in ("n_slides", "template_used",
                                          "overflow_pages", "layout_degraded",
                                          "status")}, ensure_ascii=False, indent=1))
    return EXIT_OK if rep["status"] == "ok" else EXIT_PARTIAL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
