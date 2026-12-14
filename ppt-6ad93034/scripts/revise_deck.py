#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""revise_deck.py — 演示稿迭代：按修订指令改稿，并留下**可回退、可逐页比对**的版本记录。

这是本题区别于"一次性生成"的核心能力。设计要点：

  1. **每个版本存档**：每次修订前把当前 deck 复制成 vN.pptx，并写一份
     结构快照 vN.json。任何版本都能拿回来，也能并排比对。
  2. **修订指令逐条可执行、可拒绝**：指令是数据（JSON），不是自由文本。
     不认识的指令类型 -> 明确报"不支持"，而不是猜着改。
  3. **diff 是结构化的**：按页列出增/删/改的标题、要点、讲稿、图。
     **不是文件级二进制差异**——那种 diff 对审稿人没意义。
  4. **每次修改记录理由与回退方式**：change_log 里写 what/why/how_to_revert，
     满足题面"改了什么、为什么、如何回退"三件事。
  5. **不静默丢内容**：删页/删要点必须在指令里显式 give，并且存档里保留旧版本，
     随时能恢复。

指令格式（JSON 数组）：
[
  {"op": "retitle", "page": 2, "text": "新标题"},
  {"op": "set_bullets", "page": 3, "bullets": ["a", "b"]},
  {"op": "add_bullet", "page": 3, "text": "新增要点"},
  {"op": "remove_bullet", "page": 3, "index": 1},
  {"op": "set_notes", "page": 4, "text": "新讲稿"},
  {"op": "delete_page", "page": 5},
  {"op": "move_page", "from": 6, "to": 2},
  {"op": "replace_text", "page": 2, "find": "旧词", "replace": "新词"}
]

用法：
    python scripts/revise_deck.py --deck /app/output/deck.pptx \
        --revisions revisions.json --out /app/output
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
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
EMU_PER_PT = 12700

PH_TITLE = 1
PH_CTR_TITLE = 3
PH_BODY = 2
PH_OBJ = 7
PH_SUBTITLE = 4

SUPPORTED_OPS = {
    "retitle", "set_bullets", "add_bullet", "remove_bullet",
    "set_notes", "delete_page", "move_page", "replace_text",
}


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


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ph_type(shp) -> int | None:
    try:
        return int(shp.placeholder_format.type)
    except (TypeError, ValueError):
        return None


def find_ph(slide, kinds: set):
    for shp in slide.placeholders:
        t = ph_type(shp)
        if t is not None and t in kinds:
            return shp
    return None


# ---------------------------------------------------------------- 结构快照

def snapshot_deck(deck_path: Path) -> dict:
    """把 deck 的**可比较结构**提出来。

    只取有审稿意义的东西：每页的标题、要点、讲稿、图与表的条数。
    形状坐标、颜色这类不进快照——它们不构成"内容修订"，
    进了反而让 diff 噪声淹没真改动。
    """
    from pptx import Presentation
    prs = Presentation(str(deck_path))
    pages = []
    for i, slide in enumerate(prs.slides, 1):
        title_ph = find_ph(slide, {PH_TITLE, PH_CTR_TITLE})
        title = (title_ph.text or "").strip() if title_ph is not None else ""
        bullets: list[str] = []
        body_ph = find_ph(slide, {PH_BODY, PH_OBJ, PH_SUBTITLE})
        if body_ph is not None and (body_ph.text or "").strip():
            bullets = [p.text.strip() for p in body_ph.text_frame.paragraphs
                       if p.text.strip()]
        # 文本框里的正文（模板无占位符时的回退路径）
        if not bullets:
            for shp in slide.shapes:
                if shp.has_text_frame and shp != title_ph:
                    txt = (shp.text or "").strip()
                    if txt and not txt.startswith("["):
                        bullets = [p.text.strip() for p in shp.text_frame.paragraphs
                                   if p.text.strip()]
                        break
        notes = ""
        if slide.has_notes_slide:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
        n_pics = sum(1 for shp in slide.shapes
                     if shp.shape_type == 13 or hasattr(shp, "image"))
        n_tables = sum(1 for shp in slide.shapes if getattr(shp, "has_table", False))
        pages.append({
            "page": i,
            "layout": slide.slide_layout.name,
            "title": title,
            "bullets": bullets,
            "notes": notes,
            "n_pictures": n_pics,
            "n_tables": n_tables,
        })
    return {
        "n_pages": len(pages),
        "pages": pages,
        "sha256": sha256_file(deck_path),
        "bytes": deck_path.stat().st_size,
        "at": now_iso(),
    }


def diff_snapshots(a: dict, b: dict) -> dict:
    """逐页比对两份快照。返回结构化差异。"""
    pa = {p["page"]: p for p in (a.get("pages") or [])}
    pb = {p["page"]: p for p in (b.get("pages") or [])}
    changed: list[dict] = []

    common = sorted(set(pa) & set(pb))
    for i in common:
        A, B = pa[i], pb[i]
        fields = []
        if A["title"] != B["title"]:
            fields.append({"field": "title", "before": A["title"], "after": B["title"]})
        if A["bullets"] != B["bullets"]:
            fields.append({"field": "bullets",
                           "before": A["bullets"], "after": B["bullets"],
                           "n_before": len(A["bullets"]), "n_after": len(B["bullets"])})
        if A["notes"] != B["notes"]:
            fields.append({"field": "notes", "before": A["notes"], "after": B["notes"]})
        if A["n_pictures"] != B["n_pictures"]:
            fields.append({"field": "n_pictures",
                           "before": A["n_pictures"], "after": B["n_pictures"]})
        if A["n_tables"] != B["n_tables"]:
            fields.append({"field": "n_tables",
                           "before": A["n_tables"], "after": B["n_tables"]})
        if A["layout"] != B["layout"]:
            fields.append({"field": "layout", "before": A["layout"], "after": B["layout"]})
        if fields:
            changed.append({"page": i, "changed_fields": fields})

    return {
        "n_pages_before": len(a.get("pages") or []),
        "n_pages_after": len(b.get("pages") or []),
        "n_changed_pages": len(changed),
        "changed": changed,
        "unchanged_pages": [i for i in common
                            if i not in {c["page"] for c in changed}],
        "sha256_before": a.get("sha256"),
        "sha256_after": b.get("sha256"),
    }


# ---------------------------------------------------------------- 指令执行

def _set_para_text(tf, texts: list[str], size_pt: float | None = None) -> None:
    tf.word_wrap = True
    tf.text = ""
    for i, t in enumerate(texts):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.text = t
        if size_pt is not None:
            try:
                from pptx.util import Pt
                for run in para.runs:
                    run.font.size = Pt(size_pt)
            except Exception:  # noqa: BLE001
                pass


def apply_revision(prs, rev: dict, page_slides: list, base_len: int) -> dict:
    """执行单条修订指令，返回 {ok, detail, revert_hint}。

    页面编号按**修订前的 deck**编号；删页会改变后续页号，所以一次
    只应用一条、重新编号，避免"删页后所有索引错位"这种经典错误。
    """
    op = rev.get("op")
    if op not in SUPPORTED_OPS:
        return {"ok": False, "detail": f"不支持的指令类型 {op!r}，"
                                       f"可用：{sorted(SUPPORTED_OPS)}"}

    def get_slide(page_no):
        if not isinstance(page_no, int) or not (1 <= page_no <= len(prs.slides._sldIdLst)):
            return None
        return prs.slides[page_no - 1]

    if op == "delete_page":
        pno = rev.get("page")
        if not isinstance(pno, int) or not (1 <= pno <= len(prs.slides._sldIdLst)):
            return {"ok": False, "detail": f"页号越界：{pno}（当前共 {len(prs.slides._sldIdLst)} 页）"}
        if len(prs.slides._sldIdLst) <= 1:
            return {"ok": False, "detail": "拒绝删除最后一页：deck 至少要有一页"}
        sldIdLst = prs.slides._sldIdLst
        rId = sldIdLst[pno - 1].rId
        old = snapshot_slide_quick(prs.slides[pno - 1])
        prs.part.drop_rel(rId)
        del sldIdLst[pno - 1]
        return {"ok": True,
                "detail": f"删除第 {pno} 页（原内容：{old['title'][:40]!r}）",
                "revert_hint": f"从上一版本存档 vN.pptx 恢复该页，或重新插入一条 add_page 指令"}

    if op == "move_page":
        frm, to = rev.get("from"), rev.get("to")
        n = len(prs.slides._sldIdLst)
        if not (isinstance(frm, int) and isinstance(to, int)):
            return {"ok": False, "detail": "move_page 需要整数 from/to"}
        if not (1 <= frm <= n and 1 <= to <= n):
            return {"ok": False, "detail": f"页号越界：from={frm} to={to}（共 {n} 页）"}
        if frm == to:
            return {"ok": True, "detail": f"第 {frm} 页移到原位，无变化"}
        sldIdLst = prs.slides._sldIdLst
        el = sldIdLst[frm - 1]
        old_title = snapshot_slide_quick(prs.slides[frm - 1])["title"]
        sldIdLst.remove(el)
        sldIdLst.insert(to - 1, el)
        return {"ok": True,
                "detail": f"第 {frm} 页（{old_title[:30]!r}）移到第 {to} 位",
                "revert_hint": f"再执行一次 move_page from={to} to={frm}"}

    slide = get_slide(rev.get("page"))
    if slide is None:
        return {"ok": False, "detail": f"页号越界或缺失：page={rev.get('page')}"}

    if op == "retitle":
        text = rev.get("text")
        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "detail": "retitle 需要非空 text"}
        ph = find_ph(slide, {PH_TITLE, PH_CTR_TITLE})
        old = (ph.text or "") if ph is not None else ""
        if ph is not None:
            ph.text = text.strip()
        else:
            # 无标题占位符：改第一个文本框
            for shp in slide.shapes:
                if shp.has_text_frame and (shp.text or "").strip():
                    shp.text_frame.text = text.strip()
                    break
            else:
                return {"ok": False, "detail": f"第 {rev['page']} 页没有可改的标题"}
        return {"ok": True, "detail": f"第 {rev['page']} 页标题改为 {text.strip()[:40]!r}",
                "revert_hint": f"retitle page={rev['page']} text={old!r}"}

    if op == "set_bullets":
        bullets = rev.get("bullets")
        if not isinstance(bullets, list) or not bullets:
            return {"ok": False, "detail": "set_bullets 需要非空数组（清空请用独立指令）"}
        ph = find_ph(slide, {PH_BODY, PH_OBJ, PH_SUBTITLE})
        old = [p.text for p in ph.text_frame.paragraphs] if ph is not None else []
        if ph is None:
            return {"ok": False, "detail": f"第 {rev['page']} 页没有正文占位符"}
        _set_para_text(ph.text_frame, [str(b) for b in bullets], 20.0)
        if len(bullets) > len(old):
            return {"ok": True,
                    "detail": f"第 {rev['page']} 页要点 {len(old)}→{len(bullets)} 条；"
                              f"条目变多可能需要复查是否溢出",
                    "revert_hint": f"set_bullets page={rev['page']} bullets={old!r}"}
        return {"ok": True, "detail": f"第 {rev['page']} 页要点 {len(old)}→{len(bullets)} 条",
                "revert_hint": f"set_bullets page={rev['page']} bullets={old!r}"}

    if op in ("add_bullet", "remove_bullet"):
        ph = find_ph(slide, {PH_BODY, PH_OBJ, PH_SUBTITLE})
        if ph is None:
            return {"ok": False, "detail": f"第 {rev['page']} 页没有正文占位符"}
        tf = ph.text_frame
        old = [p.text for p in tf.paragraphs]
        if op == "add_bullet":
            text = rev.get("text")
            if not isinstance(text, str) or not text.strip():
                return {"ok": False, "detail": "add_bullet 需要非空 text"}
            if not old or (len(old) == 1 and not old[0].strip()):
                tf.text = text.strip()
            else:
                para = tf.add_paragraph()
                para.text = text.strip()
                try:
                    from pptx.util import Pt
                    for run in para.runs:
                        run.font.size = Pt(20.0)
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": True,
                    "detail": f"第 {rev['page']} 页加一条要点（{len(old)}→{len(old) + 1} 条）",
                    "revert_hint": f"remove_bullet page={rev['page']} index={len(old) + 1}"}
        # remove_bullet
        idx = rev.get("index")
        if not isinstance(idx, int) or not (1 <= idx <= len(old)):
            return {"ok": False, "detail": f"index 越界：{idx}（共 {len(old)} 条）"}
        _set_para_text(tf, [t for j, t in enumerate(old, 1) if j != idx], 20.0)
        return {"ok": True,
                "detail": f"第 {rev['page']} 页删除第 {idx} 条要点（{old[idx - 1][:30]!r}）",
                "revert_hint": f"add_bullet page={rev['page']} text={old[idx - 1]!r}"}

    if op == "set_notes":
        text = rev.get("text")
        if not isinstance(text, str):
            return {"ok": False, "detail": "set_notes 需要字符串 text"}
        old = ""
        if slide.has_notes_slide:
            old = slide.notes_slide.notes_text_frame.text or ""
        # 保留 build_deck 写进 notes 尾部的"[第 N 页 · 证据定位] <证据列表>"。
        # 它是页级证据映射的一部分，如果被整段替换，回退时也补不回来，
        # 页与证据的绑定就断了。所以替换正文，拼接回原尾部。
        ev_tail = ""
        m = re.search(r"\n\n\[第\s*\d+\s*页\s*·\s*证据定位\][^\n]*\s*$", old)
        if m:
            ev_tail = m.group(0)
        new_notes = text.rstrip() + ev_tail
        slide.notes_slide.notes_text_frame.text = new_notes
        return {"ok": True, "detail": f"第 {rev['page']} 页讲稿已改写",
                "revert_hint": f"set_notes page={rev['page']} text={old!r}",
                "notes_evidence_tail_preserved": bool(ev_tail)}

    if op == "replace_text":
        find, repl = rev.get("find"), rev.get("replace")
        if not isinstance(find, str) or not find:
            return {"ok": False, "detail": "replace_text 需要非空 find"}
        if not isinstance(repl, str):
            return {"ok": False, "detail": "replace_text 需要字符串 replace"}
        n = 0
        for shp in slide.shapes:
            if not shp.has_text_frame:
                continue
            for para in shp.text_frame.paragraphs:
                for run in para.runs:
                    if find in run.text:
                        before = run.text
                        n += before.count(find)
                        # 替换后要收拾**替换词两侧的空白**：
                        # 英文原句 "Table 1 reports" 里 'Table 1' 换成 '表 1' 时，
                        # 由于中文与拉丁字母之间视觉上需要间隙，直接换会得到
                        # "表 11 reports"（数字粘连）或 "表  1"（双空格）。
                        # 这里做最小规范化：把连续空格压成一个，
                        # 并在"中文字符紧邻数字/字母"时补一个空格。
                        new = before.replace(find, repl)
                        new = re.sub(r"[ \t]{2,}", " ", new)
                        # CJK 与拉丁/数字交界补空格
                        new = re.sub(
                            r"(?<=[\u4e00-\u9fff])(?=[0-9A-Za-z])", " ", new)
                        new = re.sub(
                            r"(?<=[0-9A-Za-z])(?=[\u4e00-\u9fff])", " ", new)
                        run.text = new
        if n == 0:
            return {"ok": False, "detail": f"第 {rev['page']} 页未找到 {find!r}，未改动"}
        return {"ok": True,
                "detail": f"第 {rev['page']} 页替换 {find!r}→{repl!r}，共 {n} 处",
                "revert_hint": f"replace_text page={rev['page']} find={repl!r} replace={find!r}"}

    return {"ok": False, "detail": f"未实现的指令 {op!r}"}


def snapshot_slide_quick(slide) -> dict:
    ph = find_ph(slide, {PH_TITLE, PH_CTR_TITLE})
    return {"title": (ph.text or "").strip() if ph is not None else ""}


# ---------------------------------------------------------------- 主流程

def revise(deck_path: Path, revisions: list[dict], out_dir: Path) -> dict:
    from pptx import Presentation

    archive_dir = out_dir / "versions"
    archive_dir.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    change_log: list[dict] = []
    rejected: list[dict] = []

    # v0 存档：任何修订之前的状态
    v0_deck = archive_dir / "v0.pptx"
    shutil.copy2(deck_path, v0_deck)
    snap0 = snapshot_deck(v0_deck)
    snap0.update({"version": 0, "deck": str(v0_deck)})
    write_json(archive_dir / "v0.json", snap0)

    prs = Presentation(str(deck_path))
    base_len = len(prs.slides._sldIdLst)

    for i, rev in enumerate(revisions, 1):
        if not isinstance(rev, dict):
            rejected.append({"index": i, "reason": "指令不是对象"})
            continue
        res = apply_revision(prs, rev, [], base_len)
        entry = {
            "step": i,
            "op": rev.get("op"),
            "page": rev.get("page"),
            "ok": res["ok"],
            "detail": res["detail"],
        }
        if res["ok"]:
            entry["revert_hint"] = res.get("revert_hint")
            change_log.append(entry)
        else:
            entry["reason"] = res["detail"]
            rejected.append(entry)
            warnings.append(f"第 {i} 条指令被拒绝（{rev.get('op')}）：{res['detail']}")

    # 保存修订后的 deck
    revised_path = out_dir / "deck.pptx"
    if revised_path.resolve() == deck_path.resolve():
        revised_path = out_dir / "deck.revised.pptx"
    prs.save(str(revised_path))

    # v1 存档
    v1_deck = archive_dir / "v1.pptx"
    shutil.copy2(revised_path, v1_deck)
    snap1 = snapshot_deck(v1_deck)
    snap1.update({"version": 1, "deck": str(v1_deck)})
    write_json(archive_dir / "v1.json", snap1)

    diff = diff_snapshots(snap0, snap1)

    # 一致性检查：实际改动数 vs 声明成功数
    if diff["n_changed_pages"] == 0 and change_log:
        warnings.append("指令都报成功，但结构快照显示 0 页变化——"
                        "可能改的是形状属性而非可比较内容，请复查")

    return {
        "deck_path": str(revised_path),
        "versions": {"v0": str(v0_deck), "v1": str(v1_deck)},
        "snapshots": {"v0": str(archive_dir / "v0.json"),
                      "v1": str(archive_dir / "v1.json")},
        "n_revisions_requested": len(revisions),
        "n_revisions_applied": len(change_log),
        "n_revisions_rejected": len(rejected),
        "change_log": change_log,
        "rejected": rejected,
        "diff": diff,
        "warnings": warnings,
        "generated_at": now_iso(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="revise_deck.py",
                                 description="按修订指令改稿并留下可比对的版本记录")
    ap.add_argument("--deck", default="/app/output/deck.pptx")
    ap.add_argument("--revisions", default="/app/work/revisions.json")
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args()

    deck = Path(args.deck).resolve()
    rev_path = Path(args.revisions).resolve()
    out_dir = Path(args.out).resolve()

    if not deck.exists():
        print(f"错误：deck 不存在 {deck}", file=sys.stderr)
        return EXIT_FATAL
    revisions = read_json(rev_path, default=None)
    if revisions is None:
        print(f"错误：读不到修订指令 {rev_path}", file=sys.stderr)
        return EXIT_FATAL
    if not isinstance(revisions, list):
        print("错误：修订指令必须是 JSON 数组", file=sys.stderr)
        return EXIT_FATAL

    rep = revise(deck, revisions, out_dir)
    write_json(out_dir / "revision_report.json", rep)

    print(json.dumps({
        "n_revisions_requested": rep["n_revisions_requested"],
        "n_revisions_applied": rep["n_revisions_applied"],
        "n_revisions_rejected": rep["n_revisions_rejected"],
        "n_changed_pages": rep["diff"]["n_changed_pages"],
        "n_pages_before": rep["diff"]["n_pages_before"],
        "n_pages_after": rep["diff"]["n_pages_after"],
        "deck": rep["deck_path"],
    }, ensure_ascii=False, indent=1))

    if rep["rejected"]:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
