---
name: academic-deck-generate-and-revise
description: 从论文 PDF/文本生成可编辑的学术汇报 PPTX：按章节产出页级主张与讲稿、套用指定模板的母版与版式、图表等比插入不裁切，并把每一轮修订存档成可比对、可回退的版本。用于"生成学术演示稿"和"按评审意见迭代改稿"两类任务。
---

# 学术 PPT 生成与编辑

把一篇论文变成**能讲、能改、可核对**的汇报稿：先规划页结构，再渲染成可编辑
`.pptx`，然后按修订指令迭代，最后导出并自证质量。全程不生成论文里没有的事实，
所有图/表/数字引用都指向原文可定位的位置。

## 这个 Skill 解决什么

做学术汇报通常是三件事叠在一起：**把论文压缩成能讲的页**、**按评审意见改**、
**证明改完还是对的**。大多数工具只做第一件，而且做完就丢掉了"每页凭什么这么写"
和"这版比上版改了什么"。本 Skill 把三件事串成一条可复现的流水线，并把中间产物
（提纲、构建报告、逐页 diff、核验清单）全部落盘，供他人复跑与逐页核对。

## 什么时候用

- 有一篇论文（PDF 或纯文本），需要做成 8–15 分钟的组会/答辩汇报稿
- 已经有一版稿子，收到"这页标题不像结论""讲稿别念 PPT"这类意见，需要改并留痕
- 单位有固定的 PPT 模板，要求**母版和版式真的被套用**，而不是新画一份像的
- 论文里的图要放进页面，且不能被拉伸变形、不能裁掉坐标轴

不适合：需要生成全新插图/示意图（本 Skill 不画图，只放已有图）、需要把中文
汇报翻译成英文（本 Skill 不翻译任何内容）。

## 核心能力

| 能力 | 做法 | 证据落点 |
|-|-|-|
| 页结构规划 | 按论文章节切段 → 映射页角色 → 每页写一条主张 | `outline.json` 的 `pages[].role/assertion` |
| 页级证据映射 | 每页记下引用到的图号/表号/章节号/数字 | `result.json` 的 `evidence.page_evidence_map` |
| 真实套模板 | 打开模板、按**占位符类型**取版式槽位写入 | `verify_template.py` 的 13 项比对 |
| 图表等比插入 | 按容器等比缩放并居中，不裁不拉伸 | `visuals_report.json` 的 `aspect_preserved` |
| 讲稿不念稿 | 讲稿用"怎么讲"的元语言，不复述页面文字 | `check_report.json` 的 C4 |
| 迭代可比对 | 每次修订存 vN + 结构快照，逐页列 diff | `revision_report.json` 的 `diff.changed` |
| 可回退 | 每条改动记 `revert_hint`（改回原值的具体指令） | `revision_report.json` 的 `change_log[].revert_hint` |
| 导出核验 | 渲染 PDF 并核对页数、记录字体回退风险 | `render_report.json` |
| 质量自证 | 六类要素 + 三条红线共 9 项机器核验 | `check_report.json` |

## 三条硬红线

1. **不生成论文里没有的事实**。页级主张只从原文句子里改写或概括；找不到可用
   句子时用标题构造，并标 `assertion_source=heading_only` 等人工复核。
2. **不编造图表引用**。每一处图/表/章节编号都必须能在材料原文里找到原位；找不到
   就标 `evidence_missing`，不做"应该是图 3"这类猜测。
3. **不静默丢弃问题**。内容放不下就报 `overflow` 请人精简，不把字号压到读不清；
   图没有源文件就记 `skipped`，不放占位图假装完整。

## 快速开始

```bash
# 安装依赖（只有 python-pptx 与 Pillow 是必需的）
pip install -r requirements.txt

# 一条命令从案例跑到 result.json
python scripts/run_ppt.py \
    --case /input/case.json \
    --work /app/work \
    --out /app/output
```

`case.json` 最小形态：

```json
{
  "case_id": "deck-001",
  "material_path": "paper.pdf",
  "template_path": "company_template.pptx",
  "target_slides": 10,
  "language": "zh",
  "images": {"Figure 2": "figures/fig2.png"},
  "revisions_path": "revisions.json"
}
```

除 `case_id` 外都可省略。省略 `template_path` 时用默认模板并**明确标注**
"模板约束不适用"，不会假装完成了模板套用。

## 端口分工

| 脚本 | 职责 | 单独可用 |
|-|-|-|
| `run_ppt.py` | 编排全流程、汇总 result.json | 是（主入口） |
| `plan_deck.py` | 材料 → `outline.json` | 是 |
| `build_deck.py` | `outline.json` → `deck.pptx` | 是 |
| `attach_visuals.py` | 把图/表放进已有 deck | 是 |
| `revise_deck.py` | 按修订指令改稿并留版本 | 是 |
| `render_deck.py` | 导出 PDF 并记录差异 | 是 |
| `check_deck.py` | 九项核验 | 是 |
| `verify_template.py` | 模板继承硬核验 | 是 |
| `material_io.py` | 材料读取与无损清理 | 是（可 import） |
| `pdf_text.py` | 零依赖 PDF 文本提取 | 是 |
| `selfcheck.py` | 本包自检 | 是 |

## 输出约定

跑完在 `--out` 目录产出：

```
deck.pptx              可编辑演示文件（核心交付件）
deck.pdf               渲染件（若环境有渲染器）
result.json            结构化结果，含 page_evidence_map
outline.json           页级提纲（工作目录）
build_report.json      每页用了哪个版式、有没有溢出
visuals_report.json    图/表插入记录与跳过原因
revision_report.json   修订记录、逐页 diff、回退指令
render_report.json     导出差异与字体风险
check_report.json      九项核验清单
```

## 已知限制（写在这里而不是藏起来）

- **不画图**：只插入已提供的位图；矢量图（EPS/SVG）需外部先转位图
- **不翻译**：材料是英文就出英文稿；混排会由 R3 核验报出来
- **双栏 PDF 有风险**：零依赖提取器没有坐标信息，左右栏可能交错。这类文本会被
  标 `assertion_source=sentence_with_layout_risk` 并在 `uncertainty` 里列出
- **渲染依赖环境**：没有 LibreOffice/WPS 命令行时不会生成 PDF，报告里写
  `checked=skipped`，不写成"已渲染"
- **模板字体可能缺失**：模板指定了本机没有的字体时，渲染会回退，`render_report`
  会报 `font_warnings`

详见 [USAGE.md](USAGE.md) 与 [EXAMPLES.md](EXAMPLES.md)。