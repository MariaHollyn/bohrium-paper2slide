# 使用说明 — 科研数据可视化

## 环境要求

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| pandas | ≥1.5（验证于 3.0.1） | 是 | 数据读取与聚合 |
| numpy | ≥1.23（验证于 2.3.5） | 是 | 数值计算 |
| matplotlib | ≥3.5 | **否** | 绘图；缺失时降级为图表规格 |

安装：

```bash
pip install -r requirements.txt
```

**关于 matplotlib**：图型决策（`choose_chart.py`）与轴检查（`check_axes.py`）**完全不依赖 matplotlib**。无 matplotlib 时绘图阶段输出图表规格 + 底层数据，可在有绘图库的环境重绘。

## 快速开始

```bash
python scripts/run_viz.py \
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
| `--intent` | 否 | 自动推断 | 强制分析意图 |
| `--no-render` | 否 | 关闭 | 只出规格不绘图 |
| `--json` | 否 | 关闭 | 打印摘要到 stdout |

### 退出码

| 码 | 含义 |
|----|------|
| 0 | 全部成功 |
| 1 | 部分成功（有降级） |
| 2 | 失败 |

## 单独使用决策引擎与检查器

### 只看图型建议（不需要绘图库）

```bash
python scripts/choose_chart.py --data data.csv
```

输出：

```json
{
  "status": "ok",
  "chart": "box",
  "rule_id": "compare_cont_by_cat",
  "reason": "组间比较（连续变量 × 分类变量）：箱线图展示中位数、四分位、离群值，是组间比较的标准图型。",
  "cautions": [
    "箱线图隐藏了组内分布形状与样本量：应在图注或图上标注每组 n。",
    "箱线图的中位数线容易被误读为均值，需在图注说明。"
  ],
  "spec": {"n": 18, "n_continuous": 3, "n_categorical": 2, ...},
  "alternatives": [...]
}
```

也可直接给规格：

```bash
python scripts/choose_chart.py --spec '{"n":100,"n_continuous":1,"n_categorical":1,"intent":"comparison"}'
```

### 强制指定意图

```bash
python scripts/choose_chart.py --data data.csv --intent distribution
```

可选值：`distribution` / `comparison` / `relationship` / `composition` / `trend` / `matrix`

### 审计一张图是否有误导性

```bash
python scripts/check_axes.py --spec '{
  "chart": "bar",
  "y_range": [20, 50],
  "error_bars": true,
  "error_type": "unknown",
  "x_label": "group",
  "y_label": "response"
}'
```

输出：

```json
{
  "status": "fail",
  "summary": {"n_pass": 1, "n_fail": 2, "n_warn": 0, "n_not_applicable": 5, "total": 8},
  "checks": [
    {
      "check": "zero_baseline",
      "status": "fail",
      "detail": "图型 bar 是面积编码，但 y 轴下限为 20.0 > 0。这会放大差异，属于误导性作图。",
      "fix": "把 y 轴下限设为 0，或改用点图/箱线图等位置编码图型。"
    },
    {
      "check": "error_bars",
      "status": "fail",
      "detail": "有误差棒但未定义其含义（SD / SEM / 95% CI 含义完全不同）。",
      "fix": "在图注写明误差棒代表 SD、SEM 还是 95% CI，并说明 n。"
    }
  ],
  "blocking_issues": [...]
}
```

## 输入格式

### case.json 结构

```json
{
  "case_id": "viz-001",
  "task": "展示三组之间的 response 差异，并展示 response 与 temperature 的关系。",
  "data_file": "data.csv",
  "intent": "comparison",
  "output_contract": {
    "required_fields": ["figures", "chart_selection", "figure_provenance", "axis_checks"]
  }
}
```

**字段说明**：

| 字段 | 必需 | 说明 |
|------|------|------|
| `case_id` | 强烈建议 | 原样写入 result.json。缺失时用 `"unknown"` |
| `data_file` | 是 | 数据文件路径（相对 case.json 或绝对） |
| `intent` | 否 | 分析意图。缺失时从变量类型推断 |
| `figure_specs` | 否 | 显式指定图表需求 |
| `output_contract` | 否 | 结果契约 |

**注意**：平台提供的 case.json 可能带 UTF-8 BOM。本 Skill 的 `read_json` 已兼容（依次尝试 utf-8-sig / utf-8 / gbk / latin-1）。

### 数据形态要求

**长表（tidy）格式**：

```csv
sample_id,group,temperature,response
S001,A,25.1,10.4
S002,A,25.3,10.8
S003,B,30.2,15.2
```

### 分析意图（intent）判定

若不指定，按下表从变量类型自动推断：

| 变量组合 | 推断意图 |
|---------|---------|
| 1 连续 + 0 分类 | distribution |
| ≥1 连续 + ≥1 分类 | comparison |
| ≥2 连续 + 0 分类 | relationship（≥3 连续时 matrix） |
| 0 连续 + ≥1 分类 | composition |
| 时间 + 连续 | trend |

## 输出说明

```
/app/output/
  result.json            ← 结构化结果（必交）
  chart_decisions.json   ← 图型决策记录
  figures/
    fig1.png             ← 图（有 matplotlib 时）
    fig1.pdf             ← 矢量图
    fig1_spec.json       ← 图表规格（无 matplotlib 时也有）
    fig1_data.csv        ← 底层数据（散点/折线类）
    fig2.png / fig2_spec.json / ...
  work/                  ← 中间产物
```

### result.json 结构

```json
{
  "case_id": "viz-demo-001",
  "status": "ok|partial|failed",
  "main_result": {
    "data": {
      "file": "data.csv", "n_rows": 18, "n_cols": 6,
      "columns": ["sample_id", "group", "temperature", "pressure",
                  "response", "treatment"],
      "encoding": "utf-8-sig"
    },
    "variable_profile": {
      "n": 18, "n_continuous": 3, "n_categorical": 2,
      "n_datetime": 0, "n_binary": 0,
      "group_column": "group", "n_groups": 3,
      "inferred_intent": "comparison",
      "columns": {
        "sample_id": {"type": "id", "n_unique": 18, "n_nonnull": 18},
        "group": {"type": "categorical", "n_unique": 3, "n_nonnull": 18},
        "temperature": {"type": "continuous", "n_unique": 6, "n_nonnull": 18},
        "...": {...}
      }
    },
    "chart_selection": [
      {
        "figure_id": "fig1",
        "chart": "box",
        "auxiliary": false,
        "reason": "多连续变量 + 分类变量、意图为组间比较：为每个连续变量各出一张分组箱线图...",
        "cautions": ["多张图必须共用同一 y 轴范围或明确标注各自范围..."],
        "rule_id": "multi_cont_with_cat_compare"
      }
    ],
    "figures": {
      "n_figures": 7, "n_rendered": 0,
      "files": [],
      "spec_files": [".../fig1_spec.json", "..."],
      "details": [
        {"figure_id": "fig1", "chart": "box", "status": "degraded",
         "file": null, "spec_file": "...", "reason": "matplotlib_unavailable",
         "backend": "none"}
      ]
    },
    "axis_checks": [
      {
        "figure_id": "fig1", "status": "warn",
        "summary": {"n_pass": 1, "n_fail": 0, "n_warn": 1, "n_not_applicable": 6, "total": 8},
        "checks": [...],
        "blocking_issues": []
      }
    ],
    "figure_provenance": [
      {
        "figure_id": "fig1", "chart": "box",
        "source_rows": 18, "aggregation": "distribution",
        "x": "group", "y": "temperature", "group": "group",
        "data_file": null
      }
    ]
  },
  "sources": [{"kind": "data", "ref": "...", "locator": {...}}],
  "evidence": {"stages": [...]},
  "rendering": {
    "status": "ok|unavailable|partial|failed",
    "backend": "matplotlib|none",
    "notes": "..."
  },
  "notes": [...],
  "change_log": [...],
  "uncertainty": [...],
  "output_contract": {"required_fields": [...], "missing_fields": [], "coverage": 1.0},
  "generated_at": "ISO8601"
}
```

## 图型决策规则表

完整规则在 `scripts/choose_chart.py` 的 `RULES` 列表中。以下为主要规则：

| 规则 ID | 数据形态 | 图型 | 关键注意事项 |
|---------|---------|------|-------------|
| `dist_cont_small_n` | 1 连续，n≤30 | strip | 小样本点图比直方图诚实 |
| `dist_cont_medium` | 1 连续，n≤500 | histogram | 必须标 bin 数与宽度 |
| `dist_cont_large` | 1 连续，n>500 | density | 必须标带宽 |
| `dist_by_group` | 1 连续 × 1 分类 | violin | 每组 n<20 改 box |
| `compare_cont_by_cat` | 1 连续 × 1 分类 | box | 必须标每组 n |
| `compare_cont_by_cat_large_groups` | ≥5 组 | grouped_bar | **必须 0 基线** |
| `relation_two_cont` | 2 连续 | scatter | 叠加回归线需报统计量 |
| `relation_multi_cont` | ≥3 连续 | pairplot | 变量 >6 时改 heatmap |
| `composition_parts` | 1 分类 | bar | **必须 0 基线**；按值排序 |
| `trend_time` | 时间 × 连续 | line | 按真实间隔；平滑须标注 |
| `multi_cont_with_cat_compare` | ≥2 连续 × ≥1 分类 | box | 共用轴范围 |

**匹配优先级**：条件越多（越具体）越优先。支持 `_min` 后缀表示下限匹配。

## 轴完整性检查项

`scripts/check_axes.py` 的 8 项检查：

| 检查 | 判据 | fail 后果 |
|------|------|----------|
| `zero_baseline` | 面积编码图 y 轴从 0 起 | 截断放大差异 |
| `position_truncation` | 位置编码图截断须标注 | 误导相对距离 |
| `log_scale` | 对数轴须标注 | 线性解读严重误判 |
| `error_bars` | 误差棒定义明确 | SD/SEM/CI 视觉长度差 2-3 倍 |
| `aggregation` | 聚合方式明确 | 读者不知柱高含义 |
| `time_axis` | 不等间隔不等距；平滑须标注 | 虚假匀速/连续趋势 |
| `category_order` | 建议按值排序 | 影响可读性 |
| `proportion_denominator` | 比例图须注明分母 | 不同分母含义不同 |

## 验证记录（实际运行）

### 测试数据

自建 18 行 × 6 列：

```csv
sample_id,group,temperature,pressure,response,treatment
S001,A,25.1,101.2,10.4,ctrl
...（A/B/C 各 6 行）
```

3 个连续变量（temperature/pressure/response），2 个分类变量（group/treatment）。

### 运行

```bash
python scripts/run_viz.py \
  --case _viz_test/case.json \
  --out _viz_test/out \
  --work _viz_test/work
```

### 实际结果

**阶段状态**：

| 阶段 | 状态 | 输出 |
|------|------|------|
| load | ✅ ok | 18 行 × 6 列 |
| profile | ✅ ok | 3 连续 / 2 分类 / intent=comparison |
| decide | ✅ ok | 7 张图型确定 |
| render | ⚠️ degraded | 本机无 matplotlib |
| axis_check | ✅ ok | 7 张全部检查 |

**图型决策（实测）**：

```
fig1: box          aux=False  rule=multi_cont_with_cat_compare
fig2: histogram    aux=True   rule=dist_cont_small_n
fig3: histogram    aux=True   rule=dist_cont_small_n
fig4: box          aux=True   rule=compare_cont_by_cat
fig5: box          aux=True   rule=compare_cont_by_cat
fig6: bar          aux=True   rule=composition_parts
fig7: bar          aux=True   rule=composition_parts
```

**关键指标**：

| 检查项 | 结果 |
|--------|------|
| 图型决策有依据 | ✅ 7 张图全部有 rule_id + reason |
| 规则匹配正确 | ✅ 3 连续 + 2 分类 → `multi_cont_with_cat_compare` → box |
| 轴检查 | ✅ 7 张全部，0 个 fail |
| 合同覆盖率 | ✅ 1.0（4/4） |
| 无 matplotlib 不崩溃 | ✅ 输出 spec + result.json |
| 来源可追溯 | ✅ `figure_provenance` 每张图都有 |

**产物**：`result.json` 22KB / `chart_decisions.json` 5.4KB / 7 个 `figN_spec.json`

## 自查方法

```bash
# 1. result.json 合法
python -c "import json; json.load(open('out/result.json'))"

# 2. 每张图都有决策依据
python -c "
import json
r = json.load(open('out/result.json'))
for d in r['main_result']['chart_selection']:
    assert d.get('rule_id'), f'{d[\"figure_id\"]} 缺少 rule_id'
    assert d.get('reason'), f'{d[\"figure_id\"]} 缺少 reason'
print('决策依据 OK:', len(r['main_result']['chart_selection']), '张图')
"

# 3. 轴检查无阻断问题
python -c "
import json
r = json.load(open('out/result.json'))
fails = [a for a in r['main_result']['axis_checks'] if a['status']=='fail']
assert not fails, f'{len(fails)} 张图有阻断问题'
print('轴检查 OK')
"

# 4. 合同覆盖率 100%
python -c "
import json
r = json.load(open('out/result.json'))
oc = r['output_contract']
assert oc.get('missing_fields') == [], f'缺失: {oc[\"missing_fields\"]}'
print('合同覆盖率:', oc.get('coverage'))
"

# 5. 每张图都有来源记录
python -c "
import json
r = json.load(open('out/result.json'))
prov = r['main_result'].get('figure_provenance') or []
assert len(prov) == r['main_result']['figures']['n_figures'], '来源记录数与图数不符'
print('来源记录 OK:', len(prov))
"
```

## 常见问题

**Q: 为什么 n_rendered 是 0？**
A: 运行环境没有 matplotlib。此时会输出 `figN_spec.json`（完整图表规格）与 `figN_data.csv`（底层数据），可在有绘图库的环境重绘。status 会是 `partial`。

**Q: 图型决策的规则能改吗？**
A: 能。编辑 `scripts/choose_chart.py` 的 `RULES` 列表，每条规则含 `when`（匹配条件）、`chart`（图型）、`reason`（理由）、`cautions`（注意事项）、`fallback`（可选备选）。

**Q: 匹配条件支持哪些比较方式？**
A: 三种：
- 精确匹配：`"n_continuous": 1`
- 上限匹配：`"max_n": 500`（真实 n ≤ 500）
- 下限匹配：`"n_continuous_min": 2`（真实 n ≥ 2）

**Q: 找不到匹配规则怎么办？**
A: 回退到通用图型（有连续变量→histogram，只有分类→bar），并在 `chart_selection[].reason` 里记录 `no_rule_matched`，写入 uncertainty。建议扩展规则表。

**Q: 轴检查报 fail 怎么办？**
A: 看 `blocking_issues[].fix` 字段，里面有具体修复建议。例如 `y_range` 下限 >0 时 fix 会建议"把 y 轴下限设为 0"。

**Q: 中文字体显示方框怎么办？**
A: 安装中文字体（Microsoft YaHei / SimHei / Noto Sans CJK 等）。Skill 会自动检测并配置，找不到时记录说明。

**Q: 支持哪些图型？**
A: 11 种：`box` / `violin` / `strip` / `bar` / `grouped_bar` / `stacked_bar` / `scatter` / `line` / `histogram` / `density` / `heatmap`。

**Q: 能画带显著性标注的图吗？**
A: 不能。本 Skill 不做统计检验，不画 p 值/星号标注。需要统计结论请配合统计分析 Skill。

## 适用范围与限制

**适用**：
- 表格数据的描述性可视化
- 图型选择咨询（即使不出图）
- 现有图的误导性审计
- 图表来源记录生成

**不适用**：
- 统计推断（不做检验）
- 交互式可视化、网页图表
- 地理空间图、网络图、3D 图
- 图像处理与医学图像
- 配色方案设计

**已知限制**：
- 规则表覆盖常见形态，特殊形态需扩展
- 无 matplotlib 时不产图
- 中文字体依赖系统
- 不支持自定义图型（需扩展代码）
- 误差棒由调用方提供，本 Skill 只检查定义