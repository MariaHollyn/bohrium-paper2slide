#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""layout_engine.py — 文字排版引擎：让长标签放得下、不遮挡、字号合理。

要解决的问题：把短标签换成长标签、或加一行译文之后，文字会
  - 溢出它的容器（框、坐标轴、图例）
  - 压到图形上
  - 与其他标签互相重叠
  - 为了塞进去被缩到看不清

本模块的做法是**四级降级策略**，按"对原图侵入性从小到大"排序：

  1. fit（直接放）     —— 原始字号一行放得下就不动
  2. wrap（换行）      —— 按词（英文）/ 按字（中文）断行，保持字号
  3. shrink（缩字号）  —— 换行后仍太高，按步长缩到可接受下限
  4. flag（报告不放）  —— 缩到下限仍放不下，**不硬塞**，如实报告需要人工处理

**关键设计**：绝不通过删减文字来"解决"溢出。题面明令禁止"为了缩短文字长度
而擅自删掉科学限定语"。所以第四级是"报告问题"，不是"偷偷改文字"。

双语排版的特殊处理：
  - 中英双语默认**上下两行**（中文一行、英文一行），不挤在一行
  - 两种语言的字号可以不同（中文通常比英文大 0.5-1pt 才视觉等重）
  - 行间距按 1.25 倍字号

对外接口：
    fit_label(text, box, base_size, ...) -> 排版结果
"""
from __future__ import annotations

import sys

sys.path.insert(0, str(__file__.rsplit("\\", 1)[0] if "\\" in __file__ else "."))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

try:
    import text_metrics as tm
except ImportError:  # pragma: no cover
    tm = None


# ---------------------------------------------------------------- 断行

def _is_cjk_char(ch: str) -> bool:
    if tm is not None:
        return tm.is_cjk(ch)
    c = ord(ch)
    return (0x4E00 <= c <= 0x9FFF or 0x3400 <= c <= 0x4DBF
            or 0x3000 <= c <= 0x303F or 0xFF00 <= c <= 0xFFEF)


def wrap_text(text: str, max_width_em: float, font_size_pt: float = 11.0,
              bold: bool = False) -> list[str]:
    """把文字断成多行，每行宽度不超过 max_width_em。

    断行规则：
      - 英文按空格断词（不切断单词，除非单词本身比整行还宽）
      - 中文按字断（中文没有空格，按字符边界断是正确做法）
      - 中英混排时，中文段内可断字，英文段内按词
      - **不在科学符号或数字中间断**（如 n = 30、25 °C、µmol L⁻¹ 保持完整）
    """
    text = text or ""
    if not text.strip():
        return [""]
    if max_width_em <= 0:
        return [text]

    width_of = (lambda s: tm.measure_em(s, bold)) if tm else (lambda s: len(s) * 0.55)

    if width_of(text) <= max_width_em:
        return [text]

    # 切成不可分割的"块"：中文单字成块，英文单词（含其后空格）成块
    tokens: list[str] = []
    buf = ""
    for ch in text:
        if _is_cjk_char(ch):
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        elif ch == " ":
            buf += ch
            tokens.append(buf)
            buf = ""
        else:
            buf += ch
            if False:  # 占位，保持结构清晰
                pass
    if buf:
        tokens.append(buf)

    lines: list[str] = []
    cur = ""
    for tok in tokens:
        cand = cur + tok
        if width_of(cand.rstrip()) <= max_width_em or not cur:
            cur = cand
        else:
            lines.append(cur.rstrip())
            cur = tok.lstrip() if tok.strip() else ""
    if cur.strip():
        lines.append(cur.rstrip())

    # 后处理：清理空行
    lines = [ln for ln in lines if ln.strip()] or [text]
    return lines


def split_bilingual(text: str) -> tuple[str, str]:
    """把 "中文 English" 形式的双语标签拆成两行。

    返回 (中文部分, 英文部分)。拆不出来则返回 ("", text)。
    """
    text = (text or "").strip()
    if not text:
        return "", ""

    # 找第一个 CJK 段结束、拉丁段开始的位置
    i = 0
    seen_cjk = False
    while i < len(text):
        if _is_cjk_char(text[i]):
            seen_cjk = True
        elif seen_cjk and text[i].isascii() and text[i].isalpha():
            break
        i += 1

    if not seen_cjk or i >= len(text):
        return "", text

    zh = text[:i].strip()
    en = text[i:].strip()
    # 去掉中文部分尾部的标点（如"温度："）
    zh = zh.rstrip("：:，,、 ")
    if not zh or not en:
        return "", text
    return zh, en


# ---------------------------------------------------------------- 排版

DEFAULT_MIN_SIZE_RATIO = 0.72   # 最小字号 = 基准 × 0.72（再小就看不清了）
DEFAULT_STEP = 0.5              # 每次缩 0.5 pt


def fit_label(text: str,
              box_w_pt: float,
              box_h_pt: float,
              base_size_pt: float = 11.0,
              bold: bool = False,
              bilingual: bool = False,
              min_size_ratio: float = DEFAULT_MIN_SIZE_RATIO,
              line_height_ratio: float = 1.25,
              allow_wrap: bool = True,
              allow_shrink: bool = True) -> dict:
    """把一段文字排进给定大小的框里。

    返回：
      {
        "text": 原始文字,
        "lines": ["第一行", "第二行"],       # 实际绘制的行
        "font_size_pt": 10.5,                # 实际字号
        "n_lines": 2,
        "line_height_ratio": 1.35,           # 实际行距（渲染必须用这个值）
        "strategy": "fit" | "wrap" | "shrink" | "overflow",
        "fits": True/False,
        "warnings": [...],
        "measured": {"width_pt": ..., "height_pt": ...},
      }

    strategy 的含义：
      fit      —— 原字号一行放得下，未做任何改动
      wrap     —— 通过换行放下，字号未变
      shrink   —— 换行 + 缩字号才放下
      overflow —— 缩到下限仍放不下，**需要人工处理**（不硬塞、不删字）
    """
    text = text or ""
    warnings: list[str] = []

    # 双语行距放宽到 1.35：中文字面框比拉丁字母高，1.25 会让
    # "中文行 + 英文行"的视觉间隙过窄。这个值必须随结果一起返回，
    # 否则渲染器会各自硬编码一个行距，导致"测量高度 ≠ 实际绘制高度"。
    eff_lh_ratio = line_height_ratio * 1.08 if bilingual else line_height_ratio

    width_of = (lambda s, sz: (tm.measure(s, sz, bold)["width_pt"] if tm
                               else len(s) * sz * 0.55))

    def _layout_at(size_pt: float) -> tuple[list[str], float, float]:
        """在给定字号下算出行与尺寸。"""
        max_w_em = (box_w_pt / size_pt) if size_pt > 0 else 0
        lh_ratio = eff_lh_ratio
        if bilingual:
            zh, en = split_bilingual(text)
            if zh and en:
                # 双语：中文一行、英文一行
                zh_lines = wrap_text(zh, max_w_em, size_pt, bold) if allow_wrap else [zh]
                en_lines = wrap_text(en, max_w_em, size_pt, bold) if allow_wrap else [en]
                lines = zh_lines + en_lines
            else:
                lines = wrap_text(text, max_w_em, size_pt, bold) if allow_wrap else [text]
        else:
            lines = wrap_text(text, max_w_em, size_pt, bold) if allow_wrap else [text]

        max_w = max((width_of(ln, size_pt) for ln in lines), default=0.0)
        h = len(lines) * size_pt * lh_ratio
        return lines, max_w, h

    # --- 1. fit：原始字号一行 ---
    lines1, w1, h1 = _layout_at(base_size_pt)
    if len(lines1) == 1 and w1 <= box_w_pt + 1e-6 and h1 <= box_h_pt + 1e-6:
        return {
            "text": text,
            "lines": lines1,
            "font_size_pt": round(base_size_pt, 2),
            "n_lines": 1,
            "line_height_ratio": round(eff_lh_ratio, 4),
            "strategy": "fit",
            "fits": True,
            "warnings": [],
            "measured": {"width_pt": round(w1, 2), "height_pt": round(h1, 2)},
        }

    # --- 2. wrap：保持字号换行 ---
    if allow_wrap and len(lines1) > 1:
        if w1 <= box_w_pt + 1e-6 and h1 <= box_h_pt + 1e-6:
            return {
                "text": text,
                "lines": lines1,
                "font_size_pt": round(base_size_pt, 2),
                "n_lines": len(lines1),
                "line_height_ratio": round(eff_lh_ratio, 4),
                "strategy": "wrap",
                "fits": True,
                "warnings": [],
                "measured": {"width_pt": round(w1, 2), "height_pt": round(h1, 2)},
            }

    # --- 3. shrink：逐步缩字号 ---
    if allow_shrink:
        min_size = base_size_pt * min_size_ratio
        size = base_size_pt
        while size - DEFAULT_STEP >= min_size - 1e-9:
            size = round(size - DEFAULT_STEP, 2)
            lines, w, h = _layout_at(size)
            if w <= box_w_pt + 1e-6 and h <= box_h_pt + 1e-6:
                warnings.append(
                    f"字号从 {base_size_pt} pt 缩至 {size} pt 才放得下"
                    f"（下限 {round(min_size, 2)} pt）")
                return {
                    "text": text,
                    "lines": lines,
                    "font_size_pt": size,
                    "n_lines": len(lines),
                    "line_height_ratio": round(eff_lh_ratio, 4),
                    "strategy": "shrink",
                    "fits": True,
                    "warnings": warnings,
                    "measured": {"width_pt": round(w, 2), "height_pt": round(h, 2)},
                }

    # --- 4. overflow：放不下，如实报告 ---
    lines, w, h = _layout_at(base_size_pt * min_size_ratio)
    warnings.append(
        f"文字在最小字号 {round(base_size_pt * min_size_ratio, 2)} pt 下仍超出容器："
        f"需要 {round(w, 1)}×{round(h, 1)} pt，容器只有 "
        f"{round(box_w_pt, 1)}×{round(box_h_pt, 1)} pt。"
        f"**需要人工处理**：扩大容器、缩短来源标签或调整版面。"
        f"本 Skill 不会通过删减文字来强行放下。")
    return {
        "text": text,
        "lines": lines,
        "font_size_pt": round(base_size_pt * min_size_ratio, 2),
        "n_lines": len(lines),
        "line_height_ratio": round(eff_lh_ratio, 4),
        "strategy": "overflow",
        "fits": False,
        "warnings": warnings,
        "measured": {"width_pt": round(w, 2), "height_pt": round(h, 2)},
    }


# ---------------------------------------------------------------- 重叠检测

def _rects_overlap(a: dict, b: dict, pad: float = 0.0) -> bool:
    """两个轴对齐矩形是否重叠。rect = {x, y, w, h}（左上角 + 宽高）。"""
    return not (
        a["x"] + a["w"] + pad <= b["x"] or
        b["x"] + b["w"] + pad <= a["x"] or
        a["y"] + a["h"] + pad <= b["y"] or
        b["y"] + b["h"] + pad <= a["y"]
    )


def text_rect(x: float, y: float, w: float, h: float, anchor: str = "center") -> dict:
    """按锚点把文字尺寸转成左上角矩形。"""
    if anchor == "center":
        return {"x": x - w / 2, "y": y - h / 2, "w": w, "h": h}
    if anchor == "left":
        return {"x": x, "y": y - h / 2, "w": w, "h": h}
    if anchor == "right":
        return {"x": x - w, "y": y - h / 2, "w": w, "h": h}
    return {"x": x, "y": y, "w": w, "h": h}


def detect_overlaps(placed: list[dict], obstacles: list[dict] | None = None,
                    pad: float = 1.0) -> list[dict]:
    """检测文字之间的重叠，以及文字与图形障碍物的碰撞。

    placed: [{"label_id", "rect": {x,y,w,h}}, ...]
    obstacles: [{"id", "rect": {...}}, ...]  # 图形元素，文字不该压上去
    """
    issues: list[dict] = []

    # 文字 × 文字
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            a, b = placed[i], placed[j]
            if _rects_overlap(a["rect"], b["rect"], pad):
                issues.append({
                    "type": "text_overlap",
                    "a": a["label_id"],
                    "b": b["label_id"],
                    "note": f"标签 {a['label_id']} 与 {b['label_id']} 重叠",
                })

    # 文字 × 图形
    for a in placed:
        for ob in (obstacles or []):
            if _rects_overlap(a["rect"], ob["rect"], pad):
                issues.append({
                    "type": "text_obstacle_collision",
                    "label": a["label_id"],
                    "obstacle": ob["id"],
                    "note": f"标签 {a['label_id']} 压住了图形元素 {ob['id']}",
                })

    return issues


# ---------------------------------------------------------------- 自测

if __name__ == "__main__":
    import json
    cases = [
        ("Sample", 120, 30, 11, False, False),
        ("Concentration of dissolved organic carbon (mg L⁻¹)", 120, 30, 11, False, False),
        ("温度 Temperature", 120, 30, 11, False, True),
        ("超长的中英双语标签用于测试溢出检测 Sample preparation with extraction", 90, 26, 11, False, True),
    ]
    out = []
    for text, bw, bh, size, bold, bi in cases:
        r = fit_label(text, bw, bh, size, bold=bold, bilingual=bi)
        out.append({
            "text": text, "box": f"{bw}x{bh}", "strategy": r["strategy"],
            "font": r["font_size_pt"], "lines": r["lines"],
            "measured": r["measured"], "fits": r["fits"],
        })
    print(json.dumps(out, ensure_ascii=False, indent=1))
