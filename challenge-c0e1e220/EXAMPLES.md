# 示例 — 统计分析与结果解读

> 本文件的**数据**均为合成示例（`examples/*.csv` 由固定随机种子生成，可复跑），
> 其中的**输出数字全部来自本机真实运行**上面这些示例数据的实际结果（不是手写估计）。
>
> ⚠️ 它们**不是平台的正式案例结果**：正式案例由平台在评测时注入，本地不可见。

## 示例 1：三组独立比较（正态、方差齐）

### 输入数据 `examples/demo_groups_normal.csv`

```csv
subject_id,group,response,batch
S000,A,10.114,lab2
S001,A,11.500,lab2
S002,A,9.689,lab1
S003,A,9.686,lab2
S004,A,9.948,lab2
...（A/B/C 各 30 行）
```

### 案例配置 `examples/demo_case_groups.json`

```json
{
  "case_id": "demo-groups",
  "task": "比较三个实验组（A/B/C）之间的 response 差异，给出描述统计、检验、效应量和置信区间，并解释结果。",
  "data_file": "demo_groups_normal.csv",
  "data_dictionary": {
    "response": {"description": "响应值（合成示例）", "unit": "a.u."},
    "group": {"description": "实验组别"}
  },
  "output_contract": {
    "required_fields": ["analysis_question", "descriptives", "test_result", "effect_size", "conclusion"]
  }
}
```

### 调用

```bash
python scripts/run_stats.py \
  --case examples/demo_case_groups.json \
  --out _testout/groups
```

### 实际输出（示例，非正式案例结果）

`result.json`（节选）：

```json
{
  "case_id": "demo-groups",
  "status": "partial",
  "main_result": {
    "analysis_question": {
      "task_kind": "group_comparison",
      "design_type": "multi_group_independent",
      "outcome_column": "response",
      "group_column": "group",
      "predictor_column": null,
      "n_groups": 3
    },
    "assumptions": {
      "alpha": 0.05,
      "normality_ok": true,
      "equal_variance_ok": true,
      "min_group_n": 30,
      "per_group_normality": {
        "A": {"n": 30, "skewness": 0.0642, "excess_kurtosis": -0.9375,
              "test": {"test": "Shapiro-Francia (simulated p)",
                       "statistic": 0.9724, "p_value": 0.5212},
              "secondary": {"test": "D'Agostino-Pearson (numpy-fallback)",
                            "statistic": 2.2975, "p_value": 0.3170},
              "normal_at_alpha": true}
      },
      "variance": {
        "levene_brown_forsythe": {"test": "Levene (Brown-Forsythe)",
                                  "statistic": 1.0524, "p_value": 0.3535,
                                  "df1": 2, "df2": 87, "center": "median"},
        "bartlett_sensitivity": {"test": "Bartlett", "statistic": 1.3422,
                                 "p_value": 0.5111, "df": 2},
        "variance_ratio": {"ratio": 1.5181, "min_variance": 1.5616,
                           "max_variance": 2.3706},
        "equal_variance_ok": true
      },
      "checks": [
        {"check": "within-group normality", "passed": true,
         "method": "Shapiro-Francia(sim)/D'Agostino-Pearson fallback"},
        {"check": "homogeneity of variance", "passed": true,
         "method": "Levene (Brown-Forsythe median-centering)"}
      ],
      "issues": []
    },
    "method_selection": {
      "matrix_version": "1.0",
      "test_key": "anova",
      "test_label": "单因素方差分析",
      "family": "parametric",
      "rule_index": 0,
      "rationale": ["多组独立、各组近似正态、方差齐：单因素方差分析（F 检验），事后两两比较并做多重比较校正"],
      "alternatives": [
        {"test_key": "welch_anova", "label": "Welch 校正方差分析",
         "why_not": "normality_ok（要求 True，实际 True）；equal_variance_ok（要求 False，实际 True）"},
        {"test_key": "kruskal", "label": "Kruskal-Wallis 检验",
         "why_not": "优先级更低"}
      ],
      "posthoc": {"needed": true, "method": "pairwise_t_holm",
                  "correction": "holm", "n_pairs": 3}
    },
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
        "ci": [0.11908565127700999, 0.4037505183931031],
        "band": {"label": "large", "rule": "eta2>=0.14"}
      },
      "supporting": [
        {"name": "omega squared", "value": 0.25696647230488634},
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
  },
  "uncertainty": [
    "未使用 scipy.stats：正态性检验改用 Shapiro-Francia W' 统计量 + 固定随机种子的蒙特卡洛零分布校准（B=2000），p 值分辨率约 5e-4；小样本下检验功效偏低。",
    "未使用 scipy.stats：方差齐性用 Brown-Forsythe 版 Levene（对组内绝对离差做单因素 ANOVA）。",
    "运行环境缺少 scipy：分布函数、正态性与方差齐性检验均使用 numpy/标准库纯实现替代。"
  ]
}
```

`descriptives.csv`（实际输出，逐字摘自本次运行；一列变量一行，含 CI 与偏度峰度）：

```csv
variable,unit,n,n_missing,missing_rate,mean,mean_ci_95,sd,se,cv,median,q1,q3,iqr,min,max,range,skewness,excess_kurtosis,trimmed_mean_10pct
response,a.u.,90,0,0.0,10.991655555555555,"[10.656263710378866, 11.327047400732244]",1.6013289015100822,0.16879488706091014,0.14568586992345448,11.0845,9.8675,11.97525,2.107750000000001,7.757,14.4,6.643000000000001,-0.1301543522056601,-0.521346464490466,11.01452777777778
```

分组描述在 `report.md` 与 `result.json` 的 `group_descriptives` 里：

| 组 | n | 均值 [95% CI] | SD | 中位数 | IQR |
|---|---|---|---|---|---|
| A | 30 | 10.0800 [9.5051, 10.6550] | 1.5397 | 10.0310 | 2.5147 |
| B | 30 | 10.7951 [10.2987, 11.2915] | 1.3294 | 10.7895 | 2.0533 |
| C | 30 | 12.0998 [11.6332, 12.5665] | 1.2496 | 11.8590 | 1.7470 |

`report.md`（示例节选）：

```markdown
# 统计分析报告

## 分析问题
比较三个实验组（A/B/C）之间的 response 差异。

## 数据概况
- 样本量：90（A=30, B=30, C=30）
- 缺失：无
- 重复：无
- 异常值：0 个变量被标记（IQR 法，标记但不删除）

## 假设检验
| 检验 | 方法 | 结果 | 结论 |
|------|------|------|------|
| 正态性 | Shapiro-Francia | 各组 p > 0.05 | 近似正态 |
| 方差齐性 | Levene (Brown-Forsythe) | 统计量 1.0524，p = 0.3535 | 齐性 |

## 方法选择
选择 **One-way ANOVA**。
理由：3 组独立 + 正态 + 方差齐，符合参数方法前提。
未选 Kruskal-Wallis：正态与方差齐性均满足，非参数方法会损失功效。

## 结果
F(2, 87) = 16.56, p = 8.04e-07
效应量：eta² = 0.276, 95% CI [0.119, 0.404]（large）

事后两两比较（Holm 校正，3 对）：
- A vs B：p_adj = 0.0591（不显著），Cohen's d = -0.497
- A vs C：p_adj < 0.001（显著），Cohen's d = -1.440
- B vs C：p_adj < 0.001（显著），Cohen's d = -1.011

## 解释
在 α=0.05 下拒绝原假设，数据与组间存在差异一致。
该结果仅说明统计判断，不等同于「证明有效」。
效应量 eta²=0.276 表示组别解释了约 27.6% 的响应变异。

## 剩余不确定性
- 独立性无法从数据验证，依赖采集设计
- 未使用 scipy，正态性检验为纯 Python 实现，精度略降
```

## 示例 2：两组偏态数据（自动切非参数）

### `examples/demo_case_skewed.json`

```json
{
  "case_id": "demo-skewed-two-group",
  "task": "比较 control 与 treatment 两组的时间指标是否有差异（数据可能偏态）。",
  "data_file": "demo_two_skewed.csv",
  "data_dictionary": {"time_to_event_h": {"description": "事件时间", "unit": "h"}},
  "output_contract": {"required_fields": ["test_result", "effect_size", "conclusion"]}
}
```

`demo_two_skewed.csv`：80 行（control=40、treatment=40），列
`sample_id, arm, time_to_event_h, batch_yield`。事件时间右偏（整体偏度 1.756）。

### 调用

```bash
python scripts/run_stats.py --case examples/demo_case_skewed.json --out _testout/skewed
```

### 实际输出（本机实跑，非正式案例结果）

```json
{
  "case_id": "demo-skewed-two-group",
  "status": "partial",
  "main_result": {
    "analysis_question": {
      "task_kind": "group_comparison",
      "design_type": "two_groups_independent",
      "outcome_column": "time_to_event_h",
      "group_column": "arm",
      "n_groups": 2
    },
    "assumptions": {
      "alpha": 0.05,
      "normality_ok": false,
      "equal_variance_ok": false,
      "per_group_normality": {
        "control":   {"n": 40, "test": {"test": "Shapiro-Francia (simulated p)",
                                        "statistic": 0.6907, "p_value": 0.0005},
                      "normal_at_alpha": false},
        "treatment": {"n": 40, "test": {"test": "Shapiro-Francia (simulated p)",
                                        "statistic": 0.8715, "p_value": 0.0005},
                      "normal_at_alpha": false}
      },
      "variance": {
        "levene_brown_forsythe": {"test": "Levene (Brown-Forsythe)",
                                  "statistic": 8.1165, "p_value": 0.005607,
                                  "df1": 1, "df2": 78, "center": "median"},
        "variance_ratio": {"ratio": 3.1233, "min_variance": 18.7179,
                           "max_variance": 58.4618},
        "equal_variance_ok": false
      }
    },
    "method_selection": {
      "matrix_version": "1.0",
      "test_key": "mann_whitney",
      "test_label": "Mann-Whitney U 检验",
      "family": "nonparametric",
      "rule_index": 3,
      "rationale": ["正态性不满足或无法判定：Mann-Whitney U（秩和）检验，报告秩双列相关"],
      "posthoc": {"needed": false}
    },
    "test_result": {
      "test_key": "mann_whitney",
      "test": "Mann-Whitney U (normal approx, tie-corrected)",
      "statistic": 378.0,
      "U1": 378.0, "U2": 1222.0,
      "z": -4.0607,
      "p_value": 4.892645652653303e-05,
      "n1": 40, "n2": 40,
      "tie_correction": 0.0,
      "method_note": "asymptotic normal approximation; exact p not computed",
      "backend": "numpy-fallback",
      "status": "ok"
    },
    "effect_size": {
      "primary": {
        "name": "rank-biserial r",
        "value": -0.5275,
        "ci": [-0.7175, -0.3037],
        "ci_method": "bootstrap percentile (B=2000, seed=20260101)",
        "direction": "正值表示 'control vs treatment' 倾向于更大",
        "band": {"label": "large", "rule": "|r|>=0.5"}
      },
      "supporting": [
        {"name": "Hodges-Lehmann 中位数差 ('control' - 'treatment')",
         "value": -4.2515,
         "ci": [-7.1533, -2.1897],
         "note": "非参数检验对应的位置差异估计；不是均值差"}
      ]
    },
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p < 0.001）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 4.892645652653303e-05,
      "significant": true
    }
  }
}
```

要点：两组**都**未通过正态性（W'=0.6907 / 0.8715，p 均为 0.0005 的分辨率下限），
且方差不齐（Levene p=0.0056，方差比 3.12），因此矩阵命中 `rule_index=3` 直接切
Mann-Whitney，而不是先试 t 检验再"换方法凑显著"。效应量用 rank-biserial r 而非
Cohen's d，并另配 Hodges-Lehmann 中位数差——非参数检验不报均值差。

## 示例 3：配对设计（长表自动转宽表）

### `examples/demo_case_paired.json`

```json
{
  "case_id": "demo-paired",
  "task": "评估干预前后（before/after）同一批受试者的 score 是否有配对差异。",
  "data_file": "demo_paired_long.csv",
  "data_dictionary": {"score": {"description": "评分", "unit": "point"}},
  "output_contract": {"required_fields": ["test_result", "effect_size", "conclusion"]}
}
```

数据是**长表**，60 名受试者 × 2 个条件 = 120 行：

```csv
subject_id,condition,score
SUBJ000,before,51.444
SUBJ000,after,52.775
SUBJ001,before,45.510
SUBJ001,after,...
```

### 调用

```bash
python scripts/run_stats.py --case examples/demo_case_paired.json --out _testout/paired
```

### 实际输出（本机实跑，非正式案例结果）

```json
{
  "case_id": "demo-paired",
  "status": "partial",
  "main_result": {
    "analysis_question": {
      "task_kind": "group_comparison",
      "design_type": "paired_two_conditions",
      "outcome_column": "score",
      "group_column": "condition",
      "n_groups": 2
    },
    "assumptions": {
      "alpha": 0.05,
      "normality_ok": true,
      "equal_variance_ok": null,
      "difference_normality": {
        "n": 60,
        "test": {"test": "Shapiro-Francia (simulated p)",
                 "statistic": 0.9741, "p_value": 0.1969},
        "note": "配对设计检验的是差值分布，不是两列各自的分布"
      }
    },
    "method_selection": {
      "test_key": "paired_t",
      "test_label": "配对 t 检验",
      "family": "parametric",
      "rule_index": 0,
      "rationale": ["配对差值近似正态且对数≥10：配对 t 检验，报告 Cohen's dz"],
      "posthoc": {"needed": false}
    },
    "test_result": {
      "test_key": "paired_t",
      "test": "paired t",
      "statistic": 3.374984327875579,
      "p_value": 0.0013101565371497878,
      "df": 59.0,
      "mean_diff": 2.4558,
      "se_diff": 0.7277,
      "sd_diff": 5.6364,
      "n": 60,
      "ci_diff": [0.9998, 3.9118],
      "pair_labels": ["after", "before"],
      "n_pairs": 60,
      "mean_first": 53.0517,
      "mean_second": 50.5959,
      "backend": "numpy-fallback",
      "status": "ok"
    },
    "effect_size": {
      "primary": {
        "name": "Cohen's dz (paired)",
        "value": 0.4357,
        "ci": [0.1709, 0.7005],
        "ci_method": "large-sample normal approximation on dz",
        "direction": "正值表示 'after' 高于 'before'",
        "n_pairs": 60,
        "band": {"label": "small", "rule": "0.2<=|d|<0.5"}
      },
      "supporting": [
        {"name": "mean paired difference (after - before)",
         "value": 2.4558, "ci": [0.9998, 3.9118],
         "ci_method": "paired t interval"}
      ]
    },
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p 0.0013）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 0.0013101565371497878,
      "significant": true
    }
  }
}
```

要点：配对设计**不检验两组各自的正态性**，检验的是差值（`difference_normality`，
W'=0.9741、p=0.1969）；`equal_variance_ok` 对配对设计无意义，明确留 `null` 而不是
硬算一个方差齐性 p 值。效应量用 **Cohen's dz**（分母是差值 SD），不是两独立样本的 d。

## 示例 4：相关分析

### `examples/demo_case_correlation.json`

```json
{
  "case_id": "demo-correlation",
  "task": "分析 cement_content 与 strength_mpa 之间的相关关系，给出区间估计。",
  "data_file": "demo_correlation.csv",
  "data_dictionary": {
    "cement_content": {"description": "水泥掺量", "unit": "kg/m3"},
    "strength_mpa": {"description": "抗压强度", "unit": "MPa"}
  },
  "output_contract": {"required_fields": ["test_result", "effect_size", "conclusion"]}
}
```

`demo_correlation.csv`：120 行，列 `obs_id, cement_content, strength_mpa`。

### 调用

```bash
python scripts/run_stats.py --case examples/demo_case_correlation.json --out _testout/correlation
```

### 实际输出（本机实跑，非正式案例结果）

```json
{
  "case_id": "demo-correlation",
  "status": "partial",
  "main_result": {
    "analysis_question": {
      "task_kind": "correlation",
      "design_type": "correlation",
      "outcome_column": "strength_mpa",
      "predictor_column": "cement_content",
      "n_groups": 0
    },
    "method_selection": {
      "test_key": "pearson",
      "test_label": "Pearson 相关",
      "family": "parametric",
      "rule_index": 0,
      "rationale": ["两变量均近似正态：Pearson r 与 Fisher z 置信区间"],
      "posthoc": {"needed": false}
    },
    "test_result": {
      "test_key": "pearson",
      "test": "Pearson r",
      "statistic": 0.9152847555103045,
      "r": 0.9152847555103045,
      "p_value": 2.01523101844045e-48,
      "df": 118,
      "n": 120,
      "ci_fisher_z": [0.8805, 0.9403],
      "ci_method": "Fisher z interval (approximate)",
      "variables": ["strength_mpa", "cement_content"],
      "backend": "numpy-fallback",
      "status": "ok"
    },
    "effect_size": {
      "primary": {
        "name": "Pearson r",
        "value": 0.9153,
        "ci": [0.8805, 0.9403],
        "ci_method": "Fisher z interval",
        "direction": "正值表示 'strength_mpa' 与 'cement_content' 同向变化",
        "n": 120,
        "band": {"label": "large", "rule": "|r|>=0.5"}
      },
      "notes": ["Pearson r 的显著性与 Fisher z 区间都依赖二元正态近似；若存在异常值，解释应回退到 Spearman ρ。"]
    },
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p < 0.001）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 2.01523101844045e-48,
      "significant": true
    }
  }
}
```

要点：相关分析里 **r 本身就是效应量**，`test_result` 与 `effect_size.primary` 的数值
必须一致（都是 0.9153）；区间用 Fisher z 变换，且明确写出"依赖二元正态近似、
有异常值时应回退 Spearman"。`posthoc` 为 `needed: false`——相关分析没有两两比较。

## 示例 5：正态但方差不齐（三组 → 自动切 Welch ANOVA）

### `examples/demo_case_unequal_variance.json`

```json
{
  "case_id": "demo-unequal-variance",
  "task": "比较 T1/T2/T3 三个处理组之间的 score 差异（各组离散程度可能不同）。",
  "data_file": "demo_unequal_variance.csv",
  "data_dictionary": {"score": {"description": "评分", "unit": "point"}},
  "output_contract": {"required_fields": ["test_result", "effect_size", "conclusion"]}
}
```

`demo_unequal_variance.csv`：90 行（T1/T2/T3 各 30），列 `record_id, treatment, score`。
三组 SD 分别约 1.21 / 2.89 / 5.09（方差比 17.61）。

### 调用

```bash
python scripts/run_stats.py --case examples/demo_case_unequal_variance.json --out _testout/unequal
```

### 实际输出（本机实跑，非正式案例结果）

```json
{
  "case_id": "demo-unequal-variance",
  "status": "partial",
  "main_result": {
    "analysis_question": {
      "task_kind": "group_comparison",
      "design_type": "multi_group_independent",
      "outcome_column": "score",
      "group_column": "treatment",
      "n_groups": 3
    },
    "assumptions": {
      "alpha": 0.05,
      "normality_ok": true,
      "equal_variance_ok": false,
      "per_group_normality": {
        "T1": {"n": 30, "test": {"test": "Shapiro-Francia (simulated p)",
                                 "statistic": 0.9854, "p_value": 0.8976},
               "normal_at_alpha": true},
        "T2": {"n": 30, "test": {"test": "Shapiro-Francia (simulated p)",
                                 "statistic": 0.9868, "p_value": 0.9280},
               "normal_at_alpha": true},
        "T3": {"n": 30, "test": {"test": "Shapiro-Francia (simulated p)",
                                 "statistic": 0.9889, "p_value": 0.9635},
               "normal_at_alpha": true}
      },
      "variance": {
        "levene_brown_forsythe": {"test": "Levene (Brown-Forsythe)",
                                  "statistic": 15.6568, "p_value": 1.5562e-06,
                                  "df1": 2, "df2": 87, "center": "median"},
        "variance_ratio": {"ratio": 17.6093, "min_variance": 1.4704,
                           "max_variance": 25.8923},
        "equal_variance_ok": false
      }
    },
    "method_selection": {
      "test_key": "welch_anova",
      "test_label": "Welch 校正方差分析",
      "family": "parametric",
      "rule_index": 1,
      "rationale": ["多组独立、正态但方差不齐：Welch 校正方差分析，事后用 Welch t + Holm 校正"],
      "alternatives": [
        {"test_key": "anova", "label": "单因素方差分析",
         "why_not": "normality_ok（要求 True，实际 True）；equal_variance_ok（要求 True，实际 False）；min_group_n_ge（要求 5，实际 30）"}
      ],
      "posthoc": {"needed": true, "method": "pairwise_welch_holm",
                  "correction": "holm", "n_pairs": 3}
    },
    "test_result": {
      "test_key": "welch_anova",
      "test": "Welch ANOVA",
      "statistic": 7.002935796491821,
      "p_value": 0.0022126153783996465,
      "df1": 2,
      "df2": 46.00966778227465,
      "ss_between": 130.7159,
      "ss_within": 1036.2791,
      "weights": [20.4029, 3.5838, 1.1586],
      "backend": "numpy-fallback",
      "group_labels": ["T1", "T2", "T3"],
      "group_n": [30, 30, 30],
      "status": "ok"
    },
    "effect_size": {
      "primary": {
        "name": "eta squared",
        "value": 0.1120107004825354,
        "ci": [0.0381, 0.4006],
        "ci_method": "noncentral F inversion (eta2 -> population proportion); the interval is not an interval for individual values",
        "df1": 2, "df2": 46,
        "band": {"label": "medium", "rule": "0.06<=eta2<0.14"}
      },
      "supporting": [
        {"name": "omega squared", "value": 0.0720,
         "measure": "omega squared (less biased estimator)"}
      ]
    },
    "posthoc": {
      "performed": true,
      "method": "pairwise_welch_holm",
      "correction": "holm",
      "family_size": 3,
      "n_significant": 2,
      "pairs": [
        {"group_a": "T1", "group_b": "T2", "test": "Welch t",
         "p_value_raw": 0.01991, "p_value_adjusted": 0.03983,
         "effect_name": "Cohen's d", "effect_value": -0.6269},
        {"group_a": "T1", "group_b": "T3", "test": "Welch t",
         "p_value_raw": 0.00411, "p_value_adjusted": 0.01232,
         "effect_name": "Cohen's d", "effect_value": -0.7977},
        {"group_a": "T2", "group_b": "T3", "test": "Welch t",
         "p_value_raw": 0.15123, "p_value_adjusted": 0.15123,
         "effect_name": "Cohen's d", "effect_value": -0.3768}
      ]
    },
    "conclusion": {
      "statement": "在 α=0.05 下拒绝原假设（p 0.0022）；该结论属于统计判断，不等同于“证明有效”。",
      "p_value": 0.0022126153783996465,
      "significant": true
    }
  },
  "uncertainty": [
    "最大/最小方差比达 17.61（>4），即使 Levene 未拒绝也应谨慎，小样本下方差检验功效低。"
  ]
}
```

要点：

- 三组**都**通过正态性（p = 0.898 / 0.928 / 0.964），但 Levene p=1.56e-06 → 矩阵命中
  `rule_index=1` 选 **Welch ANOVA**，而不是普通 ANOVA。
- Welch 的自由度是**小数**（df2=46.01），不是 n−k=87——这是 Welch 与普通 ANOVA
  最关键的区别，报告里必须照抄这个数。
- 事后比较也跟着换：`pairwise_welch_holm`（Welch t + Holm），不是普通 pooled t。
- T2 vs T3 校正后 p=0.1512 不显著，报告里如实写"2 对显著、1 对不显著"。

## 示例 6：故意触发降级

### 6.1 样本量过小（n=2/组）

`tiny.csv` 每组只有 2 个样本：

```csv
id,group,value
t1,A,1.0
t2,A,1.4
t3,B,2.0
t4,B,2.6
```

实际输出（本机实跑）：

```json
{
  "status": "partial",
  "test_result": {
    "test_key": "mann_whitney",
    "test": "Mann-Whitney U (exact, no ties)",
    "statistic": 0.0,
    "U1": 0.0, "U2": 4.0,
    "p_value": 0.3333333333333333,
    "n1": 2, "n2": 2,
    "method_note": "exact conditional distribution by rank-sum enumeration",
    "status": "ok"
  },
  "uncertainty": [
    "最小组样本量 n=2（<5），检验结果不稳定，只能作为探索性结论。"
  ]
}
```

要点：n=2 **不会**硬拒绝运行——它改用**精确枚举**的 Mann-Whitney（不套正态近似），
并把"n<5，只能作探索性结论"写进 `uncertainty`。宁可给出带警告的最小结果，
也不假装算不出来。`status` 因为缺 scipy 与样本量双重原因记 `partial`。

### 6.2 单组数据（无可比设计）

只有一列数值、没有分组时，识别为 `descriptive_only`：不跑任何推断检验，
`test_result.status = "not_run"` 并写明原因，只给描述统计。

```json
{
  "status": "partial",
  "main_result": {
    "analysis_question": {"design_type": "descriptive_only", "outcome_column": "value"},
    "test_result": {
      "status": "not_run",
      "error": "识别到的设计类型为 'descriptive_only'，无法进行组间/关联推断（可能只有单一组别或缺少可比较变量）。"
    }
  }
}
```

### 6.3 声明的数据文件不存在（硬失败，不静默换文件）

```json
{"case_id": "missing", "data_file": "nofile.csv"}
```

即使同目录下放着别的 csv，也**不会**拿它顶替。实际输出（本机实跑，exit code 2，
`result.json` 仍然写出）：

```json
{
  "case_id": "missing",
  "status": "failed",
  "main_result": {},
  "evidence": {
    "error": "RuntimeError: case.json 声明的数据文件不存在：nofile.csv [data_file]（已检查目录：...）；未改用其他文件，避免分析错对象。"
  },
  "uncertainty": ["无法读取输入数据：case.json 声明的数据文件不存在：nofile.csv [data_file]..."],
  "output_contract": {"declared": false, "fields": {}}
}
```

同类保护还覆盖两种容易"分析错对象"的路径：

| 情形 | 行为 |
|---|---|
| `--case bad_path.json` 显式指定但文件不存在 | 直接报错，**不**扫描该目录（防止把邻桌的表当成案例数据） |
| `case.json` 里声明的是**输出**文件（如 `result.csv`） | 只记一条 uncertainty，不阻断（交付物本来就还没生成） |
| 未声明数据文件、目录里有多张表 | 按"声明优先 → 表格优先于 JSON → 大文件优先"排序，并在 `uncertainty` 里写明选了哪个、理由是什么 |

## 接口速查

| 你要做的事 | 怎么改 |
|-----------|--------|
| 改显著性水平 | `--alpha 0.01` |
| 加新的设计类型 | 编辑 `reference/test_selection_matrix.json` |
| 提高 bootstrap 精度 | `--n-boot 10000` |
| 固定随机种子 | `--seed 1234` |
| 跳过自动发现，直指数据 | `--data path/to/data.csv` |
| 限制读取行数（调试） | `--max-rows 100` |

## 重要声明

- 示例**数据**是合成的（`examples/*.csv`，固定种子，可复跑），不含任何真实受试者信息。
- 示例**输出**是本机对这些合成数据真实运行 `scripts/run_stats.py` 的结果，
  与 `_testout/<name>/result.json` 一一对应，可按上面的命令复算。
- 正式案例由平台在评测时注入，本地不可见，本文件**不冒充**正式结果。
- `status: "partial"` 是**如实标注**：本环境没有 scipy，分布函数、正态性与方差齐性
  检验都用 numpy/标准库实现（见 `uncertainty`），数值与 scipy 参考实现存在末位差异。
