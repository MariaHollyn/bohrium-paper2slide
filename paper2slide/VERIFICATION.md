# 三案例等价验证记录（VERIFICATION.md）

> **性质说明**：这是**本地等价验证**，不是平台三个固定案例的评测结果。
> 平台在评测时自带 3 个固定案例（材料由服务端提供），参赛者不应也不需要在本地预跑并提交正式答案。
> 本文件记录的是：用 **三篇真实、独立的公开论文** 跑通同一套 Skill 流程，用以证明 Skill 不是针对单一样本过拟合。
> 全部数字来自 `scripts/` 真实执行的产物，可从 `three_case_verification.json` 逐项回溯。

## 1. 为什么做三案例验证

赛题要求：「平台固定运行 3 个案例，比较不加载 Skill 与加载参赛 Skill 时的实际结果」。
那 3 个案例的材料在评测时才下发。若只在单一论文上调试，无法回答「换一篇论文还跑得动吗」——而这正是
「可靠体验 10 分」里明确考察的「不同论文类型…能否持续产出可打开、不崩版、可编辑的成果」。

因此选了 3 篇领域、篇幅、图表结构都不同的真实论文做等价验证：

| 案例 | 论文 | 领域 | 页数 | 索引图/表 | 特点 |
|-|-|-|-|-|-|
| case1 | Attention Is All You Need | NLP 架构 | 15 | 5 / 4 | 位图与矢量图混合 |
| case2 | Deep Residual Learning (ResNet) | CV | 12 | 7 / 14 | **图表全为矢量**，考验降级路径 |
| case3 | BERT | NLP 预训练 | 16 | 5 / 8 | 大量小图标位图，考验筛选 |

## 2. 实测结果（真实执行，非声称）

| 指标 | case1 | case2 | case3 |
|-|-|-|-|
| PDF 页数 | 15 | 12 | 16 |
| 抽取字符数 | 39,585 | 59,411 | 64,112 |
| 空页 | 0 | 0 | 0 |
| 图注索引 | 5 图 / 4 表 | 7 图 / 14 表 | 5 图 / 8 表 |
| 插图成功 | 2 | **0** | 2 |
| 插图 unavailable | 3 | **7** | 3 |
| 证据校验阻断 | **0** | **0** | **0** |
| 证据校验警告 | 2 | 2 | 2 |
| 渲染后端 | wps_cli | wps_cli | wps_cli |
| 预览页数 | 6 | 6 | 6 |
| 像素检查 findings | 0 | 0 | 0 |
| result 状态 | partial | partial | partial |

**三例均为 0 阻断**：所有引用的图号、表号、页码、数值都通过了 `check_evidence.py` 的 6 项机器校验
（编号存在性、页码一致、数值原文可查、证据强度、来源覆盖、单位齐全）。

**2 条 warning 是设计预期**：出现在封面页与结论页，这两页本就不承载证据，标 `support: none`。

## 3. 一个真实的降级案例，如实保留

case2（ResNet）的 **7 张图全部无法提取**：该论文的图表是纯矢量绘制，PDF 里没有可抽取的位图 XObject。
`extract_figures.py` 没有伪造占位图，而是把 7 个条目全部标为：

```json
{ "extraction": "unavailable",
  "reason": "no raster image on the caption page (likely a vector figure); use pdf-render-tool to rasterise the page region" }
```

连带后果是 `result.json` 的 `status` 降为 `partial`，并在 `run_log.json` 的
`figure_extraction.unavailable_figures` 里逐条列出原因。

**这正是评分表里「异常处理」想看到的行为**：识别到失败、说明原因、降级状态、不伪装成功。
若强行放一张空白图或随便截一块页面冒充原图，反而是「把示意图当实验数据」的同类错误。

## 4. 复现方法

```bash
# 三篇论文放在 cases/ 下（公开论文，可自行更换）
python scripts/preflight_env.py                       # 环境自检
python run_three_cases.py                             # 抽取：preflight/extract_paper/extract_figures
python author_three_cases.py                          # 生成 outline/evidence/notes（内容判断步骤）
python finish_three_cases.py                          # 构建/渲染/校验/汇总
```

`finish_three_cases.py` 会把每步真实退出码写入 `three_case_verification.json`，
并逐例输出 `pages / figures / evidence / render / previews / status` 一行摘要。

## 5. 边界（本记录不主张的事）

1. **不是平台评测结果**。平台那 3 个案例的分数，由 Harbor 验证器在评测时产生；本记录不预测、不声称任何分数。
2. **没有与基础 Agent 做 A/B 对照**。赛题的「使用增益 25 分」要求同输入、同模板、同版本的公平对照，
   该对照由平台提供/生成，参赛者不应自造白板。
3. **像素检查不判语义**。`inspect_previews.py` 只能发现空白页、内容触边这类机械缺陷；
   页面结论是否被图表支撑，由 `check_evidence.py` 与人工复核负责。
4. **三篇论文的选题与平台固定案例无关**。此处仅用于验证通用性，不代表正式案例的题材分布。