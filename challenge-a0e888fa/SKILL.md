---
name: scientific-data-cleaning
description: Clean and standardize messy scientific data exports (dirty CSV/TSV/Excel/SQLite) into a reproducible cleaned table plus a field-level quality report. Separates four distinct missing-value semantics (not-tested / below-LOD / entry-missing / true-zero), identifies exact and near-duplicate records, normalizes units with a reversible mapping, and logs every change. Use when a lab or instrument export must be made analysis-ready and auditable without imputing source values.
---

# 科研数据清洗与处理

把仪器导出、手工转录、多来源汇总的"脏"科研表格，清洗成**可分析、可复核、可反推**的干净表，并产出一份**数字与清洗表严格一致**的质量报告。

## 这个 Skill 解决什么问题

科研数据在进入分析之前往往要经过一段很脏的路：仪器导出的宽表列名是缩写；缺失值有的写成空格、有的写成 `-999`；同一个样品在三个表里出现三次，单位一处是 `mg/L`、一处是 `μg/mL`；异常值可能是真实高值，也可能是加样失误；数据质量报告最后一页的数字，和清洗后的表对不上。

现有 Agent 的典型失败：直接给一段通用脚本，不读数据字典和字段语义；缺失值按列均值一填了事，把"未检测"和"检测为 0"混为一谈；去重只删整行完全相同的记录，近似重复留在表里；格式转换丢掉精度，或把日期转成文本；质量报告靠自然语言描述，数字与结果表不一致；失败时直接覆盖原文件，无法回退。

本 Skill 用**五段式清洗流水线 + 全程留痕**把这套流程固定下来：读字典 → 故障识别 → 语义分类 → 分字段处理 → 质量报告，每一步的输入、规则、影响行数都落盘。

## ⚠️ 硬性红线（本题组织方特别声明，必须遵守）

本题的案例是**已发表汇总表的转录 + 人为注入的存储/编码故障**，**不是原始实验数据**。因此：

1. **不得做群体统计推断**——不要从清洗后的表推断总体参数、显著性、置信区间。本 Skill 只做清洗，不做推断统计。
2. **不得对缺失/无效源值做数值插补**——缺失值只能**标记**或**按 worklist 明确指定的规则处理**。绝不用均值、中位数、众数、插值、前向填充、模型预测来填补数值。
3. 若 cleaning workorder **明确要求**某种填补，必须照做，但要在 `result.json` 的 `uncertainty` 中用最醒目的措辞标注：`"按 workorder 第 N 条执行了数值填补（策略=X），这违反了'不插补'默认红线，仅因 workorder 明确要求"`。
4. 不存在 `quality-gold.md` 运行时文件——不要去找它，不要假装引用它。

## 何时使用 / 何时不用

**使用**：
- 拿到仪器/实验室/LIMS 导出的 CSV、TSV、Excel，需要清洗成分析就绪表
- 多张表需要合并，字段名/单位/主键对不齐
- 需要一份能交给导师/评审的字段级质量报告
- 需要证明"我改了什么、为什么改、改了多少行"

**不用**：
- 需要统计推断、假设检验、建模 → 用统计分析类 Skill
- 需要出图 → 用可视化类 Skill
- 原始数据本身不可信且无数据字典 → 先要求提供字典，不要猜

## 输入契约

运行时输入（平台注入）：

```
/input/case.json          ← 案例配置：数据文件路径、cleaning workorder、数据字典位置、output_contract
/input/task.md            ← 任务说明
（数据文件本身：CSV / TSV / XLSX / SQLite，路径由 case.json 给出）
```

`case.json` 的关键字段（缺一不可，缺失时按下方"异常处理"降级）：

| 字段 | 含义 | 缺失时 |
|------|------|--------|
| `case_id` | 案例标识，必须原样写入 result.json | 用 `"unknown"` 并在 uncertainty 记录 |
| `data_files` / `inputs` | 待清洗文件路径列表 | 扫描 `/input` 下所有 csv/tsv/xlsx/db |
| `data_dictionary` | 字段语义、单位、允许范围的字典文件路径 | 从数据本身推断，并把推断依据写入 `field_statistics[*].notes` |
| `cleaning_workorder` | 清洗工单（明确的处理指令） | 只做保守处理（标记不删除），并在 uncertainty 记录 |
| `output_contract` | 结果契约，列出 result.json 必填字段 | 输出完整默认结构 |

## 输出契约

写入 `/app/output/`：

| 文件 | 内容 | 完成标准 |
|------|------|---------|
| `result.json` | 结构化结果，含 `case_id` + `output_contract` 全部字段 | 合法 JSON，字段齐全 |
| `cleaned_table.csv` | 清洗后的表（UTF-8-SIG，Excel 可直接打开） | 行数可解释，列与字典一致 |
| `cleaned_table.xlsx` | 同上，Excel 格式 | 可打开，无公式错误 |
| `cleaning_log.csv` / `cleaning_log.json` | 逐字段逐操作的变更日志 | 每条含 原值→新值→依据 |
| `quality_report.md` | 字段级质量报告（人读） | 所有数字与 cleaned_table 一致 |
| `quality_payload.json` | 质量报告的结构化版本 | 与 md 同源 |
| `fault_report.json` | 识别到的存储/编码故障清单 | 每条含类型、位置、处置 |
| `duplicate_report.json` | 重复组明细（精确 + 近似） | 每组含成员、判定依据、保留策略 |
| `unit_mappings/index.json` | 单位换算映射表（可反算） | 含 source_unit / target_unit / factor / offset |

## 核心流程（五步）

### 第 1 步 · 读字典与工单（不读就清洗 = 盲改）

1. 读 `data_dictionary`：拿到每个字段的**语义**（id / numeric / categorical / date / text / unit-bearing）、**单位**、**允许范围**、**缺失约定**。
2. 读 `cleaning_workorder`：拿到**明确要求**的处理指令（哪些字段要转换、哪些值要标记为缺失、哪些重复要合并）。
3. **把字典和工单原样存档**到 `/app/work/00_inputs/`，后续所有判断都要能追溯到这两份文件的具体条目。

脚本：`scripts/load_table.py`（读文件）+ `scripts/detect_faults.py`（故障扫描）

### 第 2 步 · 识别故障（不识别就转换 = 掩盖问题）

对每个字段扫描以下故障类型，写进 `fault_report.json`：

| 故障类型 | 检测方法 | 典型样例 |
|---------|---------|---------|
| `encoding_corruption` | 尝试 utf-8 / gbk / latin-1 解码，出现替换字符 `�` 或高频非打印字符 | `mg/L` 变成 `mg��L` |
| `numeric_as_text` | 列中 >50% 值可被 `float()` 解析但 dtype 是 object | `"1,234.5"`、`"3.2E-4"`、`" 42 "` |
| `unit_mixed_in_field` | 同一列中出现多个单位标记 | `"12 mg/L"` 与 `"0.012 mg/mL"` 混在一列 |
| `unit_in_header` | 列名里带单位而值里没有 | 列名 `GLU (mg/dL)` |
| `date_misaligned` | 日期列中出现 1900 年前的年份、或月份>12 | `2024-13-05`、`01/02/03` 歧义 |
| `decimal_comma` | 值形如 `1,5` 且同列其他值形如 `1.5` | 欧洲十进制逗号 |
| `fullwidth_chars` | 含全角数字/标点 `０-９．，` | `１２．５` |
| `whitespace_padding` | 首尾有空格、或含不换行空格 `\u00a0` | `" 0.85 "` |
| `negative_sentinel` | 出现 `-999`、`-9999`、`-1` 且与字段范围不符 | 缺失被编码成 `-999` |
| `truncated_precision` | 原值有效位 > 目标类型精度 | `0.123456789` 存成 `0.12` |
| `bom_present` | 文件头有 `\ufeff` | Excel 导出常见 |

每条故障记录：`{"field": "...", "fault_type": "...", "n_affected": N, "examples": [...], "disposition": "..."}`

### 第 3 步 · 缺失语义分类（本题最核心）

**必须把以下四类分开，绝不能合并**：

| 语义 | 判定依据（按优先级） | 处理 |
|------|---------------------|------|
| `NOT_TESTED`（未检测） | 值 ∈ {空, `NA`, `N/A`, `n/a`, `null`, `NULL`, `--`, `-`}；或字典明确说明该字段可空表示未测 | **标记为缺失，不填补**；在报告中单列计数 |
| `BELOW_LOD`（低于检出限） | 值 ∈ {`<LOD`, `<LOQ`, `BDL`, `ND`, `n.d.`, `<0.01`} 等带比较符或缩写 | **标记为 `censored`，保留比较符原文**；不得替换成 0 或 LOD/2 |
| `ENTRY_MISSING`（录入缺失） | 值 ∈ {`-999`, `-9999`, `999`, `9999`, `#N/A`, `ERR`} 且该值超出字典允许范围 | **标记为缺失**，并记录"疑似 sentinel 值" |
| `TRUE_ZERO`（真值 0） | 值 == `0` 或 `0.0`，且字典允许范围包含 0 | **保留为 0，绝不是缺失** |

脚本：`scripts/missing_semantics.py`（判定器）+ `reference/missing_tokens.json`（可扩展字典）

**输出**：每个字段的 `missing_semantics` 计数，例如：
```json
"missing_semantics": {"VALID": 152, "NOT_TESTED": 8, "BELOW_LOD": 3, "ENTRY_MISSING": 2, "TRUE_ZERO": 15}
```

### 第 4 步 · 分字段处理（每步留痕）

按字典里的字段角色分别处理：

| 字段角色 | 处理 |
|---------|------|
| `id` | 归一化：去首尾空格、统一大小写策略、编号补零到固定宽度。**不删改原始值**，新值写新列 `_normalized` |
| `numeric` | 转数值（处理十进制逗号、全角、千分位、科学计数法）→ 按字典范围检查 → 异常值判定（见下）→ 单位换算 |
| `categorical` | 归一化（大小写、同义词合并，如 `M`/`male`/`男`）→ 记录合并映射 |
| `date` | 解析（优先 ISO 8601，其次字典指定格式）→ 保留时区信息 → **不以文本形式存日期** |
| `text` | 去首尾空格、统一换行符、保留原始内容到 `_raw` 列 |

**异常值判定**（三档，必须给出理由）：
- `physical_violation`：超出字典允许范围（如 pH > 14）→ **必须标记为无效**，写入 fault_report
- `statistical_outlier`：IQR 法（超出 Q1-1.5·IQR 或 Q3+1.5·IQR）或 MAD 法（|x-median| > 3.5·MAD）→ **保留原值但标记**，在 uncertainty 说明"统计异常，未剔除，需人工确认"
- `plausible_high`：在范围内但接近上限 → **保留，不标记**

**绝不做**：删除"异常"行、对异常值做 winsorize/盖帽（除非 workorder 明确要求，且要记录）

**重复记录处理**（`scripts/dedupe.py`）：
1. **精确重复**：全字段完全一致 → 保留一条，记录删除
2. **近似重复**：按主键（样品编号 + 时间戳，或字典指定的 key）分组，组内比较：
   - 主键归一化后再比较（大小写、空格、前导零、单位统一）
   - 组内如果数值字段差异在容差内（字典指定或用相对差 <1%），判为近似重复
   - 保留策略：`most_complete`（非空字段最多）> `earliest`（时间最早）> `first`
3. 每一组都写进 `duplicate_report.json`：`{"key": "...", "members": [...], "match_type": "exact|near", "kept": "...", "reason": "..."}`

**单位换算**（`scripts/convert_units.py`）：
- 从 `reference/unit_conversions.json` 读换算表
- **必须可反算**：记录 `factor` 与 `offset`，并验证 `(converted - offset) / factor == original`（在浮点容差内）
- 换算后**保留原值列**：`<field>_raw`（原值和原单位）+ `<field>`（换算值）
- 未知单位：**不猜**，保留原值并标记 `unit_conversion_refused`

### 第 5 步 · 生成质量报告（数字必须同源）

`scripts/quality_report.py` 必须从**同一个结果对象**生成 md 和 json，禁止分别计算两遍。

报告必含：

| 小节 | 内容 |
|------|------|
| 数据概览 | 行数（原始 → 清洗后）、列数、文件列表、编码检测结果 |
| 字段级问题清单 | 每个字段一行：类型、单位、缺失率、四类缺失计数、异常条数、重复组、转换次数 |
| 重复记录 | 组数、删除行数、每组判定依据 |
| 单位换算 | 涉及字段、换算方向、条数、是否可反算 |
| 故障清单 | 每类故障的条数与处置 |
| 未处理/待确认 | 无法判定的项，逐条列出 |

**一致性校验**（`quality_report.py` 内置）：
```python
assert report["rows_out"] == len(cleaned_df)
assert report["columns_out"] == len(cleaned_df.columns)
for f, s in report["field_statistics"].items():
    assert s["n_total"] == len(cleaned_df)
    assert s["n_missing"] == cleaned_df[f].isna().sum() + (cleaned_df[f] == "<LOD").sum() ...
```
校验失败 → 直接抛异常，不允许出报告。

## 异常处理（必读）

| 情况 | 处置 | 记录位置 |
|------|------|---------|
| 文件不存在 / 路径无效 | 跳过该文件，继续处理其余；status=partial | `uncertainty` |
| 文件完全无法解码（三种编码都失败） | 用 `errors='replace'` 读入并**标记所有替换字符位置**；status=partial | `fault_report.json` + `uncertainty` |
| 表为空（0 行） | 输出空表 + 说明；status=failed（无法完成清洗任务） | `uncertainty` + `notes` |
| 某列全部为缺失 | 该列保留，`n_valid=0`，不做任何填补；标记 `column_all_missing` | `fault_report.json` |
| 字典缺少某字段条目 | 按数据推断角色，写入 `field_statistics[*].notes = "字段 X 未在字典中，按数据推断为 numeric（依据：95% 可转 float）"` | `notes` |
| workorder 引用了不存在的字段 | 记录 `workorder_field_not_found`，跳过该条，继续其余 | `uncertainty` |
| 主键冲突（同 key 多行且无法判定保留谁） | 保留全部，标记 `unresolved_duplicate_group`，**不擅自删除** | `uncertainty` |
| 单位未知 | 保留原值，标记 `unit_conversion_refused`，不猜 | `fault_report.json` |
| Excel 有多个 sheet | 按 case.json 指定；未指定则读第一个并在 uncertainty 记录"仅处理了 sheet X，共 N 个" | `uncertainty` |
| 输出目录不可写 | 明确报错，status=failed，action_required | `result.json` |

**绝不静默**：任何跳过、降级、无法判定，都必须出现在 `uncertainty` 数组里，且措辞要能让读者直接判断影响。

## 自查清单（交付前逐条过）

- [ ] `result.json` 合法 JSON，含 `case_id` 与 `output_contract` 全部字段
- [ ] `status` 与实际完成度相符（ok / partial / failed）
- [ ] 四类缺失语义**分开计数**，`TRUE_ZERO` 没有被当成缺失
- [ ] **没有**对任何数值做均值/中位数/插值填补
- [ ] 每个单位换算都能用映射表反算回原值
- [ ] `quality_report.md` 的每个数字都能在 `cleaned_table.csv` 中复算出来
- [ ] 每条清洗操作都在 `cleaning_log` 里有 原值→新值→依据
- [ ] 所有跳过/降级都写进了 `uncertainty`
- [ ] 包内无 `.pyc` / `__pycache__` / 任何二进制文件

## 依赖与版本

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | 3.10+ | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 表格处理 |
| numpy | ≥1.23（验证于 2.3.5） | 数值计算 |
| openpyxl | ≥3.0（验证于 3.1.5） | Excel 读写 |

无 scipy / matplotlib 依赖。所有统计量（IQR、MAD、偏度峰度）用 pandas/numpy 自实现。

## 适用范围与限制

**适用**：
- 单表或多表合并的表格清洗（≤50 万行）
- CSV / TSV / XLSX / SQLite
- 有或没有数据字典都能跑（无字典时走推断模式，可信度降低并记录）

**不适用**：
- 图像、PDF 内的表格、扫描件（需先 OCR，属其他 Skill）
- 需要统计推断（本 Skill 明确不做）
- 缺失率 >70% 的字段（无法可靠处理，会标记但不做判断）

**已知限制**：
- 无字典时字段角色推断可能出错（会在 notes 里标注推断依据与置信度）
- 近似重复的容差判定依赖字典；无字典时用 1% 相对差，可能漏判或误判
- 极大文件（>50 万行）建议先分块
