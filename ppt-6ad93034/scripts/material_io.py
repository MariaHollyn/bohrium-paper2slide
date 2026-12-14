#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""material_io.py — 把案例材料统一成纯文本，供 plan_deck 使用。

支持的来源（自动识别）：
  - .pdf          用同目录的 pdf_text.py 抽文本（无第三方依赖）
  - .txt/.md/.tex 直接读，按候选编码尝试
  - .json         若是 case.json，取 text / sections 字段

为什么单独一层：
  plan_deck 只关心"文本是什么"，不关心"文本从哪来"。把来源适配隔离在
  这个模块里，新增来源类型（docx、html）只需要改这里。

**清理规则只修 PDF 抽取的损伤，不改写内容**：
  - 连字丢失：`bene ted` → 由词表修复常见几例，不认识的保持原样并记录
  - 页眉页脚与页码：按"在多页重复出现"判定后删除
  - 断词连字符：行尾 `-` 后接小写，合并
这些都不涉及语义改写。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def read_text_any(p: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except (OSError, UnicodeDecodeError):
            continue
    return ""


# PDF 字体子集常把 ligature（fi/ff/fl）抽成空格或丢掉字符。
# 只修**高频且确定**的几个词，不做全文替换猜测。
#
# 观察到的实际形态有两种：
#   1) 控制字符：'signi\x02cant'（字体里缺字形，抽出 U+0002）
#   2) 空格：'signi cant'（部分抽取器把缺字形转成空格）
# 因此先用正则把 \x00-\x08 / \x0b-\x1f 这类控制字符统一成空格，
# 再按下面的词表修。
#
# 注意替换顺序：长词必须排在它的前缀词**之前**，否则短词先替换会把长词的
# 开头吃掉，产生错拼。例如先替换 "signi cance" → "significance"，再处理
# "signi cant" → "significant"；若顺序反过来，"signi cant" 先变成
# "significant"，后面再拿 "signi cance" 去匹配就会把 "signi" 后面的
# "cant" 当成 "cance"，得到 "signi cancance" 这种错拼。
_LIGATURE_FIXES = {
    # ---- 长词优先（fix -ance 系列先于 -ant 系列）----
    "signi cance": "significance",
    "identi cation": "identification",
    "classi cation": "classification",
    "con guration": "configuration",
    # ---- 短词 ----
    "bene ted": "benefited",
    " bene": " benefit",
    "di cult": "difficult",
    "di erent": "different",
    "e ective": "effective",
    "e ciency": "efficiency",
    "signi cant": "significant",
    " rst": "first",
    " rstly": "firstly",
    " ndings": "findings",
    " nd": "find",
    "nally": "finally",
    "classi er": "classifier",
    "identi ed": "identified",
    "speci c": "specific",
    "de ned": "defined",
    "referred": "referred",
}


_CTRL_TO_SPACE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def fix_ligatures(text: str) -> tuple[str, int]:
    """修复 PDF 抽取常见的连字丢失。返回 (修正后文本, 修正次数)。

    先把控制字符（缺字形抽出 U+0002 等）归一成空格，让两种形态走同一套词表；
    再按词表替换。这样不会出现"控制字符被后面的清理步骤改写后产生错拼"。

    替换**大小写不敏感**：正文里常见 "Classi cation"（句首大写），
    如果只匹配小写会漏掉。替换后按原文首字母大小写还原。
    """
    out, n_ctrl = _CTRL_TO_SPACE.subn(" ", text)
    n = 0
    for bad, good in _LIGATURE_FIXES.items():
        # 用正则做大小写不敏感匹配，逐处按原大小写还原
        def _repl(m: re.Match, _good: str = good) -> str:
            src = m.group(0)
            if src[:1].isupper():
                return _good[:1].upper() + _good[1:]
            return _good
        out, c = re.subn(re.escape(bad), _repl, out, flags=re.IGNORECASE)
        n += c
    return out, n + (1 if n_ctrl else 0)


def strip_repeated_headers(pages: list[str], min_repeat: int = 3) -> tuple[list[str], int]:
    """删除在多页重复出现的短行（页眉/页脚/页码/期刊名）。

    判据：长度 ≤ 90 字符，且在 ≥ min_repeat 页里以"整行相同"出现。
    只删这些行，不动其它内容。
    """
    if len(pages) < min_repeat:
        return pages, 0

    from collections import Counter
    cnt: Counter = Counter()
    for pg in pages:
        seen = set()
        for ln in pg.splitlines():
            s = ln.strip()
            if 0 < len(s) <= 90:
                seen.add(s)
        for s in seen:
            cnt[s] += 1

    repeated = {s for s, c in cnt.items() if c >= min_repeat}
    # 形如纯数字/页码的也算
    out: list[str] = []
    removed = 0
    for pg in pages:
        keep = []
        for ln in pg.splitlines():
            s = ln.strip()
            if s and (s in repeated or re.fullmatch(r"\d{1,4}", s)):
                removed += 1
                continue
            keep.append(ln)
        out.append("\n".join(keep))
    return out, removed


def merge_hyphenation(text: str) -> str:
    """合并行尾断词：`classi-\\nfication` → `classification`。

    只合并"行尾连字符 + 下一行小写字母开头"的情形，避免误合 `well-\\nknown`
    这类本来就带连字符的复合词（后者下一行也常是小写，故仅当连字符前后
    都是小写字母时合并，且不是常见复合词前缀）。
    """
    KEEP = {"well", "state", "of", "self", "end", "long", "short", "high",
            "low", "real", "non", "pre", "post", "multi", "cross", "co"}
    def repl(m: re.Match) -> str:
        left, right = m.group(1), m.group(2)
        if left.lower() in KEEP:
            return f"{left}-{right}"
        return left + right
    return re.sub(r"([A-Za-z]{2,})-\n([a-z]{2,})", repl, text)


def collapse_blank_lines(text: str, max_blank: int = 1) -> str:
    return re.sub(r"\n{%d,}" % (max_blank + 1), "\n" * max_blank, text)


def looks_like_columns(text: str) -> bool:
    """粗判是否为双栏排版（PDF 抽出的双栏文本会左右交错，读起来是断句）。

    判据：存在大量"短且以句中小写字母开头"的行。
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 40:
        return False
    odd = sum(1 for ln in lines
              if len(ln) < 60 and ln[:1].islower())
    return odd / len(lines) > 0.25


def load_pdf(p: Path) -> dict:
    """用同目录 pdf_text.py 抽 PDF 文本。"""
    scripts = Path(__file__).resolve().parent
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import pdf_text  # noqa: E402  (延迟导入，允许本模块无 PDF 时也能用)

    data = pdf_text.extract(str(p))
    pages = [pg.get("text") or "" for pg in (data.get("pages") or [])]
    warnings = list(data.get("warnings") or [])
    return {"pages": pages, "warnings": warnings, "meta": {
        "n_pages": len(pages),
        "encrypted": data.get("encrypted"),
        "bytes": data.get("bytes"),
    }}


def load_material(path: Path) -> dict:
    """统一入口。返回 {text, pages, warnings, meta, source_kind}。"""
    p = Path(path)
    if not p.exists():
        return {"text": "", "pages": [], "warnings": [f"材料不存在：{p}"],
                "meta": {}, "source_kind": "missing"}

    suffix = p.suffix.lower()
    warnings: list[str] = []

    if suffix == ".pdf":
        data = load_pdf(p)
        pages = data["pages"]
        warnings += data["warnings"]
        kind = "pdf"
        meta = data["meta"]
    elif suffix == ".json":
        raw = read_text_any(p)
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            return {"text": raw, "pages": [raw], "warnings": ["JSON 解析失败，按纯文本处理"],
                    "meta": {}, "source_kind": "text"}
        if isinstance(d.get("pages"), list):
            pages = [pg.get("text") if isinstance(pg, dict) else str(pg)
                     for pg in d["pages"]]
        elif d.get("text"):
            pages = [str(d["text"])]
        elif isinstance(d.get("sections"), list):
            pages = [f"{s.get('heading', '')}\n{s.get('text', '')}"
                     if isinstance(s, dict) else str(s) for s in d["sections"]]
        else:
            pages = [raw]
        kind = "json"
        meta = {"n_pages": len(pages)}
    else:
        raw = read_text_any(p)
        pages = [raw]
        kind = "text"
        meta = {"n_pages": 1, "chars": len(raw)}

    # ---- 清理（不改语义）----
    # 顺序很重要，写成固定的四步：
    #   1) 删跨页重复的页眉/页脚（先删，避免它们干扰后续断词合并）
    #   2) 合并行尾断词（classi-\ncation → classification）——
    #      必须在连字修复**之前**，否则连字规则看到的是 "classi-" + 换行，
    #      匹配不上，而 merge 之后又不会再回头修。
    #   3) 修复 PDF 连字丢失（把控制字符/空格形态的缺字形补回）
    #   4) 压缩多余空行
    pages, n_removed = strip_repeated_headers(pages)
    if n_removed:
        warnings.append(f"删除 {n_removed} 行跨页重复的页眉/页脚/页码")

    joined = "\n\n".join(pages)
    joined = merge_hyphenation(joined)
    joined, n_fix = fix_ligatures(joined)
    if n_fix:
        warnings.append(f"修复 {n_fix} 处 PDF 连字丢失（如 'bene ted' → 'benefited'）")
    joined = collapse_blank_lines(joined)

    if looks_like_columns(joined):
        warnings.append(
            "文本疑似来自双栏排版，抽取后左右栏可能交错，句子顺序不可靠；"
            "页级主张会标 assertion_source=sentence_with_layout_risk，建议人复核")

    return {
        "text": joined,
        "pages": pages,
        "warnings": warnings,
        "meta": {**meta, "chars": len(joined)},
        "source_kind": kind,
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="材料 → 纯文本")
    ap.add_argument("--path", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    r = load_material(Path(args.path))
    if args.out:
        Path(args.out).write_text(json.dumps({
            "text": r["text"], "warnings": r["warnings"], "meta": r["meta"],
            "source_kind": r["source_kind"],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {args.out}: {len(r['text'])} chars, "
              f"{len(r['warnings'])} warnings")
    else:
        print(json.dumps({k: r[k] for k in ("meta", "warnings", "source_kind")},
                         ensure_ascii=False, indent=1))
        print("\n--- first 600 chars ---")
        print(r["text"][:600])
