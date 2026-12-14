# EXAMPLES — 最小调用示例

> 本文件里的所有输出都是**示例**，用于说明接口和完整使用流程，
> 不冒充平台正式案例结果。平台使用其固定的 3 个案例运行本 Skill。

---

## 示例 1：最小可跑（一个案例、一个模板、一张图）

### 输入

`case.json`：

```json
{
  "case_id": "demo-001",
  "title": "Graph Neural Networks for Molecular Property Prediction: A Scaling Study",
  "objective": "向计算化学与药物发现团队汇报深度缩放实验的主要结论与使用建议",
  "material_path": "material.txt",
  "template_path": "template.pptx",
  "target_slides": 9,
  "language": "en",
  "body_pt": 18.0,
  "footer": "Bohrium Academic Seminar 2026",
  "images": { "Figure 1": "fig2.png", "Figure 2": "fig3.png", "Figure 3": "fig4.png" }
}
```

`material.txt`（节选，实际更长）：

```
Graph Neural Networks for Molecular Property Prediction: A Scaling Study

Abstract
We study how graph neural network depth and width affect molecular property
prediction accuracy on established benchmarks...

3 Experiments
Accuracy improves sharply from depth 2 to depth 6, then saturates at depth 8...
Figure 1 shows the accuracy versus depth curves for all three collections.
Figure 2 presents the oversmoothing diagnostic...
```

`template.pptx`：11 个版式的学术模板，主题 `BohriumAcademic`。

### 调用

```bash
python scripts/run_ppt.py --case case.json --work work --out out
```

### 示例输出（stdout）

```json
{
 "case_id": "demo-001",
 "status": "ok",
 "n_slides": 8,
 "template_used": true,
 "inheritance": "pass",
 "consistency": { "total": 10, "pass": 10, "fail": 0, "warn": 0 },
 "render_backend": "libreoffice",
 "render_ok": true,
 "hard_fail": false,
 "n_warnings": 0,
 "n_uncertainty": 1,
 "seconds": 1.7,
 "result": "out/result.json"
}
```

### 示例输出：`outline.json` 的页结构

```json
{
 "case_id": "demo-001",
 "n_pages": 8,
 "roles": {
   "title": 1, "overview": 1, "motivation": 1, "method": 1,
   "setup": 1, "discussion": 1, "limitation": 1, "conclusion": 1
 },
 "pages": [
  { "page": 1, "role": "title",
    "assertion": "Graph Neural Networks for Molecular Property Prediction: A Scaling Study",
    "bullets": [], "evidence": [], "notes": "Introduction to the topic and structure." },
  { "page": 5, "role": "setup",
    "assertion": "The ablation in Figure 3 isolates the contribution of the gated readout...",
    "evidence": [
      { "kind": "figure", "ref": "Figure 1", "locator": { "section": "3 Experiments" } },
      { "kind": "figure", "ref": "Figure 2", "locator": { "section": "3 Experiments" } },
      { "kind": "figure", "ref": "Figure 3", "locator": { "section": "3 Experiments" } },
      { "kind": "table",  "ref": "Table 1",  "locator": { "section": "3 Experiments" } },
      { "kind": "section","ref": "3 Experiments", "locator": { "heading": "3 Experiments" } }
    ] }
 ]
}
```

### 示例输出：`visuals_report.json`（图表放置）

```json
{
 "n_items": 3, "n_ok": 3, "n_warn": 0, "n_skipped": 0,
 "n_unmapped": 0, "n_never_placed": 0,
 "items": [
  { "figure": "Figure 1", "page": 5, "status": "ok",
    "container_source": "figure_slot:FigureSlot 1", "column_index": 0, "n_same_page": 3,
    "plan": { "scale": 1568.45, "aspect_preserved": true, "crop": null,
              "legibility_risk": false },
    "caption": "Figure 1" },
  { "figure": "Figure 2", "page": 5, "status": "ok", "column_index": 1, "n_same_page": 3,
    "plan": { "scale": 1045.63, "aspect_preserved": true, "crop": null } },
  { "figure": "Figure 3", "page": 5, "status": "ok", "column_index": 2, "n_same_page": 3,
    "plan": { "scale": 1045.63, "aspect_preserved": true, "crop": null } }
 ],
 "mapping": {
  "figure_to_page": { "Figure 1": 5, "Figure 2": 5, "Figure 3": 5 },
  "unmapped_figure_refs": [],
  "images_never_placed": []
 },
 "rule": "等比缩放、不裁切、图注用论文原始图号；对不上号的不放"
}
```

关键可核验字段：`scale`（缩放比）、`aspect_preserved: true`、`crop: null`。

### 示例输出：`consistency_report.json`（批量一致性）

```json
{
 "n_slides": 8,
 "counts": { "total": 10, "pass": 10, "fail": 0, "warn": 0 },
 "status": "pass",
 "checks": [
  { "code": "C1", "name": "页码连续且与页序一致", "ok": true, "n_checked": 8 },
  { "code": "C2", "name": "页脚全册一致", "ok": true, "n_checked": 8 },
  { "code": "C3", "name": "同版式标题位置一致", "ok": true, "n_checked": 3 },
  { "code": "C4", "name": "同版式标题字号一致", "ok": true, "n_checked": 3 },
  { "code": "C5", "name": "正文字号不低于下限且全册统一", "ok": true, "n_checked": 7 },
  { "code": "C6", "name": "所有元素在画布内", "ok": true, "n_checked": 8 },
  { "code": "C7", "name": "字号阶梯自洽", "ok": true, "n_checked": 1 },
  { "code": "C8", "name": "无残留空占位符", "ok": true, "n_checked": 8 },
  { "code": "C9", "name": "每页有讲稿备注", "ok": true, "n_checked": 8 },
  { "code": "C10", "name": "图表编号连续且不跨页重号", "ok": true, "n_checked": 3 }
 ]
}
```

`C3`/`C4` 的 `n_checked=3` 是指 3 个**版式组**（`Title Slide`、`Title and Content`、
`Two Content`），同一版式内跨页比较，而不是把不同版式混在一起比。

### 示例输出：`inheritance_report.json`（模板继承硬核验）

```json
{
 "status": "pass",
 "n_pages": 8,
 "n_pages_bad": 0,
 "checks": [
  { "code": "P1",  "name": "逐页版式部件来自模板", "ok": true, "detail": "8 页检查完毕" },
  { "code": "P3",  "name": "每页标题落在标题占位符", "ok": true, "detail": "8 页" },
  { "code": "P4",  "name": "正文使用占位符而非文本框顶替", "ok": true, "detail": "无降级页" },
  { "code": "P5e", "name": "主题部件字节级一致", "ok": true },
  { "code": "P7",  "name": "母版部件与数量一致", "ok": true }
 ],
 "pages": [
  { "page": 1, "layout_name": "Title Slide",
    "layout_partname": "/ppt/slideLayouts/slideLayout1.xml",
    "ok": true, "issues": [], "n_text_placeholders": 1, "n_textboxes": 2 },
  { "page": 5, "layout_name": "Two Content",
    "layout_partname": "/ppt/slideLayouts/slideLayout4.xml",
    "ok": true, "issues": [], "n_text_placeholders": 2, "n_textboxes": 5 }
 ],
 "findings": []
}
```

### 示例输出：`result.json` 的关键片段

```json
{
 "case_id": "demo-001",
 "status": "ok",
 "main_result": {
   "n_slides": 8, "template_used": "…/template.pptx",
   "body_pt": 18.0,
   "type_scale": {
     "title":   { "pt": 32.4, "line_spacing": 1.15, "bold": true },
     "body_l1": { "pt": 18.0, "line_spacing": 1.2, "space_before_pt": 6.3 },
     "body_l2": { "pt": 16.0, "line_spacing": 1.2, "space_before_pt": 3.6 },
     "caption": { "pt": 13.0, "line_spacing": 1.2, "space_before_pt": 5.4 }
   },
   "n_figures_placed": 3,
   "consistency": { "total": 10, "pass": 10, "fail": 0, "warn": 0 },
   "inheritance": "pass",
   "render": { "backend": "libreoffice", "ok": true, "pages_match": true }
 },
 "evidence": {
   "page_level": [
     { "page": 5, "role": "setup",
       "assertion": "The ablation in Figure 3 isolates the contribution…",
       "assertion_source": "sentence",
       "layout": "Two Content",
       "evidence": [
         { "kind": "figure", "ref": "Figure 1", "locator": { "section": "3 Experiments" } },
         { "kind": "figure", "ref": "Figure 2", "locator": { "section": "3 Experiments" } }
       ],
       "evidence_missing": false }
   ],
   "figure_mapping": { "figure_to_page": { "Figure 1": 5, "Figure 2": 5, "Figure 3": 5 } }
 },
 "uncertainty": [
   "正文字号由缺省值（18.0pt）推定，若模板有明确规范请用 body_pt 指定"
 ],
 "output_contract": { "all_present": true }
}
```

---

## 示例 2：没有模板时会发生什么（失败要说清楚）

```bash
python scripts/run_ppt.py --case case_no_template.json --work work --out out
```

示例输出：

```json
{
 "status": "partial",
 "template_used": false,
 "inheritance": null,
 "n_warnings": 1
}
```

`result.json` 的 `uncertainty` 会写：

```
案例未提供可用模板：本次未达成模板继承，母版/版式继承项应判未完成
```

这比"看起来成功"有用得多——评审能立刻知道哪一项没达成、为什么。

---

## 示例 3：没有渲染器时（不假装成功）

```bash
python scripts/run_ppt.py --case case.json --work work --out out --skip-render
```

结果：

```json
{
 "status": "partial",
 "render_backend": null,
 "render_ok": null,
 "consistency": { "fail": 0 },
 "inheritance": "pass"
}
```

`uncertainty` 会写：

```
导出渲染未成功或未经渲染；pptx 与 PDF 一致性无法证明，需在装有 LibreOffice/WPS 的环境重跑 render_deck.py
```

---

## 示例 4：图号对不上时会怎样（不猜、不静默丢）

如果 `images` 里只有 `"Figure 1"`，但正文引用了 `Figure 1/2/3`：

```json
{
 "n_items": 1, "n_ok": 1, "n_skipped": 0,
 "n_unmapped": 2,
 "mapping": {
   "unmapped_figure_refs": [
     { "figure": "Figure 2", "pages": [5],
       "reason": "outline 引用了该图号，但 images 映射里没有对应文件" },
     { "figure": "Figure 3", "pages": [5],
       "reason": "outline 引用了该图号，但 images 映射里没有对应文件" }
   ],
   "images_never_placed": []
 }
}
```

`status` 变为 `partial`，`uncertainty` 里写明"有 2 处正文引用的图号在 images
映射里找不到文件，这些页未放图（已列出，不静默丢弃）"。

反过来，如果 `images` 里给了 `"Figure 9"` 但正文从没引用：

```json
"images_never_placed": [
  { "figure": "Figure 9", "file": "fig9.png",
    "reason": "images 提供了该图，但没有任何页的 evidence 引用它" }
]
```

本 Skill **不会**把它强行塞到某一页——那是制造新的错位。

---

## 示例 5：只重跑其中一步（例如换了模板）

```bash
# 只重新生成 deck 和核验，不动提纲
python scripts/fill_slots.py --plan work/outline.json --template new_tpl.pptx \
       --out out/ --body-pt 18 --figure-pages 5
python scripts/check_consistency.py --deck out/deck.pptx --out out/consistency_report.json
python scripts/verify_inheritance.py --template new_tpl.pptx --deck out/deck.pptx \
       --build-report out/build_report.json --out out/inheritance_report.json
```

---

## 示例 6：单独复算字号阶梯

```bash
python scripts/type_scale.py --body-pt 18 --out work/type_scale.json
```

输出：

```json
{
 "title":   { "pt": 32.4, "line_spacing": 1.15, "bold": true },
 "section": { "pt": 25.9, "line_spacing": 1.15, "bold": true },
 "body_l1": { "pt": 18.0, "line_spacing": 1.2, "space_before_pt": 6.3 },
 "body_l2": { "pt": 16.0, "line_spacing": 1.2, "space_before_pt": 3.6 },
 "body_l3": { "pt": 14.3, "line_spacing": 1.2, "space_before_pt": 1.8 },
 "caption": { "pt": 13.0, "line_spacing": 1.2, "space_before_pt": 5.4 }
}
```

换成 `--body-pt 20` 则整册同步放大（title=36.0、section=28.8、caption=14.0），
所有层级同比例变化——这就是"改一处可全册复算"的意思。