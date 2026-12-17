# 端到端流水线：阶段、脚本与产物

`scripts/run_ppt.py` 是唯一入口，它按固定顺序编排其余脚本。
每个阶段都会写自己的报告，**不是最后拼一份总结**。

## 1. 阶段总览

| # | 阶段 | 脚本 | 主要输入 | 主要产物 |
|---|---|---|---|---|
| 0 | 探测模板骨架 | `probe_template.py` | `template.pptx` | `work/template_structure.json` |
| 1 | 内容规划 | `plan_slides.py` | 论文素材、`template_structure.json` | `work/outline.json` |
| 2 | 字号阶梯 | `type_scale.py` | 模板主题字号、正文基准 | `work/type_scale.json` |
| 3 | 建稿填充 | `fill_slots.py` | `outline.json`、`type_scale.json`、模板 | `deck.pptx` 初稿 |
| 4 | 图表适配与放置 | `fit_visuals.py`、`place_figures.py` | 图片文件、`outline.json` 的图位 | 图片按等比放入占位区 |
| 5 | 渲染导出 | `render_deck.py` | `deck.pptx` | `deck.pdf`、`render/slide-NN.png` |
| 6 | 一致性检查 | `check_consistency.py` | `deck.pptx` | `consistency_report.json` |
| 7 | 继承核验 | `verify_inheritance.py` | `template.pptx` + `deck.pptx` | `inheritance_report.json` |

共用件：`common.py`（路径、日志、JSON 读写等工具）、`material_io.py`（论文文本读取与分段）、`pdf_text.py`（从 PDF 抽文本用于核对）。

## 2. 编排行为

`run_ppt.py` 把每个阶段的标准输出/标准错误落盘到 `work/logs/NN_<stage>.stdout.txt`
与 `.stderr.txt`，因此**任何一步失败都能定位到具体脚本**，不只是一句"运行失败"。

阶段失败时的处理策略：

- **模板探测失败** → 硬失败，因为后续所有排版都依赖模板骨架；
- **单页填充溢出** → 不压字号，记入 `build_report.json` 的 `overflow_pages`，
  继续完成其余页；
- **渲染失败** → `render_report.json` 标 `skipped`/失败原因，
  **不会伪报 pass**；
- **一致性/继承检查有违规** → 写进报告并汇总到 `result.json` 的
  `hard_fail` / `n_warnings`。

## 3. 产物清单

输出目录（`--out`）下：

| 文件 | 内容 |
|---|---|
| `result.json` | 汇总结果（见 `output-contract.md`） |
| `build_report.json` | 每页构建明细、字号阶梯、溢出页、降级与回退 |
| `consistency_report.json` | 全册 10 项一致性检查（C1–C10） |
| `inheritance_report.json` | 母版/版式/主题继承硬证据（P1–P7） |
| `render_report.json` | 渲染后端、页数、成功/跳过 |
| `visuals_report.json` | 图表等比缩放与放置记录 |
| `deck.pptx` | 可编辑演示稿 |
| `deck.pdf` | 导出件 |
| `render/slide-NN.png` | 每页渲染图（渲染可用时） |

## 4. 为什么拆成多脚本而不是一个大函数

- 每个阶段可**单独运行**，便于定位问题（例如只重跑一致性检查）；
- 每个阶段有自己的报告文件，**检查结论与构建过程分离**，
  避免"跑完了就声称全对"；
- 阶段之间只通过 JSON 交换数据，任何一步都能被外部审阅。

## 5. 边界

- 流水线面向**单份论文 + 单份模板**的常规汇报场景，
  不做多模板混合、不做在线素材抓取；
- 内容规划依赖素材本身的可读性；素材是扫描图时，
  `pdf_text.py` 抽不到文字会如实降级并记入 `notes`，不会编造正文。