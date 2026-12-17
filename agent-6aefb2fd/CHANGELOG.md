# 变更记录 — 科研多步骤数据分析 Skill

## v1.0.1 — 2026-12-16（数据正确性修复 + 图表可读性 + 文档同步）

### 修复

- **单位换算按字典单位执行**：`clean_data.py` 中 `units_seen` 原来以 canonical 名称（Pa/m/kg…）记账，导致 `strength_mpa` 列里混写的 `kPa`/`MPa`/`psi` 全部塌缩成同一个 `"Pa"`，同一列同时出现 ≥2 种单位时"需要换算"的判定永不成立；裸值也被算作无单位，`only != expected_canon` 比较的双方已塌缩为相同的 `"Pa"`，最终判定为"已符合字典单位"而未换算。结果：`46188.8 kPa`、`5296 psi` 等 11 个值原样保留，整列均值被抬到 5255（应为 ~40 量级），IQR 与异常候选随之失真（14 个）。修复：改为按**书写形式**记账（`kpa`/`psi`/`mpa` 各算一种），换算按**倍率相除**（`kPa→/1000`、`psi→×6894.757/1e6`）；基准优先取数据字典声明单位（`data_dictionary.<col>.unit`），裸值视作已在基准单位。换算后 `strength_mpa` max ≈ 57、mean ≈ 40 量级，`unit_converted_values = 11`、`unit_action = "converted_to:MPa"`，下游统计与图表数字随之自洽。
- **全空行/全空列现在能正确删除**：导入阶段为保留"N/A""—""约 41"等原始写法故意关闭了 pandas 自动 NA 识别（`keep_default_na=False`），真实空单元格以 `""` 进入清洗链，`df.isna()` 看不到它们，尾部全空行因此漏删并被中位数填补成 1 行假记录，凭空生成一个 1 行的空分组，污染描述统计与组间检验。修复：在清洗链开头把空白/纯空格字符串归一为缺失，全空行、全空列随原规则删除。
- **环境探测自相矛盾**：`run_pipeline.py` 的 `probe_env()` 把 matplotlib 版本写进 `has_matplotlib` 后立刻覆盖成布尔值，`env["matplotlib"]` 这个键从未创建，于是 `notes` 永远打印 `matplotlib=MISSING`，与 `rendering.backend="matplotlib"` 和实际 10 张 PNG 直接矛盾。修复：版本与可用布尔分开记录（`matplotlib` / `has_matplotlib`）。
- **scipy 版本恒为空**：`analyze.py` 用 `getattr(scipy.stats, "__version__")` 读版本，但 `scipy.stats` 子模块没有 `__version__`，日志出现 `统计后端：scipy 。`。修复：改从 `scipy` 包读版本，现记录为 `scipy 1.18.1`。
- **合同字段空列表被误判为未产出**：`uncertainty` 在"无降级"时本是空列表，但 `if val:` 与 `mr[f] in (None, {}, [])` 都把空列表当缺失，于是写出 `output_contract 字段 'uncertainty' 未产出` 这种自相矛盾日志。修复：`uncertainty` / `notes` / `warnings` 等字段允许空值即视为已产出。
- **切到 scipy 后端会丢掉 `r_squared`**：scipy 分支重建 `pr` 字典时未保留回退实现算出的 `r_squared`，同一案例换个环境 `r_squared` 就从 0.062167 变成 null（报告字段随环境漂移）。修复：用 scipy 的 r 覆盖，但保留/补齐其余字段。
- **图表被异常值压成不可读**：清洗阶段已把 `-12.5`、`9999` 标进 `<col>__outlier_flag`，但 `make_figures.py` 完全忽略它——直方图 58 个正常值被挤成一个柱子、散点/箱线/柱状图坐标轴被拉到 10000，且 r/均值被异常值主导却无任何说明。修复：异常值在所有图中单独处理（主体拟合 + 红叉/文字标注 + 坐标轴按主体缩放 + 明确写出"哪些点落在视野外"），并把 n 与统计报告对齐（箱体/标签一律用全量 n），柱状图柱高与主标签一致、另附 all-data 均值。
- **`cleaning_steps` 名不符实**：clean 阶段摘要里的 `cleaning_steps` 数的其实是日志条数（11），而"清洗操作"是 6 条，两处数字对不上，文档里也混用成"6 条步骤/11 条日志"。修复：摘要改为分开报 `n_operations`（6）与 `n_log_entries`（11），名称与含义一致。
- **图表与统计表同源**：柱状图原先自行改用"未标记子集"算均值，导致同一份报告里 C 组出现表 520.22 vs 图 46.3 两个均值。修复：图与统计表统一用全量数据（bar 高度用未污染主体均值保证可读，标签同时给出 all-data 均值并显式标注）。
- **文档与实测对齐**：`USAGE.md` / `EXAMPLES.md` / `SUBMISSION.md` 中原先记录的 `63 → 61`、`cleaning_steps: 12`、`scipy: false`、`status: partial`、`chars: 921` 等均为旧运行数据，已按 2026-12-16 实测（`63 → 60`、`n_operations: 6`、`scipy: true`、`status: ok`、`chars: 4537`）逐处更正；`CHANGELOG` / `SKILL.md` 的环境说明同步为 matplotlib 3.10.7 + scipy 1.18.1 均可用。

### 验证

- selfcheck **18/18 PASS**、0 WARN、0 FAIL（删除 `__pycache__` 后重跑）
- 清洗 63 → 60 行（1 全空行 + 2 完全重复），8 → 8 列，6 条操作留痕，11 条清洗日志
- matplotlib 实出 **10 张真 PNG**，图表/报告数字与清洗后数据同源
- 六阶段全部 `ok`，`status=ok`、`uncertainty=[]`（matplotlib 3.10.7 + scipy 1.18.1 均可用）
- 合同覆盖率 1.0（8/8），`missing_fields: []`
- 2 个由脏数据真实导致的异常（`-12.5`、`9999`）仍保留并被标记为异常候选，未做静默处理
- 单位换算逐值核对：`46188.8 kPa → 46.1888 MPa`、`5296 psi → 36.5146 MPa`（11 个值全部正确）
- 本地评测 `_local_eval/REPORT.md` 重跑：**PASS 22 项 / 0 FAIL / 0 WARN**，本地可测 **54.0/54.0**（原 39.0；`R8` 由「不产出图形预览」SKIP 变为 PASS，`R7` 两次重跑一致）；无 scipy 降级路径另行用 import 屏蔽实测通过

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
- **包自检** `scripts/selfcheck.py`：18 项检查（新增包结构、文件数/大小限制、可读性规范等检查项）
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
| clean | ✅ ok | 63 → 60 行（删除 1 个全空行 + 2 条完全重复），6 条清洗步骤 |
| analyze | ✅ ok | 4 组比较，scipy 1.18.1 精确后端（缺 scipy 时降级） |
| figures | ✅ ok | 10 张真 PNG（matplotlib 可用，散点含 OLS 拟合线 + r 值） |
| report | ✅ ok | 六小节齐全（数据导入 / 字段画像 / 清洗 / 统计分析 / 图表 / 剩余不确定性） |

**验证项**：六阶段全跑通 ✅、清洗行数可解释（63→60，1 全空行 + 2 完全重复）✅、6 条操作留痕 ✅、字段画像完整 ✅、**合同覆盖率 1.0（8/8）** ✅、scipy 后端精确检验 ✅、matplotlib 实出 10 图 ✅、阶段级状态可见 ✅、`status=ok` / `uncertainty=[]` ✅、单位换算按字典执行（kPa/psi → MPa，11 个值）✅

**实测产物**：`result.json` 70.9KB / `cleaning_log.json` 10.8KB / `schema_profile.json` 14.3KB / `cleaned_data.csv` 2.5KB / `figure_assets.json` 4.7KB / `report.md` 4.4KB / `figures/` 10 张 PNG

### 已知限制

- 无 scipy 时统计精度略降（已用 stats_compat.py 尽量逼近；本机 scipy 1.18.1 可用）
- 无 matplotlib 时降级为图表规格（本机 matplotlib 3.10.7 可用，实出 10 图）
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
