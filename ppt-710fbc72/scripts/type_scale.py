#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""type_scale.py — 版式阶梯计算器（字号 / 行距 / 段前距按层级推导）。

设计命题：
  模板只给了字号（有时连字号都没给），但一册几十页里真正难的是**层级之间的关系**：
  H1 是 H2 的多少、正文二级是正文一级的多少、段前距随层级怎么变。
  把这些关系写成可解释的公式，一致性检查才有判据，改一处才不会全册错位。

阶梯模型（每一步都能复算）：
    title_pt   = clamp(round(body_pt * title_ratio),  MIN_TITLE_PT, 44)
    section_pt = round(body_pt * section_ratio)
    body_l1_pt = body_pt
    body_l2_pt = max(MIN_BODY_PT, round(body_pt * level_ratio))
    body_l3_pt = max(MIN_BODY_PT, round(body_pt * level_ratio ** 2))
    caption_pt = max(MIN_CAPTION_PT, round(body_pt * caption_ratio))
    line_spacing = 1.20（正文）/ 1.15（标题）
    space_before = 0.35 行（L1）/ 0.15 行（L2）...

硬规则：所有字号不得低于 MIN_BODY_PT（正文）/ MIN_TITLE_PT（标题）。
       内容放不下时返回 overflow，**不降字号**。

用法：
    python scripts/type_scale.py --body-pt 18 --out scale.json
    python scripts/type_scale.py --body-pt 18 --measure content.json --box-pt 840x260
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    MIN_BODY_PT, MIN_CAPTION_PT, MIN_TITLE_PT, ensure_utf8_stdio,
    normalize_text, now_iso, read_json, write_json,
)

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

# 版式阶梯默认比例（相对正文字号）。改这里等于改全册风格，
# 一致性检查器读同一份 scale 对象，不会各算各的。
DEFAULT_RATIOS = {
    "title": 1.80,       # 32 / 18
    "section": 1.44,     # 26 / 18
    "level": 0.89,       # 16 / 18
    "caption": 0.72,     # 13 / 18
    "line_spacing_body": 1.20,
    "line_spacing_title": 1.15,
    "space_before_ratio": {"l1": 0.35, "l2": 0.20, "l3": 0.10, "caption": 0.30},
}


def char_width_em(ch: str) -> float:
    """单字符宽度（em）。CJK 1.0，大写 0.66，小写/数字 0.52，空格 0.28。

    这是**保守**估算：宁可高估（报 overflow）也不要低估（实际溢出没报）。
    渲染后仍应目视复核，估算替代不了看图。
    """
    o = ord(ch)
    if (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF
            or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF
            or 0x3040 <= o <= 0x30FF or 0xAC00 <= o <= 0xD7AF):
        return 1.0
    if ch == " ":
        return 0.28
    if ch.isupper():
        return 0.66
    if ch.isdigit():
        return 0.56
    return 0.52


def text_width_pt(text: str, size_pt: float) -> float:
    return sum(char_width_em(c) for c in (text or "")) * size_pt


def est_lines(text: str, size_pt: float, width_pt: float) -> int:
    if not text:
        return 0
    if width_pt <= 0:
        return 1
    w = text_width_pt(text, size_pt)
    return max(1, int(w / width_pt) + (1 if w % width_pt else 0))


def build_scale(body_pt: float = 18.0,
                ratios: dict | None = None,
                min_body_pt: float = MIN_BODY_PT,
                min_title_pt: float = MIN_TITLE_PT) -> dict:
    """从正文字号出发推导整册阶梯。纯函数，可复算。"""
    r = {**DEFAULT_RATIOS, **(ratios or {})}
    body = float(body_pt)
    if body < min_body_pt:
        raise ValueError(f"body_pt={body} 低于可读下限 {min_body_pt}")

    def clamp(v: float, lo: float, hi: float) -> float:
        return round(min(max(v, lo), hi), 1)

    ladder = {
        "title": {"pt": clamp(body * r["title"], min_title_pt, 44.0),
                  "line_spacing": r["line_spacing_title"], "bold": True},
        "section": {"pt": clamp(body * r["section"], min_title_pt, 36.0),
                    "line_spacing": r["line_spacing_title"], "bold": True},
        "body_l1": {"pt": round(body, 1), "line_spacing": r["line_spacing_body"],
                    "space_before_pt": round(body * r["space_before_ratio"]["l1"], 1)},
        "body_l2": {"pt": clamp(body * r["level"], min_body_pt, body),
                    "line_spacing": r["line_spacing_body"],
                    "space_before_pt": round(body * r["space_before_ratio"]["l2"], 1)},
        "body_l3": {"pt": clamp(body * r["level"] ** 2, min_body_pt, body),
                    "line_spacing": r["line_spacing_body"],
                    "space_before_pt": round(body * r["space_before_ratio"]["l3"], 1)},
        "caption": {"pt": clamp(body * r["caption"], MIN_CAPTION_PT, body),
                    "line_spacing": r["line_spacing_body"],
                    "space_before_pt": round(body * r["space_before_ratio"]["caption"], 1)},
    }
    return {
        "base_body_pt": round(body, 1),
        "ratios": {k: v for k, v in r.items() if not isinstance(v, dict)},
        "ladder": ladder,
        "floors": {"min_body_pt": min_body_pt, "min_title_pt": min_title_pt,
                   "min_caption_pt": MIN_CAPTION_PT},
        "rule": ("层级公式：title=body*{title_ratio}、section=body*{section_ratio}、"
                 "body_l2=body*{level}、body_l3=body*{level}^2、caption=body*{caption}；"
                 "全部不低于硬下限").format(**{
                     "title_ratio": r["title"], "section_ratio": r["section"],
                     "level": r["level"], "caption": r["caption"]}),
        "derivation": ("每层字号 = 上一级 * 比例，四舍五入到 0.1pt；"
                       "段前距 = 本层字号 * 段前比例；行距为字号倍数"),
        "generated_at": now_iso(),
    }


def measure_blocks(blocks: list[dict], scale: dict,
                   box_w_pt: float, box_h_pt: float) -> dict:
    """量一页内容在给定容器里是否放得下。

    blocks: [{"level":"body_l1"|"body_l2"|"body_l3"|"title"|"caption",
              "text":"..."} , ...]
    返回 fits / needed_height_pt / per_block / suggestions。
    放不下时**不缩字号**，只给 overflow 结论与"需要压缩多少字"的量化建议。
    """
    ladder = scale["ladder"]
    per: list[dict] = []
    need = 0.0
    for i, b in enumerate(blocks or []):
        level = b.get("level") or "body_l1"
        spec = ladder.get(level) or ladder["body_l1"]
        size = float(spec["pt"])
        text = normalize_text(str(b.get("text") or ""))
        lines = est_lines(text, size, box_w_pt)
        ls = float(spec.get("line_spacing") or 1.2)
        space_before = float(spec.get("space_before_pt") or 0.0) if i else 0.0
        h = lines * size * ls + space_before
        need += h
        per.append({
            "index": i, "level": level, "font_size_pt": size,
            "chars": len(text), "est_lines": lines,
            "space_before_pt": round(space_before, 1),
            "height_pt": round(h, 1),
        })
    fits = need <= box_h_pt + 1e-6
    out = {
        "fits": fits,
        "overflow": (not fits),
        "needed_height_pt": round(need, 1),
        "box_height_pt": round(box_h_pt, 1),
        "box_width_pt": round(box_w_pt, 1),
        "headroom_pt": round(box_h_pt - need, 1),
        "per_block": per,
        "strategy": "fit" if fits else "report_overflow",
        "notes": [],
    }
    if not fits:
        # 量化建议：按当前阶梯，这页需要压缩掉多少行/多少字
        avg_line_h = need / max(1, sum(p["est_lines"] for p in per))
        excess_lines = max(1, int((need - box_h_pt) / max(1.0, avg_line_h) + 0.999))
        total_chars = sum(p["chars"] for p in per)
        chars_per_line = total_chars / max(1, sum(p["est_lines"] for p in per))
        out["suggestions"] = [
            f"超出 {round(need - box_h_pt, 1)}pt，约 {excess_lines} 行",
            f"按当前阶梯需删减约 {int(excess_lines * chars_per_line)} 字，"
            f"或拆成两页",
            "本计算器不会把字号压到 "
            f"{scale['floors']['min_body_pt']}pt 以下来硬塞",
        ]
    return out


def auto_body_pt(box_w_pt: float, box_h_pt: float, n_blocks: int,
                 max_body_pt: float = 24.0) -> float:
    """在合法范围内选一个起点字号：只用来给建议，不再是"越填越大"。"""
    if n_blocks <= 0:
        return 18.0
    # 每块平均可用高度，换算成"行"：留 30% 余量给行距与段前距
    per_block = box_h_pt / n_blocks * 0.7
    guess = min(max_body_pt, max(MIN_BODY_PT, per_block / 1.2))
    return round(guess, 1)


def main() -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(prog="type_scale.py",
                                 description="推导版式字号/行距/段前距阶梯，并检查内容是否放得下")
    ap.add_argument("--body-pt", type=float, default=18.0, help="正文字号（pt），默认 18")
    ap.add_argument("--ratios", default=None, help="比例表 JSON 路径（可选）")
    ap.add_argument("--measure", default=None,
                    help="要测量的内容 JSON：{\"blocks\":[{\"level\":\"body_l1\",\"text\":\"...\"}]}")
    ap.add_argument("--box-pt", default=None, help="容器尺寸，格式 宽x高（pt），如 840x260")
    ap.add_argument("--out", default=None, help="输出 JSON 路径")
    args = ap.parse_args()

    ratios = read_json(Path(args.ratios)) if args.ratios else None
    try:
        scale = build_scale(args.body_pt, ratios)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_FATAL

    payload: dict = {"scale": scale}
    rc = EXIT_OK
    if args.measure:
        content = read_json(Path(args.measure), default={}) or {}
        blocks = content.get("blocks") or []
        if not blocks and content.get("bullets"):
            blocks = [{"level": "body_l1", "text": t} for t in content["bullets"]]
        box_w = box_h = None
        if args.box_pt:
            try:
                w, h = args.box_pt.lower().split("x")
                box_w, box_h = float(w), float(h)
            except ValueError:
                print("错误：--box-pt 需要 宽x高，如 840x260", file=sys.stderr)
                return EXIT_FATAL
        else:
            print("错误：给了 --measure 就必须给 --box-pt", file=sys.stderr)
            return EXIT_FATAL
        measured = measure_blocks(blocks, scale, box_w, box_h)
        payload["measure"] = measured
        if measured["overflow"]:
            rc = EXIT_PARTIAL

    if args.out:
        write_json(Path(args.out), payload)
        print(f"wrote {args.out}")
    import json
    if "measure" in payload:
        m = payload["measure"]
        print(json.dumps({"fits": m["fits"], "needed_height_pt": m["needed_height_pt"],
                          "box_height_pt": m["box_height_pt"],
                          "n_blocks": len(m["per_block"])}, ensure_ascii=False))
    else:
        print(json.dumps(scale["ladder"], ensure_ascii=False))
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
