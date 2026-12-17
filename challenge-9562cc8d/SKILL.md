---
name: scientific-data-visualization
description: Choose defensible chart types for scientific data and produce them with provenance - the chart decision is driven by a documented rule matrix over variable types and analysis intent, axis integrity is checked for truncation and error-bar ambiguity, and every figure carries a data-source record so it can be regenerated or audited. Use when scientific data must be turned into figures that do not amplify or conceal differences, and when the reviewer needs to know why each chart type was chosen.
---

# 科研数据可视化

为科研数据选择**经得起审稿人质疑**的图型，并让每张图都带可复算的来源记录。

## 这个 Skill 解决什么问题

数据可视化最常见的错误不是"图画丑了"，而是**图型选错、轴做手脚、误差含义不清**，导致图形系统性地放大或掩盖差异：

- 三组连续数据用饼图"比较大小"
- 柱状图 y 轴从 20 开始，把 5% 的差异画成 3 倍
- 误差棒是 SD 还是 SEM 还是 95% CI 不说明（三者视觉长度差 2-3 倍）
- 箱线图不标每组 n，读者不知道中位数背后的样本量
- 时间点间隔不等却等距排列，制造虚假的匀速趋势
- 折线做了平滑却不标注，制造虚假的连续变化
- 比例图不写分母，同一数字在不同分母下含义完全不同
- 多变量关系只画一条总体回归线，掩盖组间斜率差异

这些错误单看都是"小问题"，但每一个都能让图形传递错误的科学结论。而且它们极难被察觉——图看起来很专业。

本 Skill 用**图型决策规则表 + 轴完整性检查 + 图表来源记录**把这三层固定下来。

## 何时使用 / 何时不用

**使用**：
- 科研数据需要出图（期刊投稿、组会、报告）
- 需要证明"为什么选这个图型"
- 需要检查现有图是否有误导性（截断、误差不清、平滑未标注）
- 需要可复算的图表来源记录

**不用**：
- 数据清洗 → 用数据清洗类 Skill
- 统计推断（本 Skill 只做描述性可视化，不做检验）
- 图表设计美化 / 配色方案设计（本 Skill 关心正确性胜过美观）
- 交互式仪表盘 / 网页可视化

## 输入契约

```
/input/case.json     ← 案例配置：数据文件、分析意图、output_contract
/input/<数据>        ← CSV / TSV / XLSX（路径由 case.json 给出）
```

`case.json` 关键字段：

| 字段 | 含义 | 缺失时 |
|------|------|--------|
| `case_id` | 案例标识 | 用 `"unknown"` 并记 uncertainty |
| `data_file` / `data_files` / `inputs` | 数据文件路径 | 扫描 `/input` 下的表格文件 |
| `intent` | 分析意图 | 从变量类型自动推断（连续×分类→比较；连续×连续→关系；时间×连续→趋势；单连续→分布；单分类→构成） |
| `figure_specs` | 显式指定图表需求 | 自动生成 |
| `output_contract` | 结果契约 | 输出完整默认结构 |

## 输出契约

写入 `/app/output/`：

| 文件 | 内容 | 完成标准 |
|------|------|---------|
| `result.json` | 结构化结果 + `case_id` + output_contract 字段 | 合法 JSON，合同覆盖率 100% |
| `chart_decisions.json` | 每张图的图型决策（规则 ID、理由、注意事项、备选） | 可追溯 |
| `figures/figN.png` | 实际图（有 matplotlib 时） | 可打开，轴完整 |
| `figures/figN_spec.json` | 图表规格（图型、字段、聚合、轴范围、注意事项） | 可在任何环境重绘 |
| `figures/figN_data.csv` | 图表底层数据（散点/折线类） | 可复算 |
| `figures/figN.pdf` | 矢量图（有 matplotlib 时） | 可缩放不失真 |

## 核心流程（五步）

### 第 1 步 · 载入数据（`scripts/run_viz.py`）

- 编码五级降级：utf-8-sig → utf-8 → gbk → gb18030 → latin-1（**注意 case.json 可能带 BOM**）
- 分隔符自动检测
- 读失败时 `errors='replace'` 兜底并标记损坏位置

### 第 2 步 · 变量画像（`choose_chart.infer_spec_from_frame`）

对每列判定类型：

| 类型 | 判定规则 |
|------|---------|
| `continuous` | 数值型且唯一值 >12 或唯一率 ≥5% |
| `categorical` | 数值型/字符串型且唯一值 ≤12 且唯一率 <5% |
| `binary` | 数值型且唯一值 ≤2 |
| `datetime` | 可解析为日期且解析率 >95% |
| `id` | 字符串型且全部唯一 |
| `text` | 其他字符串型 |
| `empty` | 全缺失 |

同时统计 `n_continuous` / `n_categorical` / `n_datetime` / `n_groups`（分类变量数）。

### 第 3 步 · 图型决策（`scripts/choose_chart.py`）

**规则表驱动**，每条规则含：匹配条件、推荐图型、理由、注意事项、备选。

核心决策矩阵（节选）：

| 数据形态 | 意图 | 图型 | 理由要点 |
|---------|------|------|---------|
| 1 连续，n≤30 | 分布 | strip（点图） | 小样本时点图保留每个观测，比直方图诚实 |
| 1 连续，n≤500 | 分布 | histogram | 展示分布形态；必须标 bin 数 |
| 1 连续，n>500 | 分布 | density | 大样本用核密度；必须标带宽 |
| 1 连续 × 1 分类 | 分布 | violin | 同时展示密度与分位数；每组 n<20 时改 box |
| 1 连续 × 1 分类 | 比较 | box | 组间比较标准图型；必须标每组 n |
| ≥5 组 | 比较 | grouped_bar | 多组时条形更紧凑；**必须 0 基线** |
| 2 连续 | 关系 | scatter | 唯一能展示个体点、非线性、离群、簇 |
| ≥3 连续 | 关系/矩阵 | pairplot 或 heatmap | 配对散点或相关热图 |
| 1 分类 | 构成 | bar | 必须 0 基线；按值排序 |
| 2 分类 | 构成 | stacked_bar | 组内构成；中间段比较不直观 |
| 时间 × 连续 | 趋势 | line | 必须按真实时间间隔；不得未标注平滑 |
| ≥2 连续 × ≥1 分类 | 比较 | box（每变量一张） | 多张图必须共用轴范围或明确标注 |

**决策优先级**：匹配条件越多（越具体）的规则优先。找不到匹配时回退到通用图型并在结果中标注 `no_rule_matched`。

**每张图都输出**：`rule_id`、`reason`、`cautions`、`alternatives`。

### 第 4 步 · 绘图（`scripts/make_charts.py`）

支持图型：`box` / `violin` / `strip` / `bar` / `grouped_bar` / `stacked_bar` / `scatter` / `line` / `histogram` / `density` / `heatmap`。

**有 matplotlib**：
- 真实渲染 PNG（300 DPI）+ PDF（矢量）
- 自动配置中文字体（Microsoft YaHei / SimHei / Noto Sans CJK 等）
- 图上自动标注每组 n
- 柱状图强制 y 轴 `bottom=0`

**无 matplotlib**（优雅降级）：
- **不崩溃**，输出 `figN_spec.json`（完整图表规格）+ `figN_data.csv`（底层数据）
- status 降级为 `degraded`，`rendering.status = "unavailable"`
- 规格里含足够信息（图型、字段、聚合、轴范围、每组统计量），可在任何有绘图库的环境重绘

### 第 5 步 · 轴完整性检查（`scripts/check_axes.py`）

这是本 Skill 的核心防线。8 项检查：

| 检查 | 判据 | 失败后果 |
|------|------|---------|
| `zero_baseline` | 面积编码图型（bar/hist/violin/box）y 轴必须从 0 起 | 截断会放大差异 |
| `position_truncation` | 位置编码图型（scatter/line）可截断，但必须标注；断轴必须显著标记 | 未标注截断会误导相对距离 |
| `log_scale` | 对数轴必须标注 | 按线性解读会严重误判 |
| `error_bars` | 误差棒必须有明确定义（SD/SEM/CI95），不得混用 | 三者视觉长度差 2-3 倍 |
| `aggregation` | 聚合图必须说明聚合方式（均值/中位数/计数） | 读者不知道柱高代表什么 |
| `time_axis` | 不等间隔时间点不得等距排列；平滑必须标注 | 制造虚假匀速/连续趋势 |
| `category_order` | 条形图建议按值排序 | 影响可读性 |
| `proportion_denominator` | 比例图必须注明分母 | 同一比例不同分母含义不同 |
| `axis_labels` | 必须有轴标签与单位 | 图无法独立理解 |

每项输出 `status`（pass/warn/fail/unknown/n/a）、`detail`、`fix`（修复建议）。
`fail` 项会写入 `result.json` 的 `uncertainty` 并降级 status。

## 异常处理

| 情况 | 处置 | 记录 |
|------|------|------|
| case.json 不可读（含 BOM 问题） | 多编码尝试；全失败则 status=failed | `uncertainty` |
| 数据文件不存在 | 扫描 `/input` 兜底；仍无则 status=failed | `uncertainty` |
| 编码损坏 | errors='replace' 读入 + 标记；status=partial | `uncertainty` |
| 数据为空（0 行） | status=failed | `uncertainty` |
| 无连续/分类变量 | 只做基础计数展示；status=partial | `uncertainty` |
| 规则表未匹配数据形态 | 回退通用图型 + 标记 `no_rule_matched`；status=partial | `uncertainty` |
| 无 matplotlib | 输出规格 + 数据表；status=partial | `rendering` + `uncertainty` |
| 单张图渲染失败 | 该图降级为规格输出，其余继续 | `figures.details[].reason` |
| 轴检查发现 fail | 该问题写入 uncertainty；status=partial | `axis_checks[].blocking_issues` |
| 全部图都无法渲染 | status=partial + `rendering.status="unavailable"` | `uncertainty` |

**核心原则**：无绘图库不等于不可用。图型决策与轴检查**完全不依赖 matplotlib**，在纯文本环境仍能给出专业判断。

## 自查清单

- [ ] `result.json` 合法 JSON，含 `case_id`
- [ ] `output_contract.missing_fields` 为空
- [ ] 每张图都有 `rule_id` 与 `reason`（不是随手画的）
- [ ] 柱状图 / 直方图 y 轴从 0 起
- [ ] 若有误差棒，`error_type` 明确（不是 unknown）
- [ ] 时间图的 x 轴按真实间隔，未标注的平滑为 0
- [ ] 每张图都有 `figure_provenance`（来源行数、聚合方式、x/y/group 字段）
- [ ] 有 matplotlib 时图文件存在且可打开
- [ ] 无 matplotlib 时规格文件完整（含每组统计量）
- [ ] 所有降级与轴问题都写进 `uncertainty`
- [ ] 包内无二进制（图文件在运行产物里，不在提交包内）

## 依赖与版本

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 是 | 数据读取与聚合 |
| numpy | ≥1.23（验证于 2.3.5） | 是 | 数值计算 |
| matplotlib | ≥3.5 | **否** | 绘图；缺失时降级为图表规格 |

## 适用范围与限制

**适用**：
- 表格数据的描述性可视化（分布/比较/关系/构成/趋势）
- 图型选择咨询（即使不出图）
- 现有图的误导性审计
- 图表来源记录生成

**不适用**：
- 统计推断（不做显著性检验，不画带 p 值的标注——这属于统计 Skill）
- 交互式可视化、网页图表
- 地理空间图、网络图、3D 图
- 图像处理与医学图像可视化
- 配色与品牌合规设计

**已知限制**：
- 规则表覆盖常见形态；特殊形态（如嵌套分组、多面板）需显式指定
- 无 matplotlib 时不产图（只产规格）
- 中文字体依赖系统字体；缺失时中文标签可能显示为方框（会记录说明）
- 不支持自定义图型（需在图型决策后手动扩展 `make_charts.py`）
- 误差棒计算（SD/SEM/CI）由调用方给出，本 Skill 只检查定义是否明确

## 参考资料

`references/` 下按主题拆分了可复核的规则与实现说明：

| 文件 | 内容 |
|---|---|
| `references/chart-selection-rules.md` | 变量类型 × 分析意图 → 图型 的规则矩阵（对应 `choose_chart.py`） |
| `references/axis-and-encoding.md` | 八类轴完整性检查与视觉编码原则（对应 `check_axes.py`） |
| `references/annotation-and-caption.md` | 轴标目、单位、图例、误差线、样本量与溯源字段 |
| `references/output-contract.md` | `result.json` 的实际结构与各行含义 |
| `references/export-and-readability.md` | 双格式导出、尺寸、配色与降级路径 |
| `references/verification-and-troubleshooting.md` | 一键运行、两套自检、常见失败与处置、提交清单 |
| `references/benchmark-selftest.md` | 固定样例上的自测基线（真实数字，可复现） |
