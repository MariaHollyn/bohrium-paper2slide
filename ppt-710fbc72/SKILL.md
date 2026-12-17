---
name: academic-slide-template-adapter
description: 把论文或研究材料套进指定 pptx 模板，产出母版/版式/占位符真实继承的可编辑演示稿：先探测模板骨架，再按占位符类型填充、按可复算的字号阶梯排版、图表等比不裁切开、全册批量一致性核验，并区分"渲染过"与"没渲染"。适用于学术汇报、组会、答辩等需要沿用单位或会议统一模板的场景。
---

# Academic Slide Template Adapter（学术 PPT 模板与格式适配）

## 1. 这道题解决什么问题

科研场景里真正难的不是"生成幻灯片"，而是**在一个别人给定的模板里**排版：
单位模板、会议模板、课题组模板规定了母版、版式、标题位置、字号层级、页脚和配色。
现有工具的典型失败不是"没做出来"，而是**做出来但进不了真实流程**：

- 论文段落整段粘进默认模板，母版和版式根本没被继承；
- 文本框溢出页面后，把字号一路压到看不清来硬塞；
- 图表被拉伸变形，或为了填满框把坐标轴和图例裁掉；
- 只修好前几页，后面还是旧模板；导出 PDF 后字体被替换、版面崩坏；
- 交付时报告写"已完成"，但没有任何证据能证明模板真的被套用了。

本 Skill 把这条链路拆成**可复算、可复核**的步骤，每个判断都留下证据文件。

## 2. 适用条件

**适合**：

- 输入是一篇论文 / 研究材料（PDF、txt、md、tex、json）+ 一个 `.pptx` 模板；
- 模板里有真实的母版（slide master）与版式（layout），需要被沿用；
- 需要可编辑的 `.pptx`（而不是只要图片或 PDF）；
- 需要对整册做一致性要求（页码、页脚、标题位置、字号层级）。

**不适合**：

- 没有模板、要求"从零设计一套视觉风格"——本 Skill 是**适配**，不是视觉设计；
- 要求生成论文结论本身（本 Skill 只组织表达，不改写科学事实）；
- 要求重画图表（本 Skill 只做等比放置，不做科研绘图美化）；
- 需要视频 / 动画 / 交互式演示。

## 3. 怎么调用

```bash
# 一条命令端到端（最常用）
python scripts/run_ppt.py \
    --case /input/case.json \
    --work /app/work \
    --out /app/output
```

`case.json` 至少需要：

```json
{
  "case_id": "my-case",
  "title": "论文标题",
  "material_path": "paper.pdf",
  "template_path": "template.pptx",
  "target_slides": 9,
  "language": "zh",
  "images": { "Figure 1": "fig1.png" }
}
```

分步调用（调试或只跑其中一段时用）：

```bash
python scripts/probe_template.py --template tpl.pptx --out structure.json
python scripts/plan_slides.py    --case case.json --out work/
python scripts/type_scale.py     --body-pt 18 --out work/type_scale.json
python scripts/fill_slots.py     --plan work/outline.json --template tpl.pptx --out out/
python scripts/place_figures.py  --deck out/deck.pptx --outline work/outline.json \
                                 --images work/images.json --out out/
python scripts/render_deck.py    --deck out/deck.pptx --out out/
python scripts/check_consistency.py --deck out/deck.pptx --out out/consistency_report.json
python scripts/verify_inheritance.py --template tpl.pptx --deck out/deck.pptx \
                                     --build-report out/build_report.json \
                                     --out out/inheritance_report.json
```

## 4. 流水线与各脚本职责

| 步骤 | 脚本 | 做什么 | 产出 |
|-|-|-|-|
| 0 | `probe_template.py` | 把模板的继承骨架摊平成 JSON：母版数、版式名、每版式占位符（类型/idx/矩形）、主题名与字体、主题色板、画布尺寸 | `template_structure.json` |
| 1 | `material_io.py` + `pdf_text.py` | 材料 → 纯文本；修 PDF 连字丢失、删重复页眉页脚、合并断词、检测双栏风险 | 纯文本 |
| 2 | `plan_slides.py` | 纯文本 → 页级提纲：页角色、页级主张、要点、证据定位、讲稿、页数裁剪 | `outline.json` |
| 3 | `type_scale.py` | 正文字号 → 全册字号/行距/段前距阶梯（比例可复算，带硬下限） | `type_scale.json` |
| 4 | `fill_slots.py` | 提纲 + 模板 → 可编辑 pptx；按**占位符类型**写标题/正文，页脚页码按版式矩形补，溢出如实报告 | `deck.pptx`、`build_report.json` |
| 5 | `place_figures.py` | 图表进指定页：等比缩放、不裁切、图号映射核验、多图互不重叠 | `visuals_report.json` |
| 6 | `render_deck.py` | 导出 PDF / PNG 并记录差异（页数、尺寸、字体回退）；无渲染器时**如实标 skipped** | `render_report.json` |
| 7 | `check_consistency.py` | 全册批量一致性 10 项（页码/页脚/标题位置/字号/版心/阶梯/空占位符/讲稿/图表编号） | `consistency_report.json` |
| 8 | `verify_inheritance.py` | 模板继承**硬核验**：逐页版式部件、占位符 idx、标题落在标题占位符、正文不用文本框顶替、主题部件字节级 | `inheritance_report.json` |
| — | `run_ppt.py` | 编排以上全部，合成 `result.json` | `result.json` |

## 5. 输入输出契约

**输入**：`/input/case.json` + `task.md` + 案例材料 + 模板 pptx +（可选）图片。

**输出**（`/app/output/`）：

- `deck.pptx` — 可编辑演示稿（真实继承模板母版与版式）
- `deck.pdf` / `render/*.png` — 渲染件（若环境有渲染器；否则报告里明确标注未渲染）
- `result.json` — 结构化结果，字段见下
- 各步骤报告：`build_report.json`、`visuals_report.json`、`render_report.json`、
  `consistency_report.json`、`inheritance_report.json`

`result.json` 字段（SPEC 全量，一个不少）：

| 字段 | 内容 |
|-|-|
| `case_id` | 案例标识 |
| `status` | `ok` / `partial` / `failed`，由各步最差值合成，核验 FAIL 不许标 ok |
| `main_result` | 页数、模板路径、deck/PDF 路径、画布尺寸、正文字号、字号阶梯、图表放置计数、一致性计数、继承结论、渲染结论 |
| `sources` | 案例、材料、模板、图片映射的实际路径 |
| `evidence` | **页级证据映射**（每页主张 + 主张来源 + 版式 + 证据数组含 locator）+ 模板结构 + 继承报告 + 一致性报告 + 图号映射 |
| `rendering` | 后端、是否成功、PDF 路径、pptx/PDF 页数、是否一致、告警、预览路径、说明 |
| `notes` | 告警、各步状态与耗时、交付件清单、预算 |
| `change_log` | 实际执行过的步骤及其状态/退出码/耗时 |
| `uncertainty` | 未达成项、溢出页、降级页、未渲染、未映射图等（**如实列出，不隐藏**） |
| `output_contract` | 契约自证：各必需字段是否齐备 + `all_present` |
| `generated_at` | 生成时间 |

## 6. 核心方法（可复算，不是"感觉对了"）

### 6.1 模板套用：按占位符**类型**取槽位，不按 idx

Office 的 `PP_PLACEHOLDER` 类型里，`13` 是 `SLIDE_NUMBER` 而不是 `TITLE`。
按 idx 找标题会写不进占位符，页面留下 `Click to add Title` 的空框，
而标题被画在旁边——结构断言（页数、字数）看不出来，只有渲染才暴露。

本 Skill 的取槽规则（`common.py` 的 `SLOT_TYPES`）：

| 槽位 | 接受的占位符类型 |
|-|-|
| title | `TITLE(1)` / `CENTER_TITLE(3)` |
| subtitle | `SUBTITLE(4)` |
| body | `BODY(2)` / `OBJECT(7)` |

装饰性占位符（`DATE(16)` / `FOOTER(15)` / `SLIDE_NUMBER(13)` / `HEADER(14)`）不承载正文，
写不进内容时保留不动；其余写不进内容的占位符**必须删除**，否则渲染出
`Click to add Text` 的灰字提示框。

### 6.2 字号阶梯：比例 + 硬下限，改一处可全册复算

从正文字号 `body_pt` 出发：

```
title_pt    = clamp(round(body * 1.80), MIN_TITLE_PT=18, 44)
section_pt  = clamp(round(body * 1.44), MIN_TITLE_PT=18, 36)
body_l1_pt  = body
body_l2_pt  = clamp(round(body * 0.89), MIN_BODY_PT=12, ...)
body_l3_pt  = clamp(round(body * 0.89²), MIN_BODY_PT=12, ...)
caption_pt  = clamp(round(body * 0.72), MIN_CAPTION_PT=10, ...)
行距：正文 1.20 / 标题 1.15；段前距：L1 0.35 行、L2 0.20 行、L3 0.10 行、图注 0.30 行
```

**内容放不下时返回 overflow，不降字号**（题面红线）。溢出页会进
`build_report.json` 的 `overflow_pages` 与 `result.json` 的 `uncertainty`，
提示拆页或删要点，而不是把 12pt 再往下压。

### 6.3 标题过长：按**框宽×框高**一起收，且同版式全册统一

只按宽度算会漏掉高度：32pt 标题在 856×75.6pt 的标题框里写 70 个字符会折成
3 行（需要 111pt 高），多出来的部分压到正文区。本 Skill 两个约束一起用：

```
行数上限 = floor(框高 / (字号 × 行距))
宽度上限 = 框宽 × 行数上限（并按单词换行保守估算，slack=0.85）
```

从基准字号往下试到 `MIN_TITLE_PT` 为止。**同一版式下全册共用一个字号**
（取该版式下最紧的那个），否则长标题页 24pt、短标题页 32pt，整册忽大忽小。

### 6.4 图表：等比、不裁切、图号不重编

- 缩放系数 `scale = min(容器宽/图宽, 容器高/图高)`，宽高比永远不变；
- `crop` 恒为 `None`；不使用会按占位符裁切的 `insert_picture`；
- 缩放比低于 `MIN_LEGIBLE_SCALE=0.35` 时仍放置并报告 `legibility_risk`（图是内容，不能丢）；
- 图注写**论文原始图号**（`Figure 3`），不重新从 1 编号——重编号就是制造错位；
- 图号映射三方对齐：`outline` 里的图号引用 ↔ `images` 映射 ↔ 实际放置页。
  映射不上的图号进 `unmapped`，提供了但正文没引用的进 `never_placed`，
  两者都**如实列出，不静默丢弃**；
- 多图同页：在**同一块图区**内切成互不重叠的子格（2 图左右并排；
  3 图以上先试并排，单格过窄改 2 列×多行）。

### 6.5 放图的页用双栏版式

图和文字抢同一块矩形时，只能"图压在文字上"或"图无处可放"。
所以需要放图的页会改用双栏版式（`Two Content` 类）：一栏写文字，
另一栏作为 `FigureSlot` 留给图，占位符名字被显式标注，下游按名字找。

### 6.6 批量一致性 10 项

| 编号 | 检查 | 判据 |
|-|-|-|
| C1 | 页码连续 | 每页有页码且与页序一致 |
| C2 | 页脚一致 | 全册页脚文本相同且非空 |
| C3 | 标题位置一致 | **同版式**下标题 left/top 相同（容差 0.01in） |
| C4 | 标题字号一致 | 同版式下字号相同且均有显式字号 |
| C5 | 正文字号 | ≥ `MIN_BODY_PT` 且全册统一 |
| C6 | 版心内 | 所有形状在画布内 |
| C7 | 阶梯自洽 | 标题字号 > 正文字号，且不低于各自下限 |
| C8 | 无空占位符 | 不残留 `Click to add` / 空文本占位符（`FigureSlot` 除外） |
| C9 | 讲稿覆盖 | 每页有 notes |
| C10 | 图表编号 | 从 1 连续，且**同一编号不跨页**（同页正文引用+图注出现两次是正常的） |

C3/C4 按**版式**分组而不是按内容角色分组：不同版式的标题框本来就在不同位置，
把"放图的页"和"纯文字页"放一组比较，会把正确的版式选择误判成不一致。

### 6.7 继承核验：防"套壳画文本框"

只比对主题名是不够的——从模板另存出来再用文本框手工画满，主题名照样一致。
`verify_inheritance.py` 额外核验：

- P1 每页 `slideLayout` 的 **partname** 在模板版式部件集合里（不是名字碰巧相同，是同一条 OPC 关系链）
- P2 该页版式的占位符 **idx 集合**与模板同名版式一致
- P3 有文字的标题落在 `TITLE` / `CENTER_TITLE` 上
- P4 正文不是用长文本框顶替占位符（除非 `build_report` 里登记为降级）
- P5 主题部件**字节级** sha256 一致（不是只看主题名）
- P6 画布尺寸一致；P7 母版部件与数量一致

### 6.8 渲染：区分"渲染过"和"没渲染"

`render_deck.py` 探测标准 LibreOffice / WPS CLI。**不把 DSH 自带的
`libreoffice-kit` 的 `dsoffice.exe` 当通用转换器**：那是 worker 协议包装器，
`--headless` 会返回 `Unknown worker argument`。把它列进候选会造成
"探测到后端但永远转不成功"的假象。

都不可用时返回 `partial` 并**如实报告没有渲染**，绝不假装成功；
`result.json` 的 `uncertainty` 会写明"pptx 与 PDF 一致性无法证明"。

## 7. 异常处理

| 情况 | 表现 |
|-|-|
| 模板不存在 | 用 python-pptx 默认模板继续，`template_used=false`，整体 `partial`，明确写"模板套用项未达成" |
| 模板无母版/版式 | `probe_template` 返回 `partial`；`fill_slots` 跳过该页并记录 |
| 版式缺标题/正文占位符 | 在版心内画文本框（降级），记 `fallbacks`，`warnings` 可见 |
| 正文溢出 | 报告 `overflow_pages` + 溢出 pt 数，**不降字号** |
| 标题装不下 | 收到 `MIN_TITLE_PT` 为止；仍装不下则 `title_overflow` + 建议人工缩短 |
| 图片文件缺失 / 读不出像素 | 该图 `skipped` + `warnings`，其余图照常放 |
| 图号映射不上 | 进 `unmapped_figure_refs`，该页不放图（不猜） |
| 无可用渲染器 | `backend=null`、`ok=null`，`uncertainty` 明示未渲染 |
| pptx / PDF 页数不一致 | `pages_match=false` + `uncertainty` |
| 案例材料缺失 | 只用 `case.json` 内嵌文本，`uncertainty` 明示 |

## 8. 交付物与边界

**能证明的**：

- 模板母版/版式/占位符继承链真实发生（P1–P7 逐页证据）；
- 页面文字、图号与源材料一致（页级 evidence 映射 + 图号三方对齐）；
- 整册版式一致（10 项跨页检查）；
- 导出与否、页数是否一致（渲染报告，没渲染就直说）。

**不能证明 / 明确不做**：

- 论文结论本身的正确性（本 Skill 只组织表达，不改写事实）；
- 视觉审美水平（不评分，也不承诺）；
- 没有渲染器的环境下的 PDF 一致性（会明确标注未验证）；
- 示例输出一律标注为示例，不冒充正式案例结果。

## 9. 自查

```bash
python scripts/selfcheck.py                  # 18 项自检
python scripts/selfcheck.py --adversarial    # 额外跑反证（需要 out/deck.pptx）
```

18 项覆盖：frontmatter、必需文件、三段式说明、GitHub 链接、无二进制、文件数与大小、
凭证泄漏、语法、占位符残留、CLI 可用、纯文本交付、result.json 字段覆盖、
字号阶梯自洽、图表等比不裁切、不降字号红线、继承核验深度、一致性覆盖数、
反证判别力。

反证自测会故意改坏一份 deck（把页码改成 99），验证检查器**真的会 FAIL**——
永远 PASS 的检查器等于没有检查。

## 10. 交付形态与文件边界

平台只接收**文本类文件**：本提交包内全部是 `.py` / `.md` / `.txt`，
不含任何 `.pptx` / `.pdf` / `.png` / `.zip`。
二进制产物（`deck.pptx`、`deck.pdf`、`render/*.png`）是**运行时生成在
`/app/output/` 的产物**，不得放进提交包——提交包只放生成它们的代码与文档。
`selfcheck.py` 的第 11 项会核验这条声明存在，第 5 项会核验包里确实没有二进制。

## 11. 参考资料

`references/` 下按主题拆分了可复核的规则与实现说明：

| 文件 | 内容 |
|---|---|
| `references/pipeline-stages.md` | 端到端阶段、脚本分工与产物清单 |
| `references/layout-and-theme.md` | 母版/版式/主题继承的判定方式（P1–P7 硬证据） |
| `references/typography-and-fit.md` | 字号阶梯推断、硬下限与溢出处理（不压字号） |
| `references/figures-and-tables.md` | 图表等比缩放、不裁切、图注与编号 |
| `references/output-contract.md` | `result.json` 与六份报告的各字段含义及交叉核对关系 |
| `references/verification-and-troubleshooting.md` | 一键运行、自检、阶段排错与提交清单 |
| `references/benchmark-selftest.md` | 固定样例上的自测基线（真实数字，可复现） |
