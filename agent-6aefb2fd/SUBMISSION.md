# 提交说明 — 科研多步骤数据分析 Skill

## 好任务

这道题解决的是科研数据分析里**最考验编排能力**的一环：把"一批原始表格 + 一句需求"推进到一份能放进组会材料、能被别人复算的分析结果。

**为什么值得做**：科研人员交给 Agent 的往往不是一道干净的编程题。真实形态是多步骤编排——导入数据、核对字段、清洗、做统计、出图、写报告，每一步都依赖上一步的产物。任何一步口径走偏，后面的数字和图形就整体失真。

现有 Agent 的典型失败（本题题面明确点名）：

- **任务边界不清**：不知道要读到哪张表、算到哪一列
- **输入输出不固定**：换一份同结构的数据就跑不动
- **过程不可复核**：只剩一个结论和一张截图
- **关键证据缺失**：清洗掉了多少行、按什么规则筛的、异常值怎么定的都说不清
- **失败后无法定位或恢复**：只能从头再来

结果是结果难以进入真实科研流程，科研人员仍然要自己重做一遍。

**适用对象与场景**：实验室数据整理、组会材料准备、投稿前的数据分析、需要交给他人复核的分析任务。

**典型输入**：`case.json`（含数据文件清单、数据字典、清洗策略、输出契约）+ 数据文件（CSV/TSV/XLSX/JSON/SQLite）。

**期望产出**：清洗后的表、字段画像、逐操作清洗日志、描述+推断统计结果、图表（或图表规格）、人读报告、结构化 `result.json`。

**明确不处理**：
- 论文级复现（含超参搜索、多轮迭代）
- 混合效应模型、生存分析、多元回归、ANCOVA
- 时间序列预测、机器学习建模
- 超大规模数据（>50 万行建议先分块）
- 只做单一环节的任务（清洗/统计/绘图各有专门 Skill）

## 好作品

Skill 用**六阶段流水线 + 阶段间产物落盘 + 合同字段校验**把编排固定下来。

### 入口与分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。含 frontmatter，写明六阶段流程、合同映射机制、异常处理、自查清单 |
| `scripts/run_pipeline.py` | **主入口**。按序调度六阶段（子进程方式），收集产物，做合同字段映射，汇总 result.json |
| `scripts/load_data.py`（879 行） | 阶段 1：多格式导入（CSV/TSV/Excel/JSON/SQLite），编码嗅探、分隔符检测、多输入合并、主表选择 |
| `scripts/profile_schema.py`（448 行） | 阶段 2：字段画像（类型推断、角色推断、缺失率、唯一值、量纲猜测、异常候选） |
| `scripts/clean_data.py`（628 行） | 阶段 3：清洗引擎（类型转换、缺失处理、重复处理、异常处理、单位换算），每步留痕 |
| `scripts/analyze.py`（622 行） | 阶段 4：描述统计 + 假设检验门控 + 推断统计 + 效应量 + CI + 方法说明 |
| `scripts/make_figures.py` | 阶段 5：按数据形态选图型并出图；无 matplotlib 时输出图表规格 |
| `scripts/build_report.py` | 阶段 6：生成报告；不可用时 `run_pipeline.py` 有内置兜底 |
| `scripts/stats_compat.py`（621 行） | **无 scipy 替代内核**：t/F/卡方分布、Shapiro-Wilk、Levene、Welch t、Mann-Whitney、ANOVA、Kruskal-Wallis、Pearson/Spearman、Cohen's d、bootstrap CI、Holm/Bonferroni |
| `scripts/common.py`（292 行） | 共用基础设施：日志、哈希、JSON 安全化、文件写入容错、环境探测 |
| `scripts/make_example.py`（147 行） | 生成合成测试数据（用于自测与 EXAMPLES 演示） |
| `scripts/selfcheck.py` | 包自检（14 项） |

### 主要步骤与判断规则

**阶段 1 导入** — 编码五级降级（utf-8→utf-8-sig→gbk→gb18030→latin-1），分隔符自动检测，多输入按 `inputs` 顺序合并，多表选行数最多且字段最全的作 primary。

**阶段 2 画像** — 类型推断用阈值（可转 float >95% → numeric；可解析日期 >95% → datetime；唯一率 <5% → categorical），角色从字典读或推断，异常候选用 IQR 标记。

**阶段 3 清洗** — 按 `cleaning_policy` 执行。**默认保守**：缺失标记不填补、异常标记不删、重复保留首条。每步记录 原值→新值→依据→影响行数。

**阶段 4 统计** — 先验假设再用：
- 正态性 → 决定参数/非参数
- 方差齐性 → 决定 Student t / Welch t / ANOVA 变体
- ≥3 组绝不选 t 检验
- 效应量与检验配套，带 bootstrap CI（固定种子）
- 输出 `reason` 与 `alternatives_considered`

**阶段 5 可视化** — 按 数据类型 × 分析意图 选图型；轴完整性检查（柱状图 y 轴必须从 0 开始）。

**阶段 6 报告** — 从 `result.json` 的同一 `main_result` 对象取数，保证数字同源。

### 关键设计：合同字段映射

平台要求 `result.json` 含 `output_contract.required_fields` 的每个字段。但各阶段产物命名不一定与契约字段名一致，所以 `_satisfy_contract()` 建立映射表：

```
cleaned_data  → output/cleaned_data.csv + 清洗摘要
statistics    → output/statistics.json
figures       → figure_assets.json 或降级说明
report        → output/report.md
cleaning_log  → output/cleaning_log.json
uncertainty   → 运行期不确定性清单
```

未产出的字段**不静默留空**，而填入 `{"status": "not_produced", "note": "原因..."}` 并写入 uncertainty。这样既满足平台字段检查，又保持诚实。

### 关键设计：阶段失败不阻断

导入失败才致命。后续每个阶段独立尽力完成：
- 画像失败 → 清洗仍可跑（用默认策略）
- 清洗失败 → 统计可基于原始数据跑（会记录"未清洗"警告）
- 统计失败 → 报告仍可生成（只含数据概况）
- 图表失败 → 报告仍完整

每个阶段的 status（ok/degraded/skipped）与 detail 都写进 `result.json` 的 `evidence.stages`。

### 如何调用

```bash
python scripts/run_pipeline.py \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

可选参数：

| 参数 | 说明 |
|------|------|
| `--no-figures` | 跳过绘图（无 matplotlib 时自动启用） |
| `--stage-timeout N` | 单阶段超时秒数（默认 600） |
| `--json` | 把最终摘要打印到 stdout |

各阶段也可单独调用（便于调试）：

```bash
python scripts/load_data.py --case /input/case.json --out /app/output --work /app/work
python scripts/profile_schema.py --case /input/case.json --out /app/output --work /app/work
python scripts/clean_data.py --case /input/case.json --out /app/output --work /app/work
python scripts/analyze.py --case /input/case.json --out /app/output --work /app/work
```

### 如何复用到新案例

1. 新案例只需提供 `case.json`（含 `inputs` / `data_dictionary` / `cleaning_policy` / `output_contract`）
2. 字段名不同无需改代码——所有字段从字典动态读取
3. 清洗策略通过 `cleaning_policy` 配置，不写死
4. 如遇新的输出契约字段，在 `_satisfy_contract()` 的 mapping 表加一条

## 好效果

### 实际做过的验证

用 `make_example.py` 生成合成混凝土强度实验数据（含人为脏数据），跑完整流水线。

**测试数据构成**（`examples/synthetic_demo/`）：

| 文件 | 内容 |
|------|------|
| `concrete_dirty.csv` | 63 行 × 6 列，含缺失值、重复记录、异常值、类型混乱 |
| `case.json` | 完整配置（数据字典 7 字段、清洗策略 6 项、输出契约 8 字段） |
| `task.md` | 任务说明 |

### 运行命令

```bash
python scripts/run_pipeline.py \
  --case examples/synthetic_demo/case.json \
  --out _agent_out \
  --work _agent_work
```

### 实际运行结果

**六阶段执行状态**：

| 阶段 | 状态 | 实测输出 |
|------|------|---------|
| import | ✅ ok | `{"tables": ["concrete_dirty"], "primary_table": "concrete_dirty", "rows": 63}` |
| profile | ✅ ok | `{"columns": 6, "group_column": "mix_type", "outcome_columns": ["curing_days", "strength_mpa", "slump_mm", "water_kg_m3"]}` |
| clean | ✅ ok | `{"rows_before": 63, "rows_after": 60, "n_operations": 6, "n_log_entries": 11}` |
| analyze | ✅ ok | `{"n_rows": 60, "group_column": "mix_type", "outcomes": [...], "comparisons": 4, "scipy": true}` |
| figures | ✅ ok | matplotlib 3.10.7 实出 10 张真 PNG（含散点 OLS 拟合线 + r） |
| report | ✅ ok | 六小节齐全（数据导入 / 字段画像 / 清洗 / 统计分析 / 图表 / 剩余不确定性） |

**产物清单**（`_agent_out/`）：

```
cleaned_data.csv       2,557 B   ← 清洗后数据
cleaning_log.json     11,018 B   ← 逐操作日志（11 条）
figure_assets.json     4,784 B   ← 图表清单 + 规格
figures/              10 张 PNG  ← 真图（自动出图）
report.md              4,537 B   ← 报告
result.json           72,552 B   ← 结构化结果
schema_profile.json   14,673 B   ← 字段画像
```

**关键指标**：

| 检查项 | 实测结果 |
|--------|---------|
| 端到端跑通 | ✅ 六阶段全部执行，无崩溃 |
| 清洗留痕 | ✅ 6 条清洗步骤 / 11 条日志，`63 → 60` 行可解释 |
| 字段画像 | ✅ 6 列全部画像，识别出 `mix_type` 为分组列、4 个连续列 |
| 统计完成 | ✅ 4 组比较，scipy 1.18.1 后端（无 scipy 时才降级到 `stats_compat`） |
| **合同覆盖率** | ✅ `coverage: 1.0`（8/8 字段全产出） |
| scipy 后端 | ✅ `backend: {"scipy": true, "version": "1.18.1"}`，无降级 |
| matplotlib 实出图 | ✅ 10 张真 PNG（散点含 OLS 拟合线 + Pearson r） |
| 阶段级状态可见 | ✅ `evidence.stages` 逐阶段记录 status/detail |
| 未静默失败 | ✅ `uncertainty: []`（两个可选依赖均可用，故无降级项） |

**`result.json` 实测结构**：

```json
{
  "case_id": "demo-synthetic-001",
  "status": "ok",
  "main_result": {
    "imported": {...}, "schema_profile": {...}, "cleaning": {...},
    "statistics": {...}, "figures": {...}, "report": {...},
    "cleaned_data": {...}, "cleaning_log": {...}, "uncertainty": []
  },
  "sources": [...], "evidence": {...},
  "rendering": {"status": "ok", "backend": "matplotlib", "notes": "生成 10 张图"},
  "notes": [...], "change_log": [...], "uncertainty": [],
  "output_contract": {"required_fields": [...], "missing_fields": [], "coverage": 1.0},
  "generated_at": "2026-12-16T21:05:00+08:00"
}
```

### 仍会失败或有局限的情况

1. **matplotlib 可选**：本机 matplotlib 3.10.7 可用，实测产出 10 张真 PNG（含散点 OLS 拟合线 + Pearson r）；缺失时降级为图表规格 JSON（图型、字段、聚合、轴范围）+ 数据表，可在有绘图库的环境重绘。
2. **scipy 可选**：本机 scipy 1.18.1 可用，实测走 scipy 精确后端；缺失时用 `stats_compat.py` 的纯 Python 实现，分布函数与检验统计量存在末位差异，并写入 `uncertainty`。
3. **无数据字典时**：字段角色靠推断，可能把编码型数值误判为类别字段（推断依据写入 `schema_profile`）。
4. **多表 join 不支持复杂键对齐**：目前只做纵向合并（同结构表拼接），不支持左连接/外连接。
5. **单因素设计为主**：多因素交互、重复测量不支持。
6. **>50 万行**：一次性载入内存，建议先分块。
7. **阶段超时**：默认 600 秒/阶段，超时后该阶段标记 degraded 并继续，可能产出不完整。

### 未做的事（诚实说明）

- 未声称"比基础 Agent 快 X%"——没有做过严格对照实验。
- 未做跨软件（SPSS/R/SAS）结果对拍。
- 未在平台正式案例上运行（正式案例评测时注入，本地不可见）。
- 未实现混合效应模型、生存分析、多元回归、时间序列。
