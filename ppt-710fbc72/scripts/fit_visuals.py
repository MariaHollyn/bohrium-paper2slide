#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fit_visuals.py — 图表等比缩放器（不拉伸、不裁切、装不下就报告）。

命题：
  "把图放进页面"最常见的两个错误是**拉伸**（宽高比变了，坐标轴刻度失真）和
  **裁切**（为了填满框把图边缘切掉，图例/轴标签没了）。两种都会让图变成错误证据。
  这里的规则只有一条：缩放系数取 min(容器宽/图宽, 容器高/图高)，宽高比永远不变；
  图在容器内居中，多出来的空间留白（letterbox）并如实记录。

"容器装不下"的判定：
  图的像素在缩到容器内之后，如果缩放比低于 MIN_LEGIBLE_SCALE（0.35），
  说明图里的字会小到看不清——此时**不裁图、不拉伸**，报告 `legibility_risk`
  并给出建议（拆页 / 换更小的图 / 提高原图分辨率）。是否继续放置由调用方决定，
  默认仍放置（图是内容，不能凭空丢），但结果状态是 warn。

用法：
    python scripts/fit_visuals.py --image fig.png --box 480x300            # 单图核算
    python scripts/fit_visuals.py --spec visuals.json --out fit_report.json # 批量核算
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import EMU_PER_PT, INCH, ensure_utf8_stdio, now_iso, read_json, write_json  # noqa: E402

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

MIN_LEGIBLE_SCALE = 0.35     # 低于此缩放比，图内文字基本不可读
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp"}


def image_pixels(path: Path) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return int(im.size[0]), int(im.size[1])
    except Exception:  # noqa: BLE001
        return None


def plan_placement(src_px: tuple[int, int], box_emu: tuple[int, int, int, int],
                   min_scale: float = MIN_LEGIBLE_SCALE) -> dict:
    """纯函数：算等比缩放后的目标矩形（绝对 EMU）。

    box_emu = (left, top, width, height)。返回：
      ok / width_emu / height_emu / left_emu / top_emu / scale / aspect_preserved
      / letterbox_* / legibility_risk / fits
    """
    left, top, bw, bh = (int(v) for v in box_emu)
    iw, ih = src_px
    if iw <= 0 or ih <= 0:
        return {"ok": False, "reason": "图片像素尺寸无效（宽或高为 0）"}
    if bw <= 0 or bh <= 0:
        return {"ok": False, "reason": f"容器尺寸无效：{bw}x{bh} EMU"}

    scale = min(bw / iw, bh / ih)
    w = int(round(iw * scale))
    h = int(round(ih * scale))
    # 防止四舍五入后越界 1px
    w = min(w, bw)
    h = min(h, bh)
    x = left + (bw - w) // 2
    y = top + (bh - h) // 2
    src_ratio = iw / ih
    dst_ratio = w / h if h else 0
    aspect_ok = abs(src_ratio - dst_ratio) < 1e-3 * max(1.0, src_ratio)
    return {
        "ok": True,
        "src_px": [iw, ih],
        "container_emu": [left, top, bw, bh],
        "container_pt": [round(bw / EMU_PER_PT, 2), round(bh / EMU_PER_PT, 2)],
        "left_emu": x, "top_emu": y, "width_emu": w, "height_emu": h,
        "left_pt": round(x / EMU_PER_PT, 2), "top_pt": round(y / EMU_PER_PT, 2),
        "width_pt": round(w / EMU_PER_PT, 2), "height_pt": round(h / EMU_PER_PT, 2),
        "scale": round(scale, 4),
        "src_aspect": round(src_ratio, 4),
        "dst_aspect": round(dst_ratio, 4),
        "aspect_preserved": bool(aspect_ok),
        "letterbox_x_emu": int(bw - w),
        "letterbox_y_emu": int(bh - h),
        "crop": None,
        "fits": True,
        "legibility_risk": bool(scale < min_scale),
        "min_legible_scale": min_scale,
    }


def place_picture(slide, img: Path, plan: dict, zorder_back: bool = False):
    """把图按 plan 的矩形放进页面。不裁切（python-pptx 的 add_picture 也不裁）。

    **不要用 picture placeholder 的 insert_picture**：它按占位符裁切填满，
    与本模块"绝不裁图"的规则冲突。
    """
    from pptx.util import Emu
    pic = slide.shapes.add_picture(
        str(img), Emu(plan["left_emu"]), Emu(plan["top_emu"]),
        width=Emu(plan["width_emu"]), height=Emu(plan["height_emu"]),
    )
    if zorder_back:
        el = pic._element
        el.getparent().remove(el)
        slide.shapes._spTree.insert(2, el)
    return pic


def plan_from_spec(item: dict) -> dict:
    """一条批量核算记录。字段：image, box_emu 或 box_pt。"""
    img = Path(item.get("image") or "")
    px = image_pixels(img) if img.exists() else None
    if px is None:
        return {"image": str(img), "ok": False,
                "reason": "图片不存在或不可读（仅支持位图：PNG/JPG/BMP/TIFF/GIF/WEBP）",
                "status": "skipped"}
    if item.get("box_emu"):
        box = tuple(int(v) for v in item["box_emu"])
    elif item.get("box_pt"):
        w_pt, h_pt = item["box_pt"]
        box = (0, 0, int(float(w_pt) * EMU_PER_PT), int(float(h_pt) * EMU_PER_PT))
    else:
        return {"image": str(img), "ok": False, "reason": "缺少 box_emu 或 box_pt",
                "status": "skipped"}
    plan = plan_placement(px, box)
    plan["image"] = str(img)
    if not plan.get("ok"):
        plan["status"] = "skipped"
        return plan
    plan["status"] = "warn" if plan["legibility_risk"] else "ok"
    if plan["legibility_risk"]:
        plan["suggestion"] = (
            f"缩放比 {plan['scale']} 低于可读阈值 {MIN_LEGIBLE_SCALE}："
            f"图内文字/图例会看不清。建议拆成整页图、或换高分辨率原图；"
            f"本模块不裁图也不拉伸")
    return plan


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="fit_visuals.py",
                                 description="图表等比缩放到容器：不拉伸、不裁切、装不下报告")
    ap.add_argument("--image", default=None, help="单张图片路径")
    ap.add_argument("--box", default=None, help="容器尺寸 宽x高（pt），如 480x300")
    ap.add_argument("--spec", default=None, help="批量核算 JSON：[{image, box_pt|box_emu}, ...]")
    ap.add_argument("--out", default=None, help="报告 JSON 输出路径")
    args = ap.parse_args()

    if not args.image and not args.spec:
        ap.error("需要 --image 或 --spec")

    if args.spec:
        spec = read_json(Path(args.spec), default=None)
        if not isinstance(spec, list):
            print("错误：--spec 需要 JSON 数组", file=sys.stderr)
            return EXIT_FATAL
        items = [plan_from_spec(it) for it in spec]
    else:
        img = Path(args.image).resolve()
        if not img.exists():
            print(f"错误：图片不存在 {img}", file=sys.stderr)
            return EXIT_FATAL
        if img.suffix.lower() not in RASTER_EXTS:
            print(f"错误：只支持位图（{sorted(RASTER_EXTS)}），收到 {img.suffix}", file=sys.stderr)
            return EXIT_FATAL
        if not args.box:
            print("错误：单图核算需要 --box 宽x高（pt）", file=sys.stderr)
            return EXIT_FATAL
        try:
            w, h = args.box.lower().split("x")
            box_pt = [float(w), float(h)]
        except ValueError:
            print("错误：--box 格式应为 宽x高，如 480x300", file=sys.stderr)
            return EXIT_FATAL
        items = [plan_from_spec({"image": str(img), "box_pt": box_pt})]

    report = {"generated_at": now_iso(), "n_items": len(items), "items": items,
              "n_ok": sum(1 for i in items if i.get("status") == "ok"),
              "n_warn": sum(1 for i in items if i.get("status") == "warn"),
              "n_skipped": sum(1 for i in items if i.get("status") == "skipped"),
              "rule": "scale=min(container_w/src_w, container_h/src_h)；不裁切、不拉伸"}
    if args.out:
        write_json(Path(args.out), report)
        print(f"wrote {args.out}")
    print(json.dumps({k: report[k] for k in ("n_items", "n_ok", "n_warn", "n_skipped")},
                     ensure_ascii=False))
    for it in items:
        print(f"  [{it.get('status','?').upper()}] {Path(it.get('image','')).name} "
              f"scale={it.get('scale')} aspect_preserved={it.get('aspect_preserved')}")
        if it.get("suggestion"):
            print(f"      {it['suggestion']}")
    return EXIT_OK if report["n_skipped"] == 0 else EXIT_PARTIAL


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
