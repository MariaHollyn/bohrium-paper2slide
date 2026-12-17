# 图表选择规则矩阵

本文件对应 `scripts/choose_chart.py` 的实际实现。选图不是凭手感，而是
**先给每个变量定类型，再判定分析意图，最后查表**。每条决策都会带
`rule_id` 与 `cautions` 写入 `result.json` 的 `chart_selection`，因此事后可复核。

## 1. 变量类型判定

`choose_chart.py` 的 `profile_frame()` 把每一列归入下列类型之一：

| 类型 | 判定依据 |
|---|---|
| `id` | 列名暗示编号（`id`/`sample_id` 等）或取值唯一率极高且非数值语义 |
| `binary` | 非空取值恰为 2 个 |
| `categorical` | 非数值，或数值但唯一值很少且重复出现 |
| `datetime` | 可被解析为日期时间 |
| `continuous` | 数值，唯一值多，可作为测量值参与统计 |

同时记录 `group_column`（第一个可用的分组列）与 `n_groups`。
这一步的产出写在 `chart_decisions.json` 的 `spec` 段，是后续决策的唯一输入，
**不允许在绘图阶段临时改判类型**。

## 2. 分析意图判定

意图取值固定为六类：

`distribution` / `comparison` / `relationship` / `composition` / `trend` / `matrix`

可由 `run_viz.py --intent` 强制指定；未指定时按数据形状推断
（有分组列且存在多个连续变量 → `comparison`；单连续变量 → `distribution`
等），推断结果同样写进 `spec.intent`，不隐藏。

## 3. 规则矩阵

| 意图 | 数据形状 | 图型 | `rule_id` | 配套要求（`cautions`） |
|---|---|---|---|---|
| comparison | 多个连续变量 + 分类变量 | 每个连续变量一张分组箱线图 | `multi_cont_with_cat_compare` | 多图须共用同一 y 范围或显式标注各自范围；每组必须标 n |
| comparison | 连续变量 + 分类变量 + 样本量小 | 分组条形图（带误差线） | `compare_small_n_bar` | 误差线必须说明是 SD 还是 SEM |
| distribution | 单连续变量，n ≤ 30 | 点图 / 条带图（strip） | `dist_cont_small_n` | 小样本用直方图时 bin 选择会误导 |
| distribution | 单连续变量，n > 30 | 直方图 | `dist_cont_large_n` | 必须标出 bin 数与样本量 |
| relationship | 两个连续变量 | 散点图（必要时分面/分组着色） | `rel_two_cont_scatter` | 分组着色需图例；不要用散点数量暗示因果 |
| relationship | 多个连续变量 | 相关矩阵热图 | `rel_multi_cont_corr` | 相关系数类型（Pearson/Spearman）必须写明 |
| composition | 分类变量 + 求和量 | 堆叠条形图或饼图 | `comp_cat_share` | 饼图仅在类别很少且合计为 100% 时使用 |
| trend | 时间变量 + 连续变量 | 折线图 | `trend_time_line` | 时间轴必须等距真实时间，不能按序号排 |
| matrix | 二维数值矩阵 | 热图 | `matrix_heatmap` | 必须给色标与其数值范围 |

## 4. 为什么这些规则可被质疑也能被复核

- 每个决策都记录 `rule_id`，规则表就是本文件，**可以对回**；
- 每条决策都带 `cautions`，写的是**这个图型最容易误导人的地方**，
  而不是复用模板句；
- 决策与数据画像（`spec`）一起落盘，换一份数据会重新判定，
  不存在写死的图型清单。

## 5. 明确的边界

- 规则表覆盖的是**常见科研数据结构**，不覆盖生存分析、空间数据、
  高维降维等专门图型；
- 当变量类型判定本身有歧义（例如整数编码的类别变量），
  本包会把它当类别处理并在 `uncertainty` 里写明，而不是静默猜。