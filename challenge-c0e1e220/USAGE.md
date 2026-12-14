# 使用说明 — 统计分析与结果解读

## 环境要求

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| numpy | ≥1.23（验证于 2.3.5） | 是 | 数值计算 |
| pandas | ≥1.5（验证于 3.0.1） | 是 | 表格处理 |
| scipy | ≥1.9 | **否** | 精确统计检验；缺失时自动降级为纯 Python 实现 |

安装：

```bash
pip install -r requirements.txt
```

**关于 scipy**：本 Skill 完全可以在无 scipy 的环境运行。`scripts/statkit.py`（1238 行）内置完整的纯 Python 统计核，包括：
- t 分布 / F 分布 / 卡方分布 CDF（用 `math.lgamma` + 正则化不完全贝塔函数实现）
- Shapiro-Francia 正态性检验（含蒙特卡洛零分布校准）
- Brown-Forsythe 方差齐性检验
- 秩和检验（Mann-Whitney U、Kruskal-Wallis、Wilcoxon）
- bootstrap 置信区间

无 scipy 时，所有降级都会逐条写入 `result.json` 的 `uncertainty`，并标注精度影响。

## 快速开始

```bash
python scripts/run_stats.py \
  --case /input/case.json \
  --out /app/output
```

### 参数说明

| 参数 | 必需 | 默认 | 说明 |
|------|------|------|------|
| `--case` | 是 | `/input/case.json` | 案例配置文件路径 |
| `--out` | 是 | `/app/output` | 结果输出目录 |
| `--data` | 否 | — | 直接指定数据文件（覆盖 case.json 的自动发现） |
| `--alpha` | 否 | 0.05 | 显著性水平 |
| `--seed` | 否 | 20260101 | bootstrap 随机种子（固定以保证可复算） |
| `--n-boot` | 否 | 2000 | bootstrap 重抽样次数 |
| `--matrix` | 否 | 内置 | 检验选择矩阵 JSON 路径 |
| `--max-rows` | 否 | 无限制 | 最大读取行数（调试用） |

### 子脚本单独调用

每个阶段也可单独运行（便于调试或部分重跑）：

```bash
# 只做设计核查
python scripts/check_design.py --case /input/case.json --out /app/output

# 只做假设检验
python scripts/test_assumptions.py --case /input/case.json --out /app/output

# 只选检验并执行
python scripts/select_test.py --case /input/case.json --out /app/output

# 只算效应量
python scripts/effect_size.py --case /input/case.json --out /app/output

# 只生成报告
python scripts/report_stats.py --case /input/case.json --out /app/output
```

## 输入格式

### case.json 结构

```json
{
  "case_id": "case-001",
  "task": "比较三个实验组之间的 response 差异，给出描述统计、检验、效应量和置信区间。",
  "data_file": "data.csv",
  "data_dictionary": {
    "response": {"description": "响应值", "unit": "a.u.", "range": [0, 100]},
    "group": {"description": "实验组别"}
  },
  "output_contract": {
    "required_fields": [
      "analysis_question", "descriptives", "test_result", "effect_size", "conclusion"
    ]
  }
}
```

**字段说明**：

| 字段 | 必需 | 说明 |
|------|------|------|
| `case_id` | 强烈建议 | 原样写入 result.json。缺失时用 `"unknown"` + uncertainty |
| `data_file` / `data_files` | 是 | 数据文件路径（相对 case.json 或绝对） |
| `data_dictionary` | 否 | 字段语义、单位、允许范围。缺失时从数据推断并记录 |
| `task` / `question` | 否 | 分析问题描述。缺失时从列名推断并记录 |
| `output_contract` | 否 | 结果契约。缺失时输出完整默认结构 |

### 数据形态要求

数据必须是**长表**（tidy）格式：

```
subject_id,group,response,batch
S000,A,10.114,lab2
S001,A,11.500,lab2
S002,B,12.310,lab1
```

支持的设计：

| 数据形态 | 自动判定 | 示例 |
|---------|---------|------|
| 分类列（2 级）+ 数值列 | 独立两组 | `group, response` |
| 分类列（≥3 级）+ 数值列 | 独立多组 | `group, response` |
| subject_id + 前后测两列 | 配对 | `subject_id, pre, post` |
| subject_id + condition + 数值（长表） | 配对长表 | `subject_id, condition, response` |
| 两数值列，无分组 | 相关 | `x, y` |
| 一数值列 | 单样本 | `response` |

## 输出说明

```
/app/output/
  result.json            ← 结构化结果（必交）
  report.md              ← 人读报告（12 节 Markdown）
  descriptives.csv       ← 描述统计表
  analysis_cleaned.csv   ← 参与分析的清洗后数据
  analysis_log.json      ← 分析日志（每步做了什么、为什么）
```

### result.json 结构

以下字段骨架取自 `demo_case_groups` 的**真实输出**（长数组与重复项省略）：

```json
{
  "case_id": "demo-groups",
  "status": "ok|partial|failed",
  "main_result": {
    "analysis_question": {
      "task_kind": "group_comparison", "design_type": "multi_group_independent",
      "outcome_column": "response", "group_column": "group",
      "predictor_column": null, "n_groups": 3
    },
    "data": {
      "case_id": "demo-groups", "data_path": "…/demo_groups_normal.csv",
      "data_sha256": "e4156d…", "source_kind": "csv",
      "rows_raw": 90, "columns_raw": 4, "analysis_rows": 90,
      "rows_dropped": 0, "analysis_variables": ["group", "response"]
    },
    "descriptives": [{"variable": "response", "unit": "a.u.", "n": 90,
                      "mean": 10.9917, "mean_ci_95": [10.6563, 11.3270],
                      "sd": 1.6013, "median": 11.0845, "iqr": 2.1078,
                      "skewness": -0.1302, "excess_kurtosis": -0.5213, "…": "…"}],
    "group_descriptives": {"outcome": "response", "group_column": "group",
                           "levels": ["A", "B", "C"],
                           "groups": [{"level": "A", "n": 30, "mean": 10.0800,
                                       "mean_ci_95": [9.5051, 10.6550],
                                       "sd": 1.5397, "…": "…"}]},
    "categorical_frequencies": [{"variable": "group", "n_levels": 3, "counts": {"A": 30, "…": "…"}}],
    "assumptions": {
      "alpha": 0.05, "normality_ok": true, "equal_variance_ok": true, "min_group_n": 30,
      "checks": [{"check": "within-group normality", "passed": true, "method": "…"},
                 {"check": "homogeneity of variance", "passed": true, "method": "…"}],
      "per_group_normality": {"A": {"n": 30,
                                    "test": {"test": "Shapiro-Francia (simulated p)",
                                             "statistic": 0.99, "p_value": 0.94},
                                    "skewness": 0.02, "normal_at_alpha": true}},
      "variance": {"levene_brown_forsythe": {"statistic": 0.20, "p_value": 0.90},
                   "bartlett_sensitivity": {"…": "…"},
                   "variance_ratio": {"ratio": 1.06, "min_variance": 1.40, "max_variance": 1.49},
                   "equal_variance_ok": true},
      "paired_normality": null,
      "issues": []
    },
    "method_selection": {
      "matrix_version": "1.0", "test_key": "anova", "test_label": "one-way ANOVA",
      "family": "parametric", "rationale": ["…"], "rule_index": 0,
      "alternatives": [{"test_key": "kruskal", "label": "Kruskal-Wallis 检验",
                        "why_not": "normality_ok（要求 True，实际 True）；…"}],
      "posthoc": {"needed": true, "method": "pairwise_t_holm", "correction": "holm", "n_pairs": 3}
    },
    "test_result": {
      "test": "one-way ANOVA", "statistic": 16.56, "p_value": 8.04e-07,
      "df1": 2, "df2": 87, "n_total": 90, "group_labels": ["A", "B", "C"],
      "group_n": [30, 30, 30], "backend": "numpy-fallback", "status": "ok"
    },
    "effect_size": {
      "primary": {"name": "eta squared", "value": 0.2758,
                  "ci": [0.1191, 0.4038], "ci_method": "noncentral F inversion …",
                  "direction": "proportion of total variability attributable to group",
                  "band": {"label": "large", "rule": "eta2>=0.14"}},
      "supporting": [{"name": "omega squared", "value": 0.2570, "ci": ["…"]},
                     {"name": "均值排序", "ordered": [{"group": "C", "mean": 12.10}]}],
      "notes": ["…"]
    },
    "posthoc": {"performed": true, "method": "pairwise_t_holm", "correction": "holm",
                "family_size": 3, "alpha": 0.05, "n_pairs": 3, "n_significant": 2,
                "pairs": [{"group_a": "A", "group_b": "B", "n_a": 30, "n_b": 30,
                           "test": "Student t (pooled)", "statistic": -1.9254,
                           "p_value_raw": 0.0591, "p_value_adjusted": 0.0591,
                           "effect_name": "Cohen's d", "effect_value": -0.4971,
                           "significant_after_correction": false}]},
    "interpretation": {"statements": ["…"], "statistical_vs_practical": ["…"],
                       "not_applicable": ["…"], "needs_human_confirmation": ["…"]},
    "sensitivity": {"seed": 20260101, "n_boot": 2000,
                    "without_deduplication": {"…": "…"}, "without_outliers": {"…": "…"}},
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p < 0.001）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 8.04e-07, "alpha": 0.05, "significant": true,
      "effect": {"name": "eta squared", "value": 0.2758, "ci": ["…"], "band": "large"},
      "outcome_column": "response"
    }
  },
  "sources": [{"kind": "data", "ref": "…/demo_groups_normal.csv",
               "locator": {"sha256": "e4156d…", "rows": 90, "columns": 4}},
              {"kind": "decision_matrix", "ref": "…/test_selection_matrix.json"},
              {"kind": "code", "ref": "scripts/run_stats.py"}],
  "evidence": {"cleaning_log": ["…"], "quality_audit": {"…": "…"},
               "assumption_tests": {"…": "…"}, "planned_effects": ["…"],
               "seeds": {"bootstrap": 20260101, "bootstrap_resamples": 2000},
               "backend": {"…": "…"}, "misuse_audit": ["…"], "artifacts": ["…"]},
  "rendering": {"status": "not_requested", "backend": "none",
                "chart_plan": [{"figure": "箱线图（每组一箱，叠加原始散点）",
                                "why": "…", "applicable_when": "…",
                                "status": "recommended", "generated": false}]},
  "notes": ["…"],
  "change_log": ["…"],
  "uncertainty": ["…"],
  "output_contract": {"declared": true, "coverage": 1.0,
                      "fields": {"analysis_question": {"…": "…"}},
                      "missing_fields": []},
  "generated_at": "2026-12-14T12:34:56+00:00"
}
```

`status` 语义：
- `ok`：全部完成，无降级
- `partial`：主体完成但有降级（如无 scipy 时的替代实现），`uncertainty` 中逐条说明
- `failed`：无法完成（如数据文件不存在）；此时 `result.json` **仍然写出**（含 `case_id`、
  `status: failed`、`evidence.error` 与 uncertainty），进程以 exit code 2 退出，
  便于调用方区分"跑失败了"与"脚本崩了"

## 验证记录（实际运行）

以下结果全部来自真实运行（Python 3.12.14 / numpy 2.3.5 / pandas 3.0.1，**无 scipy**），
不是设计意图的描述。复算方式：`python scripts/run_stats.py --case <case.json> --out <dir>`。

### 1. 示例清单（`examples/`）

| 文件 | 设计 | 特征 | 实测走向 |
|------|------|------|---------|
| `demo_case_groups.json` + `demo_groups_normal.csv` | 3 组独立（各 30） | 正态、方差齐 | one-way ANOVA + eta² + CI |
| `demo_case_skewed.json` + `demo_two_skewed.csv` | 2 组独立（各 40） | 指数分布右偏 | Mann-Whitney U + rank-biserial |
| `demo_case_unequal_variance.json` + `demo_unequal_variance.csv` | 3 组（各 30） | SD ≈ 1.21 / 2.89 / 5.09（方差比 17.6） | Welch ANOVA + eta² |
| `demo_case_paired.json` + `demo_paired_long.csv` | 配对长表（60 对） | 前后测 | paired t + Cohen's dz |
| `demo_case_correlation.json` + `demo_correlation.csv` | 相关（n = 120） | 两连续变量 | Pearson r + Fisher z CI |

### 2. 五条路径的实测输出

| 用例 | design_type | 检验 | 统计量 | p | 效应量 [95% CI] | 事后 |
|---|---|---|---|---|---|---|
| groups | multi_group_independent | one-way ANOVA | F = 16.5625 | 8.04e-07 | η² = 0.2758 [0.1191, 0.4038] | pairwise t + Holm（3 对） |
| skewed | two_groups_independent | Mann-Whitney U | —（U 检验） | 4.89e-05 | rank-biserial = −0.5275 [−0.7175, −0.3037] | 不适用 |
| unequal | multi_group_independent | Welch ANOVA | F = 7.0029 | 0.00221 | η² = 0.1120 [0.0381, 0.4006] | pairwise Welch + Holm（3 对） |
| paired | paired_two_conditions | paired t | t = 3.3750 | 0.00131 | dz = 0.4357 [0.1709, 0.7005] | 不适用 |
| correlation | correlation | Pearson r | r = 0.9153 | 2.02e-48 | r = 0.9153 [0.8805, 0.9403] | 不适用 |

关键行为已核实：

- 偏态数据**自动切到非参数**，不需要人工干预（skewed 用例：组内正态性拒绝 → 矩阵选中 MWU）。
- 方差悬殊数据**自动切到 Welch**，而不是普通 ANOVA（unequal 用例）。
- 三组设计**没有**走 t 检验；事后两两比较全部带 Holm 校正，raw p 与 adjusted p 同时保留。
- 每个检验都有配套效应量且带区间；区间方法随检验不同（非中心 F 反演 / bootstrap / Fisher z）。
- 配对结构经"重复 id + 两水平"识别（`demo_paired_long.csv` 每个 subject 两行），未声明的疑似配对会被降级为独立并在 uncertainty 提示。

### 3. 边界与异常输入的实测（10 组回归用例，全部通过）

| 输入 | 结果 |
|---|---|
| 1030 行含 25 组完全重复行 + 20% 缺失 + 8 个极端异常值 | 检出 25 行重复并去重（`cleaning_log` 记录行数）、标记 2 个变量异常值、相关分析跑通、敏感性分析给出"去重/剔异常值后"对照 |
| 缺失率 60% 的两组数据 | 整行删除后 `status=partial`，uncertainty 明写"删除 67.5% 行，剩余样本可能不代表原总体" |
| 一组方差为 0 | 不崩溃；跳过方差齐性、走 Kruskal-Wallis，`status=partial` 并说明 |
| 每组仅 2 例 | 不崩溃；`status=partial`，uncertainty 写"最小组样本量 n=2（<5）" |
| 只有一列数值（单组） | 降级为 `descriptive_only`，`status=partial`，报告仍生成 |
| SQLite（两张表，任务文本指名单张） | 按表名 hint 选中 `iris_measurements`，识别 3 组并跑通检验 |
| Excel（.xlsx） | 读入并识别 2 组 |
| GBK 编码 + 中文表头 + "NA" 缺失 token | 正确解码、识别 `分组/测量值`、2 组 |
| `output_contract` 含不存在的字段 | 该字段置 `null` + uncertainty 记录，**不编造**；已知字段覆盖率 1.0 |
| 全表只有 2 种取值且大量重复 | 不崩溃，去重/零方差处置均写入结果 |
| `case.json` 声明 `data_file` 但该文件不存在，同目录另有无关 csv | **硬失败**（exit 2，`status=failed`），不拿邻文件顶替 |
| `--case` 指向不存在的路径（如文件名打错） | **硬失败**，不回退目录扫描，避免分析错对象 |

### 4. 打包自检（`scripts/selfcheck.py`）

```
PASS SKILL.md frontmatter   name='scientific-statistics' description_len=449
PASS 必需文件齐全             共 18 个必需文件
PASS 仅文本文件/无二进制        已扫描 30 个文件
PASS 无 __pycache__           []
PASS 文件数量 ≤ 50            实际 30
PASS 单文件 ≤ 500KB           []
PASS 总体积 ≤ 2MB            实际 352.9 KB
PASS GITHUB_URL.txt 格式      https://github.com/MariaHollyn/bohrium-paper2slide/tree/main/challenge-c0e1e220
PASS 脚本无遗留占位标记          []
PASS demo 冒烟测试            exit=0 status=partial test=Mann-Whitney U p=4.89e-05
------------------------------------------------------------------
10/10 PASS，0 FAIL，0 WARN
```

### 5. 实际产物（demo_case_groups）

```
groups/
  analysis_cleaned.csv    1,794 B   清洗后进入分析的数据
  analysis_log.json      14,917 B   每一步删除/选择/检验的结构化日志
  descriptives.csv          416 B   描述统计表
  report.md              11,063 B   12 节 Markdown 报告
  result.json            33,547 B   机器可读结果（11 个顶层字段）
```

### 6. 可复算性实测

同一份输入、同一参数连续跑两次，除 `generated_at` 时间戳外 `result.json` **逐字节一致**
（`json.dumps(sort_keys=True)` 比较为 `True`），p 值与效应量区间完全相同：
bootstrap 与蒙特卡洛降级均使用固定种子（`--seed`，默认 20260101）。

### 7. 关于"图表选择"

目标运行环境无 matplotlib，提交包也只收文本文件，因此本 Skill **不生成图片**。为避免"题目要求图表、
答案却没有"的空缺，报告第 10 节与 `result.json.rendering.chart_plan` 给出**选图依据**：
每种设计的推荐图、选它的理由、适用条件，并注明数值取自哪一节（防图数不一致）。
这是显式的口径说明，不是把图片伪装成文本。

### 8. 需如实说明的降级

本机无 scipy，所有用例 `status=partial`，`uncertainty` 逐条记录：
正态性用 Shapiro-Francia W' + 2000 次固定种子蒙特卡洛校准（n>200 时用 D'Agostino-Pearson）；
方差齐性用 Brown-Forsythe 版 Levene；Bartlett 按公式手算。
这是如实报告环境能力，不是结果失效——方法替代与精度影响均已写明。

## 自查方法

```bash
# 1. result.json 合法
python -c "import json; json.load(open('out/result.json'))"

# 2. 确认做了假设检验（不是直接套检验）
python -c "
import json
r = json.load(open('out/result.json'))
a = r['main_result'].get('assumptions')
assert a, '缺少 assumptions：未做假设检验！'
assert a.get('checks'), '缺少假设检验项目'
assert a.get('per_group_normality') or a.get('paired_normality') or a.get('variance'), \
    '缺少正态性/方差齐性结果'
print('假设检验 OK:', [c['check'] for c in a['checks']])
"

# 3. 确认 ≥3 组没用两样本 t 检验
python -c "
import json
r = json.load(open('out/result.json'))
q = r['main_result']['analysis_question']
t = r['main_result']['test_result']['test']
if (q.get('n_groups') or 0) >= 3:
    bad = ('student' in t.lower()) or ('welch t' in t.lower())
    assert not bad, f\"{q['n_groups']} 组用了 {t}！\"
print('方法选择 OK:', t)
"

# 4. 确认效应量带 CI
python -c "
import json
r = json.load(open('out/result.json'))
e = (r['main_result'].get('effect_size') or {}).get('primary')
assert e and e.get('value') is not None, '缺少效应量'
assert e.get('ci'), '效应量缺少置信区间'
print('效应量 CI OK:', e['name'], e['value'], e['ci'])
"

# 5. 确认结论不含禁止措辞，且 p 值与效应量同时存在
#    （允许"不等同于『证明有效』"这类否定式警示，只拦截把 p 值当作"已证明"的断言）
python -c "
import json
r = json.load(open('out/result.json'))
mr = r['main_result']
s = mr['conclusion']['statement']
for bad in ['证明', '证实']:
    if bad in s:
        idx = s.index(bad)
        negated = any(w in s[max(0, idx - 12):idx]
                      for w in ['不等同', '不能', '并非', '不代表', '不意味'])
        assert negated, f'结论把 p 值当作断言「{bad}」: {s}'
assert mr['test_result'].get('p_value') is not None
assert (mr.get('effect_size') or {}).get('primary', {}).get('ci')
print('结论措辞 OK；p 值 + 效应量 + CI 齐备')
"

# 6. 产物完整性（五件套）
python -c "
import os
for f in ['result.json','report.md','analysis_cleaned.csv','descriptives.csv','analysis_log.json']:
    assert os.path.isfile(os.path.join('out', f)), '缺少 ' + f
print('产物齐全')
"

# 7. 打包自检（含 demo 冒烟测试）
python scripts/selfcheck.py --smoke
```

## 常见问题

**Q: 为什么 status 是 partial？**
A: 检查 `uncertainty` 数组。最常见原因是运行环境无 scipy，正态性与方差齐性检验用了纯 Python 替代。这是降级而非失败——结果仍然有效，精度影响已说明。

**Q: 我的数据是三组，为什么没做 t 检验？**
A: 三组及以上**不允许**用两样本 t 检验（会大幅增加 I 类错误）。本 Skill 会自动选 ANOVA 或 Kruskal-Wallis，并做事后检验 + 多重比较校正。

**Q: 效应量分级（small/medium/large）是绝对标准吗？**
A: 不是。Cohen 的 0.2/0.5/0.8 是经验惯例，依赖研究领域。报告里已注明这一点。

**Q: 独立性怎么保证？**
A: 无法从数据检验。本 Skill 假设样本独立（由采集设计保证）并在报告中明示。如果数据有聚类/重复测量结构，结论可能无效——需要换用混合效应模型（本 Skill 不支持）。

**Q: 怎么加新的设计类型？**
A: 编辑 `reference/test_selection_matrix.json`，添加新的 `design + assumptions → test` 条目。`select_test.py` 会按矩阵查找。

**Q: bootstrap 结果不稳定怎么办？**
A: 提高 `--n-boot`（如 5000 或 10000），或检查数据中是否有极端离群值。种子固定为 `--seed`，同一数据同一参数结果可复算。

**Q: 支持哪些多重比较校正？**
A: 内置三种（`statkit.adjust_pvalues`）：Holm（默认）、Bonferroni、Benjamini-Hochberg(FDR)。
事后两两比较的实现是 pairwise t（参数路径）/ pairwise Welch t / pairwise Mann-Whitney（非参数路径），
统一套 Holm 校正，输出 raw p 与 adjusted p 两列。改矩阵里的 `posthoc` 字段即可换路径。

## 适用范围与限制

**适用**：
- 独立组比较（2 组 / 多组）
- 配对设计（前后测、配对样本）
- 相关分析（Pearson / Spearman）
- 每组样本量 ≥3（建议 ≥10）

**不适用**：
- 混合效应模型、重复测量 ANOVA（多时间点）
- 生存分析
- 多元回归、协方差分析（ANCOVA）
- 机器学习 / 预测建模
- 贝叶斯统计

**已知限制**：
- 只支持单因素设计（一个分组变量）
- 无 scipy 时检验精度下降（尤其小样本）
- bootstrap CI 依赖重抽样次数
- 不处理复杂抽样设计（加权、分层、聚类）
- 独立性必须由采集设计保证，本 Skill 无法验证
