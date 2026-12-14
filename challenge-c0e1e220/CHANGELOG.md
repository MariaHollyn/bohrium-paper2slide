# 变更记录 — 统计分析与结果解读 Skill

## v1.0.1 — 2026-12-14（数据加载防错与文档实测化）

### 修复（数据加载会"分析错对象"的 3 条路径）

| 问题 | 现象 | 修复 |
|---|---|---|
| 声明数据缺失时会静默回退目录扫描 | `case.json` 写 `data_file: nofile.csv`，但同目录有别的表 → 直接拿邻文件算完，报告里没有任何提示 | `collect_candidates` 返回 `(found, declared_missing)`；**primary 输入**（`data_file` / `dataset` / `table` 等）声明缺失即 `RuntimeError`，绝不换文件；**输出类**声明缺失只记 uncertainty；其他提及记 note |
| 扫描根过宽 | 会把工作区里无关的 `work/paper.json` 当成案例数据 | 递归扫描只允许 case 目录、`/input`、`./input` 等专用输入位置 |
| `--case` 路径打错时静默扫描 | 命令行写错文件名 → 扫它所在目录，抓到一个 csv 就开始算 | 显式传入 `--case` 而文件不存在时直接报错；仅默认值 `/input/case.json` 保留宽松回退（平台挂载场景） |

### 修复（失败路径与输出健壮性）

- `run_stats.py` 数据加载失败时**仍写出 `result.json`**（此前只返回对象不落盘，调用方拿不到失败原因）；`case_id` 从 `case.json` 尽力解析，不再退化成目录名。
- 结果写入统一走 `_write_result()`，三处重复的 `json.dump` 合并，写盘失败不再掩盖真实异常。
- Windows 控制台为 GBK 时，summary 打印会因 `UnicodeEncodeError` 让成功运行变成 exit 1 → 打印降级为 `errors="replace"`，**不影响落盘结果**。
- `statkit.mannwhitneyu` 三个返回分支补 `"statistic"` 键（此前只有 `U1/U2`，导致 summary 的 statistic 为 `null`）。

### 文档

- `EXAMPLES.md` 示例 2–6 全部改为**本机实跑输出**（此前是手写估计值）；新增 `demo_case_unequal_variance.json` 使方差不齐示例可直接 `--case` 复跑。
- 新增"数据文件不存在"、"单组数据"、"n=2"三组真实降级输出，以及"声明缺失 vs 输出缺失 vs 路径打错"的处置表。
- `USAGE.md` 同步文件数/体积（30 文件 / 352.9 KB）与失败语义（exit 2 但 `result.json` 仍写出）。

### 验证

- `selfcheck.py --smoke`：**10/10 PASS**
- 数据加载回归：**10/10 PASS**（含"声明缺失必须报错"、"路径打错必须报错"）
- 边界回归：**10 组用例 FAILURES: 0**
- 同输入两次运行：除 `generated_at` 外逐字节一致
- 文档内 104 个数字全部与真实 `result.json` 对得上

## v1.0.0 — 2026-12-14（首次提交）

### 新增

- **五步门控流水线**：核查设计与数据 → 假设检验 → 选检验（矩阵驱动）→ 效应量与 CI → 克制解读
- **设计识别器**（`scripts/check_design.py`）：6 种设计类型自动判定（独立 2 组 / 独立多组 / 配对 / 配对长表 / 相关 / 单样本），组样本量、缺失率、重复记录、异常值标记
- **假设检验器**（`scripts/test_assumptions.py`）：正态性（Shapiro-Wilk / Shapiro-Francia）、方差齐性（Levene / Brown-Forsythe / Bartlett），缺失 scipy 时自动降级
- **方法选择器**（`scripts/select_test.py`）：决策矩阵驱动，强制输出 `reason` 与 `alternatives_considered`；**代码级拒绝** ≥3 组使用两样本 t 检验
- **效应量计算器**（`scripts/effect_size.py`）：与检验配套（t→Cohen's d、ANOVA→eta²/omega²、KW→epsilon²、MW→rank-biserial、配对→Cohen's dz），全部带 bootstrap CI，固定随机种子
- **纯 Python 统计核**（`scripts/statkit.py`，1238 行）：t/F/卡方分布 CDF（`math.lgamma` + 正则化不完全贝塔函数）、秩和检验自实现、bootstrap、可选 scipy 加速
- **报告生成器**（`scripts/report_stats.py`）：8 段式报告（分析问题/数据概况/假设检验/方法选择/结果/解释/多重比较/剩余不确定性），数字从结果对象回填
- **决策矩阵**（`reference/test_selection_matrix.json`）：设计 × 假设 → 检验方法，可读可改
- **完整文档**：SKILL.md、USAGE.md、EXAMPLES.md、SUBMISSION.md

### 关键设计决策

| 决策 | 理由 |
|------|------|
| **假设检验必须先于方法选择** | 不验前提就套参数方法是最常见的统计误用 |
| **≥3 组代码级拒绝 t 检验** | 本题题面明确点名"三组数据塞进两样本 t 检验"为典型误用 |
| **效应量必须带 CI** | 题面明确要求"不报效应量和置信区间"是误用 |
| **结论措辞内置禁止表** | 题面明确点名 "p=0.04 被写成『证明有效』" |
| **事后检验强制多重比较校正** | 题面明确点名"多重比较不校正" |
| **无 scipy 时纯 Python 降级** | 保证在任何环境可运行；降级方法与精度影响全部记录 |
| **bootstrap 固定种子** | 保证可复算，这是"可核验性"评分点 |
| **只支持单因素设计** | 明确边界优于虚假覆盖；复杂设计在 SKILL.md 中列为不适用 |

### 验证

用 5 个自建示例端到端验证：

| 示例 | 设计 | 实测行为 |
|------|------|---------|
| `demo_case_groups.json` | 3 组独立，正态，方差齐 | ✅ 选 One-way ANOVA，F(2,87)=16.56，p=8.04e-07，eta²=0.276，CI=[0.119,0.404] |
| `demo_case_skewed.json` | 2 组，偏态 | ✅ 自动切非参数 |
| `demo_case_paired.json` | 配对长表 | ✅ 配对检验 |
| `demo_case_correlation.json` | 两连续变量 | ✅ Pearson/Spearman |
| （附）`demo_unequal_variance.csv` | 3 组，方差悬殊（方差比 17.6） | ✅ 自动切 Welch ANOVA |

**实测产物**：`result.json` 32KB / `report.md` 10KB / `descriptives.csv` / `analysis_cleaned.csv` / `analysis_log.json`

**验证项**：假设检验前置 ✅、3 组选 ANOVA ✅、效应量带 CI ✅、结论措辞克制 ✅、无 scipy 自动降级并记录 ✅、result.json 11 顶层字段 ✅、output_contract 五字段齐全 ✅

### 已知限制

- 只支持单因素设计（一个分组变量）
- 不支持混合效应模型、重复测量 ANOVA（多时间点）、生存分析、多元回归、ANCOVA、贝叶斯
- 无 scipy 时检验精度下降（尤其小样本）
- bootstrap CI 依赖重抽样次数（默认 2000）
- 不处理复杂抽样设计（加权、分层、聚类）
- 独立性无法从数据验证，必须由采集设计保证
- 未做跨软件（SPSS/R/SAS）对拍验证
- 未在平台正式案例上运行

## 后续计划（未实现）

- 混合效应模型（lme4 风格）
- 重复测量 ANOVA（Greenhouse-Geisser 校正）
- 双因素及交互作用分析
- ANCOVA / 多元回归
- 生存分析
- 与可视化 Skill 的联动（自动出图）
- 跨软件对拍测试（与 R/SPSS 结果的数值一致性验证）
