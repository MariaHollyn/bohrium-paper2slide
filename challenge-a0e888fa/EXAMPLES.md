# 示例 — 科研数据清洗与处理 Skill

> ⚠️ 下面所有数据均为**虚构示例**，用于说明接口与调用流程，**不是正式案例结果**，不代表真实科研数据。

## 示例 1：最小调用（有数据字典与工单）

### 目录结构

```
example/
  case.json
  data_dictionary.md
  cleaning_workorder.md
  lab_export.csv
```

### `lab_export.csv`（示例数据，5 行）

```csv
sample_id,collection_date,ALT,GLU,NOTE
S001,2024-03-01,35,92,
s001 ,2024-03-01,35,92.0,repeat
S002,2024-03-02,-999,105,
S003,2024-03-03,<LOD,0,fasting
S004,2024-03-04, 42 ,１２５,fullwidth
```

注意这张表里人为藏了 6 类问题：
- `s001 ` 首尾空格 + 与 `S001` 构成近似重复
- `-999` 是录入缺失的 sentinel
- `<LOD` 是低于检出限
- `0` 是真值（不是缺失）
- ` 42 ` 有空格 padding
- `１２５` 是全角数字

### `data_dictionary.md`（示例）

```markdown
# 数据字典（示例）

| 字段 | 语义 | 单位 | 允许范围 | 缺失约定 |
|------|------|------|---------|---------|
| sample_id | 样品编号 | — | 4–6 位字母数字 | 必填 |
| collection_date | 采集日期 | — | ISO 8601 | 必填 |
| ALT | 丙氨酸氨基转移酶 | U/L | 0–2000 | -999=录入缺失，空=未检测 |
| GLU | 血糖 | mg/dL | 0–600 | <LOD 表示低于检出限 |
| NOTE | 备注 | — | 自由文本 | 可空 |

主键：sample_id + collection_date
近似重复容差：1%
```

### `cleaning_workorder.md`（示例）

```markdown
# 清洗工单（示例）

1. `sample_id` 统一大写，去首尾空格。
2. `ALT` 与 `GLU` 中的 `-999` 视为录入缺失，不参与后续分析。
3. `GLU` 从 mg/dL 换算为 mmol/L（系数 0.0555），保留 2 位小数。
4. `NOTE` 仅去首尾空格。
5. 按 sample_id + collection_date 去重，保留非空字段最多的一条。
```

### `case.json`（示例）

```json
{
  "case_id": "example-001",
  "data_files": ["lab_export.csv"],
  "dictionary": "data_dictionary.md",
  "workorder": "cleaning_workorder.md"
}
```

### 调用

```bash
python scripts/run_cleaning.py \
  --case example/case.json \
  --out example/out \
  --work example/work
```

### 示意输出（示例，非正式案例结果）

`result.json`（节选）：

```json
{
  "case_id": "example-001",
  "status": "ok",
  "cleaning_summary": {
    "rows_in": 5,
    "rows_out": 4,
    "columns_in": 5,
    "columns_out": 7,
    "n_duplicate_groups": 1,
    "n_duplicates_removed": 1,
    "n_faults": 6,
    "n_cleaning_operations": 11
  },
  "field_statistics": {
    "ALT": {
      "role": "numeric",
      "unit": "U/L",
      "n_total": 4,
      "n_valid": 3,
      "n_missing": 1,
      "missing_semantics": {
        "VALID": 3,
        "NOT_TESTED": 0,
        "BELOW_LOD": 1,
        "ENTRY_MISSING": 1,
        "TRUE_ZERO": 0
      }
    },
    "GLU": {
      "role": "numeric",
      "unit": "mmol/L",
      "source_unit": "mg/dL",
      "n_total": 4,
      "n_valid": 4,
      "missing_semantics": {
        "VALID": 3,
        "NOT_TESTED": 0,
        "BELOW_LOD": 0,
        "ENTRY_MISSING": 0,
        "TRUE_ZERO": 1
      },
      "n_converted": 3
    }
  },
  "unit_conversion": {
    "n_fields": 1,
    "all_reversible": true,
    "mappings": [
      {"field": "GLU", "from": "mg/dL", "to": "mmol/L", "factor": 0.0555}
    ]
  },
  "uncertainty_notes": [
    "字段 GLU 的值 '１２５' 含全角数字，已归一化为 125 后换算；原始字符串保留在 GLU_raw 列。"
  ]
}
```

`cleaned_table.csv`（示例）：

```csv
sample_id,collection_date,ALT,ALT_raw,GLU,GLU_raw,NOTE
S001,2024-03-01,35,35,5.11,92,
S002,2024-03-02,,−999,5.83,105,
S003,2024-03-03,<LOD,<LOD,0.00,0,fasting
S004,2024-03-04,42," 42 ",6.94,125,fullwidth
```

`quality_report.md`（示例节选）：

```markdown
# 数据质量报告（示例）

## 数据概览
- 原始行数：5 → 清洗后：4（删除 1 条近似重复）
- 原始列数：5 → 清洗后：7（新增 ALT_raw / GLU_raw 保留原值）

## 字段级问题
| 字段 | 类型 | 单位 | 缺失率 | NOT_TESTED | BELOW_LOD | ENTRY_MISSING | TRUE_ZERO | 异常 | 转换 |
|------|------|------|--------|-----------|-----------|---------------|-----------|------|------|
| ALT | numeric | U/L | 25% | 0 | 1 | 1 | 0 | 0 | 0 |
| GLU | numeric | mmol/L | 0% | 0 | 0 | 0 | 1 | 0 | 3 |

## 重复记录
- 1 组：`S001` 与 `s001 ` 归一化后同键，保留非空字段较多的一条

## 未处理 / 待确认
- 无
```

## 示例 2：无字典降级模式

只给数据不给字典：

```json
{
  "case_id": "example-002",
  "data_files": ["mystery.csv"]
}
```

调用同上。`result.json` 的 `field_statistics[*].notes` 会出现推断记录：

```json
"notes": [
  "字段 'col_1' 未在字典中，按数据推断为 numeric（依据：100% 可转 float）",
  "字段 'col_3' 未在字典中，按数据推断为 id（依据：全部唯一且形如编号）",
  "未提供数据字典，单位换算不可用，所有数值列保留原单位"
]
```

同时 `uncertainty_notes` 会记录：

```json
"uncertainty_notes": [
  "未提供数据字典：字段角色由数据推断，可能将编码型数值误判为类别字段；单位一律未换算。"
]
```

## 示例 3：Excel 多 sheet

```json
{
  "case_id": "example-003",
  "data_files": ["workbook.xlsx"],
  "sheet": "Sheet2"
}
```

若未指定 `sheet`，读第一个 sheet 并记录：

```json
"uncertainty_notes": [
  "工作簿含 3 个 sheet（Sheet1/Sheet2/Sheet3），未指定 sheet，本次仅处理 Sheet1。"
]
```

## 示例 4：故意触发降级

缺文件：

```json
{
  "case_id": "example-004",
  "data_files": ["exists.csv", "missing.csv"]
}
```

输出 `status: "partial"`，`uncertainty_notes`：

```json
[
  "文件不存在，已跳过：missing.csv",
  "已成功处理 1/2 个输入文件。"
]
```

## 接口速查

| 你要做的事 | 怎么改 |
|-----------|--------|
| 加新的缺失标记写法 | 编辑 `reference/missing_tokens.json` |
| 加新的单位换算 | 编辑 `reference/unit_conversions.json` |
| 改近似重复容差 | 在字典中设 `near_duplicate_tolerance` |
| 改去重保留策略 | 在工单中明确写；默认 `most_complete` |
| 关掉 Excel 输出 | 加 `--skip-xlsx` |
| 允许工单指定的填补 | 加 `--respect-workorder-imputation`（会高亮警告） |
| 提高日志详细度 | 加 `--log-level DEBUG` |

## 重要声明

- 以上所有数据、数字、输出均为**虚构示例**，仅用于说明接口形态。
- 正式案例由平台在评测时注入，本地不可见，本文件不冒充正式结果。
- 示例中的 `rows_in`/`rows_out`/`n_faults` 等数字仅演示结构，不是真实测量值。