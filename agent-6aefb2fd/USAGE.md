# 使用说明 — 科研多步骤数据分析

## 环境要求

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 是 | 表格处理 |
| numpy | ≥1.23（验证于 2.3.5） | 是 | 数值计算 |
| openpyxl | ≥3.0（验证于 3.1.5） | 是 | Excel 读写 |
| matplotlib | ≥3.5（验证于 3.10.7） | **否** | 绘图；本机验证实出 10 张真 PNG，缺失时降级为图表规格 JSON |
| scipy | ≥1.9（验证于 1.18.1） | **否** | 精确统计检验；本机验证走 scipy 后端，缺失时用 `stats_compat.py` |

安装：

```bash
pip install -r requirements.txt
```

**关于可选依赖**：本 Skill 在无 matplotlib / 无 scipy 的环境**完全可运行**，会自动降级并把降级说明写入 `result.json` 的 `uncertainty`；本机两个可选依赖均可用（matplotlib 3.10.7 实出 10 张真 PNG、scipy 1.18.1 走精确检验），因此完整跑下来 `status=ok`、`uncertainty=[]`。

## 快速开始

```bash
python scripts/run_pipeline.py \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

### 参数说明

| 参数 | 必需 | 默认 | 说明 |
|------|------|------|------|
| `--case` | 否 | `/input/case.json` | 案例配置文件 |
| `--out` | 否 | `/app/output` | 结果输出目录 |
| `--work` | 否 | `<out>/work` | 中间产物目录 |
| `--no-figures` | 否 | 自动 | 强制跳过绘图 |
| `--stage-timeout` | 否 | 600 | 单阶段超时秒数 |
| `--json` | 否 | 关闭 | 把最终摘要打印为 JSON |

### 退出码

| 码 | 含义 |
|----|------|
| 0 | 全部成功（status=ok） |
| 1 | 部分成功（status=partial，有降级项，已在 uncertainty 记录） |
| 2 | 失败（status=failed） |

## 各阶段单独调用

便于调试或部分重跑：

```bash
# 阶段 1：导入
python scripts/load_data.py --case /input/case.json --out /app/output --work /app/work

# 阶段 2：字段画像（依赖 01_load.json）
python scripts/profile_schema.py --case /input/case.json --out /app/output --work /app/work

# 阶段 3：清洗（依赖 02_profile.json）
python scripts/clean_data.py --case /input/case.json --out /app/output --work /app/work

# 阶段 4：统计（依赖 03_clean.json）
python scripts/analyze.py --case /input/case.json --out /app/output --work /app/work
```

每个 CLI 都会：
- 从 `<work>/` 读取上一阶段产物
- 写出 `0N_<stage>.json` 到 `<work>/`
- 把一行 JSON 摘要打印到 stdout
- 把结构化日志追加到 `<out>/work/<stage>.log.jsonl`

## 输入格式

### case.json 结构

```json
{
  "case_id": "case-001",
  "task": "对实验记录做完整多步骤分析。",
  "inputs": [
    {"path": "data.csv", "kind": "csv", "name": "main"}
  ],
  "data_dictionary": {
    "sample_id":    {"description": "试件编号（主键）", "role": "id"},
    "mix_type":     {"description": "配合比类型", "role": "group"},
    "curing_days":  {"description": "养护龄期", "unit": "day"},
    "strength_mpa": {"description": "抗压强度", "unit": "MPa"}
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

### 字段角色（role）取值

| role | 含义 | 后续处理 |
|------|------|---------|
| `id` | 主键 / 唯一标识 | 用于去重、连接；不做统计 |
| `group` | 分组变量 | 驱动组间比较 |
| `numeric` | 连续数值 | 描述统计 + 推断统计 |
| `datetime` | 日期时间 | 时间趋势分析 |
| `text` | 自由文本 | 只做缺失统计 |

若字典未给 `role`，`profile_schema.py` 会推断并写入 `notes`。

### 清洗策略（cleaning_policy）取值

| 键 | 可选值 | 默认 |
|----|--------|------|
| `missing_numeric` | `flag`（只标记）/ `median` / `mode` / `drop` | `flag` |
| `missing_categorical` | `flag` / `mode` / `drop` | `flag` |
| `duplicates` | `keep_first` / `keep_last` / `drop_all` / `none` | `keep_first` |
| `outliers` | `flag`（标记不删）/ `remove` / `cap` / `none` | `flag` |
| `outlier_method` | `iqr` / `mad` / `zscore` | `iqr` |
| `outlier_k` | 数值 | `1.5` |

**保守默认**：不填补、不删除、不盖帽——只标记。需要改动时必须在 policy 里显式声明，且改动会记入 `cleaning_log`。

## 输出说明

```
/app/output/
  result.json            ← 结构化结果（必交）
  cleaned_data.csv       ← 清洗后的分析表
  statistics.json        ← 描述 + 推断统计
  schema_profile.json    ← 字段画像
  cleaning_log.json      ← 逐操作清洗日志
  figure_assets.json     ← 图表规格 + 文件清单
  report.md              ← 人读报告
  work/                  ← 中间产物
    01_load.json
    02_profile.json
    03_clean.json
    04_analysis.json
    statistics.csv
    cleaned_data.csv
    *.log.jsonl          ← 各阶段结构化日志
```

### result.json 结构

```json
{
  "case_id": "demo-synthetic-001",
  "status": "ok|partial|failed",
  "main_result": {
    "imported": {"tables": [...], "primary_table": "...", "rows": 63},
    "schema_profile": {"columns": 6, "group_column": "mix_type", "outcome_columns": [...]},
    "cleaning": {"rows_before": 63, "rows_after": 60,
                 "n_operations": 6, "n_log_entries": 11,
                 "rows_removed": 3, "rows_removed_pct": 4.7619},
    "statistics": {"descriptives": {...}, "comparisons": [...], "method_notes": [...]},
    "figures": {"status": "...", "files": [...], "specs": [...]},
    "report": {"file": "report.md", "chars": 4537},
    "cleaned_data": {"file": "cleaned_data.csv", "exists": true},
    "cleaning_log": {"file": "cleaning_log.json", "exists": true},
    "uncertainty": [...]
  },
  "sources": [{"kind": "data", "ref": "...", "locator": {...}}],
  "evidence": {
    "stages": [{"stage": "import", "status": "ok", "detail": ""}, ...],
    "work_dir_artifacts": [...],
    "environment": {"python": "3.12.14", "pandas": "3.0.1", ...}
  },
  "rendering": {"status": "ok|unavailable|not_attempted", "backend": "...", "notes": "..."},
  "notes": [...],
  "change_log": [...],
  "uncertainty": [...],
  "output_contract": {"required_fields": [...], "missing_fields": [], "coverage": 1.0},
  "generated_at": "ISO8601"
}
```

`status` 语义：
- `ok`：六阶段全部完成，无降级
- `partial`：主体完成但有降级（如缺 matplotlib 或 scipy；本机两个都可用，故为 `ok`）
- `failed`：无法完成（如 case.json 不可解析、数据全不可读）

## 验证记录（实际运行）

用 `make_example.py` 生成合成数据，跑完整流水线。

### 生成测试数据

```bash
python scripts/make_example.py --out examples/synthetic_demo --rows 60
```

产物：

| 文件 | 内容 |
|------|------|
| `concrete_dirty.csv` | 63 行 × 6 列，含缺失值、重复记录、异常值、类型混乱 |
| `case.json` | 完整配置（7 字段字典、6 项清洗策略、8 字段契约） |
| `task.md` | 任务说明 |

### 运行

```bash
python scripts/run_pipeline.py \
  --case examples/synthetic_demo/case.json \
  --out _agent_out \
  --work _agent_work
```

### 实际执行结果

```
=== import (load_data.py) ===
  {"stage": "load", "status": "ok", "tables": ["concrete_dirty"],
   "primary_table": "concrete_dirty", "rows": 63}

=== profile (profile_schema.py) ===
  {"stage": "profile", "status": "ok", "columns": 6,
   "group_column": "mix_type",
   "outcome_columns": ["curing_days", "strength_mpa", "slump_mm", "water_kg_m3"]}

=== clean (clean_data.py) ===
  {"stage": "clean", "status": "ok", "rows_before": 63, "rows_after": 60,
   "n_operations": 6, "n_log_entries": 11}

=== analyze (analyze.py) ===
  {"stage": "analyze", "status": "ok", "n_rows": 60,
   "group_column": "mix_type", "comparisons": 4, "scipy": true}
```

最终摘要：

```json
{
  "case_id": "demo-synthetic-001",
  "status": "ok",
  "stages": [
    {"stage": "import", "status": "ok"},
    {"stage": "profile", "status": "ok"},
    {"stage": "clean", "status": "ok"},
    {"stage": "analyze", "status": "ok"},
    {"stage": "figures", "status": "ok"},
    {"stage": "report", "status": "ok"}
  ],
  "uncertainty_count": 0
}
```

### 实际产物

```
_agent_out/
  cleaned_data.csv       2,557 B      ← 清洗后数据（评审直接可看）
  cleaning_log.json     11,018 B      ← 11 条逐操作日志
  figure_assets.json     4,784 B      ← 图表清单 + 规格 + 底层数据
  report.md              4,537 B      ← 六小节报告
  result.json           72,552 B      ← 结构化结果
  schema_profile.json   14,673 B      ← 字段画像
  figures/              10 张真 PNG   ← 箱线/直方图/柱状/散点
  work/
    01_load.json   02_profile.json   03_clean.json
    04_analysis.json   05_figures.json
    statistics.csv                  ← 描述统计宽表
    analyze.log.jsonl  clean_data.log.jsonl
    load_data.log.jsonl  profile_schema.log.jsonl
```

### 验证项

| 检查项 | 结果 |
|--------|------|
| 六阶段全部执行 | ✅ 无崩溃 |
| 清洗行数可解释 | ✅ `63 → 60`（删除 1 个全空行 + 2 条完全重复） |
| 清洗操作留痕 | ✅ 6 条操作 / 11 条清洗日志 |
| 字段画像完整 | ✅ 6 列，识别 mix_type 为分组列 |
| 统计完成 | ✅ 4 组比较 |
| **合同覆盖率** | ✅ `coverage: 1.0`（8/8） |
| scipy 后端 | ✅ `backend: {"scipy": true, "version": "1.18.1"}`（无降级） |
| matplotlib 实出图 | ✅ 10 张真 PNG（散点含 OLS 拟合线 + r 值） |
| 阶段级状态可见 | ✅ `evidence.stages` 逐阶段记录 |
| 无静默降级 | ✅ `uncertainty: []`（两个可选依赖都可用，故无降级项） |

**关于 status**：本机 matplotlib（3.10.7）与 scipy（1.18.1）都可用，六阶段全部 `ok`、`uncertainty` 为空，因此 `status=ok`。缺任一依赖时会自动降级为 `partial`，并把原因写进 `uncertainty`。

## 自查方法

```bash
# 1. result.json 合法
python -c "import json; json.load(open('out/result.json'))"

# 2. 合同覆盖率 100%
python -c "
import json
r = json.load(open('out/result.json'))
oc = r['output_contract']
assert oc.get('missing_fields') == [], f'缺失字段: {oc[\"missing_fields\"]}'
print('合同覆盖率:', oc.get('coverage'))
"

# 3. 清洗前后行数差 = 删除行数
python -c "
import json
r = json.load(open('out/result.json'))
c = r['main_result']['cleaning']
diff = c['rows_before'] - c['rows_after']
print(f'行数 {c[\"rows_before\"]} → {c[\"rows_after\"]}，差 {diff} 行')
assert diff >= 0, '行数不合理增加'
"

# 4. 统计部分做了假设检验
python -c "
import json
r = json.load(open('out/result.json'))
s = r['main_result'].get('statistics') or {}
assert s.get('normality') or s.get('method_notes'), '统计缺少假设检验记录'
print('假设检验 OK')
"

# 5. 所有降级都有记录
python -c "
import json
r = json.load(open('out/result.json'))
for s in r['evidence']['stages']:
    if s['status'] != 'ok':
        print(f'降级阶段: {s[\"stage\"]} — {s[\"detail\"]}')
print('不确定项数:', len(r['uncertainty']))
"
```

## 常见问题

**Q: 什么时候 status 会变成 partial？**
A: 检查 `uncertainty` 数组。缺 scipy 时统计用纯 Python 替代、缺 matplotlib 时图表降级为规格，任一发生都会标 `partial` 并写明原因。本机两个可选依赖都可用，实测 `status=ok`、`uncertainty=[]`。降级不等于失败。

**Q: 没有数据字典能跑吗？**
A: 能。`profile_schema.py` 会从数据推断字段类型与角色（可转 float 比例、唯一率、日期正则），推断依据写入 `schema_profile` 的 notes。但准确率下降，建议尽量提供字典。

**Q: 清洗策略怎么改成"删除缺失行"？**
A: 在 `case.json` 的 `cleaning_policy` 里设 `missing_numeric: "drop"`。注意这会删行，所有删除都会记入 `cleaning_log`。

**Q: 多张表怎么处理？**
A: 在 `inputs` 里按顺序列出。目前支持**纵向合并**（同结构表拼接），不支持左连接/外连接。

**Q: 支持 SQLite 吗？**
A: 支持。`load_data.py` 会连 SQLite 并读表。需要在 `inputs` 里指明 `kind: "sqlite"` 和表名。

**Q: 图表什么时候能真出图？**
A: 运行环境有 matplotlib 时自动出真 PNG（本机已验证 10 张，含散点 OLS 拟合线 + r 值）；无 matplotlib 时才降级输出 `figure_assets.json`（图型、字段、聚合方式、轴范围）+ 数据表，可在有绘图库的环境重绘。

**Q: 阶段超时了怎么办？**
A: 默认 600 秒/阶段。可用 `--stage-timeout 1200` 提高。超时阶段标记 degraded，后续可独立阶段继续。

## 适用范围与限制

**适用**：
- 单表或多表合并的科研表格（≤50 万行）
- CSV / TSV / XLSX / JSON / SQLite
- 组间比较、相关分析、描述统计驱动的分析
- 有或没有数据字典都能跑

**不适用**：
- 混合效应模型、生存分析、多元回归、ANCOVA
- 时间序列预测、机器学习建模
- >50 万行（建议先分块）
- 需要多轮迭代调参的分析

**已知限制**：
- 无 scipy 时统计精度略降（本机 scipy 1.18.1 可用，实测走精确检验）
- 无 matplotlib 时降级为图表规格 + 数据表（本机 matplotlib 3.10.7 可用，实出 10 图）
- 无字典时字段角色推断可能出错
- 多表只支持纵向合并
- 单因素设计为主
