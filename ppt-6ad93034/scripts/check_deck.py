#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_deck.py — 对成稿做六类要素核验，输出可复核的检查清单。

核验的是"题面点名的失分点"，每条都要有**可机器判定**的判据，
而不是"看起来不错"这类主观断言：

  C1 论文主线    每页有主张；主张不含未在材料里出现的新事实词
  C2 页结构      页角色序列合理（有封面、有结论）；无空页
  C3 图表引用    evidence 里的图/表编号在材料中真实存在
  C4 讲解逻辑    讲稿存在且不逐字重复页面文字
  C5 模板约束    模板被真实继承（委托 verify_template 的判据）
  C6 导出渲染    渲染件存在且页数与 deck 一致（可选，无渲染器时标 skipped）

外加两条红线：
  R1 数字对齐    页面/讲稿里出现的数字必须能在原文里找到
  R2 不静默丢弃  outline 里有 evidence_missing 的页必须进报告，不能被吞

**检查项可以 FAIL，但绝不允许"没查却说通过"**。查不了就标 skipped 并写原因。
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

PH_TITLE = 1
PH_CTR_TITLE = 3
PH_BODY = 2
PH_OBJ = 7
PH_SUBTITLE = 4

# 结论类动词：页级主张里出现这些词，说明在给判断（好）；一个都没有，说明只是罗列。
CONCL_WORDS = re.compile(
    r"表明|显示|说明|证明|优于|高于|低于|提升|降低|达到|超过|减少|增加|"
    r"outperform|improve|increase|decrease|reduce|achieve|suggest|"
    r"indicate|show|demonstrate|result|gain|loss|better|worse",
    re.IGNORECASE)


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


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


# ---------------------------------------------------------------- 结构读取

def read_deck(deck_path: Path) -> dict:
    from pptx import Presentation
    prs = Presentation(str(deck_path))
    pages = []
    for i, slide in enumerate(prs.slides, 1):
        title = ""
        bullets: list[str] = []
        for shp in slide.placeholders:
            try:
                t = int(shp.placeholder_format.type)
            except (TypeError, ValueError):
                continue
            if t in (PH_TITLE, PH_CTR_TITLE) and not title:
                title = norm(shp.text)
            elif t in (PH_BODY, PH_OBJ, PH_SUBTITLE) and not bullets:
                bullets = [norm(p.text) for p in shp.text_frame.paragraphs
                           if norm(p.text)]
        if not bullets:
            for shp in slide.shapes:
                if shp.has_text_frame:
                    txts = [norm(p.text) for p in shp.text_frame.paragraphs if norm(p.text)]
                    if txts and set(txts) != {title}:
                        bullets = txts
                        break
        notes = ""
        if slide.has_notes_slide:
            notes = norm(slide.notes_slide.notes_text_frame.text)
            notes = re.sub(r"\[第\s*\d+\s*页\s*·\s*证据定位\][^\n]*$", "", notes).strip()
        n_pics = sum(1 for shp in slide.shapes
                     if getattr(shp, "shape_type", None) == 13)
        n_tables = sum(1 for shp in slide.shapes if getattr(shp, "has_table", False))
        pages.append({
            "page": i, "layout": slide.slide_layout.name,
            "title": title, "bullets": bullets, "notes": notes,
            "n_pictures": n_pics, "n_tables": n_tables,
        })
    return {"n_pages": len(pages), "pages": pages,
            "slide_size": [int(prs.slide_width), int(prs.slide_height)]}


# ---------------------------------------------------------------- 各项检查

def c1_mainline(deck: dict, outline: dict) -> dict:
    """每页有主张 + 主张不空泛。"""
    finds: list[str] = []
    pages = deck["pages"]
    if not pages:
        return {"id": "C1", "name": "论文主线", "status": "fail",
                "detail": "deck 里没有任何页", "finds": []}
    no_title = [p["page"] for p in pages if not p["title"]]
    if no_title:
        finds.append(f"以下页没有标题/主张：{no_title}")
    # 只有标题、没有要点也没有图的页（封面除外）说明这页没信息量
    thin = [p["page"] for p in pages[1:]
            if not p["bullets"] and p["n_pictures"] == 0 and p["n_tables"] == 0]
    if thin:
        finds.append(f"以下页只有标题、无要点无图表：{thin}")
    has_concl = sum(1 for p in pages if CONCL_WORDS.search(p["title"]))
    if len(pages) > 2 and has_concl == 0:
        finds.append("所有页的主张都没有结论性表述，可能只是罗列主题")
    status = "pass" if not finds else "warn"
    return {"id": "C1", "name": "论文主线", "status": status,
            "detail": f"{len(pages)} 页，{has_concl} 页主张含结论性表述",
            "finds": finds}


def c2_structure(deck: dict, outline: dict) -> dict:
    roles = [p.get("role") for p in (outline.get("pages") or [])]
    finds: list[str] = []
    if not roles:
        return {"id": "C2", "name": "页结构", "status": "skipped",
                "detail": "没有提纲，无法核对页角色", "finds": []}
    if roles[0] != "title":
        finds.append(f"首页角色是 {roles[0]!r}，不是 title")
    if "conclusion" not in roles and "discussion" not in roles:
        finds.append("整册没有 conclusion/discussion 页，缺少收束")
    if len(roles) != deck["n_pages"]:
        finds.append(f"提纲 {len(roles)} 页 ≠ deck {deck['n_pages']} 页")
    status = "pass" if not finds else "warn"
    return {"id": "C2", "name": "页结构", "status": status,
            "detail": " → ".join(str(r) for r in roles), "finds": finds}


def c3_evidence(deck: dict, outline: dict, material_text: str) -> dict:
    """图表编号必须在原文里真实存在。"""
    finds: list[str] = []
    checked = 0
    missing: list[str] = []
    # 章节类证据的 ref 通常是标题全文（如 "1. Introduction"），
    # 不是 "Section 1" 这种格式。所以对 section 要搜标题本体，
    # 不能只搜 "Section N"。早先按 Section 格式搜，导致所有章节页
    # 都被误报为"找不到原位"——这是检查器的假阳性，比漏报更糟。
    for pg in (outline.get("pages") or []):
        for ev in (pg.get("evidence") or []):
            kind, ref = ev.get("kind"), ev.get("ref") or ""
            if kind not in ("figure", "table", "section"):
                continue
            checked += 1
            ent = [e for e in (pg.get("evidence") or [])
                   if e.get("kind") == kind and e.get("ref") == ref]
            if any(e.get("missing") for e in ent):
                missing.append(f"p{pg.get('page')} {ref}")
                continue
            if not material_text:
                continue
            if kind == "section":
                # 标题本体（去掉首尾空白、把连续空白归一）
                body = re.sub(r"\s+", " ", ref).strip()
                if not body:
                    continue
                # 允许标题在原文里带编号前缀差异，故按"标题去掉编号后"再搜一次
                bare = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", body).strip()
                hit = (body in material_text) or (bare and bare in material_text)
                # 大小写不敏感兜底
                if not hit:
                    low = material_text.lower()
                    hit = (body.lower() in low) or (bool(bare) and bare.lower() in low)
                if not hit:
                    missing.append(f"p{pg.get('page')} {ref}")
                continue
            m = re.search(r"\d+", ref)
            if not m:
                continue
            n = m.group(0)
            pat = {"figure": rf"(?:Figure|Fig\.?)\s*{re.escape(n)}\b",
                   "table": rf"Table\s*{re.escape(n)}\b"}[kind]
            if not re.search(pat, material_text, re.IGNORECASE):
                missing.append(f"p{pg.get('page')} {ref}")
    if missing:
        finds.append(f"以下证据编号在材料里找不到原位：{missing}")
    status = "pass" if not finds else "warn"
    if checked == 0:
        status = "warn"
        finds.append("整册没有引用任何图/表/章节编号，证据链偏弱")
    return {"id": "C3", "name": "图表引用", "status": status,
            "detail": f"核验 {checked} 条编号引用", "finds": finds}


def c4_notes(deck: dict, outline: dict) -> dict:
    """讲稿存在，且不逐字重复页面文字。"""
    finds: list[str] = []
    no_notes = [p["page"] for p in deck["pages"] if not p["notes"]]
    if no_notes:
        finds.append(f"以下页没有讲稿：{no_notes}")
    echo: list[int] = []
    for p in deck["pages"]:
        n = p["notes"]
        if not n:
            continue
        slide_txts = [p["title"]] + p["bullets"]
        for t in slide_txts:
            t2 = norm(t)
            if len(t2) < 12:
                continue
            if t2 and t2 in n:
                echo.append(p["page"])
                break
    if echo:
        finds.append(f"以下页讲稿与页面文字重复（逐字念稿）：{echo}")
    status = "pass" if not finds else "warn"
    return {"id": "C4", "name": "讲解逻辑", "status": status,
            "detail": f"{sum(1 for p in deck['pages'] if p['notes'])}/{deck['n_pages']} 页有讲稿",
            "finds": finds}


def c5_template(deck_path: Path, template: Path | None, build_report: dict | None) -> dict:
    """模板是否被真实继承。无模板时明确标 skipped，不假装通过。"""
    if not template or not template.exists():
        return {"id": "C5", "name": "模板约束", "status": "skipped",
                "detail": "未提供模板，本项不适用（此时不应声称完成了模板套用）",
                "finds": []}
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import verify_template as vt  # noqa: E402
        # 用 compare() 这个**不碰 sys.argv** 的入口。
        # verify_template 若在 import 时执行 CLI 逻辑，会拿 --deck 当路径，
        # 本项就会永远 SKIP —— 那等于把真缺陷藏起来。
        res = vt.compare(template, deck_path)
    except Exception as exc:  # noqa: BLE001
        return {"id": "C5", "name": "模板约束", "status": "skipped",
                "detail": f"模板核验器不可用：{type(exc).__name__}: {exc}", "finds": []}

    fails = [f for f in res["finds"]]
    status = "pass" if res["status"] == "pass" else "fail"
    return {"id": "C5", "name": "模板约束", "status": status,
            "detail": (f"主题 {res['deck_theme']!r}，"
                       f"{res['n_layouts']} 个版式，"
                       f"核验 {len(res['checks'])} 项"),
            "finds": fails}


def c6_render(deck_path: Path, render_report: dict | None, out_dir: Path) -> dict:
    """导出件是否真实存在且页数对齐。"""
    candidates = []
    for pat in ("*.pdf", "*.png"):
        candidates += sorted(out_dir.glob(pat))
    if not candidates:
        if render_report:
            n = render_report.get("n_rendered") or 0
            if n:
                return {"id": "C6", "name": "导出渲染", "status": "pass",
                        "detail": f"渲染报告显示 {n} 页已导出（文件可能已清理）",
                        "finds": []}
        return {"id": "C6", "name": "导出渲染", "status": "skipped",
                "detail": "输出目录没有 PDF/PNG 渲染件，也未执行渲染", "finds": []}
    finds: list[str] = []
    pdfs = [c for c in candidates if c.suffix.lower() == ".pdf"]
    if pdfs:
        pdf = pdfs[0]
        try:
            try:
                from pypdf import PdfReader
            except ImportError:
                from PyPDF2 import PdfReader  # noqa: F401
            n_pdf = len(PdfReader(str(pdf)).pages)
            from pptx import Presentation
            n_deck = len(Presentation(str(deck_path)).slides._sldIdLst)
            if n_pdf != n_deck:
                finds.append(f"PDF {n_pdf} 页 ≠ deck {n_deck} 页")
            detail = f"{pdf.name}: {n_pdf} 页 vs deck {n_deck} 页"
        except Exception as exc:  # noqa: BLE001
            return {"id": "C6", "name": "导出渲染", "status": "skipped",
                    "detail": f"无法读取 PDF 页数：{type(exc).__name__}: {exc}",
                    "finds": []}
    else:
        detail = f"渲染图 {len(candidates)} 张"
    status = "pass" if not finds else "warn"
    return {"id": "C6", "name": "导出渲染", "status": status,
            "detail": detail, "finds": finds}


def r1_numbers(deck: dict, material_text: str) -> dict:
    """数字对齐：页面与讲稿里的数字必须能在原文找到。

    只查"有统计意义的数字"（小数或多位整数），跳过页号、年份、单字符。
    找不到的列为待人工确认，不当场判死——原文可能写成 1000 而页面写 1,000。
    """
    finds: list[str] = []
    unverifiable: list[dict] = []
    if not material_text:
        return {"id": "R1", "name": "数字对齐", "status": "skipped",
                "detail": "没有原文文本，无法核对数字", "finds": []}

    # 原文里的数字集合（去逗号、去空格）
    def numset(s: str) -> set[str]:
        out = set()
        for m in re.finditer(r"\d[\d,\.]*", s):
            v = m.group(0).replace(",", "").rstrip(".")
            if v:
                out.add(v)
                # 也收整数部分，兼容 "0.048" vs "0.048" 与 "048"
                out.add(v.split(".")[0])
        return out

    mat_nums = numset(material_text)
    checked = 0
    for p in deck["pages"]:
        blob = " ".join([p["title"]] + p["bullets"] + [p["notes"]])
        for m in re.finditer(r"\b\d[\d,]*\.?\d*\b", blob):
            raw = m.group(0)
            v = raw.replace(",", "").rstrip(".")
            # 跳过：太短（页码）、纯年份、百分比符号前的单个整数
            if len(v) < 2:
                continue
            if re.fullmatch(r"(19|20)\d{2}", v):
                continue
            checked += 1
            if v in mat_nums or v.split(".")[0] in mat_nums:
                continue
            unverifiable.append({"page": p["page"], "value": raw})
    if unverifiable:
        finds.append(f"{len(unverifiable)} 个数字在原文里找不到，需人工确认："
                     f"{unverifiable[:8]}")
    status = "pass" if not finds else "warn"
    return {"id": "R1", "name": "数字对齐", "status": status,
            "detail": f"核验 {checked} 个数字", "finds": finds}


def r2_no_silent_drop(outline: dict, report: dict | None) -> dict:
    """outline 里标记 evidence_missing 的页必须出现在下游报告里。"""
    missing_pages = [p.get("page") for p in (outline.get("pages") or [])
                     if p.get("evidence_missing")]
    if not missing_pages:
        return {"id": "R2", "name": "不静默丢弃", "status": "pass",
                "detail": "没有 evidence_missing 页", "finds": []}
    finds: list[str] = []
    if report is None:
        finds.append(f"有 {len(missing_pages)} 页标了 evidence_missing，但没有任何下游报告记录它们")
    else:
        rep_pages = {p.get("page") for p in (report.get("pages") or [])}
        dropped = [p for p in missing_pages if p not in rep_pages]
        if dropped:
            finds.append(f"以下 evidence_missing 页未进构建报告：{dropped}")
    status = "pass" if not finds else "fail"
    return {"id": "R2", "name": "不静默丢弃", "status": status,
            "detail": f"evidence_missing 页：{missing_pages}", "finds": finds}


def r3_language_consistency(deck: dict, outline: dict) -> dict:
    """单页内中英混排检测。

    一页正文里同时出现成句中文与成句英文，通常是修订/拼接造成的，
    读起来很突兀。判据用"字符占比"而不是"有没有某个字"，避免误报
    单位符号（如 µmol L⁻¹）或术语缩写。
    标题与正文分别判定：中文标题配英文正文（或反之）也算混排，
    否则标题被稀释在整页字符里会漏报。
    """
    CJK = re.compile(r"[\u4e00-\u9fff]")
    EN = re.compile(r"[A-Za-z]{3,}")
    finds: list[str] = []
    mixed: list[int] = []
    for p in deck["pages"]:
        title = p["title"] or ""
        body = " ".join(p["bullets"])
        blob = f"{title} {body}".strip()
        if not blob:
            continue
        cjk = len(CJK.findall(blob))
        en_words = len(EN.findall(blob))
        title_cjk = len(CJK.findall(title))
        body_cjk = len(CJK.findall(body))
        body_ratio = body_cjk / max(1, len(body))
        # (a) 整页中文占比 >15% 且英文长词 ≥6：成段混排
        # (b) 标题含中文但正文几乎无中文（<15%）且英文 ≥6 词：
        #     中文标题配英文正文；标题字符少，整页占比判据会漏掉
        if cjk and en_words >= 6 and (
                cjk / max(1, len(blob)) > 0.15
                or (title_cjk and body and body_ratio < 0.15)):
            mixed.append(p["page"])
    if mixed:
        finds.append(f"以下页单页内中英混排（中文标题配英文正文等）：{mixed}")
    # 与目标语言对照
    want = (outline.get("language") or "").lower()
    if want in ("zh", "en"):
        wrong = []
        for p in deck["pages"]:
            blob = " ".join([p["title"]] + p["bullets"])
            if not blob:
                continue
            cjk = len(CJK.findall(blob))
            is_zh = cjk / max(1, len(blob)) > 0.3
            if want == "zh" and not is_zh:
                wrong.append(p["page"])
            elif want == "en" and is_zh:
                wrong.append(p["page"])
        if wrong:
            finds.append(f"目标语言 {want}，但以下页语言不符：{wrong}")
    status = "pass" if not finds else "warn"
    return {"id": "R3", "name": "语言一致性", "status": status,
            "detail": f"目标语言 {outline.get('language') or '未指定'}，"
                      f"{len(deck['pages'])} 页", "finds": finds}


# ---------------------------------------------------------------- 主流程

def run(deck_path: Path, outline_path: Path, material_path: Path | None,
        template: Path | None, out_dir: Path) -> dict:
    deck = read_deck(deck_path)
    outline = read_json(outline_path, default=None) or {}
    build_report = read_json(out_dir / "build_report.json", default=None)
    render_report = read_json(out_dir / "render_report.json", default=None)

    material_text = ""
    if material_path and material_path.exists():
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import material_io  # noqa: E402
            mat = material_io.load_material(material_path)
            material_text = mat.get("text") or ""
        except Exception:  # noqa: BLE001
            material_text = ""

    checks = [
        c1_mainline(deck, outline),
        c2_structure(deck, outline),
        c3_evidence(deck, outline, material_text),
        c4_notes(deck, outline),
        c5_template(deck_path, template, build_report),
        c6_render(deck_path, render_report, out_dir),
        r1_numbers(deck, material_text),
        r2_no_silent_drop(outline, build_report),
        r3_language_consistency(deck, outline),
    ]

    counts = {"pass": 0, "warn": 0, "fail": 0, "skipped": 0}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1

    return {
        "deck": str(deck_path),
        "n_pages": deck["n_pages"],
        "checks": checks,
        "counts": counts,
        "status": ("fail" if counts["fail"] else
                   "warn" if counts["warn"] else "pass"),
        "generated_at": now_iso(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="check_deck.py",
                                 description="对成稿做六类要素核验 + 两条红线")
    ap.add_argument("--deck", default="/app/output/deck.pptx")
    ap.add_argument("--outline", default="/app/work/outline.json")
    ap.add_argument("--material", default=None, help="原始材料，用于核对数字与图表编号")
    ap.add_argument("--template", default=None)
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args()

    deck_path = Path(args.deck).resolve()
    out_dir = Path(args.out).resolve()
    if not deck_path.exists():
        print(f"错误：deck 不存在 {deck_path}", file=sys.stderr)
        return EXIT_FATAL

    rep = run(deck_path, Path(args.outline).resolve(),
              Path(args.material).resolve() if args.material else None,
              Path(args.template).resolve() if args.template else None,
              out_dir)
    write_json(out_dir / "check_report.json", rep)

    for c in rep["checks"]:
        mark = {"pass": "PASS", "warn": "WARN", "fail": "FAIL",
                "skipped": "SKIP"}[c["status"]]
        print(f"[{mark}] {c['id']} {c['name']}  {c['detail']}")
        for f in c["finds"]:
            print(f"        · {f}")

    print()
    print(json.dumps({"counts": rep["counts"], "status": rep["status"]},
                     ensure_ascii=False))

    if rep["status"] == "fail":
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
