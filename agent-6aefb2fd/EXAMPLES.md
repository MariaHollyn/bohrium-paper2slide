# 示例 — 科研多步骤数据分析

> ⚠️ 本文件所有数据均为**合成示例**，用于说明接口与调用流程，**不是正式案例结果**。

## 示例 1：完整流水线（合成混凝土强度数据）

### 生成测试数据

Skill 自带生成器，可一键造出含人为脏数据的案例：

```bash
python scripts/make_example.py --out examples/synthetic_demo --rows 60 --seed 7
```

产物：

```
examples/synthetic_demo/
  concrete_dirty.csv     ← 63 行 × 6 列
  case.json              ← 完整配置
  task.md                ← 任务说明
```

### `concrete_dirty.csv`（示例数据节选）

```csv
sample_id,mix_type,curing_days,strength_mpa,slump_mm,water_kg_m3
S001,M1,7,28.5,120,185
S002,M1,7,,115,182
S003,M1,28,42.1,118,185
S003,M1,28,42.1,118,185
S004,M2,,35.7,95,172
S005,M2,28,41.2,98,-999
S006,M3,7,31.8,105,168
S007,M3,28,999.0,102,170
```

注意这张表里藏了 5 类问题：
- `S002` 的 `strength_mpa` 缺失
- `S003` 重复出现（整行相同）
- `S004` 的 `curing_days` 缺失
- `S005` 的 `water_kg_m3` 是 `-999`（sentinel 缺失）
- `S007` 的 `strength_mpa` 是 `999.0`（超出物理范围）

### `case.json`（示例）

```json
{
  "case_id": "demo-synthetic-001",
  "task": "对合成混凝土强度实验记录做完整多步骤分析：导入→字段核对→清洗→统计→可视化→报告。",
  "inputs": [
    {"path": "concrete_dirty.csv", "kind": "csv", "name": "concrete_dirty"}
  ],
  "data_dictionary": {
    "sample_id":    {"description": "试件编号（主键）", "role": "id"},
    "mix_type":     {"description": "配合比类型", "role": "group"},
    "curing_days":  {"description": "养护龄期", "unit": "day"},
    "strength_mpa": {"description": "抗压强度", "unit": "MPa"},
    "slump_mm":     {"description": "坍落度", "unit": "mm"},
    "water_kg_m3":  {"description": "用水量", "unit": "kg/m^3"}
  },
  "cleaning_policy": {
    "missing_numeric": "median",
    "missing_categorical": "mode",
    "duplicates": "keep_first",
    "outliers": "flag",
    "outlier_method": "iqr",
    "outlier_k": 1.5
  },
  "output_contract": {
    "required_fields": [
      "case_id", "status", "cleaned_data", "statistics",
      "figures", "report", "cleaning_log", "uncertainty"
    ]
  }
}
```

### 调用

```bash
python scripts/run_pipeline.py \
  --case examples/synthetic_demo/case.json \
  --out _agent_out \
  --work _agent_work
```

### 实际输出（示例，非正式案例结果）

**阶段执行摘要**：

```
=== import (load_data.py) ===
  {"stage": "load", "status": "ok", "tables": ["concrete_dirty"],
   "primary_table": "concrete_dirty", "rows": 63}

=== profile (profile_schema.py) ===
  {"stage": "profile", "status": "ok", "columns": 6,
   "group_column": "mix_type",
   "outcome_columns": ["curing_days", "strength_mpa", "slump_mm", "water_kg_m3"]}

=== clean (clean_data.py) ===
  {"stage": "clean", "status": "ok", "rows_before": 63, "rows_after": 61,
   "cleaning_steps": 12}

=== analyze (analyze.py) ===
  {"stage": "analyze", "status": "ok", "n_rows": 61,
   "group_column": "mix_type", "comparisons": 4, "scipy": false}
```

**`result.json`（节选）**：

```json
{
  "case_id": "demo-synthetic-001",
  "status": "partial",
  "main_result": {
    "imported": {"tables": ["concrete_dirty"], "primary_table": "concrete_dirty", "rows": 63},
    "schema_profile": {
      "columns": 6,
      "group_column": "mix_type",
      "outcome_columns": ["curing_days", "strength_mpa", "slump_mm", "water_kg_m3"]
    },
    "cleaning": {
      "rows_before": 63,
      "rows_after": 61,
      "cleaning_steps": 12
    },
    "statistics": {
      "descriptives": {...},
      "comparisons": [...],
      "method_notes": ["3 组独立 + 非正态 → Kruskal-Wallis"]
    },
    "figures": {"status": "degraded", "reason": "matplotlib_unavailable"},
    "report": {"file": "report.md", "chars": 921},
    "cleaned_data": {"file": "cleaned_data.csv", "exists": true},
    "cleaning_log": {"file": "cleaning_log.json", "exists": true}
  },
  "evidence": {
    "stages": [
      {"stage": "import", "status": "ok"},
      {"stage": "profile", "status": "ok"},
      {"stage": "clean", "status": "ok"},
      {"stage": "analyze", "status": "ok"},
      {"stage": "figures", "status": "degraded"},
      {"stage": "report", "status": "degraded"}
    ]
  },
  "rendering": {
    "status": "unavailable",
    "backend": "none",
    "notes": "无 matplotlib：产物为图表规格 JSON + 数据表，未生成图片。"
  },
  "uncertainty": [
    "运行环境缺少 scipy：统计检验使用 stats_compat 纯 Python 实现替代，数值与 scipy 存在末位差异。",
    "运行环境缺少 matplotlib：未生成图片，改以图表规格 JSON + 数据表代替，可在有绘图库的环境重绘。",
    "output_contract 字段 'cleaning_log' 未产出，已在 main_result 中显式标注 not_produced。"
  ],
  "output_contract": {
    "required_fields": ["case_id", "status", "cleaned_data", "statistics",
                        "figures", "report", "cleaning_log", "uncertainty"],
    "missing_fields": [],
    "coverage": 1.0
  },
  "generated_at": "2026-12-14T20:44:27+08:00"
}
```

**`report.md`（示例节选）**：

```markdown
# 多步骤数据分析报告

- case_id: `demo-synthetic-001`
- 生成时间: 2026-12-14T20:44:27+08:00
- 运行状态: **partial**

## 数据导入
- 主表: concrete_dirty
- 行数: 63
- 列数: 6

## 字段画像
| 字段 | 类型 | 缺失率 |
|------|------|--------|
| sample_id | id | 0% |
| mix_type | group | 0% |
| curing_days | numeric | 1.6% |
| strength_mpa | numeric | 3.2% |
| slump_mm | numeric | 0% |
| water_kg_m3 | numeric | 0% |

## 清洗
- 清洗操作数: 12
- 行数: 63 → 61

## 统计分析
- 3 组独立（M1/M2/M3）
- 正态性：Kruskal-Wallis 适用（至少一组非正态）
- 方法：Kruskal-Wallis + Dunn 事后 + Holm 校正

## 图表
- 状态: degraded
- 原因: matplotlib_unavailable

## 剩余不确定性
- 运行环境缺少 scipy ...
- 运行环境缺少 matplotlib ...
```

## 示例 2：无 matplotlib 环境（降级模式）

运行环境没有 matplotlib 时，流水线**不崩溃**，图表阶段自动降级：

```json
{
  "figures": {
    "status": "degraded",
    "reason": "matplotlib_unavailable",
    "specs": [
      {
        "figure_id": "fig1",
        "chart_type": "box",
        "x": "mix_type",
        "y": "strength_mpa",
        "aggregation": "per-group distribution",
        "y_range": [0, null],
        "note": "y 轴从 0 起，避免放大差异"
      }
    ],
    "files": []
  },
  "rendering": {
    "status": "unavailable",
    "backend": "none",
    "notes": "无 matplotlib：产物为图表规格 JSON + 数据表，未生成图片。"
  }
}
```

`figure_assets.json` 里同时有每张图的底层数据表，可在有绘图库的环境直接重绘。

## 示例 3：无 scipy 环境（统计降级）

```json
{
  "statistics": {
    "comparisons": \[...\],
    "scipy": false,
    "method_notes": [
      "未使用 scipy.stats：正态性用 stats_compat.shapiro_wilk 纯 Python 实现（近似算法）",
      "方差齐性用 Brown-Forsythe 版 Levene（对绝对离差做单因素 ANOVA）",
      "t/F 分布 CDF 用 math.lgamma + 正则化不完全贝塔函数实现"
    ]
  },
  "uncertainty": [
    "运行环境缺少 scipy：统计检验使用 stats_compat 纯 Python 实现替代，数值与 scipy 存在末位差异。"
  ]
}
```

## 示例 4：无数据字典（推断模式）

`case.json` 只有 `inputs` 和 `output_contract`：

```json
{
  "case_id": "example-nodict",
  "inputs": [{"path": "mystery.csv", "kind": "csv"}],
  "output_contract": {"required_fields": ["case_id", "status", "cleaned_data", "statistics"]}
}
```

`schema_profile.json` 会出现推断记录：

```json
{
  "columns": 5,
  "inference_notes": [
    "字段 'col_1' 推断为 numeric（依据：100% 可转 float）",
    "字段 'col_2' 推断为 categorical（依据：唯一值 4 个，唯一率 0.06）",
    "字段 'col_3' 推断为 id（依据：全部唯一，形如编号）"
  ],
  "uncertainty": [
    "未提供数据字典：字段角色由数据推断，可能将编码型数值误判为类别字段。"
  ]
}
```

## 示例 5：故意触发降级

### 输入文件缺失

```json
{
  "case_id": "example-missing",
  "inputs": [
    {"path": "exists.csv", "kind": "csv"},
    {"path": "nope.csv", "kind": "csv"}
  ]
}
```

输出：

```json
{
  "status": "partial",
  "uncertainty": [
    "输入文件不存在，已跳过：nope.csv",
    "已成功处理 1/2 个输入文件。"
  ]
}
```

### case.json 完全无法解析

```json
{
  "status": "failed",
  "uncertainty": ["无法读取或解析 case.json：/input/case.json"],
  "main_result": {}
}
```

退出码 2。

## 示例 6：自定义清洗策略

### 删除缺失行 + 删除重复 + 移除异常

```json
{
  "cleaning_policy": {
    "missing_numeric": "drop",
    "missing_categorical": "drop",
    "duplicates": "drop_all",
    "outliers": "remove",
    "outlier_method": "mad",
    "outlier_k": 3.5
  }
}
```

所有删除操作都会记入 `cleaning_log.json`：

```json
{
  "operations": [
    {"op": "drop_missing", "field": "strength_mpa", "n_rows_dropped": 3},
    {"op": "drop_duplicates", "key": ["sample_id"], "n_groups": 2, "n_rows_dropped": 2},
    {"op": "remove_outliers", "field": "strength_mpa", "method": "mad", "k": 3.5, "n_rows_dropped": 1}
  ],
  "rows_before": 63,
  "rows_after": 57
}
```

## 接口速查

| 你要做的事 | 怎么改 |
|-----------|--------|
| 改清洗策略 | `case.json` 的 `cleaning_policy` |
| 加字段角色 | `case.json` 的 `data_dictionary.<field>.role` |
| 跳过绘图 | `--no-figures` |
| 提高阶段超时 | `--stage-timeout 1200` |
| 只跑某一阶段 | 单独调用 `scripts/<stage>.py` |
| 生成测试数据 | `python scripts/make_example.py --out <dir>` |

## 重要声明

- 以上所有数据、数字、输出均为**合成示例**，仅用于说明接口形态。
- 正式案例由平台在评测时注入，本地不可见，本文件不冒充正式结果。
- 示例中的行数（63/61）、统计量、p 值等数字仅演示结构，不是真实分析结果。