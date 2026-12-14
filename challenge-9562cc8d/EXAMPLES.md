# 示例 — 科研数据可视化

> ⚠️ 本文件所有数据均为**合成示例**，用于说明接口与调用流程，**不是正式案例结果**。

## 示例 1：只看图型建议（不需要绘图库）

最轻量的用法——只问"这批数据该画什么图"。

### 输入

```csv
sample_id,group,temperature,response
S001,A,25.1,10.4
S002,A,25.3,10.8
S003,A,24.8,9.7
S004,B,30.2,15.2
S005,B,30.5,16.1
S006,B,29.8,14.4
```

### 调用

```bash
python scripts/choose_chart.py --data data.csv
```

### 输出

```json
{
  "status": "ok",
  "chart": "box",
  "rule_id": "compare_cont_by_cat",
  "reason": "组间比较（连续变量 × 分类变量）：箱线图展示中位数、四分位、离群值，是组间比较的标准图型。",
  "cautions": [
    "箱线图隐藏了组内分布形状与样本量：应在图注或图上标注每组 n。",
    "箱线图的中位数线容易被误读为均值，需在图注说明。"
  ],
  "spec": {
    "n": 6, "n_continuous": 2, "n_categorical": 1,
    "n_datetime": 0, "n_binary": 0, "n_groups": 2,
    "intent": "comparison", "group_column": "group"
  },
  "alternatives": [
    {"chart": "violin", "rule_id": "dist_by_group",
     "why_not_chosen": "规则 compare_cont_by_cat 更具体"}
  ]
}
```

## 示例 2：完整流水线

### case.json

```json
{
  "case_id": "viz-demo-001",
  "task": "展示三组之间的 response 差异，并展示 response 与 temperature 的关系。",
  "data_file": "data.csv",
  "output_contract": {
    "required_fields": ["figures", "chart_selection", "figure_provenance", "axis_checks"]
  }
}
```

### 调用

```bash
python scripts/run_viz.py \
  --case _viz_test/case.json \
  --out _viz_test/out \
  --work _viz_test/work
```

### 实际输出（示例，非正式案例结果）

```json
{
  "case_id": "viz-demo-001",
  "status": "partial",
  "stages": [
    {"stage": "load", "status": "ok"},
    {"stage": "profile", "status": "ok"},
    {"stage": "decide", "status": "ok"},
    {"stage": "render", "status": "degraded"},
    {"stage": "axis_check", "status": "ok"}
  ],
  "n_figures": 7,
  "n_rendered": 0,
  "uncertainty_count": 1
}
```

**图型决策**：

```
fig1: box          aux=False  rule=multi_cont_with_cat_compare
fig2: histogram    aux=True   rule=dist_cont_small_n
fig3: histogram    aux=True   rule=dist_cont_small_n
fig4: box          aux=True   rule=compare_cont_by_cat
fig5: box          aux=True   rule=compare_cont_by_cat
fig6: bar          aux=True   rule=composition_parts
fig7: bar          aux=True   rule=composition_parts
```

**axis_checks**（节选）：

```json
{
  "figure_id": "fig1",
  "status": "warn",
  "summary": {"n_pass": 1, "n_fail": 0, "n_warn": 1, "n_not_applicable": 6, "total": 8},
  "checks": [
    {"check": "zero_baseline", "status": "pass", "detail": "y 轴从 0 起，无截断放大。"},
    {"check": "aggregation", "status": "pass", "detail": "聚合方式明确：distribution。"},
    {"check": "axis_labels", "status": "warn",
     "detail": "缺少：单位（x 或 y 至少一个）。轴标签与单位缺失会让图无法独立理解。",
     "fix": "补齐 x_label / y_label 与单位。"}
  ],
  "blocking_issues": []
}
```

## 示例 3：审计一张有问题的图

### 场景

有人给你一张图：柱状图，y 轴从 20 开始，有误差棒但没说是什么，比例图没写分母。

### 调用

```bash
python scripts/check_axes.py --spec '{
  "chart": "bar",
  "y_range": [20, 50],
  "error_bars": true,
  "error_type": "unknown",
  "x_label": "group",
  "y_label": "response",
  "is_proportion": true,
  "denominator": null,
  "category_order": "alphabetical"
}'
```

### 输出（3 个 fail）

```json
{
  "status": "fail",
  "summary": {"n_pass": 0, "n_fail": 3, "n_warn": 1, "n_not_applicable": 4, "total": 8},
  "checks": [
    {"check": "zero_baseline", "status": "fail",
     "detail": "图型 bar 是面积编码，但 y 轴下限为 20.0 > 0。这会放大差异，属于误导性作图。",
     "fix": "把 y 轴下限设为 0，或改用点图/箱线图等位置编码图型。"},
    {"check": "error_bars", "status": "fail",
     "detail": "有误差棒但未定义其含义（SD / SEM / 95% CI 含义完全不同）。",
     "fix": "在图注写明误差棒代表 SD、SEM 还是 95% CI，并说明 n。"},
    {"check": "proportion_denominator", "status": "fail",
     "detail": "比例图未注明分母。同一比例在不同分母下含义完全不同。",
     "fix": "在图注写明分母（如「占全部 120 例的百分比」）。"},
    {"check": "category_order", "status": "warn",
     "detail": "类别排序方式为 alphabetical。若目的是比较大小，按值排序更易读。",
     "fix": "建议按值升序或降序排列条形。"}
  ],
  "blocking_issues": [
    {"check": "zero_baseline", "status": "fail", "..." : "..."},
    {"check": "error_bars", "status": "fail", "..." : "..."},
    {"check": "proportion_denominator", "status": "fail", "..." : "..."}
  ]
}
```

## 示例 4：无 matplotlib 环境（降级模式）

运行环境没有 matplotlib 时**不崩溃**：

```json
{
  "status": "partial",
  "main_result": {
    "figures": {
      "n_figures": 7,
      "n_rendered": 0,
      "files": [],
      "spec_files": [
        "_viz_test/out/figures/fig1_spec.json",
        "..."
      ],
      "details": [
        {"figure_id": "fig1", "chart": "box", "status": "degraded",
         "file": null, "reason": "matplotlib_unavailable", "backend": "none"}
      ]
    }
  },
  "rendering": {
    "status": "unavailable",
    "backend": "none",
    "notes": "未渲染任何图片；产物为图表规格 JSON + 数据表。"
  },
  "uncertainty": [
    "所有图都无法渲染（可能缺少 matplotlib 或绘图异常）：已输出图表规格与底层数据，可在有绘图库的环境重绘。"
  ]
}
```

`fig1_spec.json` 里含足够信息重绘：

```json
{
  "figure_spec": {
    "figure_id": "fig1",
    "chart": "box",
    "x": null, "y": "temperature", "group": "group",
    "aggregation": "distribution",
    "x_label": "group", "y_label": "temperature",
    "n_per_group": {"A": 6, "B": 6, "C": 6},
    "source_rows": 18
  },
  "data": {
    "groups": {
      "A": {"n": 6, "mean": 25.15, "median": 25.1,
            "q1": 24.925, "q3": 25.35, "min": 24.8, "max": 25.5},
      "B": {"n": 6, "mean": 30.16, "median": 30.15, ...},
      "C": {"n": 6, "mean": 35.26, "median": 35.25, ...}
    }
  }
}
```

## 示例 5：强制指定意图

数据同时适合"分布"和"比较"时，可强制指定：

```bash
# 强制按分布看
python scripts/run_viz.py --case case.json --out out/ --intent distribution

# 强制按关系看
python scripts/run_viz.py --case case.json --out out/ --intent relationship
```

不同意图会得到不同图型：

| 意图 | 图型 |
|------|------|
| `distribution` | violin / histogram / strip |
| `comparison` | box / grouped_bar |
| `relationship` | scatter / pairplot / heatmap |
| `composition` | bar / stacked_bar |
| `trend` | line |
| `matrix` | pairplot / heatmap |

## 示例 6：故意触发规则未匹配

给一个极端形态：

```bash
python scripts/choose_chart.py --spec '{"n":10,"n_continuous":0,"n_categorical":0,"intent":"comparison"}'
```

输出：

```json
{
  "status": "no_rule_matched",
  "chart": "bar",
  "reason": "数据形态未匹配任何规则：{...}。已回退到通用图型。建议明确分析意图。",
  "cautions": ["规则表可能需扩展以覆盖该数据形态。"],
  "alternatives": []
}
```

## 接口速查

| 你要做的事 | 怎么做 |
|-----------|--------|
| 只看图型建议 | `python scripts/choose_chart.py --data data.csv` |
| 审计一张图的误导性 | `python scripts/check_axes.py --spec '<json>'` |
| 跑完整可视化 | `python scripts/run_viz.py --case case.json --out out/` |
| 强制分析意图 | `--intent distribution` |
| 只出规格不绘图 | `--no-render` |
| 加新图型规则 | 编辑 `choose_chart.py` 的 `RULES` |
| 加新图型实现 | 编辑 `make_charts.py` 的 `make_chart()` |

## 重要声明

- 以上所有数据、数字、输出均为**合成示例**，仅用于说明接口形态。
- 正式案例由平台在评测时注入，本地不可见，本文件不冒充正式结果。
- 示例中的图型决策、轴检查结果仅演示结构，不是真实评测结果。
