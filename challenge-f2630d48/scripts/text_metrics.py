#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""text_metrics.py — 文字宽度测量。

排版要"不拥挤、不遮挡"，前提是能算出文字实际占多宽。本模块提供两级测量：

  1. 精确级（有 matplotlib 时）：用 matplotlib 的字体管理器取真实字体度量，
     通过 TextPath 计算字符串的墨迹宽度。这是真实测量，不是估算。
  2. 估算级（无 matplotlib 时）：用 Helvetica/Arial 的公开 advance width 表
     按字符查表累加。误差约 ±3%，对于"会不会超出框"这类判断足够了。

CJK 字符按 1.0 em 处理（全角），这也是真实排版里的通行规则。

对外接口：
    measure(text, font_size_pt, bold=False) -> 宽度（单位同 font_size_pt，通常是 pt）
    measure_em(text, bold=False)            -> 宽度（单位 em，与字号无关）
"""
from __future__ import annotations

import sys

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# ---------------------------------------------------------------- 精确测量

_MPL_READY = None
_MPL_ERROR = ""


def _try_matplotlib():
    """尝试加载 matplotlib。返回 (可用, 错误信息)。"""
    global _MPL_READY, _MPL_ERROR
    if _MPL_READY is not None:
        return _MPL_READY, _MPL_ERROR
    try:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.textpath import TextPath
        from matplotlib.font_manager import FontProperties
        _MPL_READY = True
    except Exception as exc:  # noqa: BLE001
        _MPL_READY = False
        _MPL_ERROR = f"{type(exc).__name__}: {exc}"
    return _MPL_READY, _MPL_ERROR


def is_cjk(ch: str) -> bool:
    """是否为 CJK / 全角字符（排版上是全角，宽 1 em）。"""
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF or      # CJK 统一汉字
        0x3400 <= code <= 0x4DBF or      # 扩展 A
        0x3000 <= code <= 0x303F or      # CJK 标点
        0xFF00 <= code <= 0xFFEF or      # 全角形式
        0x3040 <= code <= 0x30FF or      # 日文假名
        0xAC00 <= code <= 0xD7AF or      # 韩文
        0x20000 <= code <= 0x2FA1F       # 扩展 B-F
    )


def _split_runs(text: str) -> list[tuple[bool, str]]:
    """把字符串切成 [(是否CJK, 片段)] 的连续段。"""
    runs: list[tuple[bool, str]] = []
    for ch in text or "":
        c = is_cjk(ch)
        if runs and runs[-1][0] == c:
            runs[-1] = (c, runs[-1][1] + ch)
        else:
            runs.append((c, ch))
    return runs


def measure_exact(text: str, font_size_pt: float = 11.0, bold: bool = False) -> float | None:
    """测量宽度（pt）。不可用返回 None。

    **重要：不能直接对含 CJK 的整串调 TextPath。**
    matplotlib 默认字体 DejaVuSans 不含 CJK 字形，每个汉字会退化成 .notdef
    方框（宽 0.5 em），而真实全角汉字宽 1.0 em——直接用会低估 50%。

    正确做法是分段：
      - 非 CJK 段 → TextPath 精确测量（字体里真的有这些字形）
      - CJK 段   → 按全角 1.0 em × 字号 计算（这是排版通行规则，
                   也与 InDesign/Word 的实际行为一致）
    """
    ok, _ = _try_matplotlib()
    if not ok:
        return None

    total = 0.0
    try:
        from matplotlib.textpath import TextPath
        from matplotlib.font_manager import FontProperties

        fp = FontProperties(weight="bold" if bold else "normal", size=font_size_pt)
        for cjk, run in _split_runs(text):
            if cjk:
                total += len(run) * 1.0 * font_size_pt
            else:
                if not run:
                    continue
                tp = TextPath((0, 0), run, prop=fp, usetex=False)
                bb = tp.get_extents()
                if bb.width > 0:
                    total += float(bb.width)
                else:
                    # 纯空白等无墨迹情形，退回 advance width 估算
                    total += measure_estimated(run, bold) * font_size_pt
        return total
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 估算表
# Helvetica / Arial 的 advance width（单位：1/1000 em）。
# 数据来源：Adobe Helvetica AFM 的公开宽度值（常用可打印 ASCII）。
_HELV_WIDTHS = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667,
    "'": 191, "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333,
    ".": 278, "/": 278, "0": 556, "1": 556, "2": 556, "3": 556, "4": 556,
    "5": 556, "6": 556, "7": 556, "8": 556, "9": 556, ":": 278, ";": 278,
    "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778,
    "H": 722, "I": 278, "J": 500, "K": 667, "L": 556, "M": 833, "N": 722,
    "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722,
    "V": 667, "W": 944, "X": 667, "Y": 667, "Z": 611,
    "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556,
    "h": 556, "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556,
    "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278, "u": 556,
    "v": 500, "w": 722, "x": 500, "y": 500, "z": 500,
    "{": 334, "|": 260, "}": 334, "~": 584,
}

# 特殊字符宽度（相对 Helvetica）
_SPECIAL_WIDTHS = {
    "±": 584, "×": 584, "÷": 584, "°": 400, "µ": 556, "μ": 556,
    "−": 584, "–": 556, "—": 1000, "‘": 222, "’": 222, "“": 333, "”": 333,
    "…": 1000, "≈": 549, "≤": 549, "≥": 549, "≠": 549, "∞": 1000,
    "α": 600, "β": 600, "γ": 600, "δ": 600, "ε": 600, "θ": 600,
    "λ": 600, "μ": 600, "π": 600, "σ": 600, "τ": 600, "φ": 600,
    "ω": 600, "Δ": 600, "Σ": 600, "Ω": 600, "√": 549, "∑": 600,
    "→": 1000, "←": 1000, "↑": 1000, "↓": 1000, "·": 278, "•": 350,
    "\u00a0": 278,  # 不换行空格
    "\u2009": 200,  # thin space
    "\u202f": 200,  # narrow no-break space
}


def _char_width_em(ch: str, bold: bool = False) -> float:
    """单个字符的宽度（em）。"""
    code = ord(ch)
    # CJK / 全角
    if (0x4E00 <= code <= 0x9FFF or      # CJK 统一汉字
            0x3400 <= code <= 0x4DBF or      # 扩展 A
            0x3000 <= code <= 0x303F or      # CJK 标点
            0xFF00 <= code <= 0xFFEF or      # 全角形式
            0x3040 <= code <= 0x30FF or      # 日文假名
            0xAC00 <= code <= 0xD7AF):       # 韩文
        return 1.0
    if ch in _SPECIAL_WIDTHS:
        w = _SPECIAL_WIDTHS[ch] / 1000.0
    else:
        w = _HELV_WIDTHS.get(ch, 556) / 1000.0
    # 粗体略宽
    return w * 1.03 if bold else w


def measure_estimated(text: str, bold: bool = False) -> float:
    """估算宽度（em）。"""
    return sum(_char_width_em(ch, bold) for ch in (text or ""))


# ---------------------------------------------------------------- 对外接口

def measure(text: str, font_size_pt: float = 11.0, bold: bool = False) -> dict:
    """测量文字宽度。

    返回 {"width_pt": float, "width_em": float, "method": "exact"|"estimated"}
    """
    text = text or ""
    em = measure_estimated(text, bold)
    exact = measure_exact(text, font_size_pt, bold)
    if exact is not None:
        return {
            "width_pt": round(exact, 3),
            "width_em": round(em, 4),
            "method": "exact",
            "n_chars": len(text),
        }
    return {
        "width_pt": round(em * font_size_pt, 3),
        "width_em": round(em, 4),
        "method": "estimated",
        "n_chars": len(text),
    }


def measure_em(text: str, bold: bool = False) -> float:
    """宽度（em），与字号无关。"""
    return measure_estimated(text, bold)


def measure_status() -> dict:
    """报告当前测量能力，用于写入 result.json 的 evidence。"""
    ok, err = _try_matplotlib()
    return {
        "backend": "matplotlib-textpath" if ok else "helvetica-width-table",
        "exact": ok,
        "error": err if not ok else "",
        "note": ("使用 matplotlib 真实字体度量" if ok
                 else "matplotlib 不可用，使用 Helvetica advance width 表估算（误差约 ±3%）"),
    }


def line_height(font_size_pt: float, ratio: float = 1.25) -> float:
    """行高。默认 1.25 倍字号是排版通行值。"""
    return font_size_pt * ratio


if __name__ == "__main__":
    import json
    samples = [
        "Sample", "Concentration (µmol L⁻¹)", "温度 Temperature",
        "p < 0.05, n = 30", "Mean ± SD (n = 3)", "图 1 样品处理流程",
    ]
    print(json.dumps({"status": measure_status()}, ensure_ascii=False, indent=1))
    for s in samples:
        m = measure(s, 11.0)
        print(f"  {s!r:38s} {m['width_pt']:8.2f} pt  {m['width_em']:7.3f} em  [{m['method']}]")