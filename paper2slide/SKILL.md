---
name: paper2slide
description: Convert a research paper (PDF/text, plus an optional editable .pptx template) into an editable academic presentation with a page-level evidence map, speaker notes that do not echo slide text, and a rendered-inspection record. Use when asked to turn a paper, preprint, or research report into a slide deck / talk / 学术汇报 PPT, especially when every slide claim must be traceable to a figure, table, section, or quote in the source.
---

# paper2slide — 论文 → 可核验的学术 PPT

## 这个 Skill 解决什么问题

论文是**连续叙述**，PPT 是**页级离散表达**。真正的转换不是把段落切成行，而是四次结构重写：

1. **主线重写**：论文按"问题→方法→证据→讨论"线性展开，PPT 必须按"听众需要先接受什么才能听懂后面"排序。
2. **主张切分**：一页 = 一个可被质疑的主张 + 支撑它的证据。段落边界 ≠ 页面边界。
3. **证据挂载**：每页每个数字/结论都要挂到一个具体位置（Fig. 3b / Table 2 / §4.1 / 原文引句），且**编号与正文引用一致**。
4. **版面收敛**：内容必须落进给定模板的占位符、字号层级和页数上限，不能溢出、不能缩到看不清。

失败的典型信号（本 Skill 的目标就是消除这些）：按论文顺序贴段落、图表编号错位、示意图当成实验数据、数值/单位被改写、长句溢出、模板被覆盖、备注复述页面文字、换机打开字体崩坏。

## 何时使用 / 何时不用

**适用**：有明确一手的论文 PDF 或全文文本；有听众、时长、页数上限等约束；要求成品可编辑、可放映、可复核。

**不适用**（要明说，不要勉强套用）：
- 需要论文精读结论生成、科研绘图美化、学术写作润色 —— 不在本 Skill 范围。
- 源材料不是论文（商业 BP、小说、纯图片扫描件）—— 本 Skill 会拒绝或降级为 `partial`。
- 没有任何图/表/章节可定位 —— 证据映射会全部标 `unmapped`，此时产物只能作草稿。

## 输入输出契约

**输入**：`/input/case.json`（案例输入，含 `case_id` 与约束）+ `task.md` + 实际提供的论文文件（PDF 为原始 PDF，无预抽取答案层）。

**必须按实际文件读取**，不要根据文件名或领域标签推断内容。PDF 先抽文本与图，读不到时按"异常处理"降级并如实记录。

**输出**（`/app/output/`，全部文本 + 可编辑二进制 + 渲染预览）：

```
/app/output/
├── result.json              # 结构化结果，含全部 output_contract 字段与 case_id
├── deck.pptx                # 可编辑演示文件（或套用模板后的成品）
├── deck.pdf                 # 导出件（用于换机/放映一致性核对）
├── preview/slide-01.png ... # 真实渲染预览，逐页
├── outline.json             # 页级大纲：主张 / 层级 / 图表引用 / 页序理由
├── evidence_map.json        # 页级证据映射（本 Skill 的核心产物）
├── notes.md                 # 讲稿/备注（与页面文字分离）
├── style_lock.json          # 模板占位符、字号、配色、页脚的锁定记录
└── run_log.json             # 运行状态、不确定性、修改记录、失败项
```

`result.json` 至少包含：`case_id`、`status`（`success`/`partial`/`failed`/`stuck`）、`main_result`、`evidence`/`sources`、`uncertainty`、`change_log`。**缺失的能力或数据一律标 `null` + 原因，不编造。**

## 核心流程（六步）

每一步的产物都要落盘，因为评分看的是"可复核"，不是"说得好"。

### 第 1 步 · 抽取主线（不按段落顺序）

先回答四个问题，答案写进 `outline.json` 的 `spine`：

- **问题**：这篇论文要解决什么？为什么现在解决不了？（对应 Abstract / Introduction 末段）
- **做法**：核心方法是什么？与已有方法的**关键差异**一句说清。
- **证据**：哪 2–4 个结果真正支撑主结论？（必须能指到具体 Figure/Table）
- **边界**：作者自己承认的限制、适用范围、未验证条件。

判定主线的硬标准：**去掉任何一页，听众还能讲通吗？** 如果某页删掉后叙事不断，它是支撑细节，应下沉到备注或附录，而不是占一页正文。

### 第 2 步 · 页结构与信息分层

- 页数上限由案例约束给定。超限时砍**支撑性细节页**，绝不压缩字号硬塞。
- 一页一个主张。页标题写成**断言句**（"X 在 Y 条件下比 Z 快 3.2×"），不要写成名词短语（"实验结果"）—— 后者是目录，前者才是汇报。
- 单页要点 ≤ 5 条，每条 ≤ 2 行。层级最多两级（结论 + 支撑）。
- 图表页：一页一图，图注带**来源编号**；不要把正文长段搬进图页。
  **需要并列比较时**（before/after、两条基线、两组消融）允许一页 2–3 图：`outline.json` 用
  `figures: [{file, caption}, ...]` 代替单值 `figure`，`build_deck.py` 会按图数自动分栏/铺条
  （2 图 = 文左图右双栏，3 图 = 文字在上、图条在下），并保持纵横比、为每条图注预留底部带。
  超过 4 图必须拆页——单页塞 5 张图在任何模板里都看不清。

- **表格页**：能放原生表格就不要截图。`outline.json` 用
  `table: {columns: [...], rows: [[...], ...], caption: "Table 2, p.6 — …"}`，
  `build_deck.py` 会生成**可编辑的 PPT 原生表格**（不是图片），列宽自动均分、
  表头加粗、字号不低于 11pt。超过 6 列或 7 数据行会被截断并记 `deviations`
  —— 完整表放附录，绝不为塞下而缩到看不清。表格页的 `bullets` 作为表前导语放在表格上方。

### 第 3 步 · 证据挂载（本 Skill 的核心）

为每页写一条记录到 `evidence_map.json`：

```json
{
  "slide": 7,
  "claim": "在 4 组基线上，方法在 LongBench 上平均高 3.2 分",
  "sources": [
    {"kind": "table", "ref": "Table 2", "locator": {"page": 6, "section": "4.2"},
     "quoted_value": "3.2", "unit": "分", "verbatim": "3.2 points absolute improvement"}
  ],
  "support": "direct",         // direct | indirect | illustrative | none
  "warnings": []
}
```

**必须遵守的四条铁律**：

1. **编号一致**：页面写 `Fig. 3` 就必须真的对应论文 Fig. 3。抽取后先建"编号→实际内容"索引，再引用；索引与正文冲突时以论文图注为准并记 `warnings`。
2. **数值/单位原样搬运**：不改写、不换算、不四舍五入到不同有效位。搬运前从原文抓取字符串，写入 `quoted_value` 保留原文。
3. **区分证据强度**：`direct` = 真实实验数据/结果表；`illustrative` = 示意图/概念图/流程框图，**不得当作实验证据陈述**。图上写 `示意图` 或备注说明。把示意图当数据是最高频的严重错误。
4. **他人结果归他人**：引用相关工作、基线复现的数值要标来源，不能写成"本文结果"。

无法定位时 → `support: "none"` + `warnings` + 该页降级或删除，并在 `run_log.json` 记 `unmapped_slides`。**宁可少一页，不可错一引。**

### 第 4 步 · 讲解备注（与页面文字分离）

`notes.md` 每页对应一段，必须满足：

- **不复述页面文字**。页面上有的数字不再念一遍，改为说明**条件、口径、可信度**：这组对比在什么设置下成立、误差从哪来、被问到时的补充证据在哪。
- 结构建议三句：`承接`（从上一页到这一页为什么这么走）→ `强调`（听众最容易误解的一点）→ `被问到`（补充证据位置：Fig. S2 / §5.3 / 附录 B）。
- 过渡句要解释**页序理由**，让别人能照着讲下来。

### 第 5 步 · 套模板（不覆盖模板）

有 `.pptx` 模板时必须**沿用其 layout 与占位符**，先读模板再写：

- 枚举模板的 `slide_layouts`、占位符索引与类型、母版字号/配色/页脚，全部写入 `style_lock.json`。
- 用 `python-pptx` 按 layout 占位符填充；**不要**新建文本框去覆盖模板标题/页脚区域，不要手改主题色。
- 占位符不足时（模板没有图位/表位）：在内容区内部新增形状，保持安全边距，并记 `style_lock.json` 的 `deviations`。
- 长标题/大表格策略：标题超长先缩写为断言句核心（保留完整版在备注）；表格超宽拆两页或改"关键行 + 完整表放附录"，不缩小到 8pt 以下。
- **多图并列**：模板没有多图版式时，不强行套单图占位符；在内容区按图数切分（见第 2 步），
  每张图各自保纵横比、各自带图注，并把"multi-figure layout"记进 `deviations` 以便复核。
- **表格**：模板有表格样式时沿用其表格样式；没有时用 `add_table` 生成原生表格（可编辑、
  可被模板主题重着色）。**不要**把表格渲染成图片贴进来——那会让整张表不可编辑，属可编辑性失分项。
  列/行超限时截断并在 `deviations` 写明"完整表移至附录"。

### 第 6 步 · 渲染与可编辑性校验

1. 导出 PDF（LibreOffice/PowerPoint COM 任一可用者），逐页渲染 PNG 到 `preview/`。
2. **真的打开看**：检查溢出、文字截断、图片错位、字体替换、页脚是否被压。
3. 记录字体与版本：`run_log.json` 写导出工具及版本、字体清单。字体缺失时**显式列出替代字体**，不要假装一致。
4. 可编辑性：确认 `deck.pptx` 每页元素仍可选中编辑（不是整页图片）。若为保真把某页转成图片，必须在 `run_log.json` 明确标注该页不可编辑。

## 异常处理（必读，评分明确考察）

| 情况 | 处置 |
|-|-|
| PDF 加密/无法解析 | 尝试 `qpdf --decrypt`；仍失败 → `status: "failed"`，写明原因，不猜内容 |
| 抽不出文本（扫描件） | 用 OCR；OCR 不可用 → `partial` + 标注哪些页未读取，绝不虚构原文 |
| 公式为图片 | 保留图片并标 `kind: "formula-image"`；不手打公式冒充原式 |
| 图表无法提取 | 三级降级：①`raster-from-pdf`（页内有位图）→ ②`screenshot`（矢量图：渲染整页后裁出图形区域，标 `warnings`，分辨率受渲染限制）→ ③`unavailable`（无可用光栅化器，写明确原因，**不建占位图**）。截图是对原页面的真实截取，不得重绘或编造 |
| 模板占位符不足 | 正文区新增形状并记 `deviations`，不覆盖母版 |
| 字体缺失 | 列出替代字体与实际渲染字体，标 `font_substituted: true` |
| 页数超限 | 砍支撑页，禁止压缩字号；在 `run_log.json` 记 `dropped_slides` 与理由 |
| 图号/引用对不上 | 以论文图注为准，记 `warnings`；对不上的页不得标 `direct` |

**任何降级都要留下痕迹**：`status` 降级 + `uncertainty` 条目 + `run_log.json` 记录。诚实标 `partial` 比伪装 `success` 得分高。

## 自查清单（交付前逐条过）

- [ ] 每页标题是断言句，不是名词短语
- [ ] 每页主张能在 `evidence_map.json` 找到 `support != "none"` 的记录
- [ ] 所有 `Fig./Table/§` 编号与论文实际一致
- [ ] 所有数值与单位能在原文找到 `quoted_value`
- [ ] 示意图/框图没有出现在 `direct` 证据位置
- [ ] 备注没有复述页面文字，且至少含一条"被问到"补充证据
- [ ] 模板标题/页脚/配色未被覆盖，`style_lock.json` 有记录
- [ ] `preview/` 有真实渲染图，且逐页看过
- [ ] `deck.pptx` 可打开、可编辑，不是整页图片
- [ ] 表格是原生可编辑表格（不是表格截图），字号 ≥ 11pt
- [ ] 多图页每张图保纵横比、未被压扁，图注在图下方且不越界
- [ ] `result.json` 含 `case_id`、`status`、`sources`、`uncertainty`、`change_log`
- [ ] 所有降级项在 `run_log.json` 有对应记录

## 命令行用法

```bash
# 0) 环境自检：确认 python-pptx / PDF 抽取 / 导出工具哪条路可用
python scripts/preflight_env.py

# 1) 抽取论文文本、图表编号索引、图片
python scripts/extract_paper.py --pdf paper.pdf --out work/

# 2) 从大纲生成演示文件（读模板则套用模板版式）
python scripts/build_deck.py --outline outline.json --evidence evidence_map.json \
    --notes notes.md --out deck.pptx [--template template.pptx]

# 3) 校验证据映射的完整性与一致性（发布前必跑）
python scripts/check_evidence.py --evidence evidence_map.json --index work/figure_index.json

# 4) 渲染预览 + 版面越界检查
python scripts/render_deck.py --pptx deck.pptx --out preview/ --pdf deck.pdf

# 5) 汇总结果
python scripts/assemble_result.py --case /input/case.json --out /app/output/result.json
```

所有脚本只依赖 `python-pptx`、`Pillow`、标准库；PDF 抽取优先用环境提供的 `pdf-text-tool`，其次 `pypdf`/`PyMuPDF`，都没有时降级并报告（`preflight_env.py` 会打印实际可用路径）。

## 依赖与版本

- Python 3.10+；`python-pptx >= 0.6.21`（本 Skill 在 1.0.2 上验证）、`Pillow >= 9`。
- PDF 文本：优先平台 `pdf-text-tool`；本地可退 `pypdf` 或内置 `pdf_text.py`。
- PDF 页面光栅化（矢量图截图回退）：自动探测 `kwpsconvert pdf2photo`（WPS）→ `PyMuPDF(fitz)` → `pdftoppm` → Ghostscript，第一个可用者生效，并把实际用到的渲染器写进 `figure_assets.json.page_rasteriser`。全都没有时该图记 `unavailable` 并写明原因，不做占位图。
- 导出：LibreOffice `soffice --headless` 或 PowerPoint COM（Windows）。两者都不可用时，`render_deck.py` 会明确报 `render_unavailable` 而不是静默跳过。
- **容器里没有渲染器时**（常见于评测容器）：`render_deck.py` 以退出码 3 + `status: render_unavailable` 返回，
  `deck.pptx` 仍然产出且可编辑，`assemble_result.py` 自动把 `status` 降为 `partial` 并写
  `uncertainty: render_unavailable`。**不崩、不伪造渲染成功**；有渲染器时自动检测并记录实际使用的后端。
- 路径均为相对 Skill 根目录；不依赖作者个人文件。

## 适用范围与限制

- 面向**单篇**论文的学术汇报（组会/会议/答辩）；多篇综述合并汇报不在范围内。
- PDF 排版极端复杂（多栏+大量浮动图）时，图注与正文的自动对齐可能失败 —— 此时以人工确认的 `figure_index.json` 覆盖，并在 `run_log.json` 记录人工介入点。
- 本 Skill 不判断论文科学结论是否正确，只保证**转述忠实、可追溯**。
