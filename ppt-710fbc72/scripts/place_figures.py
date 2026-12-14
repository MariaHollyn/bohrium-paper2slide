#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""place_figures.py — 把图表放进已生成的 deck，并保留**图号 ↔ 页 ↔ 引用**三方对应。

命题来源（题面"图表适配"方向）：
  图表相关的事故几乎都是"编号错位"而不是"图画错了"：
    - 第 3 页正文写 "如图 2 所示"，而该页放的是图 3；
    - 图号在正文里被改成 Figure 1 起算，论文里却是 Figure 4；
    - 同一张图在两页各放一次，编号却不一样。
  所以这里不做"找到一张图就往上贴"，而是**先建立图号→文件→页的映射表**，
  只有映射到某一页的图才会被放到那一页，并把映射表原样写进报告。

放置规则（复用 fit_visuals 的纯函数，保证几何可复算）：
  - 等比缩放：scale = min(容器宽/图宽, 容器高/图高)，绝不拉伸
  - 绝不裁切：不调用 place_picture 之外的任何 crop
  - 容器取**该页版式里可用的内容区**：优先图占位符，其次正文占位符矩形，
    都没有则用版心减去标题带
  - 缩放比低于 MIN_LEGIBLE_SCALE 时报告 legibility_risk（仍放置，不丢内容）
  - 图下方加图注文本框，写**论文原始图号 + 图题**

用法：
    python scripts/place_figures.py --deck deck.pptx --outline outline.json \
        --images images.json --out /app/output
    python scripts/place_figures.py --deck deck.pptx --outline outline.json \
        --images images.json --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    DECORATIVE_PH, EMU_PER_PT, INCH, PH_BODY, PH_OBJECT, PH_PICTURE,
    PH_TITLE, PH_CENTER_TITLE, ensure_utf8_stdio, now_iso, ph_rect_emu,
    placeholder_type_id, read_json, write_json,
)
from fit_visuals import (  # noqa: E402
    MIN_LEGIBLE_SCALE, image_pixels, place_picture, plan_placement,
)

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

MARGIN_X = int(0.55 * INCH)
MARGIN_TOP = int(0.40 * INCH)
MARGIN_BOTTOM = int(0.45 * INCH)
TITLE_BAND = int(0.95 * INCH)
CAPTION_H = int(0.32 * INCH)
CAPTION_GAP = int(0.06 * INCH)


def content_box(slide, prs) -> dict:
    """算该页可容纳图形的矩形（EMU）。返回 {box:[l,t,w,h], source:str}。"""
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    # 1) 图占位符 / 正文占位符：用它自己的矩形，最贴合版式设计
    for shp in slide.placeholders:
        t = placeholder_type_id(shp)
        if t in (PH_PICTURE, PH_BODY, PH_OBJECT):
            r = ph_rect_emu(shp)
            if r["width"] and r["height"]:
                return {"box": [int(r["left"] or 0), int(r["top"] or 0),
                                int(r["width"]), int(r["height"])],
                        "source": f"placeholder:{shp.name}"}
    # 2) 没有合适占位符：版心内扣掉标题带
    top = MARGIN_TOP + TITLE_BAND
    return {"box": [MARGIN_X, top, slide_w - 2 * MARGIN_X,
                    slide_h - top - MARGIN_BOTTOM],
            "source": "page_margin_fallback"}


def split_columns(box: list[int], n: int, gutter: int = int(0.18 * INCH)) -> list[list[int]]:
    """把容器横向切成 n 列（多图并排）。**不重叠**是这里唯一的要求。

    题面明确提到"多图并排"是版式约束之一。若把多张图都放进同一个矩形，
    它们会叠在一起——渲染上看着像"一张图坏了"，实际上是三张图重合。
    """
    if n <= 1:
        return [list(box)]
    l, t, w, h = box
    total_gutter = gutter * (n - 1)
    col_w = (w - total_gutter) // n
    if col_w <= 0:
        return [list(box)]
    return [[l + i * (col_w + gutter), t, col_w, h] for i in range(n)]


def split_grid(box: list[int], n: int,
               gutter: int = int(0.15 * INCH)) -> list[list[int]]:
    """把容器切成 n 个**互相不重叠**的子矩形。

    选择逻辑（按优先级，取第一个能保证每个子格够大的方案）：
      n=1      整块
      n=2      左右并排（每格更宽，图更好读）
      n>=3     先试 n 列；若单格宽度 < MIN_CELL_W，改为 2 列 × ceil(n/2) 行
    —— 竖排堆叠对宽高比 4:3 的图很不利（每格太扁），所以只在横向真的
       放不下时才用。
    """
    if n <= 1:
        return [list(box)]
    l, t, w, h = box
    MIN_CELL_W = int(1.35 * INCH)

    cols = n
    if (w - gutter * (n - 1)) // n < MIN_CELL_W and n >= 3:
        cols = 2
    rows = max(1, -(-n // cols))    # ceil

    cell_w = (w - gutter * (cols - 1)) // cols
    cell_h = (h - gutter * (rows - 1)) // rows
    if cell_w <= 0 or cell_h <= 0:
        return [list(box)]

    cells: list[list[int]] = []
    for i in range(n):
        r, c = divmod(i, cols)
        cells.append([l + c * (cell_w + gutter), t + r * (cell_h + gutter),
                      cell_w, cell_h])
    return cells


def _text_rects(slide) -> list[list[int]]:
    """页面上已有内容的形状矩形（排除装饰性页脚/页码、图片、空的图槽位）。"""
    out = []
    for shp in slide.shapes:
        if (shp.name or "").startswith("FigureSlot"):
            continue    # 图槽位是留给图的，不算文字占位
        try:
            t = placeholder_type_id(shp)
        except Exception:  # noqa: BLE001
            t = None
        if t in DECORATIVE_PH:
            continue
        if t in (PH_PICTURE, 9):    # BITMAP
            continue
        try:
            if not (shp.text_frame.text or "").strip():
                continue
        except Exception:  # noqa: BLE001
            continue
        out.append([int(shp.left or 0), int(shp.top or 0),
                    int(shp.width or 0), int(shp.height or 0)])
    return out


def figure_region(slide, prs) -> tuple[list[int], str]:
    """找一个**不与现有文字重叠**的图形区域。

    优先级：
      1. fill_slots 留下的 "FigureSlot N" 占位符 —— 它本来就是版式为
         "文字一栏、图一栏" 预留的矩形，用它不会压到文字。
      2. 从画面里扣掉所有已有文字形状的包围盒，在剩余空间里挑最大的一块。
      3. 都没有（或太小）：返回空区域，调用方如实跳过。

    为什么不能直接用正文占位符矩形：
      正文占位符里已经写了字，把图放进同一个矩形就会**压在文字上**
      （本批 e2e 真实出现过：图盖住两行要点，渲染出来像乱码）。
    """
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)

    # 1) 专用图槽位
    slots = [s for s in slide.shapes if (s.name or "").startswith("FigureSlot")]
    if slots:
        r = [int(slots[0].left or 0), int(slots[0].top or 0),
             int(slots[0].width or 0), int(slots[0].height or 0)]
        if r[2] > 0 and r[3] > 0:
            return (r, f"figure_slot:{slots[0].name}")

    # 绝对版心（扣掉上下左右留白与底部装饰带）
    reg_l, reg_t = MARGIN_X, MARGIN_TOP
    reg_r, reg_b = slide_w - MARGIN_X, slide_h - MARGIN_BOTTOM - int(0.25 * INCH)
    rects = _text_rects(slide)

    if not rects:
        return ([reg_l, reg_t + TITLE_BAND, reg_r - reg_l,
                 reg_b - reg_t - TITLE_BAND], "empty_page")

    # 文字包围盒
    occ_l = min(r[0] for r in rects)
    occ_t = min(r[1] for r in rects)
    occ_r = max(r[0] + r[2] for r in rects)
    occ_b = max(r[1] + r[3] for r in rects)

    # 候选1：文字包围盒右侧
    cand_right = [max(occ_r, reg_l), reg_t, max(0, reg_r - max(occ_r, reg_l)),
                  reg_b - reg_t]
    # 候选2：文字包围盒下方
    cand_below = [reg_l, max(occ_b, reg_t), reg_r - reg_l,
                  max(0, reg_b - max(occ_b, reg_t))]
    # 候选3：整版心（仅当文字包围盒很小、不影响时才会被选中）
    cands = [
        ("right_of_text", cand_right),
        ("below_text", cand_below),
    ]
    best_name, best = None, [0, 0, 0, 0]
    best_area = 0
    for name, box in cands:
        area = box[2] * box[3]
        if box[2] > 0 and box[3] > 0 and area > best_area:
            best_name, best, best_area = name, box, area

    min_area = int(1.6 * INCH) * int(1.0 * INCH)
    if best_area < min_area:
        return ([0, 0, 0, 0], f"no_room({best_name})")
    return (best, best_name)


def build_map(outline: dict, images: dict) -> dict:
    """建立 图号 → 文件 → 页 的映射。

    来源优先级：
      a) outline 每页 evidence 里 kind=figure 的 ref（"Figure 3" 或 "Fig. 3"）
      b) images.json 的键（"Figure 2": "fig2.png"）
    只把**能对上号的**放上去；对不上的如实报告，绝不猜测。
    """
    fig_to_file: dict[str, str] = {}
    for k, v in (images or {}).items():
        norm = normalize_fig_key(k)
        if norm:
            fig_to_file[norm] = str(v)

    fig_to_pages: dict[str, list[int]] = {}
    for pg in outline.get("pages") or []:
        pno = int(pg.get("page") or 0)
        for e in pg.get("evidence") or []:
            if (e.get("kind") or "").lower() != "figure":
                continue
            norm = normalize_fig_key(e.get("ref") or "")
            if norm:
                fig_to_pages.setdefault(norm, []).append(pno)

    planned: list[dict] = []
    unmapped_pages: list[dict] = []
    for norm, pages in fig_to_pages.items():
        f = fig_to_file.get(norm)
        if not f:
            unmapped_pages.append({"figure": norm, "pages": pages,
                                   "reason": "outline 引用了该图号，但 images 映射里没有对应文件"})
            continue
        for p in pages:
            planned.append({"figure": norm, "file": f, "page": p})

    # images 里有、outline 没引用的图：不静默丢弃，列为 never_placed
    never = [{"figure": k, "file": v,
              "reason": "images 提供了该图，但没有任何页的 evidence 引用它"}
             for k, v in fig_to_file.items() if k not in fig_to_pages]

    return {"planned": planned, "unmapped": unmapped_pages, "never_placed": never}


def normalize_fig_key(s: str) -> str:
    """把 "Fig. 3" / "figure 3" / "Figure3" 统一成 "Figure 3"。"""
    import re
    m = re.search(r"(?:fig(?:ure)?)\s*\.?\s*(\d{1,3})", str(s or ""), re.I)
    return f"Figure {int(m.group(1))}" if m else ""


def caption_text(figure_norm: str, page: dict) -> str:
    """图注用**论文原始图号**，不重新编号——重编号就是制造错位。"""
    cap = str(page.get("caption") or "").strip()
    return f"{figure_norm}. {cap}" if cap else figure_norm


def place(deck_path: Path, outline: dict, images: dict, out_dir: Path,
          dry_run: bool = False) -> dict:
    from pptx import Presentation
    from pptx.util import Emu, Pt

    prs = Presentation(str(deck_path))
    slides = list(prs.slides)
    mapping = build_map(outline, images)

    items: list[dict] = []
    warnings: list[str] = []
    page_by_no = {int(p.get("page") or 0): p for p in (outline.get("pages") or [])}

    # 同一页可能有多张图：按页分组后横向分列，避免叠在一起。
    #
    # 注意这里**不能用 id(plan) 当键**：plan 是同一个 dict 对象被反复引用，
    # 且循环里 id 可能复用，早先版本用 id(对象) 做索引导致同页第 2、3 张图
    # 取不到列号而被跳过（渲染出来只有一张图，报告却写 n_items=3）。
    # 正确做法：一次遍历里同时拿到序号与总数，直接带在计划上。
    by_page: dict[int, list[dict]] = {}
    for plan in mapping["planned"]:
        by_page.setdefault(int(plan["page"]), []).append(plan)
    for pno, plans in by_page.items():
        for j, pl_item in enumerate(plans):
            pl_item["_col_index"] = j
            pl_item["_n_same_page"] = len(plans)

    for plan in mapping["planned"]:
        pno, fig, fpath = plan["page"], plan["figure"], plan["file"]
        rec = {"figure": fig, "page": pno, "image": fpath, "status": "skipped"}
        img = Path(fpath)
        if not img.exists():
            rec.update(status="skipped", reason="图片文件不存在")
            warnings.append(f"第 {pno} 页图 {fig}：文件不存在 {fpath}")
            items.append(rec)
            continue
        px = image_pixels(img)
        if px is None:
            rec.update(status="skipped", reason="无法读取图片像素尺寸")
            warnings.append(f"第 {pno} 页图 {fig}：读不出像素尺寸（非位图或文件损坏）")
            items.append(rec)
            continue
        if not (1 <= pno <= len(slides)):
            rec.update(status="skipped", reason=f"页码 {pno} 超出 deck 页数 {len(slides)}")
            warnings.append(f"图 {fig} 指向第 {pno} 页，但 deck 只有 {len(slides)} 页")
            items.append(rec)
            continue

        slide = slides[pno - 1]
        fig_box, box_source = figure_region(slide, prs)
        if fig_box[2] <= 0 or fig_box[3] <= 0:
            rec.update(status="skipped",
                       reason=f"该页没有不与文字重叠的图形区域（{box_source}）："
                              f"不把图压在文字上，也不缩小到不可读")
            warnings.append(f"第 {pno} 页图 {fig}：无可用图形区域（{box_source}），未放置")
            items.append(rec)
            continue
        j, n_same_page = plan["_col_index"], plan["_n_same_page"]
        # 同页多图：在**同一块图区**内切成互不重叠的子格（2 图左右并排、
        # 3 图以上先试并排，单格过窄再改成 2 列 × 多行）。
        columns = split_grid(fig_box, n_same_page)
        if j >= len(columns):
            rec.update(status="skipped", reason="子格数量不足，未放置")
            items.append(rec)
            continue
        l, t, w, h = columns[j]
        # 给图注留出空间：容器高度扣掉图注带
        h_for_img = max(int(0.5 * h), h - CAPTION_H - CAPTION_GAP)
        pl = plan_placement(px, (l, t, w, h_for_img))
        rec.update({
            "container_source": box_source,
            "column_index": j,
            "n_same_page": n_same_page,
            "container_emu": [l, t, w, h_for_img],
            "plan": pl,
        })
        if not pl.get("ok"):
            rec.update(status="skipped", reason=pl.get("reason"))
            items.append(rec)
            continue

        rec["status"] = "warn" if pl.get("legibility_risk") else "ok"
        if pl.get("legibility_risk"):
            rec["suggestion"] = (
                f"缩放比 {pl['scale']:.3f} < {MIN_LEGIBLE_SCALE}，图内文字可能不可读；"
                f"建议拆页、换更小的图或提高原图分辨率（本 Skill 仍放置此图）")
            warnings.append(f"第 {pno} 页图 {fig}：{rec['suggestion']}")

        if not dry_run:
            place_picture(slide, img, pl)
            # 图注：紧跟图下沿，宽度与图对齐，绝不覆盖图
            cap_text = caption_text(fig, page_by_no.get(pno) or {})
            cap_top = pl["top_emu"] + pl["height_emu"] + CAPTION_GAP
            box = slide.shapes.add_textbox(
                Emu(pl["left_emu"]), Emu(cap_top), Emu(pl["width_emu"]), Emu(CAPTION_H))
            box.text_frame.word_wrap = True
            box.text_frame.text = cap_text
            for p in box.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(11)
            rec["caption"] = cap_text
            rec["caption_rect_emu"] = [pl["left_emu"], cap_top, pl["width_emu"], CAPTION_H]
        items.append(rec)

    n_ok = sum(1 for i in items if i["status"] == "ok")
    n_warn = sum(1 for i in items if i["status"] == "warn")
    n_skip = sum(1 for i in items if i["status"] == "skipped")

    report = {
        "generated_at": now_iso(),
        "deck": str(deck_path.resolve()),
        "dry_run": bool(dry_run),
        "items": items,
        "mapping": {
            "figure_to_page": {k: v for k, v in
                               ((p["figure"], p["page"]) for p in mapping["planned"])},
            "unmapped_figure_refs": mapping["unmapped"],
            "images_never_placed": mapping["never_placed"],
        },
        "n_items": len(items), "n_ok": n_ok, "n_warn": n_warn, "n_skipped": n_skip,
        "n_unmapped": len(mapping["unmapped"]),
        "n_never_placed": len(mapping["never_placed"]),
        "warnings": warnings,
        "rule": "等比缩放、不裁切、图注用论文原始图号；对不上号的不放",
        "status": "ok" if (n_skip == 0 and not mapping["unmapped"]) else "partial",
    }

    if not dry_run:
        deck_path.write_bytes(deck_path.read_bytes())  # 不改内容，仅确保可写
        prs.save(str(deck_path))
        write_json(out_dir / "visuals_report.json", report)
    return report


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="place_figures.py",
                                 description="图表等比放置 + 图号映射核验")
    ap.add_argument("--deck", required=True)
    ap.add_argument("--outline", required=True)
    ap.add_argument("--images", default=None, help='{"Figure 2": "fig2.png"}')
    ap.add_argument("--out", default=".")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    deck, outline_p = Path(args.deck), Path(args.outline)
    for p in (deck, outline_p):
        if not p.exists():
            print(f"错误：文件不存在 {p}", file=sys.stderr)
            return EXIT_FATAL
    outline = read_json(outline_p, default={}) or {}
    images = read_json(Path(args.images), default={}) if args.images else {}
    if not isinstance(images, dict):
        print("错误：--images 需要 JSON 对象 {图号: 路径}", file=sys.stderr)
        return EXIT_FATAL

    rep = place(deck, outline, images, Path(args.out), dry_run=args.dry_run)
    print(json.dumps({k: rep[k] for k in ("n_items", "n_ok", "n_warn", "n_skipped",
                                          "n_unmapped", "n_never_placed", "status")},
                     ensure_ascii=False, indent=1))
    for it in rep["items"]:
        print(f'  [{it["status"].upper()}] p{it["page"]} {it["figure"]} '
              f'{Path(it.get("image","")).name} scale={((it.get("plan") or {}).get("scale"))}')
        if it.get("suggestion"):
            print(f'      {it["suggestion"]}')
    for u in rep["mapping"]["unmapped_figure_refs"]:
        print(f'  [UNMAPPED] {u["figure"]} 页{u["pages"]}: {u["reason"]}')
    return EXIT_OK if rep["status"] == "ok" else EXIT_PARTIAL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)