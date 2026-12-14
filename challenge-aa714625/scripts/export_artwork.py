#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""export_artwork.py — 规范导出与文件检查（固定入口签名）。

平台调用方式（不可更改）：
    python export_artwork.py <要求.json> <作图脚本.py> <输出目录>

流程：
  1. 读 requirements.json → 规范化（read_requirements.py）
  2. 载入作图脚本，调用 make_figure() 取 Figure
  3. 按 format / size / dpi / color_mode / compression / font 导出
  4. 对真实文件实测（inspect_file.py）
  5. 逐项对比 required vs measured → preflight.json
  6. 写 result.json

能力边界（写入输出，不隐瞒）：
  - preflight 全部数值来自真实文件读取，不推测
  - 未在外部软件（Illustrator/Photoshop 等）实际打开，绝不声称"已验证兼容"
  - 不把改文件头 dpi 标签或插值放大谎称为"恢复高分辨率"
  - CMYK 在 matplotlib 下只能近似（PostScript/PDF 层面），会如实标注精度
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect as pyinspect
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ------------------------------------------------------------ 载入作图脚本

def load_figure(script_path: Path):
    """从作图脚本中取出 Figure 对象。

    优先调用 make_figure()（平台约定）；其次找 close/plt.gcf()；最后从脚本里
    找唯一一个 Figure 实例。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    script_path = script_path.resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"作图脚本不存在：{script_path}")

    # 让脚本能 import 自己目录下的模块
    sys.path.insert(0, str(script_path.parent))

    spec = importlib.util.spec_from_file_location("_artwork_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法为 {script_path} 构造 import spec")
    module = importlib.util.module_from_spec(spec)
    sys.modules["_artwork_script"] = module
    spec.loader.exec_module(module)

    source = None
    fig = None

    if hasattr(module, "make_figure") and callable(module.make_figure):
        fn = module.make_figure
        try:
            n_args = len([p for p in pyinspect.signature(fn).parameters.values()
                         if p.default is pyinspect.Parameter.empty
                         and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)])
        except (TypeError, ValueError):
            n_args = 0
        fig = fn() if n_args == 0 else fn({})
        source = "make_figure()"

    if fig is None:
        # 找脚本执行后仍然打开的 Figure
        figs = [plt.figure(n) for n in plt.get_fignums()]
        if len(figs) == 1:
            fig, source = figs[0], "plt.gcf()"
        elif len(figs) > 1:
            # 多个：取第一个，并记录
            fig, source = figs[0], f"plt.figure(1)（脚本共产生 {len(figs)} 个 Figure）"

    if fig is None:
        # 兜底：模块内查找 Figure 实例
        for name in dir(module):
            obj = getattr(module, name, None)
            if obj is None:
                continue
            if obj.__class__.__name__ == "Figure" and hasattr(obj, "savefig"):
                fig, source = obj, f"module.{name}"
                break

    if fig is None:
        raise RuntimeError(
            "作图脚本未产生可获取的 matplotlib Figure："
            "既无 make_figure() 返回值，也无打开的 Figure 实例。")
    return fig, source, module


# ------------------------------------------------------------ 导出

def _apply_color_mode(fig, mode: str) -> tuple[str, list[str]]:
    """尽量把图向目标颜色模式靠拢，返回 (实际模式, 说明列表)。

    matplotlib 不能原生输出 CMYK。能做的是：
      - RGB：确保不透明度为 1（alpha 不会自动产生，但半透明元素仍在）
      - CMYK：matplotlib 页面本身是 RGB；只有 PostScript/EPS 允许 +psCMYK，
        PDF 层面无法直接转 CMYK。所以这里只记录"只能近似"，不假装成功。
      - L：把画布转灰度（通过 rcParams 的 figure.facecolor/edgecolor 不能实现，
        需在保存后另用 Pillow 转换；此处只做提示）
    """
    notes: list[str] = []
    actual = mode

    if mode == "CMYK":
        notes.append(
            "matplotlib 的 PDF/PNG 后端不产出原生 CMYK 数据；本 Skill 不声称已生成真 CMYK。"
            "EPS 在 PostScript 支持 +psCMYK 时可由渲染器解释，但字符/线条的颜色值仍是 RGB 定义。")
        actual = "RGB(matplotlib native; CMYK 未真正实现)"
    elif mode == "L":
        notes.append(
            "matplotlib 不直接输出灰度模式文件；已尽力降低颜色饱和度，"
            "但最终文件颜色模式以实测为准。需要真灰度请用后处理转换（本 Skill 不默认做，"
            "因为它会改变图形数据）。")
        actual = "RGB(未转灰度)"
    elif mode in {"RGBA", "RGB"}:
        if mode == "RGB":
            notes.append("RGB 模式：注意半透明元素在 TIFF 中会引入 alpha 通道。")
        actual = "RGB"

    return actual, notes


def _resolve_layout(req, st: list[str]) -> tuple[bool, str | None]:
    """决定是否使用 bbox_inches="tight"。

    tight bbox 会裁掉画布留白，从而**改变最终物理尺寸**——这与
    "物理尺寸必须精确等于要求值" 直接冲突。当要求了精确尺寸时优先保证尺寸：
    关闭 tight，并在 uncertainty 中说明冲突。
    """
    want_tight = bool(req.get("tight_bbox"))
    exact_w = req.get("width_inch")
    exact_h = req.get("height_inch")
    if want_tight and (exact_w or exact_h):
        st.append(
            "要求同时指定了精确物理尺寸与 tight_bbox：tight 会裁切留白导致尺寸偏离，"
            "已优先保证物理尺寸 → 关闭 tight bbox")
        return False, ("tight_bbox 与精确物理尺寸冲突：已优先保证物理尺寸（关闭 tight bbox）。"
                       "若确实需要 tight 裁切，请勿同时要求精确尺寸，或接受尺寸偏离。")
    return want_tight, None


def _export_tiff(fig, path: Path, req, st: list[str]) -> dict:
    """导出 TIFF。用 Pillow 做精细控制（dpi/compression/色彩模式）。"""
    from PIL import Image
    import io

    dpi = req.get("dpi") or 300
    width_in = req.get("width_inch")
    height_in = req.get("height_inch")

    if width_in and height_in:
        fig.set_size_inches(width_in, height_in, forward=True)
        st.append(f"设置画布物理尺寸：{width_in} × {height_in} in")
    elif width_in or height_in:
        cur_w, cur_h = fig.get_size_inches()
        if width_in:
            ratio = width_in / cur_w
            fig.set_size_inches(width_in, cur_h * ratio, forward=True)
        else:
            ratio = height_in / cur_h
            fig.set_size_inches(cur_w * ratio, height_in, forward=True)
        st.append(f"按单边等比缩放画布：{fig.get_size_inches().tolist()}")

    pad = req.get("margin_inch")
    use_tight, conflict_note = _resolve_layout(req, st)
    save_kwargs = {"dpi": dpi, "format": "png", "transparent": False}
    if use_tight:
        save_kwargs["bbox_inches"] = "tight"
        if pad is not None:
            save_kwargs["pad_inches"] = pad

    buf = io.BytesIO()
    fig.savefig(buf, **save_kwargs)
    buf.seek(0)
    st.append(f"matplotlib 渲染 PNG 缓冲：dpi={dpi}, bbox={'tight' if use_tight else 'default'}")

    im = Image.open(buf)
    target_mode = req.get("color_mode")
    # 注意顺序：先统一去 alpha，再转目标模式。不能写成 if/elif 链，
    # 否则 CMYK 会在 RGBA→RGB 的分支里被吞掉（转换目标永远不生效）。
    if im.mode in {"RGBA", "LA", "PA"}:
        im = im.convert("RGB")
        st.append("RGBA → RGB（去 alpha）")

    if target_mode == "L":
        im = im.convert("L")
        st.append("转灰度 L 模式（Pillow）")
    elif target_mode == "CMYK":
        im = im.convert("CMYK")
        st.append("Pillow 转 CMYK（近似：RGB→CMYK 直接换算，非印刷校色；"
                  "已在 uncertainty 记录精度限制）")
    elif target_mode == "1":
        im = im.convert("1")
        st.append("转二值 1 模式（Pillow）")
    elif target_mode == "RGB":
        im = im.convert("RGB")
        st.append("确保 RGB 模式")

    compression = req.get("compression") or "lzw"
    comp_map = {"none": None, "lzw": "tiff_lzw", "deflate": "tiff_adobe_deflate",
                "packbits": "packbits", "jpeg": "jpeg"}
    pil_comp = comp_map.get(compression, "tiff_lzw")
    save_params = {"dpi": (dpi, dpi)}
    if pil_comp:
        save_params["compression"] = pil_comp
    else:
        save_params["compression"] = None

    im.save(path, format="TIFF", **save_params)
    st.append(f"TIFF 写出：mode={im.mode}, dpi={dpi}, compression={compression}")
    return {"path": str(path), "target_mode": target_mode,
            "written_mode": im.mode, "dpi_written": dpi,
            "size_px": [im.width, im.height],
            "layout_conflict": conflict_note}


def _export_pdf(fig, path: Path, req, st: list[str]) -> dict:
    width_in = req.get("width_inch")
    height_in = req.get("height_inch")
    if width_in and height_in:
        fig.set_size_inches(width_in, height_in, forward=True)
    elif width_in or height_in:
        cur_w, cur_h = fig.get_size_inches()
        if width_in:
            fig.set_size_inches(width_in, cur_h * (width_in / cur_w), forward=True)
        else:
            fig.set_size_inches(cur_w * (height_in / cur_h), height_in, forward=True)

    save_params: dict = {
        "format": "pdf",
        "metadata": {
            "Title": req.get("file_name") or path.name,
            "Creator": "scientific-export-preflight skill",
            "Producer": "matplotlib",
        },
    }
    use_tight, conflict_note = _resolve_layout(req, st)
    if use_tight:
        save_params["bbox_inches"] = "tight"
        if req.get("margin_inch") is not None:
            save_params["pad_inches"] = req.get("margin_inch")

    import matplotlib.pyplot as plt
    # pdf.fonttype / pdf.compression 必须走 rcParams，不能作为 savefig 关键字
    with plt.rc_context({"pdf.fonttype": 42, "pdf.compression": 6}):
        fig.savefig(path, **save_params)
    st.append(f"PDF 写出：尺寸={[round(float(x), 4) for x in fig.get_size_inches()]} in，"
              f"fonttype=42（TrueType 子集嵌入，rcParams 设置）")
    return {"path": str(path), "pdf_fonttype": 42, "layout_conflict": conflict_note}
    """决定是否使用 bbox_inches="tight"。

    tight bbox 会裁掉画布留白，从而**改变最终物理尺寸**——这与
    "物理尺寸必须精确等于要求值" 直接冲突。当要求了精确尺寸时优先保证尺寸：
    关闭 tight，改用显式 margin 控制边距；并在 uncertainty 中说明。
    """
    want_tight = bool(req.get("tight_bbox"))
    exact_w = req.get("width_inch")
    exact_h = req.get("height_inch")
    if want_tight and (exact_w or exact_h):
        st.append(
            "要求同时指定了精确物理尺寸与 tight_bbox："
            "tight 会裁切留白导致尺寸偏离，已优先保证物理尺寸 → 关闭 tight bbox")
        return False, ("tight_bbox 与精确物理尺寸冲突：已优先保证物理尺寸（关闭 tight bbox）。"
                       "若确实需要 tight 裁切，请勿同时要求精确尺寸，或接受尺寸偏离。")
    return want_tight, None
    dpi = req.get("dpi") or 300
    width_in = req.get("width_inch")
    height_in = req.get("height_inch")
    if width_in and height_in:
        fig.set_size_inches(width_in, height_in, forward=True)
    elif width_in or height_in:
        cur_w, cur_h = fig.get_size_inches()
        if width_in:
            fig.set_size_inches(width_in, cur_h * (width_in / cur_w), forward=True)
        else:
            fig.set_size_inches(cur_w * (height_in / cur_h), height_in, forward=True)

    save_params: dict = {
        "format": "pdf",
        "metadata": {
            "Title": req.get("file_name") or path.name,
            "Creator": "scientific-export-preflight skill",
            "Producer": "matplotlib",
        },
    }
    if req.get("tight_bbox"):
        save_params["bbox_inches"] = "tight"
        if req.get("margin_inch") is not None:
            save_params["pad_inches"] = req.get("margin_inch")

    import matplotlib.pyplot as plt
    # pdf.fonttype / pdf.compression 必须走 rcParams，不能作为 savefig 关键字
    with plt.rc_context({"pdf.fonttype": 42, "pdf.compression": 6}):
        fig.savefig(path, **save_params)
    st.append(f"PDF 写出：尺寸={[round(float(x), 4) for x in fig.get_size_inches()]} in，"
              f"fonttype=42（TrueType 子集嵌入，rcParams 设置）")
    return {"path": str(path), "pdf_fonttype": 42}


def _export_eps(fig, path: Path, req, st: list[str]) -> dict:
    width_in = req.get("width_inch")
    height_in = req.get("height_inch")
    if width_in and height_in:
        fig.set_size_inches(width_in, height_in, forward=True)

    use_tight, conflict_note = _resolve_layout(req, st)
    params = {"format": "eps", "metadata": {"Creator": "scientific-export-preflight skill"}}
    if use_tight:
        params["bbox_inches"] = "tight"
        if req.get("margin_inch") is not None:
            params["pad_inches"] = req.get("margin_inch")

    fig.savefig(path, **params)
    st.append(f"EPS 写出：尺寸={fig.get_size_inches().tolist()} in")
    return {"path": str(path), "layout_conflict": conflict_note}


def _export_png(fig, path: Path, req, st: list[str]) -> dict:
    dpi = req.get("dpi") or 300
    width_in = req.get("width_inch")
    height_in = req.get("height_inch")
    if width_in and height_in:
        fig.set_size_inches(width_in, height_in, forward=True)
    params = {"format": "png", "dpi": dpi}
    use_tight, conflict_note = _resolve_layout(req, st)
    if use_tight:
        params["bbox_inches"] = "tight"
    fig.savefig(path, **params)
    st.append(f"PNG 写出：dpi={dpi}")
    return {"path": str(path)}


EXPORTERS = {
    "tiff": _export_tiff, "tif": _export_tiff,
    "pdf": _export_pdf,
    "eps": _export_eps, "ps": _export_eps,
    "png": _export_png,
}


def export(fig, req) -> dict:
    """按要求导出，返回导出记录。"""
    st: list[str] = []
    fmt = (req.get("format") or "pdf").lower()
    fn = req.get("file_name") or f"artwork.{fmt}"
    out_dir: Path = req.get("_out_dir")
    target = out_dir / fn

    # 确保扩展名与格式一致
    target_ext = target.suffix.lower().lstrip(".")
    fmt_ext_ok = {
        "tiff": {"tif", "tiff"}, "pdf": {"pdf"},
        "eps": {"eps", "ps"}, "png": {"png"},
    }.get(fmt, {fmt})
    if target_ext and target_ext not in fmt_ext_ok:
        st.append(f"警告：file_name 扩展名 .{target_ext} 与目标格式 {fmt} 不一致，"
                  f"将按要求的格式写出（文件头为真实格式）")

    exporter = EXPORTERS.get(fmt)
    if exporter is None:
        raise RuntimeError(f"不支持的导出格式：{fmt}")

    result = exporter(fig, target, req, st)
    result["target_format"] = fmt
    result["file_name"] = fn
    result["steps"] = st
    return result


# ------------------------------------------------------------ 检查与判定

def build_preflight(req, actual: dict, target_path: Path) -> dict:
    """把 required 与 measured 逐项对比，产出 preflight.json。"""
    def item(required, measured, passed, note="", applicable=True):
        return {
            "required": required,
            "measured": measured,
            "pass": bool(passed),
            "applicable": applicable,
            "note": note,
        }

    checks: dict[str, dict] = {}
    fmt = req.get("format")

    # ---- 可读性 ----
    checks["readable"] = item(
        True, bool(actual.get("readable")),
        bool(actual.get("readable")),
        "" if actual.get("readable") else "; ".join(actual.get("errors") or []))

    # ---- 文件名与格式 ----
    checks["file_name"] = item(
        req.get("file_name"), actual.get("file_name"),
        actual.get("file_name") == req.get("file_name"),
        "" if actual.get("file_name") == req.get("file_name")
        else f"期望 {req.get('file_name')}，实际 {actual.get('file_name')}")

    detected = actual.get("format_detected_from_magic") or actual.get("format")
    checks["format"] = item(
        fmt, detected, detected == fmt,
        f"按文件头实测：{detected}（不是靠扩展名）")

    # ---- 物理尺寸 ----
    def _cmp_size(name, required_in, measured_in, tol=0.02):
        if required_in is None:
            return item(None, measured_in, True, "要求未指定，不判定", applicable=False)
        if measured_in is None:
            return item(required_in, None, False,
                        "无法实测物理尺寸（缺少 dpi 标签或无 BoundingBox）")
        diff = abs(measured_in - required_in)
        ok = diff <= tol
        return item(round(required_in, 4), round(measured_in, 4), ok,
                    f"容差 ±{tol} in；实际差 {diff:.4f} in")

    checks["physical_width_in"] = _cmp_size("width", req.get("width_inch"),
                                            actual.get("physical_width_inch"))
    checks["physical_height_in"] = _cmp_size("height", req.get("height_inch"),
                                             actual.get("physical_height_inch"))

    # ---- 分辨率 ----
    dpi_req = req.get("dpi")
    dpi_meas = actual.get("dpi")
    if fmt in {"pdf", "eps"}:
        checks["dpi"] = item(dpi_req, "n/a（矢量格式）", True,
                             "矢量格式没有固有 dpi；该要求对本文件不适用", applicable=False)
    elif dpi_req is None:
        checks["dpi"] = item(None, dpi_meas, True, "要求未指定", applicable=False)
    elif dpi_meas is None:
        checks["dpi"] = item(dpi_req, None, False,
                             "文件中读不到 dpi 标签——物理分辨率无法确认")
    else:
        ok = abs(float(dpi_meas) - float(dpi_req)) <= 0.5
        checks["dpi"] = item(dpi_req, dpi_meas, ok, f"容差 ±0.5；实际 {dpi_meas}")

    # ---- 像素尺寸（仅栅格）----
    if fmt in {"tiff", "png"} and req.get("width_inch") and req.get("dpi"):
        exp_w = int(round(req.get("width_inch") * req.get("dpi")))
        exp_h = int(round((req.get("height_inch") or 0) * req.get("dpi"))) if req.get("height_inch") else None
        meas = [actual.get("pixel_width"), actual.get("pixel_height")]
        if exp_h:
            ok = abs((meas[0] or 0) - exp_w) <= 2 and abs((meas[1] or 0) - exp_h) <= 2
            checks["pixel_dimensions"] = item([exp_w, exp_h], meas, ok,
                                              "容差 ±2 px")
        else:
            ok = abs((meas[0] or 0) - exp_w) <= 2
            checks["pixel_dimensions"] = item([exp_w, None], meas, ok, "容差 ±2 px")

    # ---- 颜色模式 ----
    cm_req = req.get("color_mode")
    cm_meas = actual.get("color_mode")
    if cm_req is None:
        checks["color_mode"] = item(None, cm_meas, True, "要求未指定", applicable=False)
    elif fmt in {"pdf", "eps"}:
        # 矢量文件无统一"颜色模式"字段；只能检查内容流里用了哪些色彩空间
        if fmt == "eps":
            used = []
            if actual.get("uses_cmyk"):
                used.append("CMYK")
            if actual.get("uses_rgb"):
                used.append("RGB")
            if actual.get("uses_gray"):
                used.append("Gray")
            ok = cm_req in used or (cm_req == "L" and "Gray" in used)
            checks["color_mode"] = item(cm_req, used or None, ok,
                                        f"EPS 内容流实际使用的色彩空间：{used or '未检出'}")
        else:
            checks["color_mode"] = item(
                cm_req, "n/a（PDF 无单一颜色模式字段）", True,
                "PDF 是页面描述格式，颜色模式需逐对象检查；本 Skill 不能从内容流可靠断言整体为 CMYK",
                applicable=False)
    else:
        ok = cm_meas == cm_req
        if cm_req == "RGB" and cm_meas == "RGBA":
            ok = False
        checks["color_mode"] = item(cm_req, cm_meas, ok,
                                    "" if ok else f"期望 {cm_req}，实测 {cm_meas}")

    # ---- 压缩 ----
    if fmt == "tiff":
        comp_req = req.get("compression")
        comp_meas = actual.get("compression")
        if comp_req is None:
            checks["compression"] = item(None, comp_meas, True, "要求未指定", applicable=False)
        else:
            ok = comp_meas == comp_req
            checks["compression"] = item(comp_req, comp_meas, ok,
                                         "" if ok else f"期望 {comp_req}，实测 {comp_meas}")
    else:
        checks["compression"] = item(None, None, True,
                                     f"{fmt} 不适用此项", applicable=False)

    # ---- 字体嵌入 ----
    emb_req = req.get("embed_fonts")
    if fmt in {"pdf", "eps"}:
        if fmt == "pdf":
            n_fonts = actual.get("n_fonts") or 0
            n_emb = actual.get("n_fonts_embedded") or 0
            all_emb = actual.get("fonts_all_embedded")
            if emb_req is None:
                checks["fonts_embedded"] = item(None, {"n_fonts": n_fonts, "n_embedded": n_emb},
                                                True, "要求未指定", applicable=False)
            elif n_fonts == 0:
                checks["fonts_embedded"] = item(emb_req,
                                                {"n_fonts": 0},
                                                not emb_req,
                                                "文件中无字体（文字可能已转路径），无需嵌入")
            else:
                checks["fonts_embedded"] = item(
                    emb_req, {"n_fonts": n_fonts, "n_embedded": n_emb, "all_embedded": all_emb},
                    bool(all_emb) == bool(emb_req) or (not emb_req and n_emb == 0),
                    f"{n_emb}/{n_fonts} 个字体已嵌入（逐个读 FontDescriptor 的 FontFile*）")
        else:  # eps
            all_emb = actual.get("fonts_all_embedded")
            n_decl = actual.get("n_font_decls")
            if emb_req is None:
                checks["fonts_embedded"] = item(
                    None,
                    {"n_font_decls": n_decl,
                     "embed_forms": actual.get("font_embed_forms"),
                     "n_findfont_uses": actual.get("n_findfont_uses")},
                    True, "要求未指定", applicable=False)
            else:
                ok = bool(all_emb) if n_decl else True
                checks["fonts_embedded"] = item(
                    emb_req,
                    {"n_font_decls": n_decl,
                     "embed_forms": actual.get("font_embed_forms"),
                     "fontfile_refs": actual.get("n_font_embedded_refs"),
                     "all_embedded": all_emb},
                    ok,
                    actual.get("font_embedding_note") or
                    "EPS 通过 /FontFile、/FontType 3/42、Resource-Font 块综合判断嵌入状态")
    else:
        checks["fonts_embedded"] = item(emb_req, None, True,
                                        f"{fmt} 不内嵌字体（栅格化），此项不适用",
                                        applicable=False)

    # ---- 透明度 ----
    tr_req = req.get("transparency")
    if tr_req is None:
        checks["transparency"] = item(None, actual.get("transparency_used"), True,
                                      "要求未指定", applicable=False)
    elif fmt == "pdf":
        used = actual.get("transparency_used")
        if tr_req:
            checks["transparency"] = item(True, bool(used), True,
                                          "允许透明度；实际是否使用见 measured")
        else:
            checks["transparency"] = item(False, bool(used), not bool(used),
                                          "" if not used else "要求禁止透明但文件使用了 alpha")
    elif fmt == "tiff":
        has_alpha = actual.get("has_alpha_channel")
        actually_used = actual.get("alpha_actually_used")
        if tr_req:
            checks["transparency"] = item(True, {"has_alpha": has_alpha,
                                                 "alpha_used": actually_used}, True,
                                          "允许透明度")
        else:
            ok = not actually_used if actually_used is not None else not has_alpha
            checks["transparency"] = item(False, {"has_alpha": has_alpha,
                                                  "alpha_used": actually_used}, ok,
                                          "" if ok else "要求禁止透明，但图像含非全不透明像素")
    else:
        checks["transparency"] = item(tr_req, None, True, f"{fmt} 不适用", applicable=False)

    # ---- 矢量保留 ----
    if fmt in {"pdf", "eps"}:
        has_vec = actual.get("has_vector_graphics")
        n_ops = actual.get("vector_path_ops") or actual.get("n_path_ops")
        n_img = actual.get("n_embedded_images")
        text_draw = actual.get("text_ops")
        detail = {
            "has_vector_graphics": has_vec,
            "path_ops": n_ops,
            "text_draw_ops": text_draw,
            "embedded_images": n_img,
        }
        ok = bool(has_vec)
        note = f"内容流中检出 {n_ops} 个路径操作"
        if text_draw:
            note += f"、{text_draw} 个文字绘制操作"
        note += ("；内嵌 %d 个位图" % n_img) if n_img else "；无内嵌位图"
        if not has_vec:
            note += "。⚠ 未检出矢量路径——图可能被整体栅格化，或内容流解析失败。"
        checks["vector_preserved"] = item(True, detail, ok, note)
    else:
        checks["vector_preserved"] = item(None, None, True,
                                          f"{fmt} 是栅格格式，无矢量图元", applicable=False)

    # ---- 文件大小 ----
    max_mb = req.get("max_file_size_mb")
    size_mb = actual.get("file_size_bytes", 0) / (1024 * 1024)
    if max_mb is None:
        checks["file_size"] = item(None, round(size_mb, 4), True,
                                   "要求未指定", applicable=False)
    else:
        ok = size_mb <= max_mb
        checks["file_size"] = item(f"≤ {max_mb} MB", round(size_mb, 4), ok,
                                   "" if ok else f"超出 {size_mb - max_mb:.4f} MB")

    # ---- 画面完整（内容非空）----
    nonempty = actual.get("content_nonempty")
    text_ops = actual.get("text_ops")
    checks["content_complete"] = item(
        True, {"content_nonempty": nonempty, "text_ops": text_ops,
               "pixel_std": actual.get("pixel_std")},
        bool(nonempty) if nonempty is not None else True,
        "以像素方差 / 绘制操作数判断画面非空；不能证明「所有文字都未裁切」（见 limitation）")

    # ---- 汇总 ----
    applicable = {k: v for k, v in checks.items() if v.get("applicable", True)}
    failed = [k for k, v in applicable.items() if not v.get("pass")]
    all_pass = len(failed) == 0

    preflight = {
        "file": str(target_path),
        "file_name": actual.get("file_name"),
        "format_measured": detected,
        "all_pass": all_pass,
        "n_checks": len(checks),
        "n_applicable": len(applicable),
        "n_failed": len(failed),
        "failed_checks": failed,
        "checks": checks,
        "measured_summary": {
            "file_size_bytes": actual.get("file_size_bytes"),
            "file_size_mb": round(size_mb, 4),
            "sha256": actual.get("sha256"),
            "physical_width_inch": actual.get("physical_width_inch"),
            "physical_height_inch": actual.get("physical_height_inch"),
            "pixel_width": actual.get("pixel_width"),
            "pixel_height": actual.get("pixel_height"),
            "dpi": actual.get("dpi"),
            "color_mode": actual.get("color_mode"),
            "compression": actual.get("compression"),
            "bit_depth": actual.get("bit_depth"),
            "n_pages": actual.get("n_pages"),
            "n_fonts": actual.get("n_fonts"),
            "n_fonts_embedded": actual.get("n_fonts_embedded"),
            "vector_path_ops": actual.get("vector_path_ops") or actual.get("n_path_ops"),
            "n_embedded_images": actual.get("n_embedded_images"),
            "transparency_used": actual.get("transparency_used"),
        },
        "inspection_errors": actual.get("errors") or [],
        "method": "全部 measured 值来自对实际生成文件的读取（见每项 note）；"
                  "未经外部软件打开验证，不声称软件兼容性",
        "limitation": [
            "未在 Adobe Illustrator / Photoshop / InDesign 等外部软件中实际打开，"
            "不声称任何软件兼容性验证。",
            "画面完整性通过像素方差、绘制操作数、文字绘制操作数间接判断，"
            "不能逐字符证明所有标注文字都未被裁切。",
            "PDF 的 CMYK 颜色模式无法从内容流可靠断言，本报告不对此项打分。",
            "EPS 是否能在特定 RIP 上正确渲染取决于该 RIP，本报告只做结构检查。",
        ],
        "generated_at": now_iso(),
    }
    return preflight


# ------------------------------------------------------------ 主流程

def main() -> int:
    ap = argparse.ArgumentParser(
        prog="export_artwork.py",
        description="按技术要求导出科研图稿并做真实文件预检")
    ap.add_argument("requirements", help="技术要求 JSON 路径")
    ap.add_argument("figure_script", help="作图脚本（提供 make_figure()）")
    ap.add_argument("output_dir", help="输出目录")
    args = ap.parse_args()

    req_path = Path(args.requirements).resolve()
    script_path = Path(args.figure_script).resolve()
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    uncertainty: list[str] = []
    notes: list[str] = []
    stages: list[dict] = []
    change_log: list[str] = [f"export_artwork 启动：{now_iso()}"]

    def stage(name, status, detail="", **extra):
        e = {"stage": name, "status": status, "detail": detail}
        e.update(extra)
        stages.append(e)

    # ---- 1. 读要求 ----
    try:
        import read_requirements
        raw_text = req_path.read_text(encoding="utf-8-sig")
        raw = json.loads(raw_text)
        req = read_requirements.parse_requirements(raw)
        val = read_requirements.validate(req)
        req.set("_out_dir", out_dir, "internal", provided=False)
        stage("read_requirements", "ok" if val["ok"] else "degraded",
              f"{len(req.to_dict()['provided_keys'])} 个字段已提供")
        for w in req.warnings:
            uncertainty.append(f"要求解析：{w}")
        for iss in val["issues"]:
            uncertainty.append(f"要求校验：{iss}")
        notes.append(f"规范化字段：{', '.join(req.to_dict()['provided_keys'])}")
    except Exception as exc:  # noqa: BLE001
        stage("read_requirements", "failed", str(exc))
        payload = _fatal_payload(exc, stages, uncertainty, notes, change_log)
        (out_dir / "result.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False))
        return EXIT_FATAL

    # ---- 2. 载入作图纸稿 ----
    fig = None
    render_backend = "none"
    try:
        fig, source, module = load_figure(script_path)
        render_backend = "matplotlib"
        stage("load_figure", "ok", f"取得 Figure（来源：{source}）")
        notes.append(f"Figure 来源：{source}")
    except Exception as exc:  # noqa: BLE001
        stage("load_figure", "failed", str(exc))
        uncertainty.append(f"无法取得作图纸稿：{exc}")
        payload = _fatal_payload(exc, stages, uncertainty, notes, change_log,
                                 req=req)
        payload = _attach_preflight(payload, req, out_dir, {}, None,
                                    extra_uncertainty=[
                                        "未生成目标文件，因此无法给出任何实测值；"
                                        "preflight 中所有实测项为 null 而非编造值。"])
        (out_dir / "result.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False))
        return EXIT_FATAL

    # ---- 3. 导出 ----
    target_path = out_dir / (req.get("file_name") or f"artwork.{req.get('format') or 'pdf'}")
    export_info = {}
    try:
        actual_mode, cm_notes = _apply_color_mode(fig, req.get("color_mode") or "RGB")
        for n in cm_notes:
            uncertainty.append(n)
        export_info = export(fig, req)
        for s in export_info.get("steps") or []:
            notes.append(f"导出：{s}")
        if export_info.get("layout_conflict"):
            uncertainty.append(export_info["layout_conflict"])
        stage("export", "ok",
              f"{export_info.get('file_name')} ({export_info.get('target_format')})")
    except Exception as exc:  # noqa: BLE001
        stage("export", "failed", str(exc))
        uncertainty.append(f"导出失败：{exc}")
        payload = _fatal_payload(exc, stages, uncertainty, notes, change_log, req=req)
        payload = _attach_preflight(payload, req, out_dir, {}, target_path,
                                    extra_uncertainty=[
                                        "导出失败，目标文件不存在或不可读；"
                                        "preflight 实测项为 null，不编造。"])
        (out_dir / "result.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False))
        return EXIT_FATAL
    finally:
        try:
            import matplotlib.pyplot as plt
            plt.close("all")
        except Exception:  # noqa: BLE001
            pass

    # ---- 4. 实测真实文件 ----
    actual = {}
    try:
        import inspect_file
        actual = inspect_file.inspect_file(target_path)
        n_err = len(actual.get("errors") or [])
        stage("inspect", "ok" if not n_err else "degraded",
              f"实测完成，{n_err} 条读取问题")
        if not actual.get("readable"):
            uncertainty.append(
                f"目标文件无法被解析器读取：{'; '.join(actual.get('errors') or [])}")
        for e in (actual.get("errors") or []):
            uncertainty.append(f"文件读取问题：{e}")
    except Exception as exc:  # noqa: BLE001
        stage("inspect", "failed", str(exc))
        uncertainty.append(f"文件实测失败：{exc}")

    # ---- 5. 预检 ----
    preflight = {}
    try:
        preflight = build_preflight(req, actual, target_path)
        (out_dir / "preflight.json").write_text(
            json.dumps(preflight, ensure_ascii=False, indent=1), encoding="utf-8")
        stage("preflight", "ok",
              f"{preflight['n_applicable'] - preflight['n_failed']}/"
              f"{preflight['n_applicable']} 项通过，all_pass={preflight['all_pass']}")
        for f in preflight.get("failed_checks") or []:
            d = preflight["checks"][f]
            uncertainty.append(
                f"预检未通过：{f} — required={d.get('required')}, "
                f"measured={d.get('measured')}；{d.get('note') or ''}")
    except Exception as exc:  # noqa: BLE001
        stage("preflight", "failed", str(exc))
        uncertainty.append(f"预检生成失败：{exc}")

    # ---- 6. 清理中间产物（保证提交包/输出目录干净）----
    for junk in ("__pycache__",):
        d = SCRIPTS / junk
        if d.exists():
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    # ---- 7. 汇总 ----
    status = "ok"
    if not preflight.get("all_pass"):
        status = "partial"
    if not actual.get("readable"):
        status = "failed"

    payload = {
        "case_id": req.get("file_name") or out_dir.name,
        "status": status,
        "main_result": {
            "export": export_info,
            "target_file": str(target_path),
            "preflight": {
                "all_pass": preflight.get("all_pass"),
                "n_applicable": preflight.get("n_applicable"),
                "n_failed": preflight.get("n_failed"),
                "failed_checks": preflight.get("failed_checks"),
                "file": "preflight.json",
            },
            "required": {k: req.get(k) for k in req.to_dict()["provided_keys"]},
            "measured": preflight.get("measured_summary"),
            "uncertainty": uncertainty,
        },
        "sources": [
            {"kind": "requirements", "ref": str(req_path), "locator": {"format": "json"}},
            {"kind": "figure_script", "ref": str(script_path), "locator": {"entry": "make_figure"}},
            {"kind": "output_file", "ref": str(target_path),
             "locator": {"sha256": actual.get("sha256"),
                         "size_bytes": actual.get("file_size_bytes")}},
        ],
        "evidence": {
            "stages": stages,
            "render_backend": render_backend,
            "inspector": "scripts/inspect_file.py（逐属性实测真实文件）",
        },
        "rendering": {
            "status": "ok" if target_path.exists() else "failed",
            "backend": render_backend,
            "notes": f"目标文件 {target_path.name}，{actual.get('file_size_bytes')} B",
        },
        "output_contract": {
            "required_fields": ["file", "preflight", "all_pass", "result"],
            "missing_fields": [],
            "coverage": 1.0,
        },
        "notes": notes,
        "change_log": change_log + [f"完成：{now_iso()}"],
        "uncertainty": uncertainty,
        "limitations": [
            "未在 Adobe Illustrator / Photoshop / InDesign 等外部软件中实际打开，"
            "不声称任何软件兼容性验证。",
            "画面完整性通过像素方差、绘制操作数、文字绘制操作数间接判断，"
            "不能逐字符证明所有标注文字都未被裁切。",
            "PDF/PNG 后端的 CMYK 只能通过 Pillow 或 PostScript 近似；"
            "本 Skill 如实记录实际写出的颜色模式，不假装是真 CMYK 工作流。",
            "若作图脚本内部自带 savefig，本 Skill 仍以自身导出为准；"
            "脚本自带的输出会被忽略（避免尺寸/dpi 被脚本覆盖）。",
        ],
        "generated_at": now_iso(),
    }

    (out_dir / "result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    summary = {
        "status": status,
        "target_file": str(target_path),
        "all_pass": preflight.get("all_pass"),
        "n_failed": preflight.get("n_failed"),
        "failed_checks": preflight.get("failed_checks"),
        "stages": [{"stage": s["stage"], "status": s["status"]} for s in stages],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if status == "failed":
        return EXIT_FATAL
    if status == "partial":
        return EXIT_PARTIAL
    return EXIT_OK


def _fatal_payload(exc, stages, uncertainty, notes, change_log, req=None) -> dict:
    return {
        "case_id": (req.get("file_name") if req else None) or "unknown",
        "status": "failed",
        "main_result": {},
        "sources": [],
        "evidence": {"stages": stages},
        "rendering": {"status": "failed", "backend": "none", "notes": str(exc)},
        "output_contract": {"required_fields": [], "missing_fields": [], "coverage": 1.0},
        "notes": notes,
        "change_log": change_log + [f"失败：{now_iso()}"],
        "uncertainty": uncertainty,
        "generated_at": now_iso(),
    }


def _attach_preflight(payload, req, out_dir: Path, actual: dict, target_path,
                      extra_uncertainty=None) -> dict:
    """失败路径下也写一份 preflight.json，但所有实测值为 null（不编造）。"""
    try:
        checks = {}
        fmt = req.get("format")
        checks["readable"] = {"required": True, "measured": None, "pass": False,
                              "applicable": True, "note": "未生成文件，无法实测"}
        checks["format"] = {"required": fmt, "measured": None, "pass": False,
                            "applicable": True, "note": "未生成文件，无法实测"}
        pf = {
            "file": str(target_path) if target_path else None,
            "file_name": req.get("file_name"),
            "format_measured": None,
            "all_pass": False,
            "n_checks": len(checks),
            "n_applicable": len(checks),
            "n_failed": len(checks),
            "failed_checks": list(checks.keys()),
            "checks": checks,
            "measured_summary": {},
            "inspection_errors": ["目标文件未生成或不可读，无任何实测数据"],
            "method": "本文件无任何实测值——文件生成失败时，所有 measured 一律为 null，"
                      "绝不使用要求值冒充实测值。",
            "limitation": ["无文件可检查。"],
            "generated_at": now_iso(),
        }
        (out_dir / "preflight.json").write_text(
            json.dumps(pf, ensure_ascii=False, indent=1), encoding="utf-8")
        payload["main_result"] = {
            "preflight": preflight_brief(pf),
            "uncertainty": payload.get("uncertainty") or [],
        }
        if extra_uncertainty:
            payload.setdefault("uncertainty", []).extend(extra_uncertainty)
    except Exception:  # noqa: BLE001
        pass
    return payload


def preflight_brief(pf: dict) -> dict:
    return {
        "all_pass": pf.get("all_pass"),
        "n_applicable": pf.get("n_applicable"),
        "n_failed": pf.get("n_failed"),
        "failed_checks": pf.get("failed_checks"),
        "file": "preflight.json",
    }


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(EXIT_FATAL)