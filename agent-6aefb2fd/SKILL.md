---
name: multistep-data-analysis
description: Orchestrate a complete scientific data analysis from raw table to reviewable report — import, schema profiling, cleaning, statistics, visualization, and report generation — with every step's artifact persisted and reconciled. Reads the case's data dictionary to align fields, logs every cleaning operation with before/after row counts, gates statistics on assumption checks, and keeps report numbers sourced from the same result object. Use when a researcher hands over a raw export plus a request and expects an end-to-end analysis that others can re-run and check.
---

# 科研多步骤数据分析

把一批原始表格加一句需求，推进到一份**能放进组会材料、能被别人复算**的分析结果。

## 这个 Skill 解决什么问题

科研人员交给 Agent 的往往不是一道干净的编程题，而是一批原始表格加一句需求：这份实验记录里缺失值和重复记录怎么处理，几个分组之间有没有差异，结果该画成什么图，最后能不能给我一份能放进组会材料的说明。

这类任务的真实形态是**多步骤编排**——导入数据、核对字段、清洗、做统计、出图、写报告，每一步都依赖上一步的产物。任何一步口径走偏，后面的数字和图形就整体失真。

现有 Agent 的典型失败：

- 任务边界不清，不知道要读到哪张表、算到哪一列
- 输入输出不固定，换一份同结构的数据就跑不动
- 过程不可复核，只剩一个结论和一张截图
- 关键证据缺失，清洗掉了多少行、按什么规则筛的、异常值怎么定的都说不清
- 失败后无法定位或恢复，只能从头再来

本 Skill 用**六阶段流水线 + 阶段间产物落盘 + 合同字段校验**把这套编排固定下来：任何一步的输入、规则、输出、影响都可追溯，任何阶段失败都不阻断后续可独立完成的阶段。

## 何时使用 / 何时不用

**使用**：
- 拿到一份原始导出表 + 一个分析需求，需要端到端产出分析结果与报告
- 需要交付"导入→清洗→统计→图表→报告"完整链条
- 需要证明每一步做了什么、影响多少行
- 需要换一份同结构数据也能跑（inputs/outputs 稳定）

**不用**：
- 只做清洗不分析 → 用数据清洗类 Skill
- 只做统计推断 → 用统计分析类 Skill
- 只出图 → 用可视化类 Skill
- 需要喂给模型的专用特征工程 → 超出本 Skill 范围
- 需要论文级复现（含超参搜索、多轮迭代）→ 本 Skill 是单轮分析

## 输入契约

```
/input/case.json     ← 案例配置
/input/task.md       ← 任务说明
/input/<数据文件>     ← CSV / TSV / XLSX / JSON / SQLite（路径由 case.json 给出）
```

### case.json 结构

```json
{
  "case_id": "case-001",
  "task": "对实验记录做完整多步骤分析：导入→字段核对→清洗→统计→可视化→报告。",
  "inputs": [
    {"path": "concrete_dirty.csv", "kind": "csv", "name": "concrete_dirty"}
  ],
  "data_dictionary": {
    "sample_id":     {"description": "试件编号（主键）", "role": "id"},
    "mix_type":      {"description": "配合比类型", "role": "group"},
    "curing_days":   {"description": "养护龄期", "unit": "day"},
    "strength_mpa":  {"description": "抗压强度", "unit": "MPa"}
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

**字段说明**：

| 字段 | 必需 | 缺失时行为 |
|------|------|-----------|
| `case_id` | 强烈建议 | 用 `"unknown"` 并记 uncertainty |
| `task` | 否 | 从列名与字典推断分析意图并记录 |
| `inputs` / `data_files` | 是 | 扫描 `/input` 下所有表格文件 |
| `data_dictionary` | 否 | 从数据推断字段角色与单位，推断依据写入 profile notes |
| `cleaning_policy` | 否 | 用保守默认策略（缺失标记不填补、异常标记不删、重复保留首条） |
| `output_contract` | 否 | 输出完整默认结构 |

## 输出契约

写入 `/app/output/`：

| 文件 | 内容 | 完成标准 |
|------|------|---------|
| `result.json` | 结构化结果 + `case_id` + output_contract 全部字段 | 合法 JSON，合同覆盖率 100% |
| `cleaned_data.csv` | 清洗后的分析表 | 行数可解释，与 cleaning_log 一致 |
| `statistics.json` | 描述统计 + 推断统计 + 方法说明 | 与 report 数字同源 |
| `schema_profile.json` | 字段画像（类型、缺失率、唯一值、量纲、异常候选） | 覆盖全部字段 |
| `cleaning_log.json` | 逐操作清洗日志 | 每条含 原值→新值→依据 |
| `figure_assets.json` | 图表规格 + 文件清单；matplotlib 可用时产出真 PNG，缺失时为规格 JSON 替代 | 每张图可复算 |
| `report.md` | 人读报告 | 所有数字可复算 |

## 核心流程（六阶段）

### 阶段 1 · 数据导入（`scripts/load_data.py`）

- 支持 CSV / TSV / Excel / JSON / SQLite
- **编码嗅探**：utf-8 → utf-8-sig → gbk → gb18030 → latin-1 逐级降级，记录实际使用的编码
- **分隔符检测**：`,` / `\t` / `;` / `|` 自动判定
- **多输入合并**：按 `case.json` 的 `inputs` 顺序读取；字段名不一致时走归一化匹配（大小写、空格、下划线/连字符等价）
- **主表选择**：多表时选行数最多且字段最完整的作为 primary，其余作为辅助表记录
- 产物：`<work>/01_load.json`（表清单、主表、行数、编码、来源）

### 阶段 2 · 字段画像（`scripts/profile_schema.py`）

对每个字段输出：

| 内容 | 方法 |
|------|------|
| 推断类型 | 全空→`empty`；可转 float 比例 >0.95→`numeric`；可解析日期 >0.95→`datetime`；唯一值 <20 或 唯一率 <0.05→`categorical`；否则 `text` |
| 角色 | 来自字典；无字典时按类型与唯一性推断（id / group / numeric / datetime / text） |
| 缺失率 | 空值 + 缺失标记（NA/NaN/-999 等）的占比 |
| 唯一值数 | `nunique()` |
| 量纲猜测 | 从字典 `unit` 取；无字典时从列名括号（如 `(mg/L)`）或值域猜 |
| 异常候选 | IQR 法（Q1−1.5·IQR / Q3+1.5·IQR）标记，**只标记不删** |

- 产物：`<work>/02_profile.json`

### 阶段 3 · 清洗（`scripts/clean_data.py`）

按 `cleaning_policy` 执行，**每步留痕**：

| 操作 | 默认策略 | 记录内容 |
|------|---------|---------|
| 类型转换 | 强制把目标列转为推断类型，无法转换的置为缺失 | 转换失败条数、示例 |
| 缺失处理 | `clean_frame` 按 policy；默认 `flag`（不填补） | 每列填补/标记条数与策略 |
| 重复处理 | 按主键（字典 `role: id` 的字段）或全字段去重；`keep_first` | 组数、删除行数、保留策略 |
| 异常处理 | `flag`（标记不删）；`remove` 才删 | 标记条数、方法、阈值 |
| 单位换算 | 若字典给出源/目标单位则换算 | 换算字段、系数、条数 |

**绝不静默**：所有删除/修改都记入 `cleaning_log`，含 原值、新值、依据、影响行数。

- 产物：`<work>/03_clean.json` + `<work>/cleaned_data.csv`

### 阶段 4 · 统计分析（`scripts/analyze.py`）

1. **描述统计**：n / mean / sd / median / min / max / Q1 / Q3 / 缺失数（按字段类型选指标）
2. **假设检验**（前置门控）：正态性（Shapiro-Wilk，无 scipy 时用偏度峰度或 Shapiro-Francia）、方差齐性（Levene / Brown-Forsythe）
3. **推断统计**（按设计选）：
   - 2 组独立 → Student t / Welch t / Mann-Whitney U
   - ≥3 组独立 → One-way ANOVA / Welch ANOVA / Kruskal-Wallis + 事后检验 + 多重比较校正
   - 相关 → Pearson / Spearman
4. **效应量 + CI**：与检验配套（Cohen's d / eta² / rank-biserial），带 bootstrap CI
5. **方法说明**：每个检验都输出 `reason`（引用假设检验结果）与 `alternatives_considered`

- 产物：`<work>/04_analysis.json` + `<work>/statistics.csv`

### 阶段 5 · 可视化（`scripts/make_figures.py`）

按数据形态选图型：

| 数据类型 | 分析意图 | 图型 |
|---------|---------|------|
| 连续 × 分组 | 分布比较 | box / violin |
| 连续 × 连续 | 关系 | scatter (+ 回归线) |
| 分类 × 计数 | 构成 | bar |
| 时间 × 连续 | 趋势 | line |
| 多连续变量 | 相关结构 | heatmap |

**轴完整性检查**：柱状图 y 轴不从 0 开始 → 报警；误差棒必须有明确定义（SD/SEM/CI 不混）。

**当 matplotlib 可用时**：输出真 PNG（散点含 OLS 拟合线 + Pearson r）；缺失时才输出图表规格 JSON（图型、字段、聚合方式、轴范围）+ 数据表，status 降级为 `degraded` 并记录，可在有绘图库的环境重绘。

- 产物：`<work>/05_figures.json` + 图片（若可用）

### 阶段 6 · 报告（`scripts/build_report.py`，内置兜底）

报告必含：

| 小节 | 内容 |
|------|------|
| 数据导入 | 行数、列数、编码、来源文件 |
| 字段画像 | 字段表：类型、角色、缺失率、单位 |
| 清洗 | 行数变化、操作数、每类操作摘要 |
| 统计 | 描述统计表、假设检验、选定方法+理由、检验结果、效应量+CI |
| 图表 | 图型清单、每张图的数据来源 |
| 剩余不确定性 | 逐条列出 |

**数字同源强制**：报告从 `result.json` 的同一 `main_result` 对象取数，不独立计算。

## 合同字段映射（关键机制）

平台要求 `result.json` 含 `output_contract.required_fields` 的每个字段。但各阶段产物命名不一定与契约字段名一致，所以 `run_pipeline.py` 的 `_satisfy_contract()` 会把实际产物映射到契约字段名：

| 契约字段 | 映射来源 |
|---------|---------|
| `cleaned_data` | `output/cleaned_data.csv` + 清洗摘要 |
| `statistics` | `output/statistics.json` |
| `figures` | `figure_assets.json` 或降级说明 |
| `report` | `output/report.md` |
| `cleaning_log` | `output/cleaning_log.json` |
| `uncertainty` | 运行期不确定性清单 |

未产出的字段**不静默留空**，而是填入 `{"status": "not_produced", "note": "原因..."}` 并写入 uncertainty。

## 异常处理

| 情况 | 处置 | 记录 |
|------|------|------|
| case.json 无法解析 | status=failed，仍输出合法 result.json | `uncertainty` |
| 数据文件不存在 | 跳过该文件，处理其余；status=partial | `uncertainty` |
| 所有输入都读不出 | status=failed | `uncertainty` |
| 编码彻底损坏 | `errors='replace'` 读入 + 标记替换字符位置；status=partial | `uncertainty` |
| 表为空（0 行） | status=failed（无法分析） | `uncertainty` |
| 某列全缺失 | 保留该列，`n_valid=0`，跳过其统计 | `uncertainty` |
| 无数据字典 | 走推断模式，推断依据写入 profile | `notes` |
| 无 matplotlib | 图表降级为规格 + 数据表；**本机已验证 matplotlib 3.10.7 可用（实出 10 张真 PNG）** | `uncertainty` + `rendering` |
| 无 scipy | 统计用 `stats_compat.py` 纯 Python 替代；**本机已验证 scipy 1.18.1 可用（走 scipy 后端）** | `uncertainty` |
| 某阶段超时 | 该阶段标记 degraded，后续可独立阶段继续 | `stages[].status` |
| 某阶段抛异常 | 同上，记录 traceback 末行 | `stages[].detail` |
| output 目录不可写 | status=failed + action_required | `result.json` |

**核心原则**：阶段失败**不阻断**流水线。导入失败才致命；后续阶段各自尽力完成并记录降级。

## 自查清单

- [ ] `result.json` 合法 JSON，含 `case_id`
- [ ] `output_contract.missing_fields` 为空（覆盖率 100%）
- [ ] `status` 与实际完成度相符
- [ ] `cleaning_log` 中每条操作都有 原值→新值→依据
- [ ] 清洗前后行数之差 = 删除行数（可复算）
- [ ] 统计部分做了假设检验再选方法
- [ ] ≥3 组未使用 t 检验
- [ ] 效应量带 CI
- [ ] 报告里每个数字都能从 `statistics.json` 或 `cleaned_data.csv` 复算
- [ ] 所有降级/跳过都写进 `uncertainty`
- [ ] `stages` 数组里每阶段的 status 与 detail 都合理
- [ ] 包内无二进制 / 无 `__pycache__`

## 依赖与版本

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 是 | 表格处理 |
| numpy | ≥1.23（验证于 2.3.5） | 是 | 数值计算 |
| openpyxl | ≥3.0（验证于 3.1.5） | 是 | Excel 读写 |
| matplotlib | ≥3.5（验证于 3.10.7） | **否** | 绘图；本机验证实出 10 张真 PNG，缺失时降级为图表规格 |
| scipy | ≥1.9（验证于 1.18.1） | **否** | 精确统计检验；本机验证走 scipy 后端，缺失时用 `stats_compat.py` 替代 |

`scripts/stats_compat.py`（621 行）提供无 scipy 时的完整等价实现：t/F/卡方分布、Shapiro-Wilk、Levene、Welch t、Mann-Whitney、ANOVA、Kruskal-Wallis、Pearson/Spearman、Cohen's d、bootstrap CI、Holm/Bonferroni 校正。

## 适用范围与限制

**适用**：
- 单表或多表合并的科研表格（≤50 万行）
- CSV / TSV / XLSX / JSON / SQLite
- 组间比较、相关分析、描述统计驱动的分析
- 有或没有数据字典都能跑

**不适用**：
- 混合效应模型、生存分析、多元回归、ANCOVA
- 时间序列预测、机器学习建模
- 超大规模数据（>50 万行建议先分块）
- 需要多轮迭代调参的分析

**已知限制**：
- 无 scipy 时统计检验精度略降（已用 `stats_compat.py` 尽量逼近）
- 无 matplotlib 时降级为图表规格 + 数据表；本机 matplotlib 可用，实出 10 图
- 无字典时字段角色推断可能出错
- 多表 join 目前只支持纵向合并，不支持复杂键对齐
- 单因素设计为主，多因素交互不支持
