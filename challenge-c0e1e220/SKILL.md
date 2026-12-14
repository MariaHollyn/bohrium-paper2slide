---
name: scientific-statistics
description: Run assumption-gated statistical analysis on scientific tabular data and produce a defensible interpretation. Detects the study design (independent or paired, number of groups), tests normality and variance homogeneity before choosing a test from a documented decision matrix, reports effect sizes with confidence intervals next to p-values, and flags multiple-comparison and misuse risks. Use for group comparisons, correlations, or paired designs.
---

# 统计分析与结果解读

把一批科研数据从"有数字"推进到"有一个**站得住脚**的统计结论"，并且把结论的适用条件、效应量、不确定性一并写清楚。

## 这个 Skill 解决什么问题

统计出错很少是因为公式写错，而是因为**方法选错、前提没验、口径不清**：

- 缺失值当 0 参与计算，或整行删除却不报删了多少
- 异常值不识别直接进入均值
- 重复记录不去重，样本量虚增，p 值人为变小
- 三组数据塞进两样本 t 检验
- 不检验正态性/方差齐性就套参数方法
- 只报 p 值，不报效应量和置信区间
- p = 0.04 被写成"证明有效"
- 多重比较不校正

这些错误在单个案例里都不难避免，但在真实课题里必须**每次都验对**，而且要让别人能复核"你为什么选这个方法"。

本 Skill 用**假设检验门控 + 决策矩阵 + 效应量必带 CI** 把方法选择过程固定下来，任何选择都能追溯到具体的检验结果和矩阵条目。

## 何时使用 / 何时不用

**使用**：
- 组间比较（2 组或多组）
- 相关性分析
- 配对设计（前后测、配对样本）
- 需要给出描述统计 + 推断统计 + 效应量 + 解释的完整报告

**不用**：
- 只做数据清洗 → 用数据清洗类 Skill
- 只出图 → 用可视化类 Skill
- 预测建模、机器学习 → 本 Skill 不做
- 样本量 < 3 的小样本探索 → 只能给描述统计，做不了推断（会在 result 中标注）

## 输入契约

```
/input/case.json     ← 案例配置：数据文件、数据字典、分析问题、output_contract
/input/task.md       ← 任务说明
（数据文件：CSV / TSV / XLSX / SQLite，路径由 case.json 给出）
```

`case.json` 关键字段：

| 字段 | 含义 | 缺失时 |
|------|------|--------|
| `case_id` | 案例标识，原样写入 result.json | 用 `"unknown"` 并记 uncertainty |
| `data_file` / `data_files` | 数据文件路径 | 仅当字段完全缺失时，扫描 case 目录与 `/input` 下的表格文件（并在 uncertainty 写明选了哪个、理由）。**字段存在但文件找不到 → 直接失败，不拿邻文件顶替** |
| `data_dictionary` | 字段语义、单位、允许范围 | 从数据推断，记录依据 |
| `task` / `question` | 分析问题 | 从列名推断（如"group" + "response" → 组间比较），并记录推断 |
| `output_contract` | 结果契约 | 输出完整默认结构 |

## 输出契约

写入 `/app/output/`：

| 文件 | 内容 | 完成标准 |
|------|------|---------|
| `result.json` | 结构化结果 + `case_id` + output_contract 全部字段 | 合法 JSON，字段齐全 |
| `report.md` | 人读报告（12 节）：描述统计、假设检验、选定方法、效应量、结论、图表选型建议 | 数字与 result.json 同源 |
| `descriptives.csv` | 描述统计表 | 可复算 |
| `analysis_cleaned.csv` | 参与分析的清洗后数据 | 与描述统计的行数一致 |
| `analysis_log.json` | 分析日志：每步做了什么、为什么 | 可追溯 |

## 核心流程（五步门控）

### 第 1 步 · 核查设计与数据（不核查就分析 = 靶子错了）

`scripts/check_design.py` 输出：

```jsonc
{
  // 数据质量（audit_quality）
  "duplicates": {"n_exact_duplicate_rows": 2, "n_rows_involved": 4,
                 "columns_used": ["subject_id", "group", "response", "batch"]},
  "missing": {"total_missing_cells": 0, "by_column": {"response": {"n_missing": 0, "rate": 0.0}}},
  "outliers": {},                       // 按 IQR / modified z 标记，空对象=未检出
  "constant_columns": [],
  "id_like_columns": ["subject_id"],

  // 设计识别（infer_design）
  "design": {
    "design_type": "multi_group_independent",   // 或 two_groups_independent /
                                                // paired_two_conditions / correlation /
                                                // descriptive_only
    "task_kind": "group_comparison",
    "outcome_column": "response",
    "group_column": "group",
    "group_levels": ["A", "B", "C"],
    "group_sizes": {"A": 30, "B": 30, "C": 30},
    "n_groups": 3,
    "grouping_evidence": {"source": "categorical_column", "score": 19.0,
                          "alternatives": [{"column": "batch", "score": 15.0}]},
    "paired": {"is_paired": false, "confirmed": false},
    "analysis_variables": ["group", "response"]
  },
  "uncertainty": [], "notes": []
}
```

**设计类型判定规则**：

| 数据形态 | 判定 | 依据 |
|---------|------|------|
| 有一个分类列（2 级）+ 一个数值列 | `independent_groups_2` | 独立两组 |
| 有一个分类列（≥3 级）+ 一个数值列 | `independent_groups_k` | 独立多组 |
| 有 subject_id + 两个数值列（前后测） | `paired` | 配对设计 |
| 有 subject_id + condition 列 + 数值列（长表） | `paired` | 配对长表 |
| 两个数值列，无分组 | `correlation` | 相关分析 |
| 一个数值列 | `single_sample` | 单样本 |

**必须报告的问题**：
- 缺失：每列缺失数与缺失率；**不擅自填补**，除非 case.json 指定策略（记录）
- 重复：完全重复行数，去重后样本量变化
- 异常值：按 IQR（超出 Q1−1.5·IQR 或 Q3+1.5·IQR）标记，**保留但不删除**，记录条数
- 组样本量极不平衡（max/min > 3）：警告

### 第 2 步 · 假设检验（先验后用，不能跳）

`scripts/test_assumptions.py` 对每个适用场景输出：

```jsonc
{
  "alpha": 0.05,
  "checks": [
    {"check": "within-group normality", "passed": true,
     "method": "Shapiro-Francia(sim)/D'Agostino-Pearson fallback"},
    {"check": "homogeneity of variance", "passed": true,
     "method": "Levene (Brown-Forsythe median-centering)"}
  ],
  "per_group_normality": {                      // 组间比较时出现
    "A": {"n": 30, "test": {"test": "Shapiro-Francia (simulated p)",
                            "statistic": 0.9901, "p_value": 0.9770,
                            "backend": "numpy-fallback"},
          "skewness": 0.0231, "excess_kurtosis": -0.7161,
          "normal_at_alpha": true}              // true / false / null(=无法判定)
  },
  "paired_normality": null,                     // 配对设计时出现：对差值做检验
  "variance": {
    "levene_brown_forsythe": {"test": "Levene (Brown-Forsythe)",
                              "statistic": 0.1485, "p_value": 0.8622,
                              "df1": 2, "df2": 87, "center": "median",
                              "backend": "numpy-fallback"},
    "bartlett_sensitivity": {"test": "Bartlett", "statistic": 0.0283,
                             "p_value": 0.9860, "df": 2},
    "variance_ratio": {"ratio": 1.0637, "min_variance": 1.4549, "max_variance": 1.5476},
    "equal_variance_ok": true
  },
  "normality_ok": true,          // 三态：true / false / null(无法判定，按不满足处理)
  "equal_variance_ok": true,
  "min_group_n": 30,
  "issues": [],
  "uncertainty": ["未使用 scipy.stats：…（替代方法与精度影响）"],
  "backend": {"backend": "numpy-fallback", "scipy_available": false,
              "numpy_version": "2.3.5"}
}
```

**注意三态语义**：`normality_ok` / `normal_at_alpha` 取 `true` / `false` / `null`。
`null` 表示样本量不足或方差为 0 导致检验无法判定，**一律按"不满足"处理**，即降级到
非参数方法，并在 `uncertainty` 里写明原因——绝不"当作满足"。

**判定阈值**（必须在报告里写明）：
- 正态性：Shapiro-Wilk p > 0.05 视为近似正态。**注意**：小样本（n<20）时该检验功效低，可能"检验不出非正态"；大样本（n>500）时轻微偏离就会显著。两种边界都要在报告里提示。
- 方差齐性：Levene p > 0.05 视为齐性。
- 无 scipy 时降级为：偏度/峰度联合判断（|skew| < 2 且 |excess kurt| < 7 近似正态）；Brown-Forsythe（对绝对离差做单因素 ANOVA）。**降级方法必须写进 uncertainty**。

### 第 3 步 · 选检验（矩阵驱动，附理由）

`scripts/select_test.py` 读取 `reference/test_selection_matrix.json`，按设计 + 假设结果选方法：

| 设计 | 正态 & 齐性 | 正态 & 方差不齐 | 非正态 / 无法判定 |
|------|------------|----------------|--------|
| 2 组独立 | Student t（每组 n≥10） | Welch t | Mann-Whitney U |
| ≥3 组独立 | One-way ANOVA → 事后 pairwise t + Holm | Welch ANOVA → 事后 pairwise Welch t + Holm | Kruskal-Wallis → 事后 pairwise Mann-Whitney + Holm |
| 配对 | Paired t（对数≥10 优先） | — | Wilcoxon signed-rank |
| 相关 | Pearson r（Fisher z CI） | — | Spearman ρ（bootstrap CI） |

表中"事后方法"是本 Skill 实际实现（`select_test.run_posthoc`）：统一走**两两比较 + Holm 校正**，
报告同时保留未校正与校正后 p 值。矩阵本身也规定了每个检验的 `posthoc` 映射，改矩阵即可改行为。

**强制规则**：
1. ≥3 组**绝不允许**用两样本 t 检验（可检测：n_groups > 2 且选定方法名含 "t-test" → 拒绝并抛错）
2. 事后检验必须带多重比较校正（Bonferroni / Holm / Benjamini-Hochberg），并在报告里写明校正方法
3. 选定方法必须输出 `reason` 字段，引用具体的假设检验结果与矩阵条目
4. 必须输出 `alternatives_considered` 列表（列出还考虑了哪些方法、为什么不选）

### 第 4 步 · 效应量与置信区间（与检验配套）

`scripts/effect_size.py`：

| 检验 | 效应量 | CI 方法 |
|------|--------|---------|
| Student/Welch t | Cohen's d | 非中心 t 分布或 bootstrap |
| One-way ANOVA | eta² / omega² | bootstrap |
| Kruskal-Wallis | epsilon² | bootstrap |
| Mann-Whitney | rank-biserial r | bootstrap |
| Wilcoxon | matched-pairs rank-biserial | bootstrap |
| Pearson | r（已含 CI 意义） | Fisher z 变换 |
| Spearman | ρ | bootstrap |

**所有效应量必须带 CI**。bootstrap 使用固定随机种子（`--seed`，默认 `20260101`）保证可复算。

**效应量分级要带保留**：小/中/大是 Cohen 的经验阈值，必须在报告里注明"该分级为经验惯例，非绝对标准"。

### 第 5 步 · 结果解读（克制表述）

`scripts/report_stats.py` 生成的结论**必须**遵守以下表述规范：

| ❌ 禁止 | ✅ 应该 |
|--------|--------|
| "证明 X 有效" | "在 α=0.05 下拒绝原假设（p=...），数据与该效应一致" |
| "p=0.04 说明差异很大" | "p=0.04 说明在该显著性水平下拒绝原假设；差异的实际大小见效应量 d=..." |
| "无显著差异，说明两者相同" | "未能在 α=0.05 下拒绝原假设；这不等于证实无差异（可能是样本量不足）" |
| "置信区间包含 0" | "95% CI = [a, b]，包含 0，与'无方向性效应'一致"（不说"证明无效应"） |
| 只报 p 值 | p 值 + 效应量 + CI + 样本量 **四件套** |

**必须包含的段落**（即 `report.md` 的 12 节，逐节对应）：

| 节 | 内容 | 取数来源 |
|---|---|---|
| 1. 数据来源与分析口径 | 分析问题、数据文件、SHA-256、清洗前后行数 | `sources` / `data` |
| 2. 描述统计 | 数值变量 + 分组描述表（n / mean / sd / median / CI） | `descriptives.csv` |
| 3. 数据质量与清洗 | 缺失、重复、异常值、删了多少行及理由 | `evidence.cleaning_log` |
| 4. 假设检验与方法选择 | 正态性/方差齐性 p 值 + 选定检验 + 备选与不选理由 | `assumptions` / `method_selection` |
| 5. 检验结果 | 统计量、自由度、p 值、后端 | `test_result` |
| 6. 效应量 | 点估计 + 95% CI + 方向 + 分级惯例 | `effect_size` |
| 7. 事后两两比较 | 校正方法、校正前后 p、差值 CI | `posthoc` |
| 8. 结果解读 | 克制的结论、统计判断 vs 实际意义 | `interpretation` |
| 9. 剩余不确定性与人工确认 | 列成清单，含无法从数据回答的问题 | `uncertainty` |
| 10. 建议图表 | 该画什么图、为什么、适用条件（本 Skill 不生成图片） | `rendering.chart_plan` |
| 11. 复现信息 | SHA-256、版本、种子、bootstrap 次数、矩阵路径、状态 | `context` |
| 12. 自查清单 | 常见误用逐条 PASS / FAIL / N/A + 证据 | `evidence.misuse_audit` |

**数字同源强制**：`report_stats.py` 从 `assemble_result.py` 构建的同一结果对象取数，禁止独立计算。

## 异常处理

| 情况 | 处置 | 记录 |
|------|------|------|
| 样本量 < 3（任一组） | 跳过推断，只给描述统计；status=partial | uncertainty |
| 组内方差为 0 | 跳过方差齐性检验，用非参数方法 | uncertainty |
| 缺失率 > 50% | 该字段不做分析，标记 `insufficient_data` | uncertainty |
| 只有 1 个组别 | 无法做组间比较，降级为单样本描述 | uncertainty |
| 完全分离（如全 0 vs 全 1） | 非参数方法也失效，报告"无法检验" | uncertainty |
| 数据类型不符（数值列含非数值） | 尝试转换，失败则排除该列并记录 | uncertainty |
| scipy 不可用 | 用纯 Python 替代实现（statkit.py 内置），逐条记录替代方法与精度影响 | uncertainty |
| 多组但事后检验样本量不足 | 只做整体检验，不做两两，记录 | uncertainty |
| 数据文件不存在（`case.json` 声明的输入） | status=failed，写明缺哪个文件、查过哪些目录；**不回退其他文件**；result.json 仍写出，进程 exit 2 | result.json 的 `evidence.error` + uncertainty |
| `--case` 指定路径不存在（文件名打错） | 同上直接失败，**不扫描该目录** | 同上 |
| `case.json` 声明的是待生成的输出文件（如 `result.csv`） | 不视为错误，只记一条 uncertainty（交付物本来就该由本次运行生成） | uncertainty |

## 自查清单

- [ ] 先做了正态性 + 方差齐性检验，再选方法
- [ ] ≥3 组未使用两样本 t 检验
- [ ] 事后检验带多重比较校正
- [ ] 每个检验都配了对应的效应量，且带 CI
- [ ] 结论措辞克制（未出现"证明""证实"）
- [ ] p 值 + 效应量 + CI + 样本量 四件套齐全
- [ ] 报告数字与 result.json / descriptives.csv 一致
- [ ] 所有降级与跳过都写进 uncertainty
- [ ] bootstrap 用了固定种子（可复算）
- [ ] 包内无二进制 / 无 `__pycache__`

## 依赖与版本

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | 3.10+ | 运行环境 |
| numpy | ≥1.23（验证于 2.3.5） | 数值计算 |
| pandas | ≥1.5（验证于 3.0.1） | 表格处理 |
| scipy | ≥1.9（**可选**） | 精确统计检验；缺失时自动降级为纯 Python 实现 |

`statkit.py` 内置完整的纯 Python 统计核（t 分布/F 分布 CDF 用 `math.lgamma` + 正则化不完全贝塔函数实现，秩和检验自实现），**无 scipy 也能跑**，只是精度略降并会在 uncertainty 中标注。

## 适用范围与限制

**适用**：
- 独立组比较（2 组 / 多组）
- 配对设计（前后测、配对样本）
- 相关分析（Pearson / Spearman）
- 样本量每组 ≥3，建议 ≥10

**不适用**：
- 混合效应模型、重复测量 ANOVA（多时间点）
- 生存分析
- 多元回归、协方差分析（ANCOVA）
- 机器学习 / 预测建模
- 贝叶斯统计

**已知限制**：
- 只支持单因素设计（一个分组变量）
- 无 scipy 时检验精度下降（尤其小样本）
- bootstrap CI 依赖重抽样次数（默认 2000，可通过 `--n-boot` 调整）
- 不处理复杂抽样设计（加权、分层、聚类）
- 独立性无法从数据检验，**必须由采集设计保证**——本 Skill 会假设独立并在报告中明示该假设
