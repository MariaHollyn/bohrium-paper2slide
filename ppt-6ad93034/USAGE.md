# 使用说明

## 环境

```bash
pip install -r requirements.txt
```

必需依赖只有两个：`python-pptx`（生成 pptx）、`Pillow`（读图片尺寸）。
可选：`pypdf`（核对 PDF 页数）。其余全部标准库，**不依赖 scipy / numpy / 任何
云端服务**。

验证环境：

```bash
python -c "import pptx, PIL; print(pptx.__version__, PIL.__version__)"
```

## 最简用法

```bash
python scripts/run_ppt.py --case /input/case.json --work /app/work --out /app/output
```

跑完看 `--out/result.json` 的 `status`：

- `ok`：全部顺利
- `partial`：有可报告的问题（图表缺源文件、修订指令被拒、无渲染器…
  **这是正常结果，不是失败**，具体问题在 `notes.warnings` 与 `uncertainty`）
- `failed`：关键步骤失败，需要看 `notes.warnings`

退出码：`0=ok`、`1=partial`、`2=failed`。

## case.json 完整字段

```json
{
  "case_id": "deck-001",
  "title": "可省略，省略时从材料首行推断",
  "objective": "可省略，用一句话说明汇报目的，会进封面讲稿",
  "material_path": "paper.pdf 或 paper.txt 或 paper.json",
  "template_path": "template.pptx",
  "target_slides": 10,
  "language": "zh",
  "constraints": {
    "audience": "计算化学方向研究者",
    "duration_min": 12
  },
  "images": {
    "Figure 2": "figures/fig2.png",
    "Table 1": "figures/table1.png"
  },
  "revisions_path": "revisions.json"
}
```

相对路径按 `case.json` 所在目录解析。

### material_path 支持的格式

| 扩展名 | 行为 |
|-|-|
| `.pdf` | 用内置零依赖提取器抽文本，自动修连字/页眉/断词 |
| `.txt` / `.md` | 直接读，按候选编码尝试 |
| `.json` | 支持 `{"pages": [...]}`、`{"text": "..."}`、`{"sections": [...]}` |

**不支持** `.docx` / `.doc`：请先转成文本或 PDF。

## 分步使用

每一步都能单跑，便于只改一处时不重跑全流程。

### 1. 只要提纲，不要 pptx

```bash
python scripts/plan_deck.py --case case.json --out work/
python scripts/plan_deck.py --material paper.pdf --target-slides 8 --language zh --out work/
```

产出 `work/outline.json`。看 `pages[].role` 是否合理、`pages[].assertion` 是否是
像样的页标题、`pages[].evidence` 是否指到真实图号。

`assertion_source` 的含义：

| 值 | 含义 | 要不要人工看 |
|-|-|-|
| `sentence` | 取自原文句子的前半段 | 抽查即可 |
| `heading_only` | 找不到可用结论句，只用标题构造 | **必须看** |
| `sentence_with_layout_risk` | 取自双栏交错文本，句子边界不可信 | **必须看** |

### 2. 只要 pptx

```bash
python scripts/build_deck.py --outline work/outline.json --out output/ \
    --template company_template.pptx
```

产出 `output/deck.pptx` + `output/build_report.json`。

`build_report.json` 里重点看三项：

- `overflow_pages`：哪些页内容放不下（需要你精简内容，不是调字号）
- `notes_echo_pages`：哪些页讲稿在复述页面文字
- `layout_degraded`：哪些页没找到匹配版式，退到了别的版式

### 3. 单独插图

```bash
# images.json: {"Figure 2": "/abs/path/fig2.png"}
python scripts/attach_visuals.py \
    --deck output/deck.pptx \
    --outline work/outline.json \
    --build-report output/build_report.json \
    --images work/images.json \
    --out output/
```

`visuals_report.json` 里看 `skipped`：每条都写了为什么没放（文件不存在 / 非位图 /
只有表号没有表格数据）。

**必须传 `--build-report`**：`build_deck` 在删空占位符之前记下了每页的内容区矩形，
不传就只能靠页面残留占位符推算，位置可能不准。

### 4. 迭代改稿

`revisions.json` 是数组，每条一个动作：

```json
[
  {"op": "retitle", "page": 2, "text": "本文解决的问题"},
  {"op": "set_bullets", "page": 3, "bullets": ["a", "b", "c"]},
  {"op": "add_bullet", "page": 3, "text": "新增一条"},
  {"op": "remove_bullet", "page": 3, "index": 1},
  {"op": "set_notes", "page": 4, "text": "这页别念公式，直接说为什么这样做"},
  {"op": "delete_page", "page": 5},
  {"op": "move_page", "from": 6, "to": 2},
  {"op": "replace_text", "page": 2, "find": "Table 1", "replace": "表 1"}
]
```

```bash
python scripts/revise_deck.py --deck output/deck.pptx \
    --revisions work/revisions.json --out output/
```

行为保证：

- 改之前把当前稿存成 `output/versions/v0.pptx` + `v0.json`（结构快照）
- 改之后存 `v1.pptx` + `v1.json`
- `revision_report.json` 的 `diff.changed` 逐页列出改了哪个字段、改前改后各是什么
- 每条成功的改动都带 `revert_hint`——**可直接执行的反向指令**
- 非法指令（不支持的 `op`、页号越界、索引越界）进 `rejected` 并写原因，不会
  静默忽略

注意：`page` 编号按**修订前**的 deck 算。有 `delete_page`/`move_page` 时后面的
页号会移位，建议把结构性改动放在最后。

### 5. 导出与核验

```bash
python scripts/render_deck.py --deck output/deck.pptx --out output/

# 环境没有 LibreOffice/WPS 命令行时，用外部工具渲染后登记：
python scripts/render_deck.py --deck output/deck.pptx --out output/ \
    --adopt-pdf /path/to/deck.pdf --backend dsh-document-render

python scripts/check_deck.py --deck output/deck.pptx \
    --outline work/outline.json --material case_material.pdf \
    --template company_template.pptx --out output/
```

`--adopt-pdf` 的意义：如果渲染是别的工具做的，报告里会写
`"source": "external"` 与 `source_note`，**不会冒充成本脚本渲染的**。

## 核验项含义

`check_report.json` 九项：

| ID | 项 | 判据 | 常见 warn 原因 |
|-|-|-|-|
| C1 | 论文主线 | 每页有主张；非封面页不能只有标题 | 某页只有标题没内容 |
| C2 | 页结构 | 首页是 title，整册有 conclusion | 缺结论页 |
| C3 | 图表引用 | 每个图/表/章节号能在原文找到 | 引用编号在原文搜不到 |
| C4 | 讲解逻辑 | 有讲稿且不逐字复述页面文字 | 讲稿在念稿 |
| C5 | 模板约束 | 主题/字体/色板/尺寸/版式全一致 | 未套模板或套错 |
| C6 | 导出渲染 | 有渲染件且页数一致 | 无渲染器（skip）或页数不符 |
| R1 | 数字对齐 | 页面上的数字能在原文找到 | 数字改写/四舍五入后对不上 |
| R2 | 不静默丢弃 | evidence_missing 页必须进报告 | 下游报告漏记 |
| R3 | 语言一致性 | 单页内不中英混排、符合目标语言 | 修订后混排 |

**重要**：`skipped` 不等于 `pass`。C5 在没有模板时是 `skipped`，此时不能说
"完成了模板套用"；C6 在没有渲染器时是 `skipped`，此时不能说"已完成导出渲染"。

## 自检

```bash
python scripts/selfcheck.py
```

14 项，覆盖文件齐全性、frontmatter、文本性（禁二进制）、体积上限、语法、CLI、
占位符残留、result.json 字段、两条红线、文档命令一致性、端到端跑通。

## 常见问题

**Q: 跑完 status 是 partial，是不是坏了？**
不是。`partial` 的意思是"做完了，但有需要你知道的问题"。看
`notes.warnings` 和 `uncertainty`，那里逐条写了原因。典型原因：某张图没有源
文件、某条修订指令页号越界、环境没有渲染器。

**Q: 标题断在半句上怎么办？**
`make_assertion` 会优先在句读标点处截断；找不到标点就保留整句（宁长勿断），
并向前收掉 `and/to/of` 这类悬空词。若仍不理想，用 `retitle` 指令手工改——
这正是 `revise_deck.py` 存在的理由。

**Q: 模板字体在本机没有，会不会有问题？**
会有。渲染时字体会静默回退，版式看起来就变了。`render_report.json` 的
`font_warnings` 会明确列出缺哪些字体。要修就在目标机器上装这些字体。

**Q: PDF 抽出来的句子乱七八糟？**
多半是双栏排版。零依赖提取器没有坐标信息，左右栏会交错。此时文本会被标
`sentence_with_layout_risk`，且 `uncertainty.duplex_layout_risk` 里会写明。
可靠做法是先用带版式分析的提取器（如 `pdftotext -layout`）转一遍，再喂文本。

**Q: 能不能自动翻译成英文？**
不能，本 Skill 不翻译任何内容。材料是什么语言就出什么语言的稿子；如果指令要求
换语言，需要人工提供译文后作为新材料输入。