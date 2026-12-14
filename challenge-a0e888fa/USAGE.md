# 使用说明 — 科研数据清洗与处理

## 环境要求

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | 3.10+ | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 表格处理 |
| numpy | ≥1.23（验证于 2.3.5） | 数值计算 |
| openpyxl | ≥3.0（验证于 3.1.5） | Excel 读写 |

安装：

```bash
pip install -r requirements.txt
```

无需 scipy、无需 matplotlib。所有统计量（IQR、MAD、偏度、峰度）用 pandas/numpy 自实现。

## 快速开始

```bash
python scripts/run_cleaning.py \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

### 参数说明

| 参数 | 必需 | 默认 | 说明 |
|------|------|------|------|
| `--case` | 是 | — | 案例配置文件（case.json）路径 |
| `--out` | 是 | — | 结果输出目录 |
| `--work` | 否 | `<out>/work` | 中间产物工作目录 |
| `--respect-workorder-imputation` | 否 | 关闭 | **仅当工单明确要求数值填补时**才启用。启用后会违反"不插补"默认红线，并在 uncertainty 中高亮 |
| `--skip-xlsx` | 否 | 关闭 | 不生成 Excel 副本 |
| `--log-level` | 否 | INFO | 日志级别（DEBUG/INFO/WARNING/ERROR） |

### 退出码

| 码 | 含义 |
|----|------|
| 0 | 成功（status=ok 或 partial 且无致命错误） |
| 1 | 部分失败（status=partial，有降级项，已在 uncertainty 记录） |
| 2 | 致命失败（status=failed，无法产出清洗表） |

## 输入格式

### case.json 结构

```json
{
  "case_id": "case-001",
  "title": "案例标题（可选）",
  "task": "任务说明（可选）",
  "data_files": ["table1.csv", "table2.csv"],
  "dictionary": "data_dictionary.md",
  "workorder": "cleaning_workorder.md",
  "output_contract": {
    "required": true,
    "schema": {
      "type": "object",
      "required": ["case_id", "cleaning_summary", "..."],
      "properties": { "...": { "type": "object" } }
    }
  }
}
```

**字段说明**：

| 字段 | 必需 | 说明 |
|------|------|------|
| `case_id` | 强烈建议 | 原样写入 result.json。缺失时用 `"unknown"` 并记 uncertainty |
| `data_files` | 是 | 待清洗文件列表（相对 case.json 所在目录或绝对路径） |
| `dictionary` | 否 | 数据字典路径。**缺失时走推断模式**，可信度下降并记录 |
| `workorder` | 否 | 清洗工单路径。缺失时只做保守处理（标记不删除） |
| `output_contract` | 否 | 结果契约。缺失时输出完整默认结构 |

### 数据字典格式（Markdown 或 JSON 均可）

Markdown 示例：

```markdown
# 数据字典

## 字段说明

| 字段 | 语义 | 单位 | 允许范围 | 缺失约定 |
|------|------|------|---------|---------|
| sample_id | 样品编号 | — | 6位字母数字 | 必填 |
| collection_date | 采集日期 | — | ISO 8601 | 必填 |
| ALT | 丙氨酸氨基转移酶 | U/L | 0–2000 | 空=未检测，-999=录入缺失 |
| GLU | 血糖 | mg/dL | 0–600 | <LOD 表示低于检出限 |
```

JSON 示例：

```json
{
  "fields": {
    "sample_id": {"role": "id", "required": true},
    "ALT": {"role": "numeric", "unit": "U/L", "range": [0, 2000],
            "missing_convention": "-999=entry_missing, ''=not_tested"},
    "GLU": {"role": "numeric", "unit": "mg/dL", "range": [0, 600]}
  },
  "primary_key": ["sample_id", "collection_date"],
  "near_duplicate_tolerance": 0.01
}
```

### 清洗工单格式

工单用自然语言 + 结构化条目混合。Skill 会逐条解析，无法解析的条目记 `uncertainty`。

```markdown
# 清洗工单

1. 将 `GLU` 字段从 mg/dL 换算为 mmol/L，保留 2 位小数。
2. `ALT` 字段中 `-999` 视为录入缺失，不参与后续分析。
3. `sample_id` 统一转为大写，前导零补足 6 位。
4. `NOTE` 字段仅去首尾空格，内容不改。
5. 按 `sample_id` + `collection_date` 去重，保留非空字段最多的一条。
```

## 输出说明

```
/app/output/
  result.json                  ← 结构化结果（必交）
  cleaned_table.csv            ← 清洗后的表
  cleaned_table.xlsx           ← 同上，Excel 格式
  cleaning_log.csv             ← 变更日志（表格视图）
  cleaning_log.json            ← 变更日志（结构化）
  quality_report.md            ← 字段级质量报告（人读）
  quality_payload.json         ← 质量报告（结构化，与 md 同源）
  fault_report.json            ← 存储/编码故障清单
  duplicate_report.json        ← 重复组明细
  unit_mappings/
    index.json                 ← 换算总表（含 all_reversible 标志）
    <field>.json               ← 分字段换算明细
```

### result.json 结构

```json
{
  "case_id": "...",
  "cleaning_summary": {
    "rows_in": 18, "rows_out": 18, "columns_in": 10, "columns_out": 15,
    "n_duplicate_groups": 2, "n_duplicates_removed": 2,
    "n_faults": 8, "n_cleaning_operations": 34,
    "changes": ["..."], "inputs": ["..."]
  },
  "cleaned_output": {
    "file": "cleaned_table.csv", "format": "csv",
    "encoding": "utf-8-sig", "rows": 18, "columns": 15, "xlsx_file": "cleaned_table.xlsx"
  },
  "field_statistics": {
    "<field>": {
      "role": "numeric", "unit": "U/L",
      "n_total": 18, "n_valid": 16, "n_missing": 2, "missing_rate": 0.111,
      "missing_semantics": {"VALID": 16, "NOT_TESTED": 1, "BELOW_LOD": 1,
                            "ENTRY_MISSING": 0, "TRUE_ZERO": 0},
      "n_outliers": 0, "outlier_counts": {}, "outlier_thresholds": {},
      "n_changed": 3, "n_converted": 0, "n_conversion_refused": 0,
      "n_capped": 0, "n_removed": 0, "notes": []
    }
  },
  "duplicate_handling": {"n_groups": 2, "n_removed": 2, "key": ["..."], "strategy": "most_complete"},
  "outlier_handling": {"n_flagged": 0, "n_removed": 0, "methods": ["iqr", "mad"]},
  "unit_conversion": {"n_fields": 0, "all_reversible": true, "mappings": [...]},
  "fault_diagnosis": [{"field":"...","fault_type":"...","n_affected":N,"examples":[...],"disposition":"..."}],
  "uncertainty_notes": ["..."],
  "status": "ok|partial|failed",
  "generated_at": "ISO8601"
}
```

`status` 语义：
- `ok`：全部要求完成，无阻断问题
- `partial`：主体完成但有降级/无法验证项（`uncertainty_notes` 中逐条说明）
- `failed`：关键产物未产出（`uncertainty_notes` 说明原因）

## 验证记录（实际运行）

用自建 fixture 做了端到端验证。

### Fixture 构成（`_selfcheck/fixture/`）

| 文件 | 内容 |
|------|------|
| `lab_export.csv` | 18 行 × 10 列化验室汇总表，8 类人为故障 |
| `data_dictionary.md` | 字段语义、单位、允许范围、缺失约定 |
| `cleaning_workorder.md` | 清洗工单（单位换算、缺失处理、去重策略） |
| `case.json` | 完整 output_contract（9 个必填字段） |

### 注入的故障类型

1. UTF-8 BOM 头（`\ufeff`）
2. 数值列混入带单位字符串（`12 mg/L`）
3. 三种缺失写法混用（`''` / `NA` / `-999`）
4. `<LOD` 检出限标记
5. 真值 `0`（与缺失共存，验证不误判）
6. 全角数字（`１２．５`）
7. 首尾空格 padding
8. 近似重复记录（编号大小写不同 + 单位写法不同）

### 运行命令

```bash
python scripts/run_cleaning.py \
  --case _selfcheck/fixture/case.json \
  --out _selfcheck/out \
  --work _selfcheck/_probe
```

### 实际结果

```json
{
  "case_id": "fixture-a0e888fa-selfcheck",
  "status": "ok"
}
```

| 检查项 | 实测结果 |
|--------|---------|
| 四类缺失语义分开计数 | ✅ VALID / NOT_TESTED / BELOW_LOD / ENTRY_MISSING / TRUE_ZERO 分别计数 |
| 真值 0 未被误判为缺失 | ✅ `TRUE_ZERO` 独立计数 |
| 重复识别 | ✅ 2 组，删除 2 行，键 `['sample_id','collection_date']`，策略 `most_complete` |
| 故障识别 | ✅ 8 条，`fault_report.json` 逐条含类型与处置 |
| 清洗操作留痕 | ✅ 34 条操作记录 |
| 质量报告一致性断言 | ✅ 通过 |
| 单位映射可反算 | ✅ `all_reversible: true` |
| result.json 九字段齐全 | ✅ |

## 自查方法

交付前逐条核对：

```bash
# 1. result.json 是合法 JSON
python -c "import json; json.load(open('out/result.json'))"

# 2. 四类缺失语义分开计数
python -c "
import json
r = json.load(open('out/result.json'))
for f, s in r['field_statistics'].items():
    print(f, s.get('missing_semantics'))
"

# 3. 确认没有数值插补（检查 cleaning_log 是否有 imputation 操作）
python -c "
import json
log = json.load(open('out/cleaning_log.json'))
imp = [e for e in log if 'imput' in str(e).lower()]
print('插补操作条数:', len(imp))
assert len(imp) == 0, '检测到插补，违反红线'
"

# 4. 报告数字与清洗表一致
python -c "
import json, pandas as pd
r = json.load(open('out/result.json'))
df = pd.read_csv('out/cleaned_table.csv')
assert r['cleaned_output']['rows'] == len(df), '行数不一致'
assert r['cleaned_output']['columns'] == len(df.columns), '列数不一致'
print('一致性 OK')
"

# 5. 单位映射可反算
python -c "
import json
idx = json.load(open('out/unit_mappings/index.json'))
assert idx.get('all_reversible', False), '存在不可反算的换算'
print('可反算 OK')
"
```

## 常见问题

**Q: 为什么不做缺失值填补？**
A: 本题组织方明确要求"不要对缺失/无效源值做数值插补"。本 Skill 把这条作为硬性红线。缺失值只标记、不填补。若工单明确要求填补，需加 `--respect-workorder-imputation` 参数，且会在 uncertainty 中高亮标注。

**Q: 为什么不做统计推断？**
A: 同样是因为组织方声明"不要推断群体统计"。本 Skill 只做清洗。需要统计推断请用统计分析类 Skill。

**Q: 没有数据字典能跑吗？**
A: 能，但走推断模式。字段角色靠数据特征推断（可转 float 比例、唯一值数、日期正则匹配），推断依据与置信度写入 `field_statistics[*].notes`。准确率下降，建议尽量提供字典。

**Q: 单位换算表没覆盖我的单位怎么办？**
A: 在 `reference/unit_conversions.json` 中添加条目。格式：

```json
{
  "mg/L": {"to": {"μg/mL": {"factor": 1.0, "offset": 0.0}}},
  "mg/dL": {"to": {"mmol/L": {"factor": 0.0555, "offset": 0.0, "note": "葡萄糖，分子量 180.16"}}}
}
```

`factor` 与 `offset` 必须填。Skill 会验证 `(converted - offset) / factor == original` 在浮点容差内。

**Q: 近似重复判定太松/太紧怎么办？**
A: 在字典中设置 `near_duplicate_tolerance`（相对差阈值）。无字典时默认 1%。

## 适用范围与限制

**适用**：
- 单表或多表合并的表格清洗（≤50 万行）
- CSV / TSV / XLSX / SQLite
- 有或没有数据字典都能跑

**不适用**：
- 图像、PDF 内表格、扫描件（需先 OCR）
- 统计推断（本 Skill 明确不做）
- 缺失率 >70% 的字段（会标记但不做判断）

**已知限制**：
- 无字典时字段角色推断可能出错
- 近似重复容差依赖字典配置
- 单位换算表需人工扩展
- 编码彻底损坏时原字符无法恢复
- >50 万行建议分块
- 未在真实仪器导出文件上验证，只在自建 fixture 上验证