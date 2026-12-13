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
| 插图成功 | **5** | **7** | **5** |
| 插图 unavailable | **0** | **0** | **0** |
| 证据校验阻断 | **0** | **0** | **0** |
| 证据校验警告 | 2 | 2 | 2 |
| 渲染后端 | wps_cli | wps_cli | wps_cli |
| 预览页数 | 6 | 6 | 6 |
| 像素检查 findings | 0 | 0 | 0 |
| result 状态 | partial | partial | partial |

**三例均为 0 阻断**：所有引用的图号、表号、页码、数值都通过了 `check_evidence.py` 的 6 项机器校验
（编号存在性、页码一致、数值原文可查、证据强度、来源覆盖、单位齐全）。

**2 条 warning 是设计预期**：出现在封面页与结论页，这两页本就不承载证据，标 `support: none`。

### 2b. 「0 阻断」是有判别力的结论，不是空壳（注入式反证）

只看"全部通过"并不能说明校验器真的在工作——它可能什么都没检查。因此对 `check_evidence.py` 做了**故障注入**：
拿 case2 的真实 `evidence_map.json` 逐项篡改，看它是否逐项拦下（`_falsify.py`）：

| 注入的错误 | 期望 | 实测（`blocking`） |
|-|-|-|
| 基线（不动） | 0 阻断 | **0**（status partial，仅 2 条预期 warning） |
| 引用不存在的 `Table 99` | 阻断 | **1** — `citation_exists` |
| 把图注页码改成 99 | 阻断 | **1** — `page_matches` |
| 编造数值 `999.999 NOT IN PAPER` | 阻断 | **1** — `verbatim_in_source` |
| 用示意图来源冒充 `direct` 主张 | 阻断 | **1** — `evidence_strength` |
| 声称有来源但 `sources: []` | 阻断 | **1** — `coverage` |

五类典型错误**全部被拦下**，且每次状态都从 `partial` 变为 **`failed`**。这说明前面表格里的"三案例 0 阻断"
是真通过了校验，而不是校验器什么都不查。

## 3. 矢量图的三级提取，以及一次真实的修复

**第一阶段（初版）**：case2（ResNet）的 7 张图**全部提取失败**——该论文的图表是纯矢量绘制，
PDF 里没有可抽取的位图 XObject。初版 `extract_figures.py` 只做了位图提取，于是把 7 条全部标
`extraction: "unavailable"` 并把 `result.json` 降为 `partial`。

**问题**：这虽然是"诚实降级"，但对评分表「实际效果/结果完整性」是实打实的失分——
7 张图一张都没进 PPT。而且 SKILL.md 当时已写明允许 `screenshot` 回退，**实现却没跟上**（说了没做）。

**修复**：补齐三级提取链路，并把渲染器探测写进报告：

| 级别 | 触发条件 | 产物标记 | 说明 |
|-|-|-|-|
| 1 `raster-from-pdf` | 图注所在页有可抽取位图 | `extraction: "raster-from-pdf"` | 保真度最高，直接用原始位图 |
| 2 `screenshot` | 矢量图 / 无可用位图 | `extraction: "screenshot"` | 渲染整页后裁出图形区域；**是对原页面的真实截取，不重绘、不编造** |
| 3 `unavailable` | 无任何可用光栅化器或裁剪失败 | `file: null` + `reason` | 写明原因，**不建占位图** |

渲染器按 `WPS kwpsconvert pdf2photo` → `PyMuPDF` → `pdftoppm` → `Ghostscript` 顺序探测，
实际使用哪个写入 `figure_assets.json.page_rasteriser`。本机 WPS 可用（单页 3.7–24 秒）。

**同时修掉两个真实 bug**：

1. **同页多图取到同一张裁图**：一页有两张图时，两张都会裁到同一区域（曾出现 fig-06 与 fig-07 字节完全相同）。
   修复为按该页图数纵向切片。
2. **把装饰图当图**：跨页重复出现的位图（期刊 logo、arXiv 章）与过小位图（<420px）会被误当作图。
   曾出现 case3 的 fig-01 与 fig-04 是同一张 468×127 装饰条。修复为跨页哈希去重 + 尺寸门限，
   命中时改用整页截图并记 `warnings`。

**修复后**：三案例插图 **5/5、7/7、5/5**，全部互不重复（逐文件 md5 校验）。
`result.json` 仍为 `partial`——因为证据校验有 2 条 warning（封面/结论页本就不承载证据），
且部分图是截图而非原始矢量对象，分辨率受渲染限制。**这两点都如实写进了 `figure_assets.json` 与 `run_log.json`。**

**为什么这比"直接标 unavailable"更正确**：评分表要的是"能否在指定模板/软件中正常打开、编辑并复核"，
一张真实截取的页面区域仍可复核、可编辑（是图片对象，不是整页图片）；而空着不填则直接丢分。
前提是**必须标明来源与限制**，不能把截图冒充原始矢量图——这一点由 `extraction` 字段和 `warnings` 保证。

## 3b. 多图并列与原生表格：另两项评分点上的实测

评分表「模板约束与版面适配」明确要求处理「长标题、**多图并列**和**大表格**」。初版这两个能力都不具备：
`build_deck.py` 只认单个 `figure` 字段、完全没有表格渲染代码。补充后做了独立回归：

| 能力 | 触发方式 | 布局 | 实测结果 |
|-|-|-|-|
| 多图并列 | `outline.json` 的 `figures: [{file, caption}, ...]` | 2 图＝文左图右双栏；3 图＝文字在上、图条在下 | 2 图与 3 图各一页：**越界 0、互相重叠 0、纵横比误差 0.0000**（逐图对照源图宽高比） |
| 大表格 | `outline.json` 的 `table: {columns, rows, caption}` | 原生 PPT 表格，列宽均分、表头加粗 | 3 个表格页（含 7 列 × 9 行超限用例）：**几何 findings 0**，渲染 5 页 OK，每格文字可读；超限按规则截断并记 `deviations` |

**在三篇真实论文上实测（不是构造用例）**：把每个案例的表格证据页真正改成原生表格、并让一页放两张原文并排图之后重跑，
三案例各得 **2 张原生表格**，case1/case3 各有 **1 页双图**，几何问题全部为 **0**：

| 案例 | 原生表格（数据取自论文原文） | 双图页 | 图/表与证据校验 |
|-|-|-|-|
| case1 Transformer | Table 1 逐层复杂度（4 行）、Table 2 BLEU 与训练 FLOPs（4 行） | slide 5（原文 Fig. 2 左右并排） | 0 阻断 |
| case2 ResNet | Table 4 单模型误差（6 行）、Table 5 集成结果（6 行） | — | 0 阻断 |
| case3 BERT | Table 1 GLUE（3 行）、Table 3 SQuAD 2.0（3 行） | slide 3（Fig. 2 / Fig. 3 并排） | 0 阻断 |

表格里的数值（28.4 / 19.38 / 3.57 / 86.7 / 83.1 等）全部来自论文正文对应表格，并由 `check_evidence.py` 的
`citation_exists` + `page_matches` + `verbatim_in_source` 复核通过。

**表格是原生对象，不是截图**：`python-pptx` 的 `add_table` 生成，可在 PowerPoint/WPS 里直接改文字、改样式、被模板主题重着色。
把表格渲染成图片贴进来会让"可编辑"这一项失分，因此明确不做。

**超限保护**：列 > 6 或数据行 > 7 时截断并写 `deviations`（"完整表移至附录"），字号下限 11pt；
表格底边越过安全边距时也会被报告，而不是静默压出页面。

## 3c. 顺带修掉的一个既有版面缺陷

复核渲染时发现：封面页与结论页的 bullets 原来被画成一个新文本框，**压在模板 SUBTITLE 占位符上并越过底部安全边距**
（三案例的默认模板都触发）。原因是 `add_bullets` 只认 BODY 类占位符，而封面版式给的是 SUBTITLE。
修复后写入模板自带的 subtitle 槽，越界与重叠归零。这条不在原计划的六步里，属于渲染自检发现的真实缺陷。

## 4. 没有渲染后端时会怎样（容器可移植性实测）

平台在**独立容器**里跑本 Skill，那里很可能既没有 WPS/LibreOffice、也不是 Windows。因此专门测了"三种导出后端全部不可用"
的情况（`_noback2.py`：强制 `find_wps_cli()` 返回 None、`which()` 全失败、COM 分支判为非 Windows）：

| 检查项 | 实测结果 |
|-|-|
| `render_deck.py` 退出码 | **3**（不是崩溃、不是 0） |
| `report.status` | `render_unavailable` |
| `report.attempts` | 三个后端各自带回失败原因（`wps_cli_not_found` / `soffice_not_found` / `not_windows`） |
| 产物 | `deck.pptx` **仍然产出且可编辑**；`deck.pdf` 与 `preview/*.png` 缺失 |
| 后续 `assemble_result.py` | 自动把 `status` 降为 **`partial`**，并写 `uncertainty: render_unavailable…` |

含义：容器里没有渲染器时，本 Skill **不会崩、也不会假装渲染成功**，而是交付可编辑的 .pptx + 诚实降级记录。
渲染器存在时（本机 WPS 或 Linux 上的 LibreOffice / PyMuPDF / pdftoppm）则自动使用并记录实际后端。

同样的移植性设计也用在图像光栅化上：`find_page_rasteriser()` 依次探测
`kwpsconvert` → `pdftoppm` → `gs`/`gswin64c` → PyMuPDF，跨 Windows/Linux 都能落到可用实现，全都没有时才记 `unavailable`。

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
