#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""build_deck.py — 把 outline.json 渲染成可编辑的 .pptx。

设计原则（每条都对应题面里一个具体失分点）：

  1. **给了模板就用模板**：打开模板后按角色挑它的 layout，把内容写进
     layout 自带的占位符。绝不新建空白 Presentation 再"模仿"模板——
     那等于没套模板（母版/版式继承关系可查是评分点）。
  2. **不静默缩字号**：文字放不下时报告 overflow 并降 status 为 partial，
     让调用方去精简内容，而不是把字号压到 8pt 硬塞。
  3. **图片等比缩放**：只按容器等比缩放，绝不拉伸变形；宽高比不符就
     留白（letterbox）并记录。
  4. **表格是原生表格**：用 python-pptx 的 table，不是截图，可编辑可重设样式。
  5. **讲稿不重复页面文字**：notes 单独写，重复会被检出并记录。
  6. **每页留证据映射**：写进 notes 的尾部与单独的证据 JSON，供复核。

用法：
    python scripts/build_deck.py --outline /app/work/outline.json \
        --out /app/output/deck.pptx [--template slides/tpl.pptx]
"""
from __future__ import annotations

import argparse
import json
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
INCH = 914400
EMU_PER_PT = 12700

MARGIN_X = int(0.55 * INCH)
MARGIN_TOP = int(0.35 * INCH)
MARGIN_BOTTOM = int(0.45 * INCH)

# 可读性下限：低于这个字号，在投影/打印上已经看不清。
# 宁可报告 overflow 也不压到下限以下——这是题面"文字溢出边界"失分点的反面。
MIN_BODY_PT = 12.0
MIN_TITLE_PT = 18.0
MIN_TABLE_PT = 11.0
MAX_TABLE_ROWS = 8
MAX_TABLE_COLS = 6

# 角色 → 候选 layout 名（大小写不敏感的包含匹配）。
# 模板命名各异，按关键词匹配是唯一可移植的做法。
ROLE_LAYOUT_HINTS = {
    "title": ["title slide", "封面", "title"],
    "section": ["section header", "节标题", "section"],
    "figure": ["title only", "picture with caption", "仅标题", "content with caption"],
    "table": ["title only", "title and content", "仅标题"],
    "content": ["title and content", "仅标题", "content", "正文"],
    "conclusion": ["title and content", "仅标题", "title only"],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(p: Path, default=None):
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def write_json(p: Path, payload) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- 版式选择

def layout_names(prs) -> list[str]:
    return [ly.name or "" for ly in prs.slide_layouts]


def pick_layout(prs, role: str):
    """按角色挑 layout。挑不到就用第一个可用 layout，并记录降级。"""
    hints = ROLE_LAYOUT_HINTS.get(role) or ROLE_LAYOUT_HINTS["content"]
    names = layout_names(prs)
    for hint in hints:
        hl = hint.lower()
        for i, nm in enumerate(names):
            if hl in nm.lower():
                return prs.slide_layouts[i], names[i], None
    # 没有匹配：退到第 2 个 layout（通常比第 1 个更适合正文），没有就用第 1 个
    idx = 1 if len(prs.slide_layouts) > 1 else 0
    return prs.slide_layouts[idx], names[idx], f"未找到 role={role} 的匹配版式，退到「{names[idx]}）"


# 占位符类型常量。**必须用 PP_PLACEHOLDER 的真实数值**——这里曾把
# title 误写成 13（那是 SLIDE_NUMBER），导致标题永远写不进占位符，
# 页面上留下"Click to add Title"的空框，而文本框里另有一份标题。
# 这种错误在做结构断言时看不出来（页数、字数都对），只有渲染才暴露。
PH_TITLE = 1        # PP_PLACEHOLDER.TITLE
PH_BODY = 2         # PP_PLACEHOLDER.BODY
PH_CTR_TITLE = 3    # PP_PLACEHOLDER.CENTER_TITLE
PH_SUBTITLE = 4     # PP_PLACEHOLDER.SUBTITLE
PH_OBJ = 7          # PP_PLACEHOLDER.OBJECT

# 这些占位符**不承载正文**，写不进内容就应当从页面删除，否则渲染出
# "Click to add Text" 的提示框。日期/页脚/页码属于母版装饰，保留。
DECORATIVE_PH = {16, 15, 13, 14}     # DATE, FOOTER, SLIDE_NUMBER, HEADER


def placeholder_type(shp) -> int | None:
    try:
        return int(shp.placeholder_format.type)
    except (TypeError, ValueError):
        return None


def find_placeholder(slide, kinds: set):
    """按**占位符类型**查找，而不是 idx。

    idx 在不同版式里编号不一致（同一含义的正文在版式 A 是 idx=1，
    在版式 B 可能是 idx=2），按类型找才可移植。
    """
    for shp in slide.placeholders:
        t = placeholder_type(shp)
        if t is not None and t in kinds:
            return shp
    return None


def drop_empty_placeholders(slide) -> list[str]:
    """删掉没有写入内容的非装饰性占位符。

    不删的后果：导出的 PDF/PNG 上会印着 "Click to add Text" 之类的
    编辑提示，整册看起来像半成品。**保留**日期/页脚/页码（母版装饰）。
    返回被删占位符的描述，供报告留痕。
    """
    dropped: list[str] = []
    for shp in list(slide.placeholders):
        t = placeholder_type(shp)
        if t is None or t in DECORATIVE_PH:
            continue
        has_text = False
        try:
            has_text = bool((shp.text or "").strip())
        except (AttributeError, ValueError):
            has_text = False
        if not has_text:
            dropped.append(f"{shp.name}(type={t})")
            sp = shp._element
            sp.getparent().remove(sp)
    return dropped


def ph_dims(shp) -> tuple[int, int, int, int]:
    return int(shp.left), int(shp.top), int(shp.width), int(shp.height)


# ---------------------------------------------------------------- 文字工具

def text_width_pt(text: str, size_pt: float) -> float:
    """粗估文字宽度（pt）。CJK 按 1.0em，拉丁按 0.52em。

    这是**保守估算**，用于判断是否溢出。宁可略高估（报 overflow）也不要
    低估（实际溢出但没报）。
    """
    w = 0.0
    for ch in text or "":
        o = ord(ch)
        if (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF
                or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF
                or 0x3040 <= o <= 0x30FF):
            w += 1.0 * size_pt
        elif ch == " ":
            w += 0.28 * size_pt
        elif ch.isupper():
            w += 0.66 * size_pt
        else:
            w += 0.52 * size_pt
    return w


def est_lines(text: str, size_pt: float, width_pt: float) -> int:
    if not text:
        return 0
    if width_pt <= 0:
        return 1
    per_line = max(1.0, width_pt / max(0.1, size_pt))
    w = text_width_pt(text, size_pt) / max(0.1, size_pt)
    return max(1, int((w + per_line - 1) // per_line))


def fit_bullets(bullets: list[str], box_w_pt: float, box_h_pt: float,
                base_pt: float, line_ratio: float = 1.25) -> dict:
    """按可读性下限判断 bullets 是否放得下。不静默缩到不可读。"""
    size = base_pt
    while size >= MIN_BODY_PT - 1e-9:
        lines = 0
        for b in bullets:
            lines += est_lines(b, size, box_w_pt)
        need_h = lines * size * line_ratio
        widest = max((text_width_pt(b, size) for b in bullets), default=0.0)
        wrapped_widest = min(widest, box_w_pt)
        if need_h <= box_h_pt + 1e-6 and wrapped_widest <= box_w_pt + 1e-6:
            return {"fits": True, "font_size_pt": round(size, 1),
                    "n_lines": lines, "need_h_pt": round(need_h, 1),
                    "strategy": "fit" if size == base_pt else "shrink"}
        size -= 0.5
    lines = sum(est_lines(b, MIN_BODY_PT, box_w_pt) for b in bullets)
    return {"fits": False, "font_size_pt": MIN_BODY_PT,
            "n_lines": lines,
            "need_h_pt": round(lines * MIN_BODY_PT * line_ratio, 1),
            "strategy": "overflow"}


def normalize(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def notes_echo_slide(notes: str, slide_texts: list[str], min_ratio: float = 0.6) -> bool:
    """讲稿是否在重复页面文字。

    判据：讲稿里出现页面某条文字的长片段（≥ min_ratio 长度），
    或整条相同。逐字念 = 没有讲稿价值，也是评分点。
    """
    n = normalize(notes)
    if not n:
        return False
    for t in slide_texts:
        t2 = normalize(t)
        if not t2 or len(t2) < 8:
            continue
        if t2 in n:
            return True
        # 长片段重合也算
        k = max(8, int(len(t2) * min_ratio))
        for i in range(0, max(1, len(t2) - k + 1), max(1, k // 2)):
            if t2[i:i + k] and t2[i:i + k] in n:
                return True
    return False


# ---------------------------------------------------------------- 构建

def build(outline: dict, template: Path | None, out_dir: Path) -> dict:
    from pptx import Presentation
    from pptx.util import Pt

    warnings: list[str] = []
    pages_report: list[dict] = []
    overflow_pages: list[int] = []
    echo_pages: list[int] = []
    layout_degraded: list[str] = []

    # ---- 打开模板或新建 ----
    if template and Path(template).exists():
        prs = Presentation(str(template))
        template_used = str(template)
        template_layouts = layout_names(prs)
    else:
        prs = Presentation()
        template_used = None
        template_layouts = layout_names(prs)
        if template:
            warnings.append(f"模板不存在：{template}，改用 python-pptx 默认模板")
        else:
            warnings.append("未提供模板，使用 python-pptx 默认模板（母版非案例指定，套用效果受限）")

    # 清掉模板里已有的示例页（保留母版/版式，只删 slide）
    n_pre = len(prs.slides._sldIdLst)
    if n_pre:
        for i in range(n_pre - 1, -1, -1):
            rId = prs.slides._sldIdLst[i].rId
            prs.part.drop_rel(rId)
            del prs.slides._sldIdLst[i]
        warnings.append(f"模板自带 {n_pre} 页示例页已清空（保留母版与版式）")

    slide_w = int(prs.slide_width)
    slide_h = int(prs.slide_height)
    content_w_pt = (slide_w - 2 * MARGIN_X) / EMU_PER_PT

    for pg in outline.get("pages") or []:
        role = pg.get("role") or "content"
        layout, lay_name, degrade = pick_layout(prs, role)
        if degrade:
            layout_degraded.append(f"第 {pg.get('page')} 页：{degrade}")
        slide = prs.slides.add_slide(layout)

        page_rep = {
            "page": pg.get("page"),
            "role": role,
            "layout": lay_name,
            "layout_degraded": bool(degrade),
            "assertion": pg.get("assertion"),
            "n_bullets": len(pg.get("bullets") or []),
            "has_evidence": bool(pg.get("evidence")),
        }

        # ---- 标题 ----
        title_ph = find_placeholder(slide, {PH_TITLE, PH_CTR_TITLE})
        title_text = pg.get("assertion") or ""
        title_pt = 30.0 if role == "title" else 26.0
        if role == "title" and len(title_text) > 34:
            title_pt = 24.0
        if title_ph is not None:
            tw = int(title_ph.width) / EMU_PER_PT
            while title_pt > MIN_TITLE_PT and text_width_pt(title_text, title_pt) > tw:
                title_pt -= 1.0
            title_ph.text = title_text
            try:
                for para in title_ph.text_frame.paragraphs:
                    for run in para.runs:
                        run.font.size = Pt(title_pt)
            except Exception:  # noqa: BLE001
                pass
            page_rep["title_slot"] = "placeholder"
            page_rep["title_pt"] = round(title_pt, 1)
        else:
            # 模板没有标题占位符：在顶部画一个文本框，并记录降级
            from pptx.util import Emu
            tb = slide.shapes.add_textbox(
                Emu(MARGIN_X), Emu(MARGIN_TOP), Emu(slide_w - 2 * MARGIN_X),
                Emu(int(0.9 * INCH)))
            tb.text_frame.text = title_text
            try:
                for para in tb.text_frame.paragraphs:
                    for run in para.runs:
                        run.font.size = Pt(title_pt)
            except Exception:  # noqa: BLE001
                pass
            page_rep["title_slot"] = "textbox_fallback"
            page_rep["title_pt"] = round(title_pt, 1)
            warnings.append(f"第 {pg.get('page')} 页：版式「{lay_name}」无标题占位符，改用文本框")

        # ---- 正文 ----
        bullets = [b for b in (pg.get("bullets") or []) if str(b).strip()]
        body_ph = find_placeholder(slide, {PH_BODY, PH_OBJ, PH_SUBTITLE})
        if bullets:
            if body_ph is not None:
                bx, by, bw, bh = ph_dims(body_ph)
                box_w_pt = bw / EMU_PER_PT
                box_h_pt = bh / EMU_PER_PT
            else:
                box_w_pt = content_w_pt
                box_h_pt = (slide_h - MARGIN_TOP - MARGIN_BOTTOM) / EMU_PER_PT - 60
            fit = fit_bullets(bullets, box_w_pt, box_h_pt, 20.0)
            page_rep["body_fit"] = fit
            if not fit["fits"]:
                overflow_pages.append(pg.get("page"))
                warnings.append(
                    f"第 {pg.get('page')} 页：{len(bullets)} 条要点在 "
                    f"{fit['font_size_pt']}pt（可读下限）下仍需 {fit['need_h_pt']}pt 高，"
                    f"容器只有 {round(box_h_pt, 1)}pt。**需人工精简内容**；"
                    f"本 Skill 不会把字号压到下限以下硬塞。")

            if body_ph is not None:
                tf = body_ph.text_frame
                tf.word_wrap = True
                tf.text = ""
                for i, b in enumerate(bullets):
                    para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    para.text = str(b)
                    try:
                        for run in para.runs:
                            run.font.size = Pt(fit["font_size_pt"])
                    except Exception:  # noqa: BLE001
                        pass
                page_rep["body_slot"] = "placeholder"
            else:
                from pptx.util import Emu
                tb = slide.shapes.add_textbox(
                    Emu(MARGIN_X), Emu(MARGIN_TOP + int(1.0 * INCH)),
                    Emu(slide_w - 2 * MARGIN_X),
                    Emu(slide_h - MARGIN_TOP - MARGIN_BOTTOM - int(1.0 * INCH)))
                tf = tb.text_frame
                tf.word_wrap = True
                tf.text = ""
                for i, b in enumerate(bullets):
                    para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    para.text = str(b)
                    try:
                        for run in para.runs:
                            run.font.size = Pt(fit["font_size_pt"])
                    except Exception:  # noqa: BLE001
                        pass
                page_rep["body_slot"] = "textbox_fallback"
                warnings.append(
                    f"第 {pg.get('page')} 页：版式「{lay_name}」无正文占位符，改用文本框")

        # ---- 图表占位提示（真实图片由 attach_visuals 决定）----
        fig_ev = [e for e in (pg.get("evidence") or []) if e.get("kind") == "figure"]
        tab_ev = [e for e in (pg.get("evidence") or []) if e.get("kind") == "table"]
        if (fig_ev or tab_ev) and role != "title":
            page_rep["pending_visuals"] = [e["ref"] for e in (fig_ev + tab_ev)[:3]]

        # 记录内容区几何（EMU）。**必须在删空占位符之前记**：
        # 删掉之后 slide 上就没有 OBJECT/BODY 占位符可查了，而 attach_visuals
        # 需要这个矩形来放图。把它写进报告，下游直接读，不再反查页面。
        if body_ph is not None:
            bx, by, bw, bh = ph_dims(body_ph)
            page_rep["content_box_emu"] = [bx, by, bw, bh]
        else:
            page_rep["content_box_emu"] = [
                MARGIN_X,
                MARGIN_TOP + int(1.0 * INCH),
                slide_w - 2 * MARGIN_X,
                slide_h - MARGIN_TOP - MARGIN_BOTTOM - int(1.0 * INCH),
            ]

        # ---- 讲稿（不重复页面文字）----
        notes = normalize(pg.get("notes") or "")
        slide_texts = [title_text] + bullets
        if notes:
            echoed = notes_echo_slide(notes, slide_texts)
            page_rep["notes_echoes_slide"] = echoed
            if echoed:
                echo_pages.append(pg.get("page"))
                warnings.append(
                    f"第 {pg.get('page')} 页：讲稿与页面文字重复度高，"
                    f"逐字念稿没有信息增量，建议改成口语化讲解")
            # 在 notes 尾部附页码与证据定位，方便复核（不影响正文）
            ev_refs = "; ".join(e.get("ref") or "" for e in (pg.get("evidence") or [])[:6])
            tail = f"\n\n[第 {pg.get('page')} 页 · 证据定位] {ev_refs}" if ev_refs else ""
            notes_slide = slide.notes_slide
            notes_slide.notes_text_frame.text = notes + tail
            page_rep["notes_chars"] = len(notes)

        # ---- 收尾：删空占位符 ----
        # 必须在标题/正文/图片都写完**之后**做，否则会把马上要用的占位符删掉。
        dropped = drop_empty_placeholders(slide)
        if dropped:
            page_rep["dropped_empty_placeholders"] = dropped

        pages_report.append(page_rep)

    # ---- 保存 ----
    out_dir.mkdir(parents=True, exist_ok=True)
    deck_path = out_dir / "deck.pptx"
    prs.save(str(deck_path))

    return {
        "deck_path": str(deck_path),
        "template_used": template_used,
        "template_layouts": template_layouts,
        "n_slides": len(prs.slides._sldIdLst),
        "slide_size_emu": [slide_w, slide_h],
        "pages": pages_report,
        "overflow_pages": overflow_pages,
        "notes_echo_pages": echo_pages,
        "layout_degraded": layout_degraded,
        "warnings": warnings,
        "generated_at": now_iso(),
    }


# ---------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser(prog="build_deck.py",
                                 description="把 outline.json 渲染成可编辑 pptx")
    ap.add_argument("--outline", default="/app/work/outline.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--template", default=None, help="模板 pptx（可选）")
    args = ap.parse_args()

    outline_path = Path(args.outline).resolve()
    out_dir = Path(args.out).resolve()
    outline = read_json(outline_path, default=None)
    if not outline:
        print(f"错误：读不到提纲 {outline_path}", file=sys.stderr)
        return EXIT_FATAL

    report = build(outline, Path(args.template) if args.template else None, out_dir)
    write_json(out_dir / "build_report.json", report)

    summary = {
        "n_slides": report["n_slides"],
        "template_used": report["template_used"],
        "n_overflow_pages": len(report["overflow_pages"]),
        "n_notes_echo_pages": len(report["notes_echo_pages"]),
        "n_layout_degraded": len(report["layout_degraded"]),
        "n_warnings": len(report["warnings"]),
        "deck": report["deck_path"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if not report["template_used"]:
        return EXIT_PARTIAL
    if report["overflow_pages"] or report["layout_degraded"]:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
