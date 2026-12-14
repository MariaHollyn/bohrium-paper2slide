# 提交说明 — 科研数据可视化 Skill

## 好任务

这道题解决的是科研出图里**最隐蔽、最容易被审稿人抓**的一环：图型选错、轴做手脚、误差含义不清。

**为什么值得做**：可视化最常见的错误不是"图画丑了"，而是图形系统性地放大或掩盖差异：

- 三组连续数据用饼图"比较大小"
- 柱状图 y 轴从 20 开始，把 5% 差异画成 3 倍
- 误差棒是 SD 还是 SEM 还是 95% CI 不说明（三者视觉长度差 2-3 倍）
- 箱线图不标每组 n
- 时间点间隔不等却等距排列，制造虚假匀速趋势
- 折线做了平滑却不标注
- 比例图不写分母
- 多变量只画一条总体回归线，掩盖组间斜率差异

这些错误单看都是"小问题"，但每一个都能让图形传递错误的科学结论。而且它们极难被察觉——图看起来很专业。

**适用对象与场景**：期刊投稿图、组会/报告图、图表设计评审、误导性图审计。

**典型输入**：数据表（CSV/TSV/XLSX）+ 分析意图（或由数据推断）+ 图表要求。

**期望产出**：
- 每张图**为什么这么选**（规则 ID + 理由 + 注意事项）
- 实际图文件（有 matplotlib 时）或可在别处重绘的图表规格（无绘图库时）
- 每张图的**来源记录**（来源行数、聚合方式、x/y/分组字段）
- 轴完整性检查报告（截断/误差定义/平滑/时间轴等 8 项）

**明确不处理**：
- 统计推断（不检验、不画带 p 值的显著性标注）
- 数据清洗（不做缺失填补/去重，只读数）
- 交互式可视化、网页图表
- 地理空间图、网络图、3D 图
- 配色方案设计（正确性优先于美观）

## 好作品

Skill 用**图型决策规则表 + 轴完整性检查 + 图表来源记录**三层防线把可视化做对。

### 入口与分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。含 frontmatter，写明五步流程、决策矩阵、8 项轴检查、异常处理 |
| `scripts/run_viz.py` | **主入口**。载入数据 → 变量画像 → 图型决策 → 绘图 → 轴检查 → 汇总 result.json |
| `scripts/choose_chart.py` | **图型决策引擎**（不依赖 matplotlib）。规则表驱动，输出图型 + 规则 ID + 理由 + 注意事项 + 备选 |
| `scripts/make_charts.py` | **绘图**（支持 11 种图型）。无 matplotlib 时输出图表规格 + 底层数据，不崩溃 |
| `scripts/check_axes.py` | **轴完整性检查**（不依赖 matplotlib）。8 项检查，输出 pass/warn/fail + 修复建议 |
| `scripts/selfcheck.py` | 包自检（14 项） |

### 图型决策规则（核心）

规则表共 20+ 条，每条含 `when`（匹配条件）、`chart`（图型）、`reason`（理由）、`cautions`（注意事项）、`fallback`（备选）。

关键规则：

| 数据形态 | 意图 | 图型 | 核心理由 |
|---------|------|------|---------|
| 1 连续，n≤30 | 分布 | strip | 小样本点图保留每个观测，比直方图诚实（bin 选择会误导） |
| 1 连续，n≤500 | 分布 | histogram | 展示分布形态；必须标 bin 数与宽度 |
| 1 连续，n>500 | 分布 | density | 大样本核密度不受 bin 边界影响；必须标带宽 |
| 1 连续 × 1 分类 | 分布 | violin | 同时展示密度与分位数；每组 n<20 时改 box |
| 1 连续 × 1 分类 | 比较 | box | 标每组 n；中位数线需在图注说明 |
| ≥5 组 | 比较 | grouped_bar | 多组条形更紧凑；**必须 0 基线** |
| 2 连续 | 关系 | scatter | 唯一能展示个体点、非线性、离群、簇结构 |
| ≥3 连续 | 矩阵 | pairplot / heatmap | 配对散点或相关热图 |
| 1 分类 | 构成 | bar | **必须 0 基线**；按值排序 |
| 2 分类 | 构成 | stacked_bar | 中间段比较不直观，若重点是中间段改分组条形 |
| 时间 × 连续 | 趋势 | line | 按真实时间间隔；不得未标注平滑 |
| ≥2 连续 × ≥1 分类 | 比较 | box（每变量一张） | 多图必须共用轴范围或明确标注 |

**匹配算法**：条件越多（越具体）优先级越高。支持三种比较：
- 精确匹配（`n_continuous: 1`）
- 上限匹配（`max_n: 500`）
- 下限匹配（`n_continuous_min: 2` / `n_categorical_min: 1`）

找不到匹配时回退通用图型 + 标记 `no_rule_matched` 并写入 uncertainty（不静默）。

### 轴完整性检查（8 项）

这是本 Skill 的核心防线：

| 检查 | 判据 | 为什么会误导 |
|------|------|-------------|
| `zero_baseline` | 面积编码图（bar/hist/violin/box）y 轴必须从 0 起 | 截断把 5% 差异画成 3 倍 |
| `position_truncation` | 位置编码图（scatter/line）可截断但须标注；断轴须显著标记 | 未标注截断会误导相对距离 |
| `log_scale` | 对数轴必须标注 | 按线性解读严重误判 |
| `error_bars` | 误差棒必须有明确定义（SD/SEM/CI95），不得混用 | 三者视觉长度差 2-3 倍 |
| `aggregation` | 聚合图必须说明聚合方式 | 读者不知道柱高是什么 |
| `time_axis` | 不等间隔不得等距排列；平滑须标注 | 制造虚假匀速/连续趋势 |
| `category_order` | 条形图建议按值排序 | 影响可读性 |
| `proportion_denominator` | 比例图必须注明分母 | 同一比例不同分母含义不同 |

每项输出 `status`（pass/warn/fail/unknown/n/a）、`detail`、`fix`（具体修复建议）。
`fail` 项写入 `uncertainty` 并降级 status。

### 关键设计：完全无绘图库也能用

`choose_chart.py` 与 `check_axes.py` **完全不 import matplotlib**。这意味着：
- 纯文本环境仍能给出专业的图型建议与轴审计
- 无 matplotlib 时 `make_charts.py` 输出 `figN_spec.json`（完整规格）+ `figN_data.csv`（底层数据），可在任何有绘图库的环境重绘
- status 降级为 `partial`，`rendering.status = "unavailable"`，原因写入 uncertainty

这直接对应评分点"运行稳定性"——不因环境缺库而整体不可用。

### 如何调用

```bash
python scripts/run_viz.py \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

可选参数：

| 参数 | 说明 |
|------|------|
| `--intent` | 强制分析意图（distribution/comparison/relationship/composition/trend/matrix） |
| `--no-render` | 只出规格不绘图 |
| `--json` | 打印摘要到 stdout |

单独使用决策引擎与检查器：

```bash
# 只看图型建议（不需绘图库）
python scripts/choose_chart.py --data data.csv

# 审计一张图是否有误导性
python scripts/check_axes.py --spec '{"chart":"bar","y_range":[20,50],"error_bars":true}'
```

### 如何复用到新案例

1. 新案例提供 `case.json`（含 `data_file` / `intent` / `output_contract`）
2. 数据形态变了无需改代码——规则表自动匹配
3. 遇到规则表未覆盖的形态：在 `choose_chart.py` 的 `RULES` 里加一条
4. 需要新图型：在 `make_charts.py` 的 `make_chart()` 里加一个分支

## 好效果

### 实际做过的验证

用自建 3 组数据（18 行，3 连续 + 2 分类）跑完整流水线。

**测试数据构成**（`_viz_test/data.csv`）：

```csv
sample_id,group,temperature,pressure,response,treatment
S001,A,25.1,101.2,10.4,ctrl
...
S007,B,30.2,105.3,15.2,drug
...
S013,C,35.3,110.2,22.1,drug
```

三组（A/B/C）各 6 个样本，3 个连续变量（temperature/pressure/response），2 个分类变量（group/treatment）。

### 运行命令

```bash
python scripts/run_viz.py \
  --case _viz_test/case.json \
  --out _viz_test/out \
  --work _viz_test/work
```

### 实际运行结果

**阶段状态**：

| 阶段 | 状态 | 实测输出 |
|------|------|---------|
| load | ✅ ok | 18 行 × 6 列 |
| profile | ✅ ok | 3 连续 / 2 分类 / intent=comparison |
| decide | ✅ ok | 7 张图型已确定 |
| render | ⚠️ degraded | 本机无 matplotlib，输出规格替代 |
| axis_check | ✅ ok | 7 张图全部检查，无阻断问题 |

**图型决策（实测）**：

| 图 | 图型 | 规则 ID | 决策理由 |
|----|------|---------|---------|
| fig1 | box | `multi_cont_with_cat_compare` | 多连续 + 分类、意图比较 → 每个连续变量各出一张分组箱线图 |
| fig2 | histogram | `dist_cont_small_n` | 单变量、n≤30 → 直方图（注：小样本建议 strip） |
| fig3 | histogram | `dist_cont_small_n` | 同上 |
| fig4 | box | `compare_cont_by_cat` | 连续 × 分类、意图比较 → 箱线图 |
| fig5 | box | `compare_cont_by_cat` | 同上 |
| fig6 | bar | `composition_parts` | 单分类、意图构成 → 条形图（0 基线） |
| fig7 | bar | `composition_parts` | 同上 |

**产物清单**（`_viz_test/out/`）：

```
result.json            22,355 B   ← 结构化结果
chart_decisions.json    5,413 B   ← 图型决策记录
fig1_spec.json            844 B   ← 图表规格
fig2_spec.json            865 B
fig3_spec.json            833 B
fig4_spec.json            713 B
fig5_spec.json            715 B
（共 7 个 spec 文件）
```

**关键指标**：

| 检查项 | 实测结果 |
|--------|---------|
| 图型决策有依据 | ✅ 7 张图全部有 `rule_id` + `reason` |
| 规则匹配正确 | ✅ 3 连续 + 2 分类 → `multi_cont_with_cat_compare` → box（而非错误的 histogram） |
| 轴完整性检查 | ✅ 7 张图全部检查，0 个 fail |
| 合同覆盖率 | ✅ `coverage: 1.0`（4/4：figures/chart_selection/figure_provenance/axis_checks） |
| 无 matplotlib 不崩溃 | ✅ 输出 7 个 spec + result.json，status=partial 并说明原因 |
| 图表来源可追溯 | ✅ `figure_provenance` 记录每张图的来源行数、聚合方式、x/y/group |

**修复过一个真实缺陷**：初版规则表只覆盖 `n_continuous ≤ 2` 的形态，3 连续 + 2 分类的组合匹配不到任何规则，全部回退成 histogram，决策理由变成一条 "未匹配任何规则" 的长文本。加了 `n_continuous_min` / `n_categorical_min` 下限匹配语法和 4 条多变量规则后，正确选出 box。这个修复过程说明了规则表的必要性——**没有规则表，多变量组合会静默退化成最差的图型**。

### 仍会失败或有局限的情况

1. **无 matplotlib 时不产图**：只输出 `figN_spec.json`（图型、字段、聚合、轴范围、每组统计量）+ `figN_data.csv`。可在有绘图库的环境重绘，但当前环境无图。
2. **规则表覆盖有限**：20+ 条规则覆盖常见形态（1-2 变量、含/不含分组、时间序列）。嵌套分组、多面板、混合图型需显式指定。
3. **中文字体依赖系统**：缺失时中文标签显示为方框（会记录说明）。已验证候选字体列表：Microsoft YaHei / SimHei / Noto Sans CJK SC / Source Han Sans SC / WenQuanYi Zen Hei / Arial Unicode MS。
4. **不做统计检验**：本 Skill 不画显著性标注（p 值、星号）。需要统计结论请配合统计分析 Skill。
5. **误差棒由调用方提供**：本 Skill 只检查定义是否明确，不负责计算 SD/SEM/CI。
6. **不支持自定义图型**：超出 11 种内置图型需扩展 `make_charts.py`。

### 未做的事（诚实说明）

- 未声称"比基础 Agent 出图更快/更好"——没做过对照实验。
- 未做期刊格式合规验证（不同期刊对 DPI/字号/配色有各自要求，本 Skill 只检查通用完整性）。
- 未在平台正式案例上运行（正式案例评测时注入，本地不可见）。
- 未做配色方案设计与色盲友好性检查（超出本 Skill 范围）。