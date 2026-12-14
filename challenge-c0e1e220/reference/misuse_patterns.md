# 常见统计误用 → 正确做法对照表

本表是 `SKILL.md` 中反模式清单的依据，也是 `scripts/` 各阶段实际执行的规则。
每条误用都对应一个可检查的代码位置或输出证据，便于复核。

| # | 误用模式（题面点名） | 为什么错 | 正确做法 | 本 Skill 的实现与证据位置 |
|---|---|---|---|---|
| 1 | 缺失值当 0 参与计算 | 把「未测到」当成「测得 0」，系统性拉低均值、放大样本量 | 明确缺失机制；按分析变量整行删除或使用有依据的插补，并报告删除数量与比例 | `check_design.audit_quality` 统计每列缺失；`resolve_analysis_frame` 对分析变量做 listwise deletion 并写 `cleaning_log`（rows_before/rows_after/rows_affected）；删除比例 >50% 时 `uncertainty` 明确提示 |
| 2 | 整行删除却不报删了多少 | 读者无法判断样本是否仍代表总体 | 每次删除都记录规则、影响行数、前后行数 | `cleaning_log` 每条含 `step/rule/columns/rows_before/rows_after/rows_affected`；报告第 3 节逐条列出 |
| 3 | 异常值不识别直接进入均值 | 均值与 SD 对极端值极敏感，可能由个别点决定结论 | 先识别（IQR、modified z），默认保留但标记，同时给中位数/截尾均值并做剔除敏感性分析 | `audit_quality.outliers`（IQR 1.5 与 \|z\|>3.5 双规则）；描述统计给 median/IQR/10% 截尾均值；`run_stats.sensitivity_analyses` 剔除 IQR 异常值重跑并对比 p 与效应量 |
| 4 | 重复记录不去重导致样本量虚增 | 完全相同的记录重复计入会虚增 n、缩小标准误、夸大显著性 | 检出完全重复行，按 keep='first' 去重，报告原始 n 与分析 n，并给出去重前后敏感性对照 | `quality.duplicates` 统计重复行；`cleaning_log` 记录 `drop_exact_duplicates`；`sensitivity.without_deduplication` 给出未去重时的 p 与效应量 |
| 5 | 三组数据塞进两样本 t 检验 | 两两做 t 检验会膨胀 I 类错误；t 检验本身只适用于两组 | 组数 ≥3 用 ANOVA / Welch ANOVA / Kruskal-Wallis，并做事后两两比较 + 多重比较校正 | `select_test.choose_test` 按 `design_type` 路由；`run_posthoc` 用 k*(k-1)/2 个两两比较 + Holm 校正；自查项“三组数据塞进两样本 t 检验”在 result.json 中留证 |
| 6 | 不检验正态性/方差齐性就套参数方法 | 小样本偏态/异方差下 t/F 的 p 值不可信 | 先做正态性（组内 Shapiro-Wilk 或 D'Agostino-Pearson）与方差齐性（Levene/Brown-Forsythe，Bartlett 仅敏感性） | `test_assumptions.run_assumptions` 产出 `normality_ok`/`equal_variance_ok`；`select_test` 只消费这份结果，不满足则切换 Welch 或非参数方法，并在 `alternatives.why_not` 写明拒绝理由 |
| 7 | 只报 p 值，不报效应量和置信区间 | p 值不告诉你差异多大；显著 ≠ 重要 | 效应量与检验配套（d/g、η²/ω²、rank-biserial、r），全部带 CI；同时给均值的 95% CI | `effect_size.compute_effects` 按检验映射效应量；`statkit.eta_squared/cohen_d/rank_biserial` 附带区间方法；报告第 6 节与 `main_result.effect_size` |
| 8 | p=0.04 被写成「证明有效」 | p 值是「无差异假设下观察到该数据的概率」，不是「处理有效的概率」 | 统一表述为「在 α 水平下拒绝/不拒绝原假设」，并说明统计显著与实际意义的区别 | `report_stats.build_interpretation` 固定措辞；`assemble_result.check_misuses` 对「证明/证实」类词自动扫描（排除否定语境），在自查清单中给出命中结果 |
| 9 | 多重比较不校正 | 比较次数越多，偶然显著越多 | 事后检验统一 Holm 校正（可配置），同时保留原始 p 与校正后 p | `statkit.holm/bh`；`run_posthoc` 输出 `p_value_raw` 与 `p_value_adjusted`；报告第 7 节注明「以校正后 p 为准」 |
| 10 | 用配对 t 检验分析独立样本（或反之） | 忽略配对结构会高估标准误、损失功效；把独立样本当配对会低估标准误 | 先识别设计：重复 id + 两条件、或前后词缀宽表 → 配对；否则独立。未确认的配对结构按独立处理并写入 uncertainty | `check_design._detect_pairing` + `infer_design` 的配对确认门槛；`resolve_analysis_frame` 保留 id 列；`test_assumptions` 对差值做正态性 |
| 11 | 把均值的置信区间当作个体取值范围 | 混淆「估计精度」与「个体波动」 | 明确说明 CI 是参数的估计区间；个体波动用 SD / 分位数 | 报告第 2 节口径说明、第 8.2 节专门解释；`mean_ci` 的 `ci_method` 标注 Student t 区间 |
| 12 | 不说明单位与有效数字就报数 | μg 与 mg 混用会让结论差 1000 倍 | 从数据字典读取单位；单位未知时明确标注 unknown 并列入人工确认 | `load_data.describe_columns`（`unit_status`）；报告第 1 节单位表；`needs_human_confirmation` 列出待确认单位 |
| 13 | 组内方差为 0 / 样本量过小仍强行算 p | 统计量无定义或功效极低，p 值没有意义 | 识别零方差组与最小组样本量；改用可定义的方法或降级为描述统计并标记 partial | `f_oneway`/`ttest_ind` 返回 NaN + note；`_variance_checks` 提示；`run_stats` 判 `status=partial` 并把原因写入 uncertainty |
| 14 | 用不同检验反复尝试直到 p<0.05 | 选择性报告导致结论不可复现 | 方法选择由假设检验前置决定并记录理由与备选，不允许事后换方法凑显著 | `plan.rationale` / `plan.alternatives` / `plan.rule_index` 全部写入 result.json；自查项可核对 |
| 15 | 把相关当因果、把显著当重要 | 观察数据不能支撑因果；大样本下微小差异也会显著 | 解读中显式声明相关 ≠ 因果；同时比较效应量与最小实际重要差异 | `build_interpretation` 的相关分支与 `statistical_vs_practical` 段落；`band` 仅作惯例参考并注明不是领域判据 |
