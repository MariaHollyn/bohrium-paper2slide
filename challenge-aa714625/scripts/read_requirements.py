#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""read_requirements.py — 技术要求配置的读取、校验与规范化。

平台给的 requirements JSON 字段名可能不完全统一（physical_width vs width_inch 等），
本模块把各种写法归一到内部分层结构，并标注每个字段是「必需」「可选」还是「未提供」。

用法：
    python scripts/read_requirements.py --req req.json
    python scripts/read_requirements.py --req req.json --out normalized.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# 单位换算到英寸
UNIT_TO_INCH = {
    "in": 1.0, "inch": 1.0, "inches": 1.0, '"': 1.0,
    "cm": 1.0 / 2.54,
    "mm": 1.0 / 25.4,
    "pt": 1.0 / 72.0, "point": 1.0 / 72.0, "points": 1.0 / 72.0,
    "px": None,  # 需要 dpi 才能换算
}

# 格式别名
FORMAT_ALIASES = {
    "tif": "tiff", "tiff": "tiff",
    "pdf": "pdf",
    "eps": "eps", "ps": "eps",
    "png": "png", "jpg": "jpeg", "jpeg": "jpeg", "svg": "svg",
}


class Req:
    """规范化后的技术要求。

    每个字段的取值形态：
        {"value": <规范化后的值>, "source": <原始字段名或 "default">, "provided": bool}
    """

    def __init__(self) -> None:
        self.fields: dict[str, dict] = {}
        self.warnings: list[str] = []
        self.raw: dict = {}

    def set(self, key: str, value, source: str, provided: bool = True) -> None:
        self.fields[key] = {"value": value, "source": source, "provided": provided}

    def get(self, key: str, default=None):
        f = self.fields.get(key)
        return f["value"] if f else default

    def provided(self, key: str) -> bool:
        f = self.fields.get(key)
        return bool(f and f["provided"])

    def to_dict(self) -> dict:
        return {
            "fields": self.fields,
            "warnings": self.warnings,
            "raw": self.raw,
            "provided_keys": sorted(k for k, v in self.fields.items() if v["provided"]),
        }


def _first(d: dict, *names, default=None):
    """按顺序找第一个存在的键，返回 (值, 键名)。"""
    for n in names:
        if n in d and d[n] is not None:
            return d[n], n
    return default, None


def _to_inch(value, unit: str | None) -> tuple[float | None, str]:
    """把带单位的值换算成英寸。返回 (英寸, 说明)。"""
    if value is None:
        return None, "无值"
    unit = (unit or "in").strip().lower()
    factor = UNIT_TO_INCH.get(unit)
    if factor is None:
        if unit == "px":
            return None, "像素单位需 dpi 才能换算，已记录但无法直接得到物理尺寸"
        return None, f"未知单位：{unit}"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None, f"数值不可解析：{value!r}"
    if v <= 0:
        return None, f"物理尺寸必须为正：{v}"
    return v * factor, f"{v} {unit} = {v * factor:.4f} in"


def parse_requirements(data: dict) -> Req:
    """把原始 requirements 解析为规范化结构。"""
    req = Req()
    req.raw = data

    # ---- 目标文件 ----
    file_name, src = _first(data, "file_name", "fileName", "filename", "output_name",
                            "outputName", "name")
    if file_name:
        req.set("file_name", str(file_name).strip(), src, provided=True)
        ext = Path(str(file_name)).suffix.lower().lstrip(".")
        if ext:
            req.set("format_from_filename", FORMAT_ALIASES.get(ext, ext),
                    f"{src} 的扩展名", provided=True)
    else:
        req.set("file_name", None, "default", provided=False)
        req.warnings.append("要求未给出 file_name：无法确定输出文件名，将使用 artwork.<format>")

    fmt, src = _first(data, "format", "file_format", "fileFormat", "target_format",
                      "targetFormat", "export_format")
    if fmt:
        f = str(fmt).strip().lower().lstrip(".")
        req.set("format", FORMAT_ALIASES.get(f, f), src, provided=True)
    elif req.get("format_from_filename"):
        req.set("format", req.get("format_from_filename"),
                "由 file_name 扩展名推导", provided=True)
        req.warnings.append("要求未给 format，已从 file_name 扩展名推导。")
    else:
        req.set("format", None, "default", provided=False)
        req.warnings.append("要求未给出导出格式，无法确定目标格式。")

    # ---- 物理尺寸 ----
    w, wsrc = _first(data, "physical_width", "physicalWidth", "width_inch", "width_inches",
                     "width_in", "width", "fig_width", "figure_width")
    h, hsrc = _first(data, "physical_height", "physicalHeight", "height_inch", "height_inches",
                     "height_in", "height", "fig_height", "figure_height")
    unit, usrc = _first(data, "unit", "size_unit", "sizeUnit", "dimension_unit",
                        "dimensionUnit", default="in")
    req.set("size_unit", str(unit).lower() if unit else "in",
            usrc or "default", provided=bool(usrc))

    if w is not None:
        inch, note = _to_inch(w, unit)
        req.set("width_inch", inch, wsrc, provided=inch is not None)
        if inch is None:
            req.warnings.append(f"宽度无法换算为英寸：{note}")
    else:
        req.set("width_inch", None, "default", provided=False)

    if h is not None:
        inch, note = _to_inch(h, unit)
        req.set("height_inch", inch, hsrc, provided=inch is not None)
        if inch is None:
            req.warnings.append(f"高度无法换算为英寸：{note}")
    else:
        req.set("height_inch", None, "default", provided=False)

    # ---- 分辨率 ----
    dpi, dsrc = _first(data, "dpi", "resolution", "resolution_dpi", "resolutionDpi",
                       "ppi", "density")
    if dpi is not None:
        try:
            dpi_v = int(float(dpi))
            req.set("dpi", dpi_v, dsrc, provided=True)
        except (TypeError, ValueError):
            req.set("dpi", None, dsrc, provided=False)
            req.warnings.append(f"dpi 不可解析：{dpi!r}")
    else:
        req.set("dpi", None, "default", provided=False)

    # ---- 颜色模式 ----
    cm, csrc = _first(data, "color_mode", "colorMode", "colorspace", "color_space",
                      "colorSpace", "mode", "colour_mode")
    if cm:
        v = str(cm).strip().upper()
        norm = {"RGB": "RGB", "RGBA": "RGBA", "CMYK": "CMYK", "GRAY": "L",
                "GREY": "L", "L": "L", "GRAYSCALE": "L", "1": "1", "BINARY": "1"}.get(v, v)
        req.set("color_mode", norm, csrc, provided=True)
    else:
        req.set("color_mode", None, "default", provided=False)

    # ---- 压缩 ----
    comp, compsrc = _first(data, "compression", "compress", "compression_type",
                           "compressionType")
    if comp:
        v = str(comp).strip().lower()
        norm = {
            "none": "none", "uncompressed": "none", "raw": "none",
            "lzw": "lzw",
            "deflate": "deflate", "zip": "deflate", "adobe_deflate": "deflate",
            "packbits": "packbits", "pack_bits": "packbits",
            "jpeg": "jpeg", "jpg": "jpeg",
            "tiff_deflate": "deflate", "tiff_lzw": "lzw",
        }.get(v, v)
        req.set("compression", norm, compsrc, provided=True)
    else:
        req.set("compression", None, "default", provided=False)

    # ---- 字体 ----
    font_family, fsrc = _first(data, "font_family", "fontFamily", "font", "fonts")
    if font_family:
        if isinstance(font_family, list):
            req.set("font_family", [str(x) for x in font_family], fsrc, provided=True)
        else:
            req.set("font_family", [x.strip() for x in str(font_family).split(",") if x.strip()],
                    fsrc, provided=True)
    else:
        req.set("font_family", None, "default", provided=False)

    embed, esrc = _first(data, "embed_fonts", "embedFonts", "font_embedded",
                         "fontEmbedded", "font_embed")
    if embed is not None:
        if isinstance(embed, str):
            v = embed.strip().lower() in {"true", "yes", "1", "required", "embed"}
        else:
            v = bool(embed)
        req.set("embed_fonts", v, esrc, provided=True)
    else:
        req.set("embed_fonts", None, "default", provided=False)

    # ---- 透明度 ----
    alpha, asrc = _first(data, "transparency", "alpha", "transparent", "allow_transparency",
                         "allowTransparency")
    if alpha is not None:
        if isinstance(alpha, str):
            low = alpha.strip().lower()
            if low in {"true", "yes", "1", "required", "allow"}:
                req.set("transparency", True, asrc, provided=True)
            elif low in {"false", "no", "0", "forbidden", "none", "not_allowed"}:
                req.set("transparency", False, asrc, provided=True)
            else:
                req.set("transparency", True, asrc, provided=True)
                req.warnings.append(f"transparency 取值 '{alpha}' 未识别，按允许处理。")
        else:
            req.set("transparency", bool(alpha), asrc, provided=True)
    else:
        req.set("transparency", None, "default", provided=False)

    # ---- 线宽 ----
    lw, lwsrc = _first(data, "line_width", "lineWidth", "linewidth", "min_line_width",
                       "line_width_pt")
    if lw is not None:
        try:
            req.set("line_width_pt", float(lw), lwsrc, provided=True)
        except (TypeError, ValueError):
            req.set("line_width_pt", None, lwsrc, provided=False)
            req.warnings.append(f"line_width 不可解析：{lw!r}")
    else:
        req.set("line_width_pt", None, "default", provided=False)

    # ---- 文件大小限制 ----
    max_size, mssrc = _first(data, "max_file_size", "maxFileSize", "max_size",
                             "file_size_limit", "fileSizeLimit", "max_size_mb")
    if max_size is not None:
        mb, note = _parse_size(max_size, mssrc)
        req.set("max_file_size_mb", mb, mssrc, provided=mb is not None)
        if mb is None:
            req.warnings.append(f"文件大小限制无法解析：{note}")
    else:
        req.set("max_file_size_mb", None, "default", provided=False)

    # ---- 其他可选要求 ----
    bbox, bsrc = _first(data, "tight_bbox", "tightBbox", "tight_layout", "tightLayout")
    if bbox is not None:
        req.set("tight_bbox", bool(bbox), bsrc, provided=True)
    else:
        req.set("tight_bbox", None, "default", provided=False)

    margin, mgsrc = _first(data, "margin", "margins", "padding", "bbox_inches_pad")
    if margin is not None:
        try:
            req.set("margin_inch", float(margin), mgsrc, provided=True)
        except (TypeError, ValueError):
            req.set("margin_inch", None, mgsrc, provided=False)
    else:
        req.set("margin_inch", None, "default", provided=False)

    return req


def _parse_size(value, src_name: str | None) -> tuple[float | None, str]:
    """解析文件大小限制，返回 MB。"""
    if isinstance(value, (int, float)):
        v = float(value)
        # 依据字段名判断单位
        if src_name and "mb" in src_name.lower():
            return v, f"{v} MB"
        if src_name and ("kb" in src_name.lower()):
            return v / 1024.0, f"{v} KB"
        # 裸数字：默认按 MB
        if v > 1024 * 1024:
            return v / (1024 ** 2), f"{v} bytes"
        return v, f"{v}（按 MB 解释）"
    text = str(value).strip().lower()
    mult = 1.0
    for suf, m in (("gb", 1024.0), ("mb", 1.0), ("kb", 1.0 / 1024), ("b", 1.0 / 1024 ** 2)):
        if text.endswith(suf):
            text = text[: -len(suf)].strip()
            mult = m
            break
    try:
        return float(text) * mult, f"{value} = {float(text) * mult:.3f} MB"
    except ValueError:
        return None, f"不可解析：{value!r}"


REQUIRED_KEYS = ["format", "file_name"]


def validate(req: Req) -> dict:
    """校验：必需字段是否齐全、取值是否在支持范围。"""
    issues = []
    for k in REQUIRED_KEYS:
        if not req.get(k):
            issues.append(f"缺少必需字段：{k}")

    fmt = req.get("format")
    supported = {"tiff", "pdf", "eps", "png"}
    if fmt and fmt not in supported:
        issues.append(f"目标格式 {fmt} 不在本 Skill 支持范围 {sorted(supported)}")

    dpi = req.get("dpi")
    if dpi is not None and (dpi < 72 or dpi > 4800):
        issues.append(f"dpi={dpi} 超出常见范围 [72, 4800]，请确认要求是否合理")

    cm = req.get("color_mode")
    if cm and cm not in {"RGB", "RGBA", "CMYK", "L", "1"}:
        issues.append(f"颜色模式 {cm} 不在支持范围 [RGB, RGBA, CMYK, L, 1]")

    comp = req.get("compression")
    if comp and comp not in {"none", "lzw", "deflate", "packbits", "jpeg"}:
        issues.append(f"压缩方式 {comp} 不在支持范围 [none, lzw, deflate, packbits, jpeg]")

    # 矢量格式不需要 dpi（但若要求了 dpi，说明可能是栅格化要求）
    if fmt in {"pdf", "eps"} and dpi is not None:
        issues.append(
            f"目标格式 {fmt} 是矢量格式，dpi 对其无意义；若确实要求 dpi，"
            f"说明该文档需内嵌位图或栅格化——本 Skill 会如实记录为「不适用」而非装作满足。")

    return {"ok": not issues, "issues": issues}


def main() -> int:
    ap = argparse.ArgumentParser(prog="read_requirements.py", description="技术要求规范化")
    ap.add_argument("--req", required=True, help="requirements JSON 路径")
    ap.add_argument("--out", help="输出规范化结果路径")
    args = ap.parse_args()

    raw_text = Path(args.req).read_text(encoding="utf-8-sig")
    data = json.loads(raw_text)

    req = parse_requirements(data)
    val = validate(req)

    payload = {
        "normalized": req.to_dict(),
        "validation": val,
        "summary": {
            k: req.get(k) for k in
            ("file_name", "format", "width_inch", "height_inch", "dpi",
             "color_mode", "compression", "embed_fonts", "transparency",
             "line_width_pt", "max_file_size_mb")
        },
    }
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if val["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())