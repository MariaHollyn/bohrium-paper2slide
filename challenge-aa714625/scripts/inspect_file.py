#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""inspect_file.py — 对真实生成的文件做属性实测。

这是本 Skill 的核心：所有 preflight 数值必须来自**实际读取文件**，
不得凭 requirements 推测、不得凭 matplotlib 导出参数声称。

检查能力（按格式）：

TIFF（用 Pillow 读）:
  - 能否打开、能否解码（verify + load）
  - 像素尺寸、dpi、颜色模式、位深
  - 压缩方式
  - 物理尺寸 = pixels / dpi
  - 位图内容非空（不是纯白/纯黑）

PDF（用 pypdf 读）:
  - 能否解析
  - 页数、页面物理尺寸（MediaBox）
  - 字体是否嵌入（逐个字体检查 /FontFile /FontFile2 /FontFile3）
  - 是否含矢量路径（统计 content stream 中的路径操作符）
  - 是否含位图（统计 /Image XObject）
  - 透明度使用（/ExtGState 的 /CA /ca）

EPS（纯文本解析）:
  - 能否解析头部（%!PS-Adobe）
  - BoundingBox 声明
  - 物理尺寸（来自 BoundingBox）
  - 是否含字体嵌入（/FontFile）
  - 是否含位图（colorimage / image 操作符）
  - 是否声明 CMYK（setcmykcolor）或 RGB（setrgbcolor）

用法：
    python scripts/inspect_file.py --file out/fig.tiff --req req.json
    python scripts/inspect_file.py --file out/fig.pdf --req req.json --out preflight_raw.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EPS_UNIT_TO_PT = {
    "in": 72.0, "inch": 72.0, "inches": 72.0,
    "cm": 72.0 / 2.54, "mm": 72.0 / 25.4, "pt": 1.0,
}

DPI_EPS = 72.0  # PostScript 默认坐标单位是 1/72 英寸

TIFF_COMPRESSION_NAMES = {
    1: "none", 2: "ccitt_rle", 3: "ccitt_group3", 4: "ccitt_group4",
    5: "lzw", 6: "jpeg_old", 7: "jpeg", 8: "deflate", 9: "packbits",
    32773: "packbits", 32946: "deflate", 34712: "jpeg2000", 50000: "zstd",
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ TIFF

def inspect_tiff(path: Path) -> dict:
    out: dict = {"format": "tiff", "readable": False, "errors": []}
    try:
        from PIL import Image
    except ImportError:
        out["errors"].append("Pillow 不可用，无法实测 TIFF 属性")
        return out

    try:
        with Image.open(path) as im:
            out["readable"] = True
            out["pixel_width"] = int(im.width)
            out["pixel_height"] = int(im.height)
            out["color_mode_pil"] = im.mode

            # 颜色模式归一
            mode_map = {"RGB": "RGB", "RGBA": "RGBA", "L": "L", "1": "1",
                        "CMYK": "CMYK", "P": "RGB", "LA": "L", "I;16": "L"}
            base_mode = im.mode.split(";")[0]
            out["color_mode"] = mode_map.get(base_mode, base_mode)
            out["has_alpha_channel"] = im.mode in {"RGBA", "LA", "PA"}
            out["bit_depth"] = _bit_depth(im)

            # dpi
            dpi = im.info.get("dpi")
            if dpi and isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
                try:
                    dx, dy = float(dpi[0]), float(dpi[1])
                    out["dpi_x"] = round(dx, 3)
                    out["dpi_y"] = round(dy, 3)
                    out["dpi"] = round((dx + dy) / 2.0, 3)
                    if abs(dx - dy) > 0.5:
                        out["errors"].append(f"x/y 分辨率不一致：{dx} vs {dy}")
                except (TypeError, ValueError):
                    out["dpi"] = None
                    out["errors"].append(f"dpi 标签不可解析：{dpi!r}")
            else:
                out["dpi"] = None
                out["errors"].append("文件中无 dpi 标签（或标签缺失），无法确认物理分辨率")

            # 物理尺寸
            if out.get("dpi"):
                out["physical_width_inch"] = round(out["pixel_width"] / out["dpi"], 4)
                out["physical_height_inch"] = round(out["pixel_height"] / out["dpi"], 4)
            else:
                out["physical_width_inch"] = None
                out["physical_height_inch"] = None

            # 压缩
            comp_id = im.info.get("compression")
            if comp_id is not None:
                out["compression_raw_tag"] = comp_id
                name = TIFF_COMPRESSION_NAMES.get(comp_id)
                if name:
                    out["compression"] = name
                else:
                    # Pillow 有时直接返回字符串（如 "tiff_lzw" / "tiff_adobe_deflate"）
                    s = str(comp_id).strip().lower()
                    s = s.removeprefix("tiff_").removeprefix("tiff-")
                    alias = {
                        "lzw": "lzw",
                        "adobe_deflate": "deflate", "deflate": "deflate",
                        "packbits": "packbits", "jpeg": "jpeg",
                        "raw": "none", "none": "none", "uncompressed": "none",
                    }.get(s, s)
                    out["compression"] = alias
            else:
                out["compression"] = None

            # 验证可完整解码
            try:
                im.load()
                out["decodable"] = True
            except Exception as exc:  # noqa: BLE001
                out["decodable"] = False
                out["errors"].append(f"像素数据解码失败：{exc}")

            # 内容非空检查（转灰度后看极值与方差）
            try:
                probe = im.convert("L")
                probe.thumbnail((256, 256))
                px = list(probe.getdata())
                if px:
                    mn, mx = min(px), max(px)
                    mean = sum(px) / len(px)
                    var = sum((p - mean) ** 2 for p in px) / len(px)
                    out["pixel_min"] = int(mn)
                    out["pixel_max"] = int(mx)
                    out["pixel_mean"] = round(mean, 2)
                    out["pixel_std"] = round(math.sqrt(var), 2)
                    out["content_nonempty"] = (mx - mn) > 2
                    if not out["content_nonempty"]:
                        out["errors"].append(
                            f"图像内容几乎为纯色（min={mn} max={mx}），可能导出为空图或文字全丢失")
                else:
                    out["content_nonempty"] = False
                    out["errors"].append("图像无像素数据")
            except Exception as exc:  # noqa: BLE001
                out["content_nonempty"] = None
                out["errors"].append(f"内容非空检查失败：{exc}")

            # TIFF 页数（多页 TIFF）
            try:
                out["n_frames"] = int(getattr(im, "n_frames", 1))
            except Exception:  # noqa: BLE001
                out["n_frames"] = 1

            # 透明通道是否真的含非全不透明像素
            if out.get("has_alpha_channel"):
                try:
                    a = im.convert("RGBA").getchannel("A")
                    a.thumbnail((128, 128))
                    vals = list(a.getdata())
                    out["alpha_min"] = int(min(vals)) if vals else None
                    out["alpha_actually_used"] = bool(vals) and min(vals) < 255
                except Exception:  # noqa: BLE001
                    pass

    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"TIFF 打开失败：{exc}")

    return out


def _bit_depth(im) -> int | None:
    """推断位深。"""
    try:
        mode = im.mode
        if mode == "1":
            return 1
        if mode in {"L", "P"}:
            return 8
        if mode == "RGB":
            return 8
        if mode == "RGBA":
            return 8
        if mode == "CMYK":
            return 8
        if mode.startswith("I;16"):
            return 16
        if mode == "I":
            return 32
        if mode == "F":
            return 32
        # 从 tag 读
        tags = getattr(im, "tag_v2", None)
        if tags is not None:
            bps = tags.get(258)  # BitsPerSample
            if bps:
                return int(bps[0]) if not isinstance(bps, (list, tuple)) else int(bps[0])
    except Exception:  # noqa: BLE001
        pass
    return None


# ------------------------------------------------------------------ PDF

def _read_content_stream(page, indirect_cls) -> bytes:
    """从页面 /Contents 直接读出解码后的内容流字节。

    不用 page.get_contents()：pypdf 的实现有副作用，重复调用会释放流对象，
    导致后续 get_data() 返回 None。这里自己处理单个流与流数组两种情况。
    """
    obj = page.get("/Contents")
    if obj is None:
        return b""

    def _decode(one) -> bytes:
        if one is None:
            return b""
        try:
            if hasattr(one, "get_object"):
                one = one.get_object()
        except Exception:  # noqa: BLE001
            pass
        try:
            data = one.get_data()
        except Exception:  # noqa: BLE001
            return b""
        return data or b""

    # 间接引用
    if isinstance(obj, indirect_cls):
        try:
            target = obj.get_object()
        except Exception:  # noqa: BLE001
            target = obj
    else:
        target = obj

    # 数组型（多段内容流）
    try:
        items = list(target) if hasattr(target, "__iter__") and not isinstance(
            target, (bytes, bytearray, str)) else None
    except Exception:  # noqa: BLE001
        items = None

    if items is not None and hasattr(target, "get_object") is False:
        return b"\n".join(_decode(it) for it in items)
    return _decode(target)


def inspect_pdf(path: Path) -> dict:
    out: dict = {"format": "pdf", "readable": False, "errors": []}
    try:
        from pypdf import PdfReader
        from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject
    except ImportError:
        out["errors"].append("pypdf 不可用，无法实测 PDF 属性")
        return out

    try:
        reader = PdfReader(str(path))
        out["readable"] = True
        out["n_pages"] = len(reader.pages)

        if len(reader.pages) == 0:
            out["errors"].append("PDF 无页面")
            return out

        page = reader.pages[0]
        box = page.mediabox
        try:
            w_pt = float(box.width)
            h_pt = float(box.height)
            out["media_box_pt"] = [round(w_pt, 2), round(h_pt, 2)]
            out["physical_width_inch"] = round(w_pt / 72.0, 4)
            out["physical_height_inch"] = round(h_pt / 72.0, 4)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"MediaBox 读取失败：{exc}")

        # ---- 字体嵌入检查 ----
        fonts_info = []
        embedded_count = 0
        font_count = 0
        try:
            resources = page.get("/Resources")
            if resources:
                resources = resources.get_object()
                font_dict = resources.get("/Font")
                if font_dict:
                    font_dict = font_dict.get_object()
                    for fname, fref in font_dict.items():
                        font_count += 1
                        fobj = fref.get_object() if isinstance(fref, IndirectObject) else fref
                        base_font = str(fobj.get("/BaseFont", fname))
                        subtype = str(fobj.get("/Subtype", ""))
                        embedded = False
                        desc = None
                        # Type0 (CID) 字体：看 DescendantFonts 里的 FontDescriptor
                        if "/DescendantFonts" in fobj:
                            try:
                                descs = fobj["/DescendantFonts"].get_object()
                                if len(descs) > 0:
                                    d = descs[0].get_object()
                                    desc = d.get("/FontDescriptor")
                            except Exception:  # noqa: BLE001
                                pass
                        if desc is None:
                            desc = fobj.get("/FontDescriptor")
                        if desc is not None:
                            try:
                                desc = desc.get_object() if isinstance(desc, IndirectObject) else desc
                                for key in ("/FontFile", "/FontFile2", "/FontFile3"):
                                    if key in desc:
                                        embedded = True
                                        break
                            except Exception:  # noqa: BLE001
                                pass
                        if embedded:
                            embedded_count += 1
                        fonts_info.append({
                            "name": base_font,
                            "subtype": subtype,
                            "embedded": embedded,
                        })
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"字体资源解析失败：{exc}")

        out["n_fonts"] = font_count
        out["n_fonts_embedded"] = embedded_count
        out["fonts"] = fonts_info
        out["fonts_all_embedded"] = (font_count > 0 and embedded_count == font_count)

        # ---- 内容流：矢量路径 / 位图 / 透明度 ----
        try:
            # 注意：pypdf 的 page.get_contents() 有状态，重复调用后流对象会被释放
            # （第二次 get_data() 返回 None）。这里统一走 /Contents 直读，
            # 并对数组型 /Contents 做拼接，避免依赖有状态的辅助方法。
            raw = _read_content_stream(page, IndirectObject)
            out["content_stream_bytes"] = len(raw)
            text = raw.decode("latin-1", errors="replace")

            # 矢量路径操作符。
            # PDF 内容流是「每行一个操作符」还是「算子后跟参数」都可能，所以不能
            # 用行首/行尾锚定。用算子集合直接数 token 出现次数更稳。
            path_draw_ops = len(re.findall(
                r"(?:^|[\s>\]\)])(?:m|l|c|v|y|h)(?=[\s]|$)", text, re.MULTILINE))
            path_paint_ops = len(re.findall(
                r"(?:^|[\s>\]\)])(?:S|s|f|F|f\*|B|B\*|b|b\*|n)(?=[\s]|$)",
                text, re.MULTILINE))
            path_ops = path_draw_ops + path_paint_ops
            out["vector_path_ops"] = path_ops
            out["vector_construct_ops"] = path_draw_ops
            out["vector_paint_ops"] = path_paint_ops
            out["has_vector_graphics"] = path_ops > 0

            # 文本绘制操作符（TJ/Tj 是绘制，Td/TD/Tm/T* 是定位）
            text_draw_ops = len(re.findall(r"(?:^|[\s>\]\)])(?:TJ|Tj)(?=[\s]|$)",
                                           text, re.MULTILINE))
            text_pos_ops = len(re.findall(r"(?:^|[\s>\]\)])(?:Td|TD|Tm|T\*)(?=[\s]|$)",
                                          text, re.MULTILINE))
            out["text_ops"] = text_draw_ops
            out["text_position_ops"] = text_pos_ops
            out["has_text"] = text_draw_ops > 0

            # 位图 XObject
            img_count = 0
            try:
                res2 = page.get("/Resources")
                if res2:
                    res2 = res2.get_object()
                    xobj = res2.get("/XObject")
                    if xobj:
                        xobj = xobj.get_object()
                        for _, v in xobj.items():
                            vv = v.get_object() if isinstance(v, IndirectObject) else v
                            if str(vv.get("/Subtype", "")) == "/Image":
                                img_count += 1
                                try:
                                    out.setdefault("embedded_images", []).append({
                                        "width": int(vv.get("/Width", 0)),
                                        "height": int(vv.get("/Height", 0)),
                                        "filter": str(vv.get("/Filter", "")),
                                    })
                                except Exception:  # noqa: BLE001
                                    pass
            except Exception:  # noqa: BLE001
                pass
            out["n_embedded_images"] = img_count

            # 透明度（ExtGState 的 /CA /ca）
            alpha_used = False
            try:
                res3 = page.get("/Resources")
                if res3:
                    res3 = res3.get_object()
                    egs = res3.get("/ExtGState")
                    if egs:
                        egs = egs.get_object()
                        for _, v in egs.items():
                            vv = v.get_object() if isinstance(v, IndirectObject) else v
                            if "/CA" in vv or "/ca" in vv:
                                alpha_used = True
                                try:
                                    ca = float(vv.get("/CA", 1))
                                    if ca < 1:
                                        alpha_used = True
                                except Exception:  # noqa: BLE001
                                    pass
            except Exception:  # noqa: BLE001
                pass
            out["transparency_used"] = alpha_used
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"内容流解析失败：{exc}")

    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"PDF 解析失败：{exc}")

    return out


# ------------------------------------------------------------------ EPS

def inspect_eps(path: Path) -> dict:
    out: dict = {"format": "eps", "readable": False, "errors": []}
    try:
        raw = path.read_bytes()
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"EPS 读取失败：{exc}")
        return out

    # EPS 是 PostScript 文本，允许 latin-1 解码
    try:
        text = raw.decode("latin-1", errors="replace")
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"EPS 文本解码失败：{exc}")
        return out

    out["file_bytes"] = len(raw)

    if not text.lstrip().startswith("%!PS"):
        out["errors"].append("文件不以 %!PS 开头，可能不是合法 PostScript/EPS")
        return out

    out["readable"] = True
    out["ps_magic"] = text[:16].strip()
    out["is_eps"] = "%!PS-Adobe" in text[:200]
    if not out["is_eps"]:
        out["errors"].append("缺少 %!PS-Adobe 头，不符合 EPS 规范要求")

    # BoundingBox
    m = re.search(r"^%%BoundingBox:\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*$",
                  text, re.MULTILINE)
    if m:
        x0, y0, x1, y1 = (int(g) for g in m.groups())
        w_pt = x1 - x0
        h_pt = y1 - y0
        out["bounding_box"] = [x0, y0, x1, y1]
        out["physical_width_inch"] = round(w_pt / DPI_EPS, 4)
        out["physical_height_inch"] = round(h_pt / DPI_EPS, 4)
        if w_pt <= 0 or h_pt <= 0:
            out["errors"].append(f"BoundingBox 尺寸非正：{w_pt}x{h_pt}")
    else:
        # 试试 HiResBoundingBox
        m2 = re.search(r"^%%HiResBoundingBox:\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)",
                       text, re.MULTILINE)
        if m2:
            x0, y0, x1, y1 = (float(g) for g in m2.groups())
            out["hires_bounding_box"] = [x0, y0, x1, y1]
            out["physical_width_inch"] = round((x1 - x0) / DPI_EPS, 4)
            out["physical_height_inch"] = round((y1 - y0) / DPI_EPS, 4)
        else:
            out["errors"].append("EPS 无 %%BoundingBox 声明，无法确认物理尺寸")

    # 版本
    mv = re.search(r"^%%Version:\s*(\S+)", text, re.MULTILINE)
    if mv:
        out["eps_version"] = mv.group(1)

    # 能否被 Ghostscript 解析（不调用外部程序，只做结构粗查）
    out["has_showpage"] = "showpage" in text
    if not out["has_showpage"]:
        out["errors"].append("EPS 中无 showpage，可能渲染不完整")

    # 字体嵌入
    #
    # PostScript/EPS 的字体嵌入有多种形式，不能只看 /FontFile：
    #   /FontFile, /FontFile2, /FontFile3  → Type1 / TrueType / CFF 嵌入
    #   /FontType 3                        → Type 3 字体，字形以 PostScript procedure 内联
    #                                        定义（matplotlib EPS 后端就是这么做的，
    #                                        属于完全内嵌，不依赖外部字体文件）
    #   /FontType 42                       → 内嵌 TrueType
    #   /FontType 1 + /FontFile            → 内嵌 Type1
    # 只有「仅用 findfont 按名字引用、无任何 FontFile/FontType 定义」才是未嵌入。
    font_files = len(re.findall(r"/FontFile[23]?\b", text))
    font_decls = len(re.findall(r"/(?:FontType|FontName)\b", text))
    type3_count = len(re.findall(r"/FontType\s+3\b", text))
    type42_count = len(re.findall(r"/FontType\s+42\b", text))
    fontname_defs = len(re.findall(r"/FontName\s+/[\w.\-]+\s+def", text))
    # 资源字体注释块（matplotlib 输出 Type3 时的标志）
    resource_font_blocks = len(re.findall(r"%!PS-Adobe-3\.0\s+Resource-Font", text))
    # 纯引用的 findfont（无嵌入定义时才是问题）
    findfont_uses = len(re.findall(r"\b[\w.\-]+\s+findfont\b", text))

    embedded_forms = []
    if font_files > 0:
        embedded_forms.append(f"/FontFile* ×{font_files}")
    if type3_count > 0:
        embedded_forms.append(f"/FontType 3 ×{type3_count}（字形内联）")
    if type42_count > 0:
        embedded_forms.append(f"/FontType 42 ×{type42_count}（内嵌 TrueType）")
    if resource_font_blocks > 0:
        embedded_forms.append(f"Resource-Font 块 ×{resource_font_blocks}")

    out["n_font_embedded_refs"] = font_files + type3_count + type42_count
    out["n_font_decls"] = font_decls
    out["n_fontname_defs"] = fontname_defs
    out["n_type3_fonts"] = type3_count
    out["n_type42_fonts"] = type42_count
    out["n_resource_font_blocks"] = resource_font_blocks
    out["n_findfont_uses"] = findfont_uses
    out["font_embed_forms"] = embedded_forms

    if font_decls == 0:
        out["fonts_all_embedded"] = True  # 无字体（纯路径化）
        out["font_embedding_note"] = "EPS 中无字体声明，文字可能已转为路径（或图中无文字）"
    elif embedded_forms:
        out["fonts_all_embedded"] = True
        out["font_embedding_note"] = (
            "EPS 以以下形式内嵌字体：" + "；".join(embedded_forms) +
            "。这些形式都把字形数据写进了文件本身，不依赖宿主系统字体。")
    else:
        out["fonts_all_embedded"] = False
        out["font_embedding_note"] = (
            f"EPS 有 {font_decls} 处字体引用、{findfont_uses} 处 findfont，"
            f"但未发现任何 /FontFile、/FontType 3/42 或 Resource-Font 定义——"
            f"字体很可能未嵌入，在其他机器上渲染时可能被替换或丢字。")
        out["errors"].append(out["font_embedding_note"])

    # 矢量 vs 位图
    img_ops = len(re.findall(r"\b(colorimage|image|imagemask)\b", text))
    path_ops = len(re.findall(r"\b(lineto|moveto|curveto|closepath|stroke|fill)\b", text))
    out["n_image_ops"] = img_ops
    out["n_path_ops"] = path_ops
    out["has_vector_graphics"] = path_ops > 0
    out["n_embedded_images"] = img_ops

    # 颜色空间
    out["uses_cmyk"] = bool(re.search(r"\b(setcmykcolor|setcolor)\b", text))
    out["uses_rgb"] = bool(re.search(r"\bsetrgbcolor\b", text))
    out["uses_gray"] = bool(re.search(r"\bsetgray\b", text))

    # 文字绘制
    text_ops = len(re.findall(r"\b(show|ashow|widthshow|cshow|moveto\s+show)\b", text))
    out["text_ops"] = text_ops
    out["has_text"] = text_ops > 0

    # 内容非空：路径 + 文字 + 位图
    total_draw = path_ops + text_ops + img_ops
    out["total_draw_ops"] = total_draw
    out["content_nonempty"] = total_draw > 3
    if not out["content_nonempty"]:
        out["errors"].append(f"EPS 绘制操作极少（{total_draw} 个），可能是空图")

    return out


# ------------------------------------------------------------------ 通用

def inspect_file(path: Path) -> dict:
    """对文件做格式嗅探 + 实测。"""
    if not path.exists():
        return {"readable": False, "errors": [f"文件不存在：{path}"],
                "format": None, "file_size_bytes": 0}

    result: dict = {
        "path": str(path),
        "file_name": path.name,
        "file_size_bytes": int(path.stat().st_size),
        "sha256": sha256_of(path),
    }

    ext = path.suffix.lower().lstrip(".")
    # magic 嗅探优先于扩展名
    head = b""
    try:
        with path.open("rb") as f:
            head = f.read(32)
    except Exception:  # noqa: BLE001
        pass

    detected = None
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        detected = "tiff"
    elif head[:5] == b"%PDF-":
        detected = "pdf"
    elif head.lstrip()[:5] == b"%!PS-":
        detected = "eps"
    elif head[:8] == b"\x89PNG\r\n\x1a\n":
        detected = "png"
    elif head[:2] == b"\xff\xd8":
        detected = "jpeg"

    result["format_detected_from_magic"] = detected
    result["format_from_extension"] = ext or None

    target = detected or ext
    if target != ext and ext:
        result.setdefault("errors", []).append(
            f"扩展名 .{ext} 与文件真实格式 {target} 不一致（按真实格式检查）")

    if target == "tiff":
        result.update(inspect_tiff(path))
    elif target == "pdf":
        result.update(inspect_pdf(path))
    elif target == "eps":
        result.update(inspect_eps(path))
    elif target == "png":
        result.update(inspect_tiff(path))  # Pillow 同样能读 PNG
        result["format"] = "png"
    else:
        result["format"] = target or "unknown"
        result.setdefault("errors", []).append(f"无法识别的格式：{target}")

    result["format"] = result.get("format") or target
    return result


def main() -> int:
    ap = argparse.ArgumentParser(prog="inspect_file.py", description="文件属性实测")
    ap.add_argument("--file", required=True, help="待检查文件路径")
    ap.add_argument("--out", help="输出 JSON 路径")
    args = ap.parse_args()

    res = inspect_file(Path(args.file))
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if res.get("readable") else 1


if __name__ == "__main__":
    sys.exit(main())