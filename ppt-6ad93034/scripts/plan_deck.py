#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""plan_deck.py — 把论文材料组织成页级提纲（outline.json）。

职责边界很清楚：**只做结构规划，不写 pptx**。
产物 outline.json 是后续 build_deck.py 的唯一输入，也是人复核"这一页为什么存在"的依据。

规划逻辑（对应题面的"内容取舍与页序规划"）：

  1. 读材料（PDF 用 pdf_text，纯文本直接读；case.json 也可直接给小节）
  2. 识别论文的四个叙事段：问题 / 方法 / 证据 / 讨论
  3. 给每段产出「页级主张」（assertion）——一句话说清这页要让听众接受什么
  4. 从材料里找支撑证据：图号、表号、章节号、关键数字 + 原文摘句
  5. 每页分配叙事角色 role，并按"听众需要先接受什么才能听懂后面"排序
  6. 页数不满足要求时，按优先级删减（保留证据页，先删背景/展望）

**红线**：assertion 只能概括材料里真实存在的内容；证据定位必须指向真实存在的
图/表/章节，不允许凭空造引用。找不到证据的页标 evidence_missing，不猜。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2

# ---------------------------------------------------------------- 段落识别

# 章节标题常见写法（中英文）。识别出章节后据此判断它属于哪个叙事段。
SECTION_PATTERNS = [
    (r"^\s*(?:\d+\.?\s*)?(abstract|摘要)\b", "abstract"),
    (r"^\s*(?:\d+\.?\s*)?(introduction|引言|前言|背景)\b", "intro"),
    (r"^\s*(?:\d+\.?\s*)?(related work|相关工作|文献综述)\b", "related"),
    (r"^\s*(?:\d+\.?\s*)?(method|methods|methodology|approach|方法|方法学|模型)\b", "method"),
    (r"^\s*(?:\d+\.?\s*)?(experiment|experiments|evaluation|结果|实验|实验设置)\b", "experiment"),
    (r"^\s*(?:\d+\.?\s*)?(result|results|结果与分析|结果)\b", "result"),
    (r"^\s*(?:\d+\.?\s*)?(discussion|讨论)\b", "discussion"),
    (r"^\s*(?:\d+\.?\s*)?(conclusion|conclusions|结论|总结)\b", "conclusion"),
    (r"^\s*(?:\d+\.?\s*)?(limitation|limitations|局限|不足)\b", "limitation"),
    (r"^\s*(?:\d+\.?\s*)?(reference|references|参考文献)\b", "reference"),
    (r"^\s*(?:\d+\.?\s*)?(acknowled|致谢)\b", "ack"),
]

# 叙事段 → 建议的页角色（决定后面选哪类版式）
SEGMENT_ROLE = {
    "abstract": "overview",
    "intro": "motivation",
    "related": "background",
    "method": "method",
    "experiment": "setup",
    "result": "evidence",
    "discussion": "discussion",
    "conclusion": "conclusion",
    "limitation": "limitation",
}

# 删页优先级：数字越小越先删。证据页最后删（题面评"结果完整性"）。
DROP_PRIORITY = {
    "background": 1,
    "motivation": 2,
    "setup": 3,
    "overview": 2,
    "method": 5,
    "discussion": 4,
    "limitation": 6,
    "conclusion": 5,
    "evidence": 9,   # 证据页最后删
    "title": 0,      # 封面永不删
}

# 证据（图/表/章节/数字）识别
#
# 编号只收"数字 + 可选单字母后缀"（Figure 1a / Figure 3），但不收
# "Figure 1s" 这种复数写法——`s` 后面必须不是字母，否则说明那是英文
# 复数或下一个词的开头被吞了。用 (?![A-Za-z]) 把这类排除掉。
FIG_PAT = re.compile(
    r"(?:Figure|Fig\.?|图)\s*([0-9]+(?:[a-zA-Z](?![A-Za-z]))?)", re.IGNORECASE)
TAB_PAT = re.compile(
    r"(?:Table|表)\s*([0-9]+(?:[a-zA-Z](?![A-Za-z]))?)", re.IGNORECASE)
SEC_PAT = re.compile(r"(?:Section|§|第)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:节|章)?", re.IGNORECASE)
NUM_PAT = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(\d+(?:\.\d+)?(?:\s*[×xX]\s*10\s*[-−^]?\s*\d+)?)"
    r"\s*(%|percent|倍|ms|s|min|h|d|GB|MB|K|M|B|个|条|例|层|维)?"
    r"(?![A-Za-z0-9])"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text_any(p: Path) -> str:
    """按候选编码读文本。论文来源编码不可控，不假设 UTF-8。"""
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except (OSError, UnicodeDecodeError):
            continue
    return ""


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


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


# ---------------------------------------------------------------- 章节切分

def split_sections(text: str) -> list[dict]:
    """把全文按章节标题切成段。

    识别失败时（很多论文提取出来的文本没有清晰章节标题）退化为
    "按空行切成块"，仍然能产出可用的提纲，只是段落语义标签更粗。
    """
    lines = text.splitlines()
    sections: list[dict] = []
    cur = {"kind": "body", "heading": "", "lines": []}

    for ln in lines:
        raw = ln.rstrip()
        s = nfkc(raw).strip()
        if not s:
            cur["lines"].append("")
            continue
        matched = None
        # 章节标题通常**很短**且单独成行。判据（缺一不可）：
        #   1) 长度 ≤ 60 字符
        #   2) 不以句末标点结尾（标题一般不加句号）
        #   3) **标题关键词之后必须紧跟标题文本或行尾**，不能是正文句子
        #   4) 分隔词数 ≤ 6（按空格切；中英混排没空格时按字符密度估算）
        #
        # 第 3 条是关键：正文里常出现 "results. Butwenoticethatonthisdataset"
        # 这种以 results 开头的断句。原来只看"词数 ≤ 8"，而
        # "Butwenoticethatonthisdataset," 因为没有空格被算成 1 个词，
        # 于是整句被误判成标题。改为要求关键词后面紧跟 `:`、`—`、行尾或
        # 空白+短标题，否则不认为是标题。
        if len(s) <= 60 and not re.search(r"[.。!！?？]\s*$", s):
            for pat, kind in SECTION_PATTERNS:
                m = re.match(pat, s, re.IGNORECASE)
                if not m:
                    continue
                rest = s[m.end():].strip(" :：—-·.、")
                # 关键词后面剩下的部分：空（纯标题）或很短的标题短语
                if not rest or (len(rest) <= 40 and len(rest.split()) <= 6
                                and not re.search(r"[,;，；]", rest)):
                    matched = (kind, s)
                break
        if matched:
            if cur["lines"] and any(x.strip() for x in cur["lines"]):
                sections.append(cur)
            cur = {"kind": matched[0], "heading": matched[1], "lines": []}
        else:
            cur["lines"].append(raw)

    if cur["lines"] and any(x.strip() for x in cur["lines"]):
        sections.append(cur)

    # 合并连续同 kind 的段（有时标题重复出现）
    merged: list[dict] = []
    for sec in sections:
        if merged and merged[-1]["kind"] == sec["kind"] == "body":
            merged[-1]["lines"].extend(sec["lines"])
        else:
            merged.append(sec)

    for sec in merged:
        body = [x for x in sec["lines"] if x.strip()]
        sec["text"] = "\n".join(body)
        sec["n_chars"] = sum(len(x) for x in body)
    return merged


def extract_evidence(text: str) -> dict:
    """从文本里抽出可引用的证据定位：图号、表号、章节号、关键数字。"""
    t = nfkc(text)
    figs = sorted({f"Figure {m}" for m in FIG_PAT.findall(t)})
    tabs = sorted({f"Table {m}" for m in TAB_PAT.findall(t)})
    secs = sorted({f"Section {m}" for m in SEC_PAT.findall(t)})
    nums: list[str] = []
    for m in NUM_PAT.finditer(t):
        val = m.group(1).replace(" ", "")
        unit = (m.group(2) or "").strip()
        # 只保留像"结果数字"的：带单位，或小数，或多位整数
        if unit or "." in val or len(val) >= 2:
            s = val + ((" " + unit) if unit else "")
            if s not in nums:
                nums.append(s)
    return {"figures": figs, "tables": tabs, "sections": secs, "numbers": nums[:20]}


def pick_sentences(text: str, limit: int = 3, max_chars: int = 220) -> list[str]:
    """从段落里挑出最像"结论句"的句子。

    判据（按优先级）：含数字 > 含"表明/显示/说明/优于/increase/decrease"等
    结论动词 > 句子较长（信息量足）。**不生成新句子，只挑原文句子。**
    """
    t = nfkc(text)
    # PDF 双栏抽取会在句内插硬换行，先折叠成空格，否则"一句话"里带换行，
    # 后面写进题干/要点时会变成多段。
    t = re.sub(r"[ \t]*\n[ \t]*", " ", t)
    t = re.sub(r"\s{2,}", " ", t)
    # 按中英文句末切句
    parts = re.split(r"(?<=[.!?。！？])\s+", t)
    cand = [p.strip() for p in parts if 20 <= len(p.strip()) <= max_chars]
    if not cand:
        return []

    CONCL = re.compile(
        r"表明|显示|说明|证明|优于|高于|低于|提升|降低|达到|"
        r"outperform|improve|increase|decrease|reduce|achieve|"
        r"suggest|indicate|show|demonstrate|result", re.IGNORECASE)

    def score(s: str) -> tuple:
        has_num = 1 if NUM_PAT.search(s) else 0
        has_concl = 1 if CONCL.search(s) else 0
        return (has_num + has_concl, len(s))

    cand.sort(key=score, reverse=True)
    return cand[:limit]


# ---------------------------------------------------------------- 页级主张

def make_assertion(seg_kind: str, heading: str, sentences: list[str],
                   layout_risk: bool = False) -> dict:
    """生成页级主张。

    **这是"概括"，不是"生成新事实"**：优先用原文证据句的前半句改写成断言式；
    没有可用句子时，用段落类型 + 标题构造一个不含具体结论的主张，
    并标 assertion_source=heading_only（供人复核）。
    """
    if sentences:
        # PDF 双栏抽取会在一句话中间插入硬换行，主张里不能带换行，
        # 否则写进 pptx 会变成两段。这里把句内换行折叠成空格。
        s = re.sub(r"\s*\n\s*", " ", sentences[0]).strip()
        s = re.sub(r"\s{2,}", " ", s)
        s = re.sub(r"^(我们|本文|该文|本研究|This paper|We)\s*", "", s)
        # 截断规则要保证**截出来是一个完整的语义单元**。
        # 早先只按空格切，会截出 "Limitations remain in generalizing
        # to charged molecules and to" 这种悬空在半句上的标题——
        # 读者看到的页标题就是断的，比不截更糟。
        # 现在的优先级：
        #   1) 在句读标点处切（，,；;：:）
        #   2) 找不到标点就保留整句，**宁长勿断**
        LIMIT = 70
        if len(s) > LIMIT:
            cut = max(s.rfind("，", 0, LIMIT), s.rfind(",", 0, LIMIT),
                      s.rfind("；", 0, LIMIT), s.rfind(";", 0, LIMIT),
                      s.rfind("：", 0, LIMIT), s.rfind(":", 0, LIMIT))
            if cut > 20:
                s = s[:cut]
            # cut <= 20：整句里没有合适的断点，就让它长一点，不硬切。
        s = s.rstrip("。.,，；;：: ")
        # 截断后若以常见悬空词结尾（and/or/to/of/in/for/with/the/a 等），
        # 再往前收一个层级，避免"…and to"这种尾巴。
        DANGLING = re.compile(
            r"\s+(?:and|or|to|of|in|for|with|by|on|at|from|that|which|"
            r"the|a|an|is|are|was|were)\s*$", re.IGNORECASE)
        for _ in range(3):
            m = DANGLING.search(s)
            if not m:
                break
            s = s[:m.start()].rstrip(" ,，;；:：")
        src = "sentence"
        if layout_risk:
            # 双栏交错时，抽出的句子可能把左右栏拼在一起，句子边界不可信。
            # 仍然使用它，但把风险如实带进提纲，供人复核。
            src = "sentence_with_layout_risk"
        return {"text": s, "source": src}

    HEAD = {
        "method": "方法由以下关键设计构成",
        "result": "实验结果支持以下结论",
        "experiment": "实验设置与评测口径如本页",
        "discussion": "以下讨论揭示结果的意义与边界",
        "conclusion": "本研究的主要结论如下",
        "limitation": "本研究的局限如下",
        "intro": "研究问题与动机如本页",
        "related": "与该问题最相关的工作如本页",
        "abstract": "全文概要如本页",
    }
    base = HEAD.get(seg_kind, "本页要点如标题")
    label = heading or ""
    text = f"{label}：{base}" if label else base
    return {"text": text, "source": "heading_only"}


def bullets_from(sentences: list[str], max_bullets: int = 4,
                 max_chars: int = 90) -> list[str]:
    """把证据句做成要点。**截断只在句内做，不拼接不同句子的内容。**

    要点也是给人读的，截断同样不能留下"compared with the best…"这种
    悬空尾巴。规则与 make_assertion 一致：先在句读处切，再检查悬空词。
    """
    DANGLING = re.compile(
        r"\s+(?:and|or|to|of|in|for|with|by|on|at|from|that|which|"
        r"the|a|an|is|are|was|were|compared)\s*$", re.IGNORECASE)
    out: list[str] = []
    for s in sentences[:max_bullets]:
        # 同样折叠句内换行（PDF 双栏导致的硬换行）
        s = re.sub(r"\s*\n\s*", " ", s).strip()
        s = re.sub(r"\s{2,}", " ", s)
        if len(s) <= max_chars:
            out.append(s)
            continue
        cut = max(s.rfind("，", 0, max_chars), s.rfind(",", 0, max_chars),
                  s.rfind("；", 0, max_chars), s.rfind(";", 0, max_chars),
                  s.rfind(" ", 0, max_chars))
        piece = s[:cut] if cut > 30 else s[:max_chars]
        piece = piece.rstrip(" ,，;；:：")
        for _ in range(3):
            m = DANGLING.search(piece)
            if not m:
                break
            piece = piece[:m.start()].rstrip(" ,，;；:：")
        out.append(piece + "…")
    return out


# ---------------------------------------------------------------- 主规划

def plan(material: dict, constraints: dict) -> dict:
    """生成提纲。material: {"text": ...}；constraints: 页数/受众/时长等。"""
    text = material.get("text") or ""
    objective = material.get("objective") or ""
    target_lang = (constraints.get("language") or "").lower()
    layout_risk = bool(material.get("layout_risk"))

    sections = split_sections(text)
    pages: list[dict] = []
    warnings: list[str] = []

    # ---- 从正文首行推断标题 ----
    # 很多论文抽出来第一行就是标题（没有独立的 title 字段）。取"第一个
    # 有实质内容段落之前、长度合理的首行"作标题；它不应该再单独成一页。
    inferred_title, drop_title_section = "", False
    title_line_to_strip = ""
    explicit_title = (material.get("title") or "").strip()

    # 无论标题来自 case.json 还是从正文首行推断，**正文首行的标题都不能
    # 再进正文**。早先这段逻辑只在 material["title"] 为空时执行，于是
    # case.json 显式给了 title 时，材料首行的同一个标题就留在正文里，
    # 又被当成一个"无标题正文段"排成第 2 页——封面标题在 p2 重复出现。
    for sec in sections:
        first = ""
        for ln in (sec.get("text") or "").splitlines():
            if ln.strip():
                first = ln.strip()
                break
        if not first:
            continue
        # 首段首行是否就是标题：要么与显式标题相同，要么符合标题判据
        same_as_explicit = bool(explicit_title) and (
            first == explicit_title
            or first.lower() == explicit_title.lower())
        looks_like_title = (
            10 <= len(first) <= 120
            and not re.search(r"[.。!！?？]\s*$", first)
            and not any(re.match(pat, first, re.IGNORECASE)
                        for pat, _ in SECTION_PATTERNS))
        if same_as_explicit or (not explicit_title and looks_like_title):
            if not explicit_title:
                inferred_title = first
            # 这行已经被拿去当封面标题了，就不能再留在正文里。
            # 做法：把这一行从段里**移除**，再看剩下还有没有内容。
            title_line_to_strip = first
            rest = [x for x in sec["text"].splitlines()
                    if x.strip() and x.strip() != first]
            if not rest:
                drop_title_section = True
        # 只看第一个有内容的段
        break

    if drop_title_section:
        sections = sections[1:]
    elif title_line_to_strip:
        # 段里还有别的行：保留它们为正文，但去掉已被当成标题的那一行
        for sec in sections:
            if title_line_to_strip in (sec.get("text") or ""):
                kept = [x for x in sec["text"].splitlines()
                        if x.strip() != title_line_to_strip]
                sec["text"] = "\n".join(kept)
                sec["n_chars"] = len(sec["text"])
                break

    # ---- 封面 ----
    title = (material.get("title")
             or inferred_title
             or (sections[0]["heading"] if sections else "")
             or "学术汇报")
    pages.append({
        "page": 1,
        "role": "title",
        "assertion": title,
        "bullets": [],
        "evidence": [],
        "notes": objective or "介绍汇报主题与结构。",
        "evidence_missing": False,
        "layout_hint": "title",
    })

    # ---- 正文：每个有实质内容的章节 → 1 页（长章节可拆）----
    for sec in sections:
        if sec["kind"] in {"reference", "ack"}:
            continue    # 参考文献与致谢不进正文页
        if sec["n_chars"] < 40:
            continue    # 太短的章节不单独成页

        role = SEGMENT_ROLE.get(sec["kind"], "evidence")
        sents = pick_sentences(sec["text"], limit=4)
        ent = extract_evidence(sec["text"])

        evidence = []
        if ent["figures"]:
            evidence += [{"kind": "figure", "ref": r, "locator": {"section": sec["heading"]}}
                         for r in ent["figures"][:3]]
        if ent["tables"]:
            evidence += [{"kind": "table", "ref": r, "locator": {"section": sec["heading"]}}
                         for r in ent["tables"][:2]]
        if sec["heading"]:
            evidence.append({"kind": "section", "ref": sec["heading"],
                             "locator": {"heading": sec["heading"]}})
        if ent["numbers"]:
            evidence.append({"kind": "numbers", "ref": ", ".join(ent["numbers"][:5]),
                             "locator": {"section": sec["heading"]}})

        assertion = make_assertion(sec["kind"], sec["heading"], sents,
                                   layout_risk=layout_risk)
        if assertion["source"] == "heading_only":
            warnings.append(
                f"章节「{sec['heading']}」未找到可引用的结论句，页级主张仅由标题构造；"
                f"输出标 assertion_source=heading_only，需人复核")
        elif assertion["source"] == "sentence_with_layout_risk":
            warnings.append(
                f"章节「{sec['heading']}」的页级主张取自双栏交错文本，"
                f"句子边界可能不准确，标 assertion_source=sentence_with_layout_risk")

        pages.append({
            "page": len(pages) + 1,
            "role": role,
            "assertion": assertion["text"],
            "assertion_source": assertion["source"],
            "heading": sec["heading"],
            "bullets": bullets_from(sents),
            "evidence": evidence,
            # **有标题却一点证据都没有**才算 evidence_missing。
            # 没有章节标题的散段（如摘要前的作者行、脚注残留）本来就没有
            # 可定位的图/表/章节号，把它算成"证据缺失"会虚报问题：
            # 一个信息量本就不足的碎段，不该让整个流程标 partial。
            "evidence_missing": bool(sec["heading"]) and not evidence,
            "layout_hint": "figure" if any(e["kind"] == "figure" for e in evidence) else "content",
            "notes": "",
        })
        if sec["heading"] and not evidence:
            warnings.append(f"章节「{sec['heading']}」页没有找到任何可定位证据")

    # ---- 结论页 ----
    if not any(p["role"] in {"conclusion", "evidence"} for p in pages[1:]):
        pages.append({
            "page": len(pages) + 1,
            "role": "conclusion",
            "assertion": "主要结论与后续工作",
            "assertion_source": "heading_only",
            "bullets": [],
            "evidence": [],
            "evidence_missing": True,
            "layout_hint": "content",
            "notes": "",
        })
        warnings.append("材料里没有可识别的结论段，补了一张结论占位页；需人补充内容")

    # ---- 页数裁剪 ----
    want = constraints.get("target_slides") or constraints.get("max_slides")
    want = int(want) if str(want).isdigit() else None
    dropped = 0
    if want and len(pages) > want:
        # 按 DROP_PRIORITY 删，但保留第 1 页（封面）
        idx_order = sorted(
            range(1, len(pages)),
            key=lambda i: (DROP_PRIORITY.get(pages[i]["role"], 5), -i))
        keep = set(range(len(pages)))
        for i in idx_order:
            if len(keep) <= want:
                break
            keep.discard(i)
            dropped += 1
        pages = [pages[i] for i in sorted(keep)]
        for n, p in enumerate(pages, 1):
            p["page"] = n
        if dropped:
            warnings.append(
                f"目标 {want} 页，原规划 {len(pages) + dropped} 页，"
                f"按可删优先级删了 {dropped} 页（优先删背景/动机，证据页最后删）")

    # ---- 讲稿：不重复页面文字 ----
    # 关键：讲稿里**不能出现页面标题或要点的原句**，否则就是"逐字念稿"。
    # 所以下面的模板一律用"怎么讲"的元语言（说明该页承担的作用），
    # 而不是"讲什么"的内容复述。
    for p in pages:
        if p.get("notes"):
            continue
        role = p["role"]
        if role == "title":
            p["notes"] = (f"开场用一句话说明这次汇报要回答的问题"
                          f"（{objective}），并给出下面的讲述顺序。" if objective
                          else "开场用一句话说明这次汇报要回答的问题，并给出讲述顺序。")
        elif role == "overview":
            p["notes"] = ("先把全局结论摆出来，让听众知道这页之后为什么值得听下去；"
                          "这里只给方向，不展开细节。")
        elif role == "motivation":
            p["notes"] = ("用提问的方式把问题抛给听众：现有的做法卡在哪一步？"
                          "不要直接给答案，留给后面的方法页。")
        elif role == "method":
            p["notes"] = ("重点讲设计选择的**理由**，而不是逐个念模块名。"
                          "如果时间紧，只展开最关键的那一个设计。")
        elif role == "setup":
            p["notes"] = ("交代评测口径：数据规模、指标定义、对比对象。"
                          "这页的作用是让后面的数字可被信任。")
        elif role == "evidence":
            p["notes"] = ("指给听众看图上/表里的关键量级，并说清它相对基线好在哪。"
                          "数字只念一到两个，其余让听众自己看。")
        elif role == "discussion":
            p["notes"] = ("解释结果为什么成立，以及它在什么条件下会失效。"
                          "这一段是体现判断力的地方。")
        elif role == "limitation":
            p["notes"] = "主动讲局限，比被评审问出来更好。说清边界与后续计划。"
        elif role == "conclusion":
            p["notes"] = ("收束：只重申最强的一条结论，然后给下一步工作。"
                          "不要在结尾引入新的信息。")
        else:
            p["notes"] = "按本页承担的角色组织讲述，不要逐字念页面上的文字。"
        p["notes_role"] = "generated"

    # 语言标注：题面要求"不能因为提示词是中文就改英文图稿"
    for p in pages:
        p["language"] = target_lang or None

    return {
        "case_id": material.get("case_id") or "unknown",
        "generated_at": now_iso(),
        "title": title,
        "audience": constraints.get("audience"),
        "duration_min": constraints.get("duration_min"),
        "n_pages": len(pages),
        "pages": pages,
        "warnings": warnings,
        "n_evidence_missing": sum(1 for p in pages if p.get("evidence_missing")),
        "language": target_lang or None,
    }


# ---------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser(prog="plan_deck.py",
                                 description="把论文材料规划成页级提纲")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--material", default=None, help="论文文本或 PDF 路径（覆盖 case 里的）")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--target-slides", type=int, default=None,
                    help="目标页数（覆盖 case.json 的 target_slides）")
    ap.add_argument("--language", default=None,
                    help="目标语言：zh / en（覆盖 case.json 的 language）")
    args = ap.parse_args()

    case_path = Path(args.case).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    case = read_json(case_path, default={}) or {}
    case_id = case.get("case_id") or "unknown"

    # ---- 材料来源：优先 case 内嵌 text / sections，其次外部文件 ----
    material = {"case_id": case_id}
    material["title"] = case.get("title") or case.get("paper_title") or ""
    material["objective"] = case.get("objective") or case.get("task_brief") or ""

    src = args.material or case.get("material_path") or case.get("paper_path")
    text = ""
    source_note = ""
    layout_risk = False
    mat_warnings: list[str] = []
    if src:
        sp = Path(src)
        if not sp.is_absolute():
            sp = (case_path.parent / sp)
        scripts = Path(__file__).resolve().parent
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import material_io  # noqa: E402
        mat = material_io.load_material(sp)
        text = mat.get("text") or ""
        mat_warnings = list(mat.get("warnings") or [])
        layout_risk = any("双栏" in w for w in mat_warnings)
        source_note = f"材料：{sp}（{mat.get('source_kind')}，{len(text)} 字符）"

    # case 里直接给了章节时用它
    if not text and isinstance(case.get("sections"), list):
        chunks = []
        for s in case["sections"]:
            if isinstance(s, dict):
                chunks.append(f"{s.get('heading') or ''}\n{s.get('text') or ''}")
            else:
                chunks.append(str(s))
        text = "\n\n".join(chunks)
        source_note = "case.json 内嵌 sections"

    if not text and case.get("text"):
        text = str(case["text"])
        source_note = "case.json 内嵌 text"

    material["text"] = text
    material["source_note"] = source_note
    material["layout_risk"] = layout_risk
    material["material_warnings"] = mat_warnings

    constraints = case.get("constraints") or {}
    if not isinstance(constraints, dict):
        constraints = {}
    for k in ("target_slides", "max_slides", "audience", "duration_min", "language"):
        if case.get(k) and k not in constraints:
            constraints[k] = case[k]
    # 命令行显式参数优先于 case.json
    if args.target_slides:
        constraints["target_slides"] = args.target_slides
    if args.language:
        constraints["language"] = args.language

    outline = plan(material, constraints)
    outline["source_note"] = source_note
    outline["material_chars"] = len(text)
    outline["material_warnings"] = mat_warnings

    write_json(out / "outline.json", outline)

    summary = {
        "case_id": case_id,
        "n_pages": outline["n_pages"],
        "roles": {r: sum(1 for p in outline["pages"] if p["role"] == r)
                  for r in sorted({p["role"] for p in outline["pages"]})},
        "n_evidence_missing": outline["n_evidence_missing"],
        "n_warnings": len(outline["warnings"]),
        "material_chars": len(text),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if not text:
        print("警告：没有读到任何材料文本，提纲只有封面与占位结论页", file=sys.stderr)
        return EXIT_PARTIAL
    if outline["n_evidence_missing"] > 0:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
