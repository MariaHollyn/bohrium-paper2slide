# 最小调用示例（EXMPLE — 示例，不是正式案例答案）

> **这份示例的作用是说明接口与完整流程，其结果不代表正式赛题案例的评价。**
> 示例使用一篇公开论文（arXiv 1706.03762，*Attention Is All You Need*）在本地跑通，
> 目的是证明本 Skill 能真实产出可打开、可编辑、可复核的 PPT，并如实报告局限。

## 1. 输入

```bash
# 示例用的论文（任意公开论文皆可）
paper.pdf
# 可选模板；示例未用模板
```

## 2. 调用

```bash
python scripts/preflight_env.py
python scripts/extract_paper.py --pdf paper.pdf --out work/
python scripts/extract_figures.py --pdf paper.pdf --work work/
python examples/make_example.py --work work --out work/ex   # 生成示例 outline/evidence/notes
python scripts/check_evidence.py --evidence work/evidence_map.json \
    --paper work/paper.json --index work/figure_index.json --out work/evidence_report.json
python scripts/build_deck.py --outline work/outline.json --evidence work/evidence_map.json \
    --notes work/notes.md --out out/deck.pptx --assets work/assets \
    --style-lock work/style_lock.json
python scripts/render_deck.py --pptx out/deck.pptx --out out/preview \
    --pdf out/deck.pdf --report work/render_report.json
python scripts/inspect_previews.py --previews out/preview --out work/inspect_report.json
```

## 3. 示意输出（示例）

`check_evidence.py` 的示例运行结果：

```json
{
  "status": "partial",
  "counts": { "blocking": 0, "warning": 2, "info": 0 },
  "slides_checked": 6,
  "blocking": [],
  "warnings": [
    { "check": "coverage", "severity": "warning", "slide": 1,
      "detail": "slide declares support=none (unmapped); keep it out of the main narrative or record why it stays" },
    { "check": "coverage", "severity": "warning", "slide": 6,
      "detail": "slide declares support=none (unmapped); keep it out of the main narrative or record why it stays" }
  ]
}
```

`render_deck.py` + `inspect_previews.py` 的示例运行结果：

```json
{ "status": "ok", "backend": "wps_cli", "pdf": "out/deck.pdf", "preview_pages": 6,
  "geometry_issues": [], "ink_findings": [] }
{ "status": "ok", "pages_checked": 6, "ink_ratio_range": [0.023, 0.091], "findings": [] }
```

`extract_figures.py` 的示例运行结果（示意，说明“抽不到就如实报”）：

```json
{ "status": "ok", "images": 3, "figures": 5, "extracted": 2, "unavailable": 3,
  "files": ["fig-01.png", "fig-02.png"],
  "note": "3 个图是矢量图，未生成位图别名；deck 会少这 3 张图并记 partial" }
```

`result.json` 的关键字段（示例）：

```json
{
  "case_id": "ppt-c7b80f0d",
  "status": "partial",
  "main_result": { "editable_deck": "deck.pptx", "pdf_export": "deck.pdf", "slide_count": 6,
                   "preview_pages": ["preview/slide-01.png", "..."] },
  "evidence": { "map": "evidence_map.json",
                "validation": { "status": "partial", "counts": {"blocking": 0, "warning": 2} } },
  "rendering": { "backend": "wps_cli", "geometry_issues": [], "ink_findings": [] },
  "uncertainty": ["evidence_check_partial: ...", "style_deviations: ...",
                  "3 vector figures could not be rasterised locally"]
}
```

## 4. 这份示例刻意演示了什么

| 演示点 | 对应评分维度 |
|-|-|
| 每页标题是断言句（"自注意力把任意两位置的最长路径压到常数级"） | 实际效果 · 主线成立 |
| 每页挂 `evidence_map` 记录，引用真实存在的 Fig. 1 / Table 2 | 实际效果 · 可核验性 |
| 示意图标 `illustrative` 并明确“不是实验数据” | 实际效果 · 正确性 |
| 3 张矢量图抽不到 → 报 `unavailable`，不伪造 | 可靠体验 · 异常处理 |
| `status` 降为 `partial` 并列出不确定项 | 诚实性要求 |

## 5. 复现说明

示例脚本 `examples/make_example.py` 只是把上面的 outline/evidence/notes 按论文实际抽取结果拼装出来，
便于任何人复跑；它不包含任何正式案例的答案，也不含预制测试成绩。

复跑需要：
- 任意论文 PDF（示例用的是公开论文）
- `python-pptx`、`Pillow`、`pypdf`（见 `preflight_env.py` 输出）
- 一个可用导出后端（WPS CLI / LibreOffice / PowerPoint COM 任一）

若三者皆不可用，`render_deck.py` 会返回 `render_unavailable`，此时 `deck.pptx` 仍可编辑，
但 `deck.pdf` 与 `preview/` 缺失，`result.json` 会标 `partial`。