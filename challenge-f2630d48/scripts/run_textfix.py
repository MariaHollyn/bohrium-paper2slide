#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_textfix.py — 文字修正与中英双语排版 主入口。

流程：
  1. 读 case.json：原图/图稿定义、标签表（expected/actual/位置）、语言要求
  2. 核对每个标签：逐字符 / 科学符号 / 限定语 / 语言版本（四层）
  3. 排版每个标签：fit → wrap → shrink → overflow 四级降级
  4. 重叠检测：文字×文字、文字×图形
  5. 渲染：SVG（可编辑，文字是 <text>）
  6. 汇总 result.json + label_report.json

关键红线（题面明文）：
  - **不自行决定科学术语翻译**：译文只能用 case 给的对照表
  - **不为缩短文字删掉科学限定语**
  - **不因任务提示词是中文就把要求英文的图改成中文**

用法：
    python scripts/run_textfix.py --case /input/case.json --out /app/output
"""
from __future__ import annotations

import argparse
import json
import re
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


def is_cjk(ch: str) -> bool:
    """是否 CJK / 全角字符。"""
    c = ord(ch)
    return (0x4E00 <= c <= 0x9FFF or 0x3400 <= c <= 0x4DBF
            or 0x3000 <= c <= 0x303F or 0xFF00 <= c <= 0xFFEF
            or 0x3040 <= c <= 0x30FF or 0xAC00 <= c <= 0xD7AF)

# 语言版本归一
LANG_ALIASES = {
    "zh": "zh", "cn": "zh", "chinese": "zh", "中文": "zh",
    "简体中文": "zh", "zh-cn": "zh", "zh_cn": "zh", "zho": "zh",
    "en": "en", "eng": "en", "english": "en", "英文": "en",
    "英语": "en", "en-us": "en", "en_us": "en",
    "bilingual": "bilingual", "both": "bilingual", "zh-en": "bilingual",
    "en-zh": "bilingual", "中英": "bilingual", "双语": "bilingual",
    "中英双语": "bilingual", "dual": "bilingual",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(p: Path, default=None):
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def write_json(p: Path, payload) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def normalize_lang(v) -> str:
    if not v:
        return ""
    return LANG_ALIASES.get(str(v).strip().lower(), str(v).strip().lower())


class State:
    def __init__(self, case_id: str):
        self.case_id = case_id
        self.status = "ok"
        self.stages: list[dict] = []
        self.uncertainty: list[str] = []
        self.notes: list[str] = []
        self.change_log: list[str] = []
        self.main_result: dict = {}
        self.sources: list[dict] = []
        self.rendering = {"status": "not_attempted", "backend": "svg", "notes": ""}
        self.contract: dict = {}

    def add_uncertainty(self, m: str) -> None:
        if m and m not in self.uncertainty:
            self.uncertainty.append(m)

    def add_note(self, m: str) -> None:
        if m and m not in self.notes:
            self.notes.append(m)

    def stage(self, name: str, status: str, detail: str = "", **extra) -> None:
        e = {"stage": name, "status": status, "detail": detail}
        e.update(extra)
        self.stages.append(e)
        if status in {"degraded", "skipped"} and self.status == "ok":
            self.status = "partial"

    def degrade(self, m: str) -> None:
        self.add_uncertainty(m)
        if self.status == "ok":
            self.status = "partial"

    def fail(self, m: str) -> None:
        self.status = "failed"
        self.add_uncertainty(m)


# ---------------------------------------------------------------- 从 case 提取

def extract_language(case: dict) -> tuple[str, str]:
    """抽取语言要求。返回 (归一后的语言, 原始写法)。"""
    raw = None
    for k in ("language", "target_language", "output_language",
              "lang", "locale", "language_requirement"):
        if case.get(k):
            raw = case[k]
            break
    if raw is None:
        for k in ("language", "target_language", "output_language"):
            v = (case.get("requirements") or {}).get(k)
            if v:
                raw = v
                break
    return normalize_lang(raw), (str(raw) if raw is not None else "")


def extract_labels(case: dict) -> list[dict]:
    """抽出标签表。容错多种字段名与嵌套。"""
    raw = None
    for k in ("labels", "label_table", "texts", "text_items",
              "annotations", "label_specs", "replacements"):
        if case.get(k):
            raw = case[k]
            break
    if raw is None:
        for k in ("labels", "texts"):
            v = (case.get("task") or {}).get(k) if isinstance(case.get("task"), dict) else None
            if v:
                raw = v
                break
    if raw is None:
        return []

    out: list[dict] = []
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                item = dict(v)
                item.setdefault("label_id", k)
                out.append(item)
            else:
                # {"L1": "正确文字"} 形式
                out.append({"label_id": k, "expected": v})
        return out

    for i, item in enumerate(raw or []):
        if isinstance(item, dict):
            e = dict(item)
            e.setdefault("label_id", e.get("id") or f"L{i + 1}")
            out.append(e)
        elif isinstance(item, str):
            out.append({"label_id": f"L{i + 1}", "expected": item})
    return out


def extract_figures(case: dict) -> list[dict]:
    """抽出图稿定义（用于渲染）。"""
    for k in ("figures", "figure_specs", "figs", "artworks"):
        v = case.get(k)
        if v:
            if isinstance(v, dict):
                res = []
                for kk, vv in v.items():
                    if isinstance(vv, dict):
                        it = dict(vv)
                        it.setdefault("id", kk)
                        res.append(it)
                return res
            return [x for x in v if isinstance(x, dict)]
    # 单图
    if case.get("objects") or case.get("nodes"):
        return [{
            "id": case.get("figure_id") or "fig1",
            "title": case.get("title"),
            "objects": case.get("objects") or case.get("nodes"),
            "edges": case.get("edges") or case.get("links"),
            "rows": case.get("rows"), "cols": case.get("cols"),
        }]
    return []


def build_translation_table(case: dict) -> dict:
    """抽取给定的中英对照表。

    **本 Skill 绝不自己翻译**——只用 case 里给的对照。
    """
    raw = None
    for k in ("translation_table", "glossary", "term_map",
              "zh_en_mapping", "bilingual_terms", "terminology"):
        if case.get(k):
            raw = case[k]
            break
    if not isinstance(raw, dict):
        return {}

    table: dict[str, str] = {}
    for k, v in raw.items():
        if isinstance(v, str):
            table[str(k).strip()] = v.strip()
        elif isinstance(v, dict):
            zh = v.get("zh") or v.get("cn") or v.get("chinese")
            en = v.get("en") or v.get("english")
            if zh and en:
                # 双向映射
                table[str(zh).strip()] = str(en).strip()
                table[str(en).strip()] = str(zh).strip()
    return table


def complete_bilingual(text: str, table: dict) -> tuple[str, str | None]:
    """若文本是纯英文且对照表里有对应中文，补成"中文 英文"。

    返回 (补全后的文本, 补全说明或 None)。

    **只在对照表精确命中时补全**，绝不做词级拼凑或自行翻译。
    匹配策略（从严到宽，每一级都必须精确命中表里的键）：
      1. 整条文本命中
      2. 文本去掉末尾括号说明后命中
      3. 文本里最长的若干连续词片段命中（≥2 词，取最长的一个）
    """
    text = (text or "").strip()
    if not text or not table:
        return text, None

    # 已含中文就不用补
    if any(is_cjk(ch) for ch in text):
        return text, None

    # 1. 整条命中
    if text in table:
        zh = table[text]
        if any(is_cjk(ch) for ch in zh):
            return f"{zh} {text}", f"整条命中对照表：{text!r} → {zh!r}"

    # 2. 去掉末尾括号后命中
    m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", text)
    if m:
        base, tail = m.group(1).strip(), m.group(2).strip()
        if base in table:
            zh = table[base]
            if any(is_cjk(ch) for ch in zh):
                return f"{zh} {base} ({tail})", \
                       f"去括号后命中对照表：{base!r} → {zh!r}，括号部分原样保留"

    # 3. 最长连续词片段命中（≥2 词）
    words = text.split()
    best = None
    for n in range(len(words), 1, -1):
        for start in range(0, len(words) - n + 1):
            cand = " ".join(words[start:start + n])
            if cand in table:
                zh = table[cand]
                if any(is_cjk(ch) for ch in zh):
                    best = (cand, zh, start, n)
                    break
        if best:
            break

    if best:
        cand, zh, start, n = best
        # 把命中的片段替换成"中文 片段"，其余部分保持原样
        before = " ".join(words[:start])
        after = " ".join(words[start + n:])
        parts = [p for p in (before, f"{zh} {cand}", after) if p]
        rebuilt = " ".join(parts)
        return rebuilt, f"片段命中对照表：{cand!r} → {zh!r}（其余部分原样保留）"

    return text, None


# ---------------------------------------------------------------- 渲染

def render_svg(figures: list[dict], labels: list[dict], placements: dict,
               language: str, out_dir: Path) -> list[dict]:
    """渲染 SVG。文字全部用 <text>，保持可编辑。"""
    from xml.sax.saxutils import escape

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict] = []

    def _esc(s) -> str:
        return escape(str(s), {'"': "&quot;"})

    for fig in figures:
        fid = fig.get("id") or "fig1"
        objs = fig.get("objects") or []
        # 画布
        canvas = fig.get("canvas") or {}
        cw = float(canvas.get("w") or fig.get("width") or 640)
        ch = float(canvas.get("h") or fig.get("height") or 400)

        parts = ['<?xml version="1.0" encoding="UTF-8"?>']
        parts.append(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{cw:g}" height="{ch:g}" '
            f'viewBox="0 0 {cw:g} {ch:g}" data-figure-id="{_esc(fid)}" '
            f'data-language="{_esc(language)}">')
        parts.append(f'<g id="background"><rect x="0" y="0" width="{cw:g}" '
                     f'height="{ch:g}" fill="#FFFFFF"/></g>')

        # 图形元素（保持原样，不改）
        parts.append('<g id="shapes">')
        for i, ob in enumerate(objs):
            oid = ob.get("id") or f"o{i + 1}"
            x = float(ob.get("x") or 40 + (i % 3) * 180)
            y = float(ob.get("y") or 60 + (i // 3) * 120)
            w = float(ob.get("w") or 140)
            h = float(ob.get("h") or 70)
            fill = ob.get("fill") or "#EAF2FA"
            stroke = ob.get("stroke") or "#2C5F8A"
            parts.append(
                f'<g id="shape-{_esc(oid)}"><rect x="{x:g}" y="{y:g}" '
                f'width="{w:g}" height="{h:g}" rx="4" ry="4" '
                f'fill="{_esc(fill)}" stroke="{_esc(stroke)}" stroke-width="1.4"/></g>')
        parts.append('</g>')

        # 文字元素（从 placements 取实际排版结果）
        parts.append('<g id="labels">')
        for pl in placements.get(fid, []):
            x, y = pl["x"], pl["y"]
            size = pl["font_size_pt"]
            lines = pl["lines"]
            lh = size * pl.get("line_height_ratio", 1.25)
            # 多行时垂直居中：整体高度 = n*lh
            total_h = len(lines) * lh
            y0 = y - total_h / 2 + lh / 2
            parts.append(
                f'<g id="label-{_esc(pl["label_id"])}" '
                f'data-strategy="{_esc(pl["strategy"])}" '
                f'data-n-lines="{len(lines)}" '
                f'data-original-text="{_esc(pl["text"])}">')
            for li, ln in enumerate(lines):
                parts.append(
                    f'<text x="{x:g}" y="{y0 + li * lh:g}" '
                    f'font-family="Arial, Microsoft YaHei, sans-serif" '
                    f'font-size="{size:g}" fill="#1A1A1A" '
                    f'text-anchor="middle" dominant-baseline="central">'
                    f'{_esc(ln)}</text>')
            parts.append('</g>')
        parts.append('</g>')
        parts.append('</svg>')

        p = out_dir / f"{fid}.svg"
        p.write_text("\n".join(parts), encoding="utf-8")
        written.append({"figure_id": fid, "svg_path": str(p),
                        "bytes": len("\n".join(parts).encode("utf-8")),
                        "n_text": sum(len(v["lines"]) for v in
                                      [pl for pl in placements.get(fid, [])])})
    return written


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser(prog="run_textfix.py",
                                 description="文字修正与中英双语排版")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    case_path = Path(args.case).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    case = read_json(case_path, default={}) or {}
    case_id = case.get("case_id") or "unknown"
    st = State(case_id)
    st.contract = case.get("output_contract") or {}
    st.add_note(f"case.json={case_path}")
    st.change_log.append(f"文字修正启动：{now_iso()}")

    import label_audit
    import layout_engine
    import text_metrics

    # ---- 1. 语言要求 ----
    language, lang_raw = extract_language(case)
    if not language:
        st.add_uncertainty(
            "case.json 未声明目标语言版本，无法判断输出应为中文/英文/双语。"
            "本次按标签表的 expected 原文输出，未做任何语言转换。")
        st.stage("language", "degraded", "未声明语言要求")
    else:
        st.stage("language", "ok", f"目标语言：{language}（原写法 {lang_raw!r}）")
    st.main_result["target_language"] = language or None
    st.main_result["target_language_raw"] = lang_raw or None

    # ---- 2. 标签表 ----
    labels = extract_labels(case)
    if not labels:
        st.add_uncertainty("case.json 未提供标签表（labels/texts/annotations 均为空），"
                           "无标签可核对或修正。")
    st.stage("labels", "ok" if labels else "degraded", f"{len(labels)} 个标签")
    st.main_result["n_labels"] = len(labels)

    # ---- 3. 对照表 ----
    trans_table = build_translation_table(case)
    if trans_table:
        st.add_note(f"案例提供了 {len(trans_table)} 条中英对照（本 Skill 只使用不推导）")
    else:
        if language == "bilingual":
            st.add_uncertainty(
                "案例要求双语输出但未提供中英对照表。本 Skill **不自行翻译**——"
                "只使用案例给出的 expected 文本。若 expected 中已含双语则照排，"
                "否则如实报告缺少对照表。")
    st.main_result["translation_table_size"] = len(trans_table)

    # ---- 4. 逐标签核对 ----
    label_entries: list[dict] = []
    for lab in labels:
        lid = lab.get("label_id") or "?"
        expected = lab.get("expected") or lab.get("correct") or lab.get("target_text")
        actual = lab.get("actual") or lab.get("current") or lab.get("original_text")
        lab_lang = normalize_lang(lab.get("language") or lab.get("lang") or "") or language

        entry = {
            "label_id": lid,
            "expected": expected,
            "actual": actual,
            # 默认 fix 模式：actual 是待修正的错误原文，expected 是正确文字。
            # 若 case 明确指出要"核对已生成图稿"，可传 mode: "verify"。
            "mode": (lab.get("mode") or "fix").lower(),
            "language": lab_lang,
            "figure_id": lab.get("figure_id") or lab.get("figure") or "fig1",
            "x": lab.get("x"), "y": lab.get("y"),
            "box_w": lab.get("box_w") or lab.get("max_width") or lab.get("available_width"),
            "box_h": lab.get("box_h") or lab.get("max_height") or lab.get("available_height"),
            "font_size": lab.get("font_size") or lab.get("base_font_size"),
            "bold": lab.get("bold"),
        }

        # 如果 expected 缺失但有对照表，尝试查表（仅当 case 明确要求用对照表）
        if not expected and actual and trans_table:
            key = str(actual).strip()
            if key in trans_table:
                entry["expected"] = trans_table[key]
                entry["expected_source"] = "translation_table"
            else:
                entry["expected_source"] = "missing"

        # 双语补全：expected 是纯英文但目标是双语时，用案例给的对照表补中文。
        # **只在对照表精确命中时补，绝不自行翻译。**
        if entry.get("expected") and lab_lang == "bilingual":
            completed, why = complete_bilingual(str(entry["expected"]), trans_table)
            if completed != entry["expected"]:
                entry["expected_original"] = entry["expected"]
                entry["expected"] = completed
                entry["bilingual_completion"] = why
                st.add_note(f"[{lid}] 双语补全：{why}")
            elif not any(is_cjk(ch) for ch in str(entry["expected"])):
                st.add_uncertainty(
                    f"[{lid}] 案例要求双语输出，但该标签的 expected 是纯英文且对照表中"
                    f"没有匹配项。本 Skill 不自行翻译，按原英文输出——"
                    f"需要案例补充中文对照。")

        label_entries.append(entry)

    audit = label_audit.audit(label_entries, language)
    write_json(out / "label_audit.json", audit)
    st.main_result["label_audit"] = {
        "status": audit["status"],
        "summary": audit["summary"],
        "failed_labels": audit["failed_labels"],
        "file": "label_audit.json",
    }
    for r in audit["entries"]:
        if r["status"] == "fail":
            for iss in r["issues"]:
                if iss["type"] in {"text_mismatch", "missing", "language_mismatch",
                                   "qualifier_dropped", "symbol_substituted"}:
                    st.add_uncertainty(f"[{r['label_id']}] {iss['note']}")
    if audit["status"] == "fail":
        st.degrade(
            f"{audit['summary']['n_fail']}/{audit['summary']['total']} 个标签核对未通过"
            f"（详见 label_audit.json 的 issues）")
        st.stage("audit", "degraded", f"{audit['summary']['n_fail']} 个标签有问题")
    else:
        st.stage("audit", "ok",
                 f"{audit['summary']['n_pass']}/{audit['summary']['total']} 通过")

    # ---- 5. 排版 ----
    figs = extract_figures(case)
    if not figs and label_entries:
        # 没有图形定义时，仍然为标签建一张画布
        figs = [{"id": "fig1", "objects": [],
                 "canvas": {"w": case.get("canvas", {}).get("w", 640),
                            "h": case.get("canvas", {}).get("h", 400)}}]
    placements: dict[str, list[dict]] = {}
    layout_issues: list[dict] = []
    n_overflow = 0
    n_shrink = 0
    n_wrap = 0

    for entry in label_entries:
        text = entry.get("expected")
        if text is None:
            continue
        fid = entry.get("figure_id") or "fig1"
        # 容器：优先用标签自己给的，否则用默认
        bw = float(entry.get("box_w") or 200)
        bh = float(entry.get("box_h") or 48)
        base_size = float(entry.get("font_size") or 11.0)
        bilingual = (entry.get("language") == "bilingual")

        res = layout_engine.fit_label(
            str(text), bw, bh, base_size,
            bold=bool(entry.get("bold")),
            bilingual=bilingual,
        )

        # 坐标：给了就用，否则自动排布
        idx = len(placements.setdefault(fid, []))
        x = float(entry.get("x")) if entry.get("x") is not None else 120 + (idx % 3) * 200
        y = float(entry.get("y")) if entry.get("y") is not None else 60 + (idx // 3) * 90

        pl = {
            "label_id": entry["label_id"],
            "figure_id": fid,
            "text": str(text),
            "lines": res["lines"],
            "font_size_pt": res["font_size_pt"],
            # 行距必须从排版结果里带出来，不能在这里硬编码——
            # 双语标签的实际行距是 1.35，硬编码 1.25 会让渲染高度
            # 小于测量高度，导致"检查通过但看起来偏挤"。
            "line_height_ratio": res.get("line_height_ratio", 1.25),
            "strategy": res["strategy"],
            "fits": res["fits"],
            "measured": res["measured"],
            "warnings": res["warnings"],
            "x": x, "y": y,
            "container": {"w": bw, "h": bh},
        }
        placements[fid].append(pl)

        if res["strategy"] == "overflow":
            n_overflow += 1
            for w in res["warnings"]:
                st.add_uncertainty(f"[{entry['label_id']}] {w}")
        elif res["strategy"] == "shrink":
            n_shrink += 1
            for w in res["warnings"]:
                st.add_note(f"[{entry['label_id']}] {w}")
        elif res["strategy"] == "wrap":
            n_wrap += 1

        # 记录排版矩形，用于重叠检测
        layout_issues.append({
            "label_id": entry["label_id"],
            "rect": layout_engine.text_rect(
                x, y, res["measured"]["width_pt"], res["measured"]["height_pt"]),
        })

    # 重叠检测
    overlaps = layout_engine.detect_overlaps(layout_issues)
    for ov in overlaps:
        st.add_uncertainty(f"排版冲突：{ov['note']}")
    if overlaps:
        st.degrade(f"{len(overlaps)} 处排版冲突（重叠或压住图形）")

    st.main_result["layout"] = {
        "n_labels": sum(len(v) for v in placements.values()),
        "n_fit": sum(1 for v in placements.values() for p in v if p["strategy"] == "fit"),
        "n_wrap": n_wrap,
        "n_shrink": n_shrink,
        "n_overflow": n_overflow,
        "n_overlaps": len(overlaps),
        "overlaps": overlaps,
        "measure_backend": text_metrics.measure_status()["backend"],
    }
    st.stage("layout",
             "ok" if (n_overflow == 0 and not overlaps) else "degraded",
             f"fit {st.main_result['layout']['n_fit']} / wrap {n_wrap} / "
             f"shrink {n_shrink} / overflow {n_overflow} / 冲突 {len(overlaps)}")

    write_json(out / "layout_report.json", {
        "case_id": case_id,
        "generated_at": now_iso(),
        "measure_backend": text_metrics.measure_status(),
        "placements": placements,
        "overlaps": overlaps,
        "summary": st.main_result["layout"],
    })

    # ---- 6. 渲染 ----
    try:
        written = render_svg(figs, label_entries, placements, language,
                             out / "figures")
        st.rendering = {
            "status": "ok",
            "backend": "svg",
            "notes": f"{len(written)} 张 SVG 已生成；文字为 <text> 元素（可编辑）",
        }
        st.main_result["figures"] = {
            "n_figures": len(written),
            "files": [w["svg_path"] for w in written],
            "details": written,
        }
        st.stage("render", "ok", f"{len(written)} 张图已渲染")
    except Exception as exc:  # noqa: BLE001
        st.fail(f"渲染失败：{exc}")
        st.stage("render", "failed", str(exc))
        st.main_result["figures"] = {"n_figures": 0, "files": [], "error": str(exc)}

    # ---- 6b. PNG 预览（自检用，非交付件）----
    try:
        import preview_png
        pv = preview_png.render_preview(figs, placements, out / "preview")
        ok_n = sum(1 for p in pv if p.get("ok"))
        st.main_result["previews"] = {
            "n_ok": ok_n,
            "files": [p["png_path"] for p in pv if p.get("ok")],
            "details": pv,
            "note": "PNG 仅为肉眼核对用的预览；交付原件是 SVG。",
        }
        if ok_n:
            st.rendering["notes"] += f"；另有 {ok_n} 张 PNG 预览（自检用）"
            st.stage("preview", "ok", f"{ok_n} 张 PNG 预览")
        else:
            st.add_uncertainty(
                "未产出 PNG 预览（" + (pv[0].get("error") if pv else "无图") +
                "）。SVG 是交付原件，不受影响。")
            st.stage("preview", "skipped", "无 PNG 预览")
    except Exception as exc:  # noqa: BLE001
        st.add_uncertainty(f"PNG 预览生成失败：{exc}（SVG 交付原件不受影响）")
        st.stage("preview", "skipped", str(exc))

    # ---- 7. 收尾 ----
    st.change_log.append(f"处理完成：{now_iso()}，status={st.status}")
    payload = assemble(st, out)
    write_json(out / "result.json", payload)

    summary = {
        "case_id": case_id,
        "status": st.status,
        "language": language or None,
        "stages": [{"stage": s["stage"], "status": s["status"]} for s in st.stages],
        "labels": audit["summary"],
        "layout": {k: v for k, v in st.main_result.get("layout", {}).items()
                   if k != "overlaps"},
        "n_figures": len(st.main_result.get("figures", {}).get("files", [])),
        "uncertainty_count": len(st.uncertainty),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if st.status == "failed":
        return EXIT_FATAL
    if st.status == "partial":
        return EXIT_PARTIAL
    return EXIT_OK


def assemble(st: State, out: Path) -> dict:
    payload = {
        "case_id": st.case_id,
        "status": st.status,
        "main_result": st.main_result,
        "sources": st.sources,
        "evidence": {"stages": st.stages},
        "rendering": st.rendering,
        "notes": st.notes,
        "change_log": st.change_log,
        "uncertainty": st.uncertainty,
        "output_contract": {},
        "generated_at": now_iso(),
    }
    required = (st.contract.get("required_fields") or st.contract.get("required") or [])
    mr = st.main_result
    mapping = {
        "figures": lambda: mr.get("figures"),
        "figure_files": lambda: mr.get("figures", {}).get("files"),
        "images": lambda: mr.get("figures", {}).get("files"),
        "output_files": lambda: mr.get("figures", {}).get("files"),
        "label_audit": lambda: mr.get("label_audit"),
        "label_report": lambda: mr.get("label_audit"),
        "labels": lambda: mr.get("label_audit"),
        "label_check": lambda: mr.get("label_audit"),
        "layout": lambda: {k: v for k, v in (mr.get("layout") or {}).items() if k != "overlaps"},
        "layout_report": lambda: mr.get("layout"),
        "language": lambda: mr.get("target_language"),
        "target_language": lambda: mr.get("target_language"),
        "text_accuracy": lambda: {
            "status": (mr.get("label_audit") or {}).get("status"),
            "n_fail": (mr.get("label_audit") or {}).get("summary", {}).get("n_fail"),
            "failed_labels": (mr.get("label_audit") or {}).get("failed_labels"),
        },
        "uncertainty": lambda: st.uncertainty,
        "rendering": lambda: st.rendering,
        "sources": lambda: st.sources,
    }
    missing = []
    for f in required:
        if f in payload and payload[f]:
            continue
        fn = mapping.get(f)
        if fn:
            try:
                v = fn()
                if v:
                    # 契约字段要落在 result 顶层：平台按顶层键核对，
                    # 只写进 main_result 会被判为字段缺失。
                    payload[f] = v
                    continue
            except Exception:  # noqa: BLE001
                pass
        if f in mr and mr[f]:
            payload[f] = mr[f]
            continue
        missing.append(f)
        payload[f] = None
    payload["output_contract"] = dict(st.contract)
    payload["output_contract"]["required_fields"] = required
    payload["output_contract"]["missing_fields"] = missing
    payload["output_contract"]["coverage"] = round(
        (len(required) - len(missing)) / len(required), 4) if required else 1.0
    if missing:
        st.add_uncertainty(
            f"output_contract 有 {len(missing)} 个字段未产出：{', '.join(missing)}")
        payload["uncertainty"] = st.uncertainty
    return payload


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
