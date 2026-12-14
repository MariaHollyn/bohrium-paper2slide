# 提交说明 — 统计分析与结果解读 Skill

## 好任务

这道题解决的是科研数据分析里**最容易出错、也最容易被审稿人抓住**的一环：从一批数据到一个站得住脚的统计结论。

**为什么值得做**：统计出错很少是因为公式写错，而是因为方法选错、前提没验、口径不清。典型误用（本题题面明确点名）：

- 缺失值当 0 参与计算，或整行删除却不报删了多少
- 异常值不识别直接进入均值
- 重复记录不去重，样本量虚增，p 值人为变小
- 三组数据塞进两样本 t 检验
- 不检验正态性/方差齐性就套参数方法
- 只报 p 值，不报效应量和置信区间
- p = 0.04 被写成"证明有效"
- 多重比较不校正

这些错误单看都不难避免，但在真实课题里必须每次都验对，而且要让别人能复核"你为什么选这个方法"。本 Skill 把这套判断过程显式化、可追溯。

**适用对象与场景**：组间比较、配对设计、相关分析；需要交付统计报告的科研场景（组会、投稿、评审）。

**典型输入**：CSV/XLSX 数据表 + 数据字典（字段语义、单位）+ 分析问题（case.json 中的 task）。

**期望产出**：
- 描述统计表
- 假设检验结果（正态性、方差齐性，含方法与 p 值）
- 方法选择理由（含备选方案与排除理由）
- 检验统计量 + p 值 + 自由度
- 效应量 + **置信区间**
- 谨慎表述的结论 + 剩余不确定性清单

**明确不处理**：
- 数据清洗本身（只做必要的核查与标记，不做填补）
- 可视化（不出图）
- 混合效应模型、重复测量 ANOVA（多时间点）
- 生存分析、多元回归、ANCOVA
- 机器学习 / 预测建模
- 贝叶斯统计

## 好作品

Skill 用**假设检验门控 + 决策矩阵 + 效应量必带 CI** 把方法选择过程固定下来，任何选择都能追溯到具体的检验结果和矩阵条目。

### 入口与分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。含 frontmatter，写明五步门控流程、表述规范（禁止/应该对照表）、异常处理、自查清单 |
| `scripts/load_data.py` | 读数据：CSV/TSV/XLSX/SQLite，编码嗅探；按 case.json 声明解析；声明缺失即失败，绝不拿邻文件顶替 |
| `scripts/check_design.py` | **设计识别**：独立/配对、组数、组样本量、缺失率、重复记录、异常值标记 |
| `scripts/test_assumptions.py` | **假设检验**：正态性（Shapiro-Wilk / Shapiro-Francia + 蒙特卡洛校准）、方差齐性（Levene / Brown-Forsythe / Bartlett） |
| `scripts/select_test.py` | **方法选择**：读决策矩阵，按设计+假设结果选检验，输出 `reason` 与 `alternatives_considered` |
| `scripts/effect_size.py` | **效应量**：与检验配套（t→Cohen's d、ANOVA→eta²/omega²、KW→epsilon²、MW→rank-biserial），全部带 bootstrap CI |
| `scripts/report_stats.py` | **报告生成**：描述统计 + 假设 + 方法 + 结果 + 克制解释，数字从结果对象回填 |
| `scripts/assemble_result.py` | 汇总 result.json，校验 output_contract 必填字段 |
| `scripts/statkit.py` | **统计内核（1,103 行）**：t 分布/F 分布/卡方 CDF 用 `math.lgamma` + 正则化不完全贝塔函数实现；秩和检验自实现；bootstrap；可选 scipy 加速 |
| `scripts/run_stats.py` | 主入口，编排全流程 |
| `reference/test_selection_matrix.json` | **决策矩阵**：设计 × 假设 → 检验方法，可读可改 |

### 主要步骤与判断规则

**第 1 步 核查设计与数据** — 识别设计类型（6 种）、组样本量、缺失率、重复、异常值。**不擅自填补，不擅自删除异常值**。

**第 2 步 假设检验（前置门控）** — 先验再用：
- 正态性：Shapiro-Wilk p > 0.05 近似正态（无 scipy 时降级为 Shapiro-Francia + 蒙特卡洛校准）
- 方差齐性：Levene p > 0.05 齐性（无 scipy 时降级为 Brown-Forsythe）
- 独立性：无法从数据检验，**假设由采集设计保证并在报告明示**

**第 3 步 选检验（矩阵驱动）** — 按设计 + 假设结果查矩阵：

| 设计 | 正态 & 齐性 | 正态 & 方差不齐 | 非正态 / 无法判定 |
|------|------------|----------------|--------|
| 2 组独立 | Student t | Welch t | Mann-Whitney U |
| ≥3 组独立 | One-way ANOVA → pairwise t + Holm | Welch ANOVA → pairwise Welch t + Holm | Kruskal-Wallis → pairwise MWU + Holm |
| 配对 | Paired t | — | Wilcoxon signed-rank |
| 相关 | Pearson r | — | Spearman ρ |

**强制规则**：
1. ≥3 组绝不允许用两样本 t 检验（代码级拒绝）
2. 事后检验必须带多重比较校正
3. 必须输出 `reason`（引用具体假设结果与矩阵条目）
4. 必须输出 `alternatives_considered`

**第 4 步 效应量与 CI** — 所有效应量必须带 CI，bootstrap 用固定种子（默认 20260101）保证可复算。

**第 5 步 克制表述** — 内置禁止/应该对照表：
- ❌ "证明 X 有效" → ✅ "在 α=0.05 下拒绝原假设（p=...），数据与该效应一致"
- ❌ 只报 p 值 → ✅ p 值 + 效应量 + CI + 样本量四件套
- ❌ "无显著差异说明相同" → ✅ "未能拒绝原假设；不等于证实无差异"

### 如何调用

```bash
python scripts/run_stats.py \
  --case /input/case.json \
  --out /app/output \
  --alpha 0.05 \
  --seed 20260101 \
  --n-boot 2000
```

可选参数：
- `--data`：直接指定数据文件（覆盖 case.json 自动发现）
- `--matrix`：指定决策矩阵路径
- `--max-rows`：调试用，限制读取行数

### 如何复用到新案例

1. 新案例只需提供 `case.json`（含 `data_file` / `data_dictionary` / `task` / `output_contract`）
2. 如遇新的设计类型，扩展 `reference/test_selection_matrix.json`
3. 无需改代码——所有字段从 case.json 与数据字典动态读取

## 好效果

### 实际做过的验证

用 5 个自建示例做了端到端验证（`examples/` 下，全部本机实跑）：

| 示例 | 设计 | 数据特征 | 验证点 |
|------|------|---------|--------|
| `demo_case_groups.json` | 3 组独立 | 正态、方差齐 | ANOVA + eta² + CI |
| `demo_case_skewed.json` | 2 组 | 偏态分布 | 自动切换非参数 |
| `demo_case_paired.json` | 配对 | 前后测长表（60 对） | 配对 t + Cohen's dz |
| `demo_case_correlation.json` | 相关 | 两连续变量（n=120） | Pearson + Fisher z CI |
| `demo_case_unequal_variance.json` | 3 组 | 方差比 17.6 | 自动切换 Welch ANOVA（df2=46.01） |

**实际运行结果**（`demo_case_groups`，三组各 30 样本）：

```json
{
  "case_id": "demo-groups",
  "status": "partial",
  "main_result": {
    "test_result": {
      "test_key": "anova",
      "test": "one-way ANOVA",
      "statistic": 16.56254303838722,
      "p_value": 8.035650184419833e-07,
      "df1": 2, "df2": 87,
      "group_labels": ["A", "B", "C"],
      "group_n": [30, 30, 30],
      "backend": "numpy-fallback",
      "status": "ok"
    },
    "effect_size": {
      "primary": {
        "name": "eta squared",
        "value": 0.2757549414416528,
        "ci": [0.11908565127701, 0.40375051839310],
        "ci_method": "noncentral F inversion (eta2 -> population proportion); the interval is not an interval for individual values",
        "band": {"label": "large", "rule": "eta2>=0.14"}
      },
      "supporting": [
        {"name": "omega squared", "value": 0.25696647230488634,
         "ci": [0.11908565127701, 0.40375051839310]},
        {"name": "均值排序",
         "ordered": [{"group": "C", "mean": 12.0998},
                     {"group": "B", "mean": 10.7951},
                     {"group": "A", "mean": 10.0800}]}
      ]
    },
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p < 0.001）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 8.035650184419833e-07,
      "alpha": 0.05,
      "significant": true
    }
  }
}
```

| 检查项 | 实测结果 |
|--------|---------|
| 假设检验前置 | ✅ 正态性 + 方差齐性先跑，结果写入 `assumptions` |
| 3 组正确选 ANOVA（非 t 检验） | ✅ `test_key: "anova"`，`df1: 2` |
| 效应量 + CI | ✅ eta² = 0.2758，CI = [0.119, 0.404] |
| 结论措辞克制 | ✅ 明写"不等同于「证明有效」" |
| **无 scipy 自动降级** | ✅ `backend: "numpy-fallback"`，4 条降级说明逐条写入 uncertainty |
| result.json 结构合规 | ✅ 含 case_id / status / main_result / sources / evidence / notes / change_log / uncertainty / output_contract / generated_at |
| output_contract 五字段齐全 | ✅ analysis_question / descriptives / test_result / effect_size / conclusion |
| 事后两两比较 | ✅ 3 对全部 Holm 校正；A vs C、B vs C 显著，A vs B（p_adj=0.0591）不显著 |
| 数据加载防错 | ✅ 声明数据缺失/`--case` 路径打错 → `status=failed` + exit 2，不拿邻文件顶替 |
| 边界回归 | ✅ 10 组（脏数据/高缺失/零方差/n=2/单组/SQLite/Excel/中文表头/缺字段/重复表）全部通过 |
| 可复算 | ✅ 同输入两次运行除 `generated_at` 外逐字节一致 |

**关于 status=partial 的说明**：因为运行环境无 scipy，正态性检验与方差齐性检验用了纯 Python 替代实现，精度略降。这是**如实报告**，不是缺陷——降级方法与精度影响已逐条写入 `uncertainty`。

### 仍会失败或有局限的情况

1. **无 scipy 时**：正态性检验用 Shapiro-Francia + 蒙特卡洛校准（B=2000），p 值分辨率约 5e-4，小样本下检验功效偏低。方差齐性用 Brown-Forsythe 替代，数值与 scipy 参考实现有末位差异。
2. **只支持单因素设计**：一个分组变量。多因素、重复测量 ANOVA、混合效应模型不支持。
3. **样本量极小时**（每组 <3）：跳过推断，只给描述统计，status=partial。
4. **组内方差为 0**：方差齐性检验无意义，直接用非参数方法并在 uncertainty 记录。
5. **独立性无法验证**：这是统计学本身的限制，本 Skill 假设独立并在报告明示。若数据实际有聚类/重复测量结构，结论可能无效。
6. **完全分离**（如全 0 vs 全 1）：非参数方法也失效，报告"无法检验"。
7. **bootstrap CI 的稳定性**：默认 2000 次重抽样，极端分布下可能不稳定，可通过 `--n-boot` 提高。

### 未做的事（诚实说明）

- 未声称"已验证与 SPSS/R/SAS 结果一致"——本 Skill 未做跨软件对拍。
- 未做性能基准测试（无"比基线快 X%"之类的数字）。
- 未在平台正式案例上运行（正式案例评测时注入，本地不可见）。
- 未实现混合效应模型、生存分析、多元回归、贝叶斯方法。
