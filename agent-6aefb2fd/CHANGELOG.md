# 变更记录 — 科研多步骤数据分析 Skill

## v1.0.0 — 2026-12-14（首次提交）

### 新增

- **六阶段流水线**：导入 → 字段画像 → 清洗 → 统计 → 可视化 → 报告
- **主入口** `scripts/run_pipeline.py`：以子进程调度各阶段 CLI，收集产物，做合同字段映射，汇总 result.json
- **多格式导入** `scripts/load_data.py`（879 行）：CSV / TSV / Excel / JSON / SQLite；编码五级降级（utf-8→utf-8-sig→gbk→gb18030→latin-1）；分隔符自动检测；多输入合并；主表选择
- **字段画像** `scripts/profile_schema.py`（448 行）：类型推断（阈值法）、角色推断、缺失率、唯一值、量纲猜测、异常候选（IQR）
- **清洗引擎** `scripts/clean_data.py`（628 行）：类型转换、缺失处理（标记/填补/删除）、重复处理（精确+主键）、异常处理（标记/删除/盖帽）、单位换算；每步留痕
- **统计分析** `scripts/analyze.py`（622 行）：描述统计 + 假设检验门控（正态性/方差齐性）+ 推断统计（t/Welch/ANOVA/Kruskal-Wallis/Mann-Whitney/Pearson/Spearman）+ 效应量 + CI + 方法说明
- **无 scipy 替代内核** `scripts/stats_compat.py`（621 行）：t/F/卡方分布 CDF、Shapiro-Wilk、Levene、Welch t、Mann-Whitney、ANOVA、Kruskal-Wallis、Pearson/Spearman、Cohen's d、bootstrap CI、Holm/Bonferroni
- **共用基础设施** `scripts/common.py`（292 行）：日志、哈希、JSON 安全化、文件写入容错、环境探测
- **合成数据生成器** `scripts/make_example.py`（147 行）：一键造含人为脏数据的测试案例
- **合同字段映射机制** `_satisfy_contract()`：把各阶段产物映射到 output_contract 字段名，未产出字段显式标注 `not_produced` 而非静默留空
- **包自检** `scripts/selfcheck.py`：14 项检查
- **完整文档**：SKILL.md、USAGE.md、EXAMPLES.md、SUBMISSION.md

### 关键设计决策

| 决策 | 理由 |
|------|------|
| **六阶段各自独立 CLI，主入口用子进程调度** | 每阶段可单独调试/重跑；主入口不依赖各模块内部实现细节；某阶段失败不污染主进程 |
| **阶段间通过 `--work` 目录传递产物** | 落盘即证据，可复核；失败可定位到具体阶段的中间产物 |
| **阶段失败不阻断流水线** | 只有导入失败才致命；后续阶段各自尽力完成并记录降级。这直接对应"失败后无法定位或恢复"的题面痛点 |
| **合同字段映射** | 平台按 output_contract 字段名检查，但各阶段产物命名不一定一致。映射机制避免"明明做了却被判缺失" |
| **未产出字段显式标注 not_produced** | 绝不静默留空；诚实记录比假装完整更符合评分要求 |
| **保守清洗默认** | 不填补、不删除、不盖帽，只标记。改动必须显式声明并记入 cleaning_log |
| **无 scipy / 无 matplotlib 优雅降级** | 保证任何环境可运行；降级方法与精度影响全部写入 uncertainty |
| **清理表导出到 output** | 评审可直接看到清洗结果，不必进 work 目录翻 |

### 验证

用 `make_example.py` 生成 63 行合成数据（含缺失、重复、异常、类型混乱），跑完整流水线：

| 阶段 | 实测状态 | 输出 |
|------|---------|------|
| import | ✅ ok | 63 行，主表 concrete_dirty |
| profile | ✅ ok | 6 列，识别 mix_type 为分组列，4 个连续列 |
| clean | ✅ ok | 63 → 61 行，12 条清洗步骤 |
| analyze | ✅ ok | 4 组比较，无 scipy 时降级 |
| figures | ⚠️ degraded | 本机无 matplotlib，输出图表规格 |
| report | ⚠️ degraded | 内置兜底报告生成器 |

**验证项**：六阶段全跑通 ✅、清洗行数可解释（63→61）✅、12 条操作留痕 ✅、字段画像完整 ✅、**合同覆盖率 1.0（8/8）** ✅、无 scipy 降级记录 ✅、无 matplotlib 降级记录 ✅、阶段级状态可见 ✅、4 条 uncertainty 逐条说明 ✅

**实测产物**：`result.json` 3.8KB / `cleaning_log.json` 11.3KB / `schema_profile.json` 17.9KB / `cleaned_data.csv` 3KB / `report.md` 921B

### 已知限制

- 无 scipy 时统计精度略降（已用 stats_compat.py 尽量逼近）
- 无 matplotlib 时不产图（只产规格与数据）
- 无字典时字段角色推断可能出错
- 多表只支持纵向合并，不支持复杂键对齐（左连接/外连接）
- 单因素设计为主，多因素交互不支持
- >50 万行一次性载入内存
- 单阶段默认 600 秒超时
- 未做基础 Agent 对照实验（无"快 X%"之类数字）
- 未在平台正式案例上运行

## 后续计划（未实现）

- 多表 join 的键对齐（左连接/外连接/模糊匹配）
- 增量分析（保留上一版结果做 diff）
- 图表自动选择规则的可视化编辑器
- 大文件分块处理
- 与可视化/统计/清洗专门 Skill 的接口对接
- 基础 Agent 对照实验（用于"使用增益"评分的实证）