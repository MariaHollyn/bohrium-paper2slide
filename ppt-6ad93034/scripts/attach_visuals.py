#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""attach_visuals.py — 把论文里的图与表放进已生成的 deck。

为什么单独一层（不在 build_deck 里做）：

  build_deck 处理的是**结构**（页、版式、占位符），它不应该知道"图片从哪来"。
  图的来源可能是：论文 PDF 里的位图、单独提供的图片文件、或从数据表重绘。
  把来源适配隔离在这里，build_deck 就能保持纯结构。

三条硬规则：

  1. **等比缩放，绝不拉伸**。宽高比不符时按长边贴合，另一维留白（letterbox），
     并把差多少如实记进报告。拉伸变形是题面点名的失分项。
  2. **不裁掉坐标轴与图例**。不做裁切，只做缩放与居中。宁可留白也不裁。
  3. **绑定到页**。图必须挂到 outline 里声明了图证据的那一页，
     不允许"随便找一页放图"——那会破坏页级证据映射。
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

# 图片只接受这些位图格式；矢量图需先转位图（本模块不假装能处理）
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp"}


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


def image_size(path: Path) -> tuple[int, int] | None:
    """读出图片像素尺寸。用 Pillow（环境里有）；不可用时返回 None。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def fit_box(src_w: int, src_h: int, box_w: int, box_h: int) -> dict:
    """等比缩放到容器内并居中。

    返回目标 left/top/width/height（相对容器）与是否留白。
    **绝不改变宽高比**：缩放系数取 min(box_w/src_w, box_h/src_h)。
    """
    if src_w <= 0 or src_h <= 0:
        return {"ok": False, "reason": "图片尺寸无效"}
    scale = min(box_w / src_w, box_h / src_h)
    w = int(round(src_w * scale))
    h = int(round(src_h * scale))
    left = (box_w - w) // 2
    top = (box_h - h) // 2
    src_ratio = src_w / src_h
    dst_ratio = (w / h) if h else 0
    return {
        "ok": True,
        "left": left, "top": top, "width": w, "height": h,
        "scale": round(scale, 4),
        "src_ratio": round(src_ratio, 4),
        "dst_ratio": round(dst_ratio, 4),
        "aspect_preserved": abs(src_ratio - dst_ratio) < 0.01,
        "letterbox_x": int(box_w - w),
        "letterbox_y": int(box_h - h),
    }


def add_picture_into(slide, img: Path, box: dict, zorder_back: bool = True):
    """把图片放进指定矩形（EMU），等比居中。"""
    from pptx.util import Emu
    pic = slide.shapes.add_picture(
        str(img),
        Emu(box["left"]), Emu(box["top"]),
        width=Emu(box["width"]), height=Emu(box["height"]),
    )
    if zorder_back:
        # 压到最底层，避免盖住标题/要点
        sp = pic._element
        sp.getparent().remove(sp)
        slide.shapes._spTree.insert(2, sp)
    return pic


def content_region(slide, prs, box_from_report=None) -> tuple[int, int, int, int]:
    """给图/表用的内容区（EMU）。避开标题与页脚。

    查找顺序（前面的优先）：
      1. build_report 里记录的内容区矩形 —— build_deck 在删空占位符**之前**
         记下的，最准。删完之后 slide 上就没有 OBJECT/BODY 可查了。
      2. 页面上仍在的 OBJECT/BODY 占位符
      3. 按页面尺寸推算
    """
    if box_from_report and len(box_from_report) == 4:
        try:
            l, t, w, h = (int(v) for v in box_from_report)
            if w > 0 and h > 0:
                return l, t, w, h
        except (TypeError, ValueError):
            pass

    for shp in slide.placeholders:
        try:
            tp = int(shp.placeholder_format.type)
        except (TypeError, ValueError):
            continue
        if tp in (7, 2):     # OBJECT / BODY
            return int(shp.left), int(shp.top), int(shp.width), int(shp.height)
    # 推算：左右各留 0.55in，顶部避标题 1.45in，底部留 0.5in
    left = int(0.55 * INCH)
    top = int(1.45 * INCH)
    width = int(prs.slide_width) - 2 * left
    height = int(prs.slide_height) - top - int(0.5 * INCH)
    return left, top, width, height


def _narrow_body_placeholder(slide, left: int, top: int,
                             width: int, height: int) -> bool:
    """把页面上的正文占位符收窄到左栏，给图片让出右栏。

    只改 OBJECT/BODY 占位符；不新建形状。收窄后文字要重新排，
    所以返回是否真的改动了（供报告记录）。
    """
    from pptx.util import Emu
    changed = False
    for shp in slide.placeholders:
        try:
            tp = int(shp.placeholder_format.type)
        except (TypeError, ValueError):
            continue
        if tp in (7, 2):     # OBJECT / BODY
            shp.left, shp.top = Emu(left), Emu(top)
            shp.width, shp.height = Emu(width), Emu(height)
            changed = True
    return changed


def build_visuals(deck_path: Path, outline: dict, image_files: dict[str, str],
                  out_dir: Path, build_report: dict | None = None) -> dict:
    from pptx import Presentation

    prs = Presentation(str(deck_path))
    report: dict = {
        "n_pictures": 0, "n_tables": 0,
        "placed": [], "skipped": [], "warnings": [],
        "generated_at": now_iso(),
    }

    # 从 build_report 取每页的内容区。图必须放在**不与文字重叠**的矩形里，
    # 否则渲染出来会盖住要点（首轮实测就是图压在了正文上）。
    boxes_by_page: dict[int, list[int]] = {}
    if build_report:
        for pr in (build_report.get("pages") or []):
            pno = pr.get("page")
            cb = pr.get("content_box_emu")
            if pno is not None and cb:
                boxes_by_page[int(pno)] = list(cb)

    pages = outline.get("pages") or []
    if len(pages) != len(prs.slides._sldIdLst):
        report["warnings"].append(
            f"提纲 {len(pages)} 页与 deck {len(prs.slides._sldIdLst)} 页不一致，"
            f"按较小值对齐；请检查 outline 与 build 是否用了同一份")

    for idx, pg in enumerate(pages):
        if idx >= len(prs.slides._sldIdLst):
            break
        slide = prs.slides[idx]
        fid = f"page{pg.get('page')}"

        # ---- 图 ----
        fig_refs = [e for e in (pg.get("evidence") or []) if e.get("kind") == "figure"]
        for ev in fig_refs:
            ref = ev.get("ref") or ""
            # 从 image_files 里找匹配的键：'Figure 2' / 'fig2' / 'page3_Figure 2'
            key = None
            for cand in (ref, ref.replace(" ", ""), ref.lower()):
                if cand in image_files:
                    key = cand
                    break
            if key is None:
                # 尝试按编号宽松匹配
                m = re.search(r"(\d+)", ref)
                if m:
                    n = m.group(1)
                    for cand in image_files:
                        if re.search(rf"fig(?:ure)?\s*0*{n}\b", cand, re.IGNORECASE):
                            key = cand
                            break
            if key is None:
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref, "reason": "未提供该图的图片文件"})
                continue

            src = Path(image_files[key])
            if not src.exists():
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref, "reason": f"文件不存在：{src}"})
                continue
            if src.suffix.lower() not in RASTER_EXTS:
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref,
                     "reason": f"非位图格式（{src.suffix}），本模块不转矢量图"})
                continue

            sz = image_size(src)
            if not sz:
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref, "reason": "读不出图片尺寸"})
                continue

            left, top, width, height = content_region(slide, prs, boxes_by_page.get(pg.get("page")))
            bullets = [b for b in (pg.get("bullets") or []) if str(b).strip()]
            if bullets:
                # 有要点：**先给文字留出左栏**，图只放右栏。
                # 同时把已有要点占位符收窄到左栏，二者互不重叠。
                GAP = int(0.25 * INCH)
                text_w = int(width * 0.40)
                box = {"left": left + text_w + GAP, "top": top,
                       "width": width - text_w - GAP, "height": height}
                _narrow_body_placeholder(slide, left, top, text_w, height)
            else:
                box = {"left": left, "top": top, "width": width, "height": height}

            geo = fit_box(sz[0], sz[1], box["width"], box["height"])
            if not geo.get("ok"):
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref, "reason": geo.get("reason")})
                continue
            if not geo["aspect_preserved"]:
                report["warnings"].append(
                    f"第 {pg.get('page')} 页图 {ref}：缩放后宽高比偏离"
                    f"（源 {geo['src_ratio']} vs 目标 {geo['dst_ratio']}）")
            if geo["letterbox_x"] > 0 and geo["letterbox_y"] > 0:
                report["warnings"].append(
                    f"第 {pg.get('page')} 页图 {ref}：为保持比例留白 "
                    f"{geo['letterbox_x']}×{geo['letterbox_y']} EMU")

            abs_box = {
                "left": box["left"] + geo["left"],
                "top": box["top"] + geo["top"],
                "width": geo["width"],
                "height": geo["height"],
            }
            add_picture_into(slide, src, abs_box)
            report["n_pictures"] += 1
            report["placed"].append({
                "page": pg.get("page"), "kind": "figure", "ref": ref,
                "src": str(src), "pixel": list(sz),
                "aspect_preserved": geo["aspect_preserved"],
                "scale": geo["scale"],
            })

        # ---- 表（原生表格）----
        tab_refs = [e for e in (pg.get("evidence") or []) if e.get("kind") == "table"]
        for ev in tab_refs:
            ref = ev.get("ref") or ""
            rows = ev.get("rows")
            if not rows or not isinstance(rows, list):
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref,
                     "reason": "未提供表格数据（只有编号引用，无法还原内容）"})
                continue
            try:
                n_cols = max(len(r) for r in rows)
            except (TypeError, ValueError):
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref, "reason": "表格数据格式不对"})
                continue
            if n_cols == 0 or len(rows) < 2:
                report["skipped"].append(
                    {"page": pg.get("page"), "ref": ref,
                     "reason": f"表格过小（{len(rows)} 行 × {n_cols} 列），不单独成表"})
                continue
            left, top, width, height = content_region(slide, prs)
            from pptx.util import Emu
            shp = slide.shapes.add_table(
                len(rows), n_cols, Emu(left), Emu(top), Emu(width), Emu(height))
            tbl = shp.table
            for ri, row in enumerate(rows):
                for ci in range(n_cols):
                    val = row[ci] if ci < len(row) else ""
                    cell = tbl.cell(ri, ci)
                    cell.text = str(val)
            report["n_tables"] += 1
            report["placed"].append({
                "page": pg.get("page"), "kind": "table", "ref": ref,
                "rows": len(rows), "cols": n_cols,
            })

    if report["n_pictures"] or report["n_tables"]:
        prs.save(str(deck_path))
    return report


# ---------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser(prog="attach_visuals.py",
                                 description="把图与表放进已生成的 deck")
    ap.add_argument("--deck", default="/app/output/deck.pptx")
    ap.add_argument("--outline", default="/app/work/outline.json")
    ap.add_argument("--build-report", default=None,
                    help="build_deck 产出的 build_report.json（提供每页内容区）")
    ap.add_argument("--images", default=None,
                    help="图片映射 JSON：{\"Figure 2\": \"path/to/fig2.png\"}")
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args()

    deck = Path(args.deck).resolve()
    outline = read_json(Path(args.outline).resolve(), default=None)
    if not deck.exists() or not outline:
        print(f"错误：deck={deck} 或 outline 读不到", file=sys.stderr)
        return EXIT_FATAL

    build_report = None
    if args.build_report:
        build_report = read_json(Path(args.build_report).resolve(), default=None)
        if build_report is None:
            print(f"警告：读不到 --build-report {args.build_report}，"
                  f"将回退到页面上现存占位符来定位内容区", file=sys.stderr)

    images = {}
    if args.images:
        images = read_json(Path(args.images).resolve(), default={}) or {}
        if not isinstance(images, dict):
            print("错误：--images 必须是 {键: 路径} 的 JSON", file=sys.stderr)
            return EXIT_FATAL

    out_dir = Path(args.out).resolve()
    rep = build_visuals(deck, outline, images, out_dir, build_report)
    write_json(out_dir / "visuals_report.json", rep)

    print(json.dumps({
        "n_pictures": rep["n_pictures"],
        "n_tables": rep["n_tables"],
        "n_skipped": len(rep["skipped"]),
        "n_warnings": len(rep["warnings"]),
    }, ensure_ascii=False, indent=1))

    if rep["skipped"]:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
