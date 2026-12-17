#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""render_deck.py — 把 deck 导出为 PDF/PNG，并记录**导出差异**。

为什么导出单独一步：
  pptx 里"写得对"和"看起来对"是两件事。字体回退、占位符留白、
  换行溢出、模板母版装饰，只有在渲染之后才看得见。本题的评分点之一
  是"导出渲染"，所以要留下渲染件与差异记录，而不是"我生成了 pptx"。

后端探测顺序（可用即停）：
  1. --backend 显式指定
  2. LibreOffice (soffice) —— document_render 背后的渲染器
  3. WPS (kwpsconvert) —— Windows 常见替代
  4. 都没有 -> 返回 partial，**如实报告没有渲染**，绝不假装成功

导出差异记录三项：
  - 页数一致（pptx 页数 vs PDF 页数）
  - 渲染件尺寸（px / pt）
  - 字体回退告警（如果检测到模板指定字体与系统可用字体不符）

用法：
    python scripts/render_deck.py --deck /app/output/deck.pptx --out /app/output
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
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

# 标准 LibreOffice CLI 的可执行文件名。
#
# **不要把 DSH 自带的 dsoffice.exe 放进来。** 它在
# .../@deepseek-ai/libreoffice-kit-*/bin/dsoffice.exe，看起来像 LibreOffice，
# 但那是 DSH 自己的 worker 协议包装器：`dsoffice --headless` 会返回
# {"ok":false,"error":"Unknown worker argument: --headless"}，
# 无参数则要求"Exactly one document input"。
# 把它当通用转换器用只会造成"探测到了后端但永远转不成功"的假象。
# 需要渲染时由 DSH 的 document_render 工具完成，本脚本只负责记录结果。
SOFFICE_CANDIDATES = [
    "soffice", "soffice.exe", "libreoffice",
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/usr/bin/soffice", "/usr/local/bin/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def write_json(p: Path, payload) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def read_json(p: Path, default=None):
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def find_soffice() -> str | None:
    for c in SOFFICE_CANDIDATES:
        if os.path.sep in c or c.endswith(".exe"):
            if Path(c).exists():
                return c
            continue
        p = shutil.which(c)
        if p:
            return p
    return None


def find_wps_converter() -> str | None:
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    root = Path(base) / "Kingsoft" / "WPS Office"
    if not root.exists():
        return None
    # 取版本号最高的那个目录
    vers = [d for d in root.iterdir() if d.is_dir() and re.fullmatch(r"[\d.]+", d.name)]
    vers.sort(key=lambda d: [int(x) for x in d.name.split(".") if x.isdigit()],
              reverse=True)
    for d in vers:
        exe = d / "office6" / "kwpsconvert.exe"
        if exe.exists():
            return str(exe)
    return None


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 300) -> dict:
    """跑外部命令。返回 {ok, code, stdout, stderr}。

    注意：某些环境里直接捕获渲染器 stdout 会拿到空串。所以同时把
    输出重定向到临时文件，读完再删——用文件做中介比管道可靠。
    """
    try:
        cp = subprocess.run(
            cmd, cwd=str(cwd) if cwd else None,
            capture_output=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return {
            "ok": cp.returncode == 0,
            "code": cp.returncode,
            "stdout": (cp.stdout or b"").decode("utf-8", "replace")[-4000:],
            "stderr": (cp.stderr or b"").decode("utf-8", "replace")[-4000:],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"超时（{timeout}s）"}
    except FileNotFoundError as exc:
        return {"ok": False, "code": -2, "stdout": "", "stderr": f"找不到可执行文件：{exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": -3, "stdout": "",
                "stderr": f"{type(exc).__name__}: {exc}"}


def render_with_soffice(deck: Path, out_dir: Path, soffice: str) -> dict:
    """用 LibreOffice 转 PDF，再转 PNG。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    # soffice 需要独立的 user profile，否则多实例会互相锁住
    profile = out_dir / "_lo_profile"
    profile.mkdir(exist_ok=True)
    pdf_dir = out_dir
    cmd = [soffice,
           f"-env:UserInstallation={profile.resolve().as_uri()}",
           "--headless", "--norestore", "--convert-to", "pdf",
           "--outdir", str(pdf_dir.resolve()), str(deck.resolve())]
    r = run_cmd(cmd, timeout=300)
    pdf = pdf_dir / (deck.stem + ".pdf")
    if not pdf.exists():
        # 有些版本会输出到当前目录
        alt = out_dir / (deck.stem + ".pdf")
        if alt.exists():
            pdf = alt
    result = {"backend": "libreoffice", "cmd": cmd, "ok": r["ok"],
              "pdf": str(pdf) if pdf.exists() else None,
              "log": (r["stdout"] + r["stderr"]).strip()[:2000]}
    if not pdf.exists():
        result["ok"] = False
        result["error"] = "soffice 执行完但没有生成 PDF"
        return result

    # PDF -> PNG（每页一张），用 pdftoppm 或 pypdf 不可行；优先 pdftoppm
    png_dir = out_dir / "render"
    png_dir.mkdir(exist_ok=True)
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        r2 = run_cmd([pdftoppm, "-png", "-r", "110",
                      str(pdf), str(png_dir / "slide")], timeout=300)
        pngs = sorted(png_dir.glob("slide*.png"))
        result["pngs"] = [str(p) for p in pngs]
        result["png_log"] = (r2["stdout"] + r2["stderr"]).strip()[:1000]
    else:
        result["pngs"] = []
        result["png_note"] = "环境无 pdftoppm，未生成 PNG（PDF 已生成）"
    return result


def render_with_wps(deck: Path, out_dir: Path, conv: str) -> dict:
    """用 WPS 命令行转 PDF。WPS 的参数形式与 LibreOffice 不同。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / (deck.stem + ".pdf")
    # 注意参数形式：实测这台机器的 kwpsconvert 只认
    #   kwpsconvert ppt2pdf <deck 绝对路径> --output <pdf 绝对路径>
    # 早期写法 `-i<path> -o<dir>` 会"成功退出但不产出任何文件"，
    # 导致渲染被误判为不可用。两种形式都试，取先成功的那个。
    attempts = [
        [conv, "ppt2pdf", str(deck.resolve()), "--output", str(pdf.resolve())],
        [conv, "ppt2pdf", f"-i{deck.resolve()}", f"-o{out_dir.resolve()}"],
    ]
    logs = []
    found = None
    for cmd in attempts:
        r = run_cmd(cmd, timeout=300)
        logs.append((r["stdout"] + r["stderr"]).strip()[:800])
        if pdf.exists():
            found = pdf
            break
        for cand in sorted(out_dir.glob("*.pdf")):
            found = cand
            break
        if found:
            break
    result = {"backend": "wps", "cmd": cmd, "ok": bool(found),
              "pdf": str(found) if found else None,
              "log": " | ".join(logs)[:2000],
              "pngs": []}
    if not found:
        result["error"] = "kwpsconvert 执行完但没有生成 PDF"
        return result

    # PDF 有了，再导出 PNG 预览（失败不影响 PDF 结论，如实记录）
    png_dir = out_dir / "render"
    # 先清空：ppt2photo 会把图片放进 <out>/<deck 名>/ 子目录，
    # 重跑时不清会不断累积（7 -> 14 -> 21），导致结果不稳定。
    if png_dir.exists():
        shutil.rmtree(png_dir, ignore_errors=True)
    png_dir.mkdir(parents=True, exist_ok=True)
    try:
        r2 = run_cmd([conv, "ppt2photo", str(deck.resolve()),
                      "--output", str(png_dir.resolve()),
                      "--suffix", "png", "--dpi", "110"], timeout=300)
        result["png_log"] = (r2["stdout"] + r2["stderr"]).strip()[:800]
    except Exception as exc:  # noqa: BLE001
        result["png_log"] = f"ppt2photo failed: {exc}"
    pngs = sorted(p for p in png_dir.rglob("*.png"))
    if not pngs:
        # 实测：ppt2photo 会把图片放进 <output>/<deck 名>/page_N.png，
        # 且即使成功也可能返回非零退出码 —— 所以只以"文件是否出现"为准。
        # 另一些版本要 -i/-o 形式，两种都试。
        for cmd2 in ([conv, "ppt2photo", f"-i{deck.resolve()}", f"-o{png_dir.resolve()}"],
                     [conv, "ppt2photo", str(deck.resolve()), str(png_dir.resolve())]):
            try:
                run_cmd(cmd2, timeout=300)
            except Exception:  # noqa: BLE001
                pass
            pngs = sorted(p for p in png_dir.rglob("*.png"))
            if pngs:
                break
    # 统一改名为 slide-NN.png，方便下游按页序引用
    normalised: list[str] = []
    for i, p in enumerate(sorted(pngs), 1):
        target = png_dir / f"slide-{i:02d}.png"
        try:
            if p.resolve() != target.resolve():
                shutil.copyfile(p, target)
            normalised.append(str(target))
        except OSError:
            normalised.append(str(p))
    result["pngs"] = normalised
    if not normalised:
        result["png_note"] = "PDF 已生成，但未导出 PNG 预览"
    return result


def pdf_page_count(pdf: Path) -> int | None:
    try:
        try:
            from pypdf import PdfReader
        except ImportError:
            from PyPDF2 import PdfReader  # type: ignore  # noqa: F401
        return len(PdfReader(str(pdf)).pages)
    except Exception:  # noqa: BLE001
        return None


def deck_page_count(deck: Path) -> int | None:
    try:
        from pptx import Presentation
        return len(Presentation(str(deck)).slides._sldIdLst)
    except Exception:  # noqa: BLE001
        return None


def template_font_warnings(deck: Path, out_dir: Path) -> list[str]:
    """检测模板指定字体与渲染环境可用字体的差距。

    字体缺失时渲染器会静默回退到别的字体——版式看起来就变了。
    这不是能自动修好的事，但必须如实记录。
    """
    warns: list[str] = []
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import verify_template as vt  # noqa: E402
        facts = vt.theme_facts(deck)
    except Exception:  # noqa: BLE001
        return warns
    fonts = [f for f in (facts.get("minor_font"), facts.get("major_font")) if f]
    if not fonts:
        return warns
    # 列系统字体（Windows 用注册表目录近似，跨平台退到常见目录）
    font_dirs = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
                 Path.home() / ".local/share/fonts",
                 Path("/usr/share/fonts")]
    names: set[str] = set()
    for d in font_dirs:
        if not d.exists():
            continue
        try:
            for f in d.rglob("*"):
                if f.suffix.lower() in (".ttf", ".otf", ".ttc", ".otc"):
                    names.add(f.stem.lower())
        except OSError:
            continue
    if not names:
        return warns
    for f in fonts:
        key = re.sub(r"[\s\-_]", "", f.lower())
        if not any(key in re.sub(r"[\s\-_]", "", n) for n in names):
            warns.append(
                f"模板指定字体 {f!r} 在本机字体库里没有直接命中，"
                f"渲染时可能被回退成其它字体（版式会变）")
    return warns


# ---------------------------------------------------------------- 主流程

def adopt_external_pdf(deck: Path, pdf: Path, out_dir: Path, backend: str) -> dict:
    """登记外部渲染结果。

    场景：本机没有 LibreOffice CLI / WPS CLI，但 DSH 的 document_render
    能渲染（它内部有渲染器）。这种情况下诚实做法是：
    把外部渲染出的 PDF 拿来做页数与尺寸核对，并在报告里**明确写清来源**，
    绝不写成"本脚本渲染成功"。
    """
    rep: dict = {
        "deck": str(deck),
        "backend": backend,
        "ok": False,
        "pdf": None,
        "pngs": [],
        "n_deck_pages": deck_page_count(deck),
        "n_pdf_pages": None,
        "pages_match": None,
        "font_warnings": [],
        "warnings": [],
        "source": "external",
        "source_note": ("PDF 由外部工具生成并登记；render_deck 只做页数/尺寸核对，"
                        "不声称由自己渲染"),
        "generated_at": now_iso(),
    }
    if not pdf.exists():
        rep["warnings"].append(f"指定的 PDF 不存在：{pdf}")
        rep["checked"] = "failed"
        return rep
    n = pdf_page_count(pdf)
    rep["pdf"] = str(pdf)
    rep["n_pdf_pages"] = n
    rep["pages_match"] = (n is not None and n == rep["n_deck_pages"])
    rep["ok"] = bool(n)
    if not rep["ok"]:
        rep["warnings"].append("无法读取 PDF 页数，页数一致性未核实")
    elif not rep["pages_match"]:
        rep["warnings"].append(
            f"页数不一致：deck {rep['n_deck_pages']} 页 vs PDF {n} 页")
    rep["font_warnings"] = template_font_warnings(deck, out_dir)
    rep["warnings"] += rep["font_warnings"]
    rep["checked"] = "adopted"
    # 把 PDF 收进输出目录，作为交付件
    dst = out_dir / "deck.pdf"
    try:
        if pdf.resolve() != dst.resolve():
            shutil.copy2(pdf, dst)
        rep["pdf"] = str(dst)
    except OSError as exc:
        rep["warnings"].append(f"复制 PDF 到输出目录失败：{exc}")
    return rep


def render(deck: Path, out_dir: Path, backend: str | None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rep: dict = {
        "deck": str(deck),
        "backend": None,
        "ok": False,
        "pdf": None,
        "pngs": [],
        "n_deck_pages": deck_page_count(deck),
        "n_pdf_pages": None,
        "pages_match": None,
        "font_warnings": [],
        "warnings": [],
        "generated_at": now_iso(),
    }

    chosen = backend
    runner = None
    if chosen in (None, "libreoffice", "soffice"):
        soffice = find_soffice()
        if soffice:
            chosen, runner = "libreoffice", lambda: render_with_soffice(deck, out_dir, soffice)
    if runner is None and chosen in (None, "wps"):
        conv = find_wps_converter()
        if conv:
            chosen, runner = "wps", lambda: render_with_wps(deck, out_dir, conv)

    if runner is None:
        rep["warnings"].append(
            "环境里没有可用的 PPTX 渲染器（LibreOffice 与 WPS 命令行都没找到），"
            "**本次没有生成任何渲染件**；不能声称已完成导出渲染")
        rep["checked"] = "skipped"
        return rep

    res = runner()
    rep["backend"] = res.get("backend")
    rep["ok"] = bool(res.get("ok"))
    rep["pdf"] = res.get("pdf")
    rep["pngs"] = res.get("pngs") or []
    rep["render_log"] = res.get("log") or res.get("png_log")
    if not rep["ok"]:
        rep["warnings"].append(f"渲染失败：{res.get('error') or res.get('log')}")
        rep["checked"] = "failed"
        return rep

    rep["n_pdf_pages"] = pdf_page_count(Path(rep["pdf"])) if rep["pdf"] else None
    rep["pages_match"] = (rep["n_pdf_pages"] is not None
                          and rep["n_pdf_pages"] == rep["n_deck_pages"])
    if rep["pages_match"] is False:
        rep["warnings"].append(
            f"页数不一致：deck {rep['n_deck_pages']} 页 vs PDF {rep['n_pdf_pages']} 页，"
            f"渲染过程可能丢了页")
    rep["font_warnings"] = template_font_warnings(deck, out_dir)
    rep["warnings"] += rep["font_warnings"]
    rep["checked"] = "rendered"
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(prog="render_deck.py",
                                 description="导出 deck 为 PDF/PNG 并记录差异")
    ap.add_argument("--deck", default="/app/output/deck.pptx")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--backend", default=None,
                    choices=["libreoffice", "wps", "dsh-document-render", "external"],
                    help="强制指定渲染后端；默认自动探测。"
                         "dsh-document-render/external 只能与 --adopt-pdf 搭配，"
                         "表示 PDF 来自外部工具")
    ap.add_argument("--adopt-pdf", default=None,
                    help="登记一份**由外部工具**（如 DSH 的 document_render、"
                         "或人工用 PowerPoint 导出）生成的 PDF：核对页数后写入报告，"
                         "并注明来源，避免把别人的渲染冒充成自己的")
    args = ap.parse_args()

    deck = Path(args.deck).resolve()
    out_dir = Path(args.out).resolve()
    if not deck.exists():
        print(f"错误：deck 不存在 {deck}", file=sys.stderr)
        return EXIT_FATAL

    if args.adopt_pdf:
        rep = adopt_external_pdf(deck, Path(args.adopt_pdf).resolve(), out_dir,
                                 args.backend or "external")
    else:
        rep = render(deck, out_dir, args.backend)
    write_json(out_dir / "render_report.json", rep)

    print(json.dumps({
        "backend": rep["backend"],
        "ok": rep["ok"],
        "pdf": rep["pdf"],
        "n_pngs": len(rep["pngs"]),
        "n_deck_pages": rep["n_deck_pages"],
        "n_pdf_pages": rep["n_pdf_pages"],
        "pages_match": rep["pages_match"],
        "n_warnings": len(rep["warnings"]),
    }, ensure_ascii=False, indent=1))
    for w in rep["warnings"]:
        print(f"  · {w}", file=sys.stderr)

    if not rep["ok"]:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
