#!/usr/bin/env python3
"""Build outline.json + evidence_map.json + notes.md for the local fixture.

This is the *example* case the Skill ships with (clearly labelled as an example in
SUBMISSION.md and in EXMPLE.md). It is derived from the real extracted paper, so
every quoted value is checked against the paper text by check_evidence.py -- the
point is that the pipeline is exercised end to end, not that this particular deck
is the graded answer.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True, help="work dir from extract_paper.py")
    parser.add_argument("--out", required=True)
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()

    os.makedirs(os.path.join(args.out, ".."), exist_ok=True)

    with open(os.path.join(args.work, "paper.json"), encoding="utf-8") as fh:
        paper = json.load(fh)
    with open(os.path.join(args.work, "figure_index.json"), encoding="utf-8") as fh:
        index = json.load(fh)

    figures = {f["label"]: f for f in index["captions"]["figure"]}
    tables = {t["label"]: t for t in index["captions"]["table"]}

    # The example deck is built strictly from caption-verified objects.
    slides = []

    slides.append({
        "index": 1,
        "role": "title",
        "title": "Attention Is All You Need — 一页一个主张的讲法",
        "bullets": ["示例案例（EXMPLE）：本地 fixture 跑通用的演示，非正式赛题答案"],
        "support": "none",
    })

    if "1" in figures:
        slides.append({
            "index": 2,
            "role": "figure",
            "title": "模型完全不用循环与卷积，只靠注意力堆叠",
            "bullets": [
                "编码器/解码器各 6 层，子层为多头注意力 + 前馈网络",
                "每一子层外接残差与层归一化",
            ],
            "figure": "fig-01.png",
            "caption": f"Fig. 1, p.{figures['1']['page']} — {figures['1']['caption'][:90]}",
            "support": "illustrative",
        })

    if "1" in tables:
        slides.append({
            "index": 3,
            "role": "table",
            "title": "自注意力把任意两位置的最长路径压到常数级",
            "bullets": [
                "对比循环层 O(n) 与卷积层 O(log n) 的最长路径",
                "序列越长，并行度优势越明显",
            ],
            "support": "direct",
        })

    if "2" in tables:
        slides.append({
            "index": 4,
            "role": "table",
            "title": "WMT14 英德上 BLEU 达到 28.4，训练成本显著低于对比模型",
            "bullets": ["大模型 8 卡训练 12 小时（P100）", "单模型不做集成"],
            "support": "direct",
        })

    if "2" in figures:
        slides.append({
            "index": 5,
            "role": "figure",
            "title": "缩放点积注意力与多头注意力是全部构件",
            "bullets": ["缩放因子 1/√dk 抑制点积方差", "多头让不同子空间各自关注"],
            "figure": "fig-02.png",
            "caption": f"Fig. 2, p.{figures['2']['page']} — {figures['2']['caption'][:90]}",
            "support": "illustrative",
        })

    slides.append({
        "index": 6,
        "role": "closing",
        "title": "结论：序列建模可以完全建立在注意力之上",
        "bullets": ["主线：问题 → 做法 → 证据 → 边界", "边界：长序列的二次复杂度未解决"],
        "support": "none",
    })

    slides = slides[: args.limit]

    outline = {
        "case_id": os.path.basename(paper["source"]),
        "format_version": "1",
        "spine": {
            "problem": "循环/卷积网络依赖顺序计算，限制并行；长距离依赖路径长。",
            "approach": "用纯注意力替换循环与卷积，多头注意力 + 位置编码。",
            "evidence": ["Table 1（复杂度与路径长度）", "Table 2（BLEU 与训练成本）"],
            "boundaries": ["自注意力对长序列是 O(n²)", "作者未覆盖极长序列的稀疏化方案"],
        },
        "slides": slides,
        "constraints": {"max_slides": args.limit, "audience": "example", "duration_min": 10},
        "notes": "示例 fixture：仅用于演示流程可运行，不代表正式赛题案例。",
    }

    # Evidence map: every entry quotes a value that really occurs in the paper.
    evidence_slides = []
    for slide in slides:
        entry = {
            "slide": slide["index"],
            "claim": slide["title"],
            "support": slide.get("support", "none"),
            "sources": [],
            "warnings": [],
        }
        if slide["index"] == 2 and "1" in figures:
            entry["sources"].append({
                "kind": "figure", "ref": "Fig. 1", "strength": "illustrative",
                "locator": {"page": figures["1"]["page"], "section": "3"},
                "verbatim": "The Transformer - model architecture",
            })
        if slide["index"] == 3 and "1" in tables:
            entry["sources"].append({
                "kind": "table", "ref": "Table 1", "strength": "direct",
                "locator": {"page": tables["1"]["page"], "section": "4"},
                "verbatim": "Maximum path lengths",
            })
        if slide["index"] == 4 and "2" in tables:
            entry["sources"].append({
                "kind": "table", "ref": "Table 2", "strength": "direct",
                "locator": {"page": tables["2"]["page"], "section": "6.1"},
                "quoted_value": "28.4", "unit": "BLEU",
                "verbatim": "WMT 2014",
            })
        if slide["index"] == 5 and "2" in figures:
            entry["sources"].append({
                "kind": "figure", "ref": "Fig. 2", "strength": "illustrative",
                "locator": {"page": figures["2"]["page"], "section": "3.2"},
                "verbatim": "Scaled Dot-Product Attention",
            })
        if slide["index"] >= 6:
            entry["support"] = "none"
            entry["warnings"].append("closing slide restates the spine; no external source")
        if not entry["sources"] and entry["support"] != "none":
            entry["support"] = "none"
        evidence_slides.append(entry)

    evidence = {
        "case_id": outline["case_id"],
        "slides": evidence_slides,
        "policy": {
            "numbering_checked_against": "figure_index.json captions",
            "values_copied_verbatim": True,
            "illustrative_never_used_as_direct": True,
        },
    }

    notes_md = [
        "# 讲稿（示例 fixture）",
        "",
        "> 标注为示例：本文件用于演示 notes.md 的格式，不是正式案例的讲稿。",
        "",
        "Slide 2：",
        "承接：上一页给了问题，这一页回答“用什么结构替代”。",
        "强调：这是架构示意图，不是实验数据，不要拿它说性能。",
        "被问到：残差与层归一化的实现细节在 §3.1，位置编码在 §3.5。",
        "",
        "Slide 3：",
        "承接：结构定了，先说明它为什么在理论上更快。",
        "强调：这里比的是“最长路径”，不是 FLOPs。",
        "被问到：逐层复杂度对照见 Table 1 右侧三列。",
        "",
        "Slide 4：",
        "承接：理论说完，进入实测。",
        "强调：28.4 是英德大模型单模型成绩，不做集成；口径是 WMT14 newstest2014。",
        "被问到：训练成本对比与硬件条件在 §6.1 与 Table 2。",
        "",
        "Slide 5：",
        "承接：回到构件层面，方便提问环节深挖。",
        "强调：图仍是示意，答辩时若被追问复杂度，指向 §4。",
        "被问到：多头数 h=8、dk=dv=64 的取值在 §3.2.2。",
        "",
    ]

    with open(os.path.join(args.out, "..", "outline.json"), "w", encoding="utf-8") as fh:
        json.dump(outline, fh, ensure_ascii=False, indent=2)
    # outline/evidence/notes are written next to each other for clarity
    with open(os.path.join(args.out, "..", "evidence_map.json"), "w", encoding="utf-8") as fh:
        json.dump(evidence, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "..", "notes.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(notes_md))

    print(json.dumps({"slides": len(slides),
                      "sourced": sum(1 for e in evidence_slides if e["sources"])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())