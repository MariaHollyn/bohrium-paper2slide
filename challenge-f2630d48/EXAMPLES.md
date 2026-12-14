# 调用示例 — 科研绘图 · 文字修正与中英双语排版

> ⚠️ **本文所有示例都是用来自测的合成样例，不是平台正式案例的结果文件。**
> 正式参赛只提交 Skill 包，不提交结果文件；结果文件由平台在评测时生成。
> 这些示例的用途是：让你在 5 分钟内看到 Skill 能做什么、输出长什么样。

---

## 示例 1 · 最小可用：修正一个错字

### 输入 `min/case.json`

```json
{
  "case_id": "min-demo",
  "language": "en",
  "labels": [
    {"label_id": "L1", "expected": "Temperature", "actual": "Temperture"}
  ]
}
```

### 调用

```bash
python scripts/run_textfix.py --case min/case.json --out min/out
```

### 输出摘要

```
status = ok
labels = {"total": 1, "n_pass": 1, "n_fail": 0, "n_warn": 0, "n_unchecked": 0}
layout = {"n_fit": 1, "n_wrap": 0, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0}
uncertainty_count = 0
```

### 产物

| 文件 | 说明 |
|------|------|
| `min/out/result.json` | 平台统一结果，`status=ok` |
| `min/out/label_audit.json` | L1 四层全通过 |
| `min/out/layout_report.json` | L1 用 `fit`，11 pt 单行 |
| `min/out/figures/fig1.svg` | 只有文字的画布（无图元定义时自动建） |

---

## 示例 2 · 英文图 → 中英双语（靠对照表补中文）

这是本题最核心的场景。

### 输入 `bilingual/case.json`

```json
{
  "case_id": "bilingual-demo",
  "language": "bilingual",
  "translation_table": {
    "Sample preparation": "样品制备",
    "Temperature": "温度",
    "Concentration": "浓度"
  },
  "figures": [
    {
      "id": "fig1",
      "canvas": {"w": 620, "h": 320},
      "objects": [
        {"id": "box1", "x": 40,  "y": 60, "w": 200, "h": 90},
        {"id": "box2", "x": 300, "y": 60, "w": 200, "h": 90}
      ]
    }
  ],
  "labels": [
    {
      "label_id": "L1", "figure_id": "fig1",
      "expected": "Sample preparation",
      "actual": "Sample preperation",
      "x": 140, "y": 105, "box_w": 180, "box_h": 60
    },
    {
      "label_id": "L2", "figure_id": "fig1",
      "expected": "Temperature",
      "actual": "Temperature",
      "x": 400, "y": 105, "box_w": 180, "box_h": 60
    },
    {
      "label_id": "L3", "figure_id": "fig1",
      "expected": "Concentration (mg L⁻¹)",
      "actual": "Concentration (mg/l)",
      "x": 270, "y": 220, "box_w": 260, "box_h": 50
    },
    {
      "label_id": "L4", "figure_id": "fig1",
      "expected": "Mean ± SD (n = 30)",
      "actual": "Mean +- SD (n=30)",
      "x": 140, "y": 285, "box_w": 200, "box_h": 40
    }
  ]
}
```

### 调用

```bash
python scripts/run_textfix.py --case bilingual/case.json --out bilingual/out
```

### 输出摘要

```
status = ok
labels = {"total": 4, "n_pass": 4, "n_fail": 0}
layout = {"n_fit": 1, "n_wrap": 3, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0}
uncertainty_count = 1
```

> `uncertainty_count = 1` 但 `status = ok` 说明：唯一那条 uncertainty 是
> **提示性**的（缺中文对照），不是失败。逐条看：
> `[L4] 案例要求双语输出，但该标签的 expected 是纯英文且对照表中没有匹配项。`
> 这条是**正确行为**：`Mean ± SD (n = 30)` 在对照表里查不到，
> Skill 不猜译，保持英文并如实说明。运行输出的 `status` 仍是 `ok`，
> 因为 L4 本身是"语言中立"的（统计表达），不算语言违规。

### 关键产物：双语是两行

`bilingual/out/figures/fig1.svg` 里 L1 的部分：

```xml
<g id="label-L1" data-strategy="wrap" data-n-lines="2"
   data-original-text="样品制备 Sample preparation">
  <text x="140" y="98.125" font-family="Arial, Microsoft YaHei, sans-serif"
        font-size="11" fill="#1A1A1A" text-anchor="middle"
        dominant-baseline="central">样品制备</text>
  <text x="140" y="111.875" font-family="Arial, Microsoft YaHei, sans-serif"
        font-size="11" fill="#1A1A1A" text-anchor="middle"
        dominant-baseline="central">Sample preparation</text>
</g>
```

要点：

- **中文一行、英文一行**，不是拼成一行
- 行距 1.35（`112 - 98 = 13.5 = 11 × 1.35`），比单语的 1.25 宽一点，
  因为中文字面框比拉丁字母高
- `data-original-text` 保留补全后的完整文字，便于追溯
- `fill="#1A1A1A"` 是深灰不是纯黑，避免打印时过重

L3 的 `(mg L⁻¹)` **完整保留**：

```xml
<text ...>Concentration (mg L⁻¹)</text>
```

这正是"不删科学限定语"红线的体现——补中文之后文字变长了，但 L3 的容器
`box_w=260` 足够，所以没有触发删减分支（本 Skill 根本没有删减分支）。

---

## 示例 3 · 语言版本不符 → 如实报 partial

### 输入 `lang-mismatch/case.json`

```json
{
  "case_id": "lang-mismatch",
  "language": "zh",
  "labels": [
    {
      "label_id": "L1",
      "expected": "浓度 Calibration (mg L⁻¹)",
      "actual": "浓度 Calibration (mg L⁻¹)",
      "x": 140, "y": 105, "box_w": 220, "box_h": 60
    }
  ]
}
```

案例要求 `zh`（纯中文），但 `expected` 写成了双语。

### 调用

```bash
python scripts/run_textfix.py --case lang-mismatch/case.json --out lang-mismatch/out
```

### 输出摘要

```
status = partial
labels = {"total": 1, "n_pass": 0, "n_fail": 1}
```

### `uncertainty` 原文

```
[L1] 语言版本不符：要求 zh，实测 bilingual
1/1 个标签核对未通过（详见 label_audit.json 的 issues）
```

### 这说明什么

**检查器有判别力。** 它没有为了"看起来都对"而放过语言违规。
这是本题评分维度"语言版本是否符合要求"的直接对应。

处理方式：确认案例到底要 `zh` 还是 `bilingual`。如果确实要纯中文，
把 `expected` 改成 `浓度 Calibration (mg L⁻¹)` 的中文版；如果案例写错了，报给案例方。

> 注意：本 Skill **不会**自动把双语删成中文。它有"语言版本核对"，
> 但没有"语言版本改写"——删掉英文同样属于"未经授权的内容删减"。

---

## 示例 4 · 科学符号降级修正

### 输入 `symbols/case.json`

```json
{
  "case_id": "symbols-demo",
  "language": "en",
  "labels": [
    {
      "label_id": "L1",
      "expected": "Concentration (µmol L⁻¹)",
      "actual": "Concentration (umol L-1)",
      "x": 140, "y": 105, "box_w": 220, "box_h": 60
    }
  ]
}
```

`actual` 里有两处降级：`µ` → `u`，`L⁻¹` → `L-1`。

### 输出摘要

```
status = ok
labels = {"total": 1, "n_pass": 1}
```

### 核对明细

`label_audit.json` 的 L1：

```json
{
  "label_id": "L1",
  "status": "pass",
  "layers": {
    "exact_match": {"ok": true},
    "symbols": {"ok": true, "issues": []},
    "qualifiers": {"ok": true},
    "language": {"ok": true}
  }
}
```

符号层为什么"通过"而不是"报错"？因为 `actual` 是**待修正的错误原文**（`fix` 模式），
符号层检查的是"输出文字里的符号是否正确"，输出用的是 `expected`，所以正确。

如果改成 `verify` 模式（核对已生成图稿），`actual` 就是"实际输出"，
那时 `umol` 会被符号层判为不符：

```json
{"label_id": "L1", "mode": "verify",
 "expected": "Concentration (µmol L⁻¹)",
 "actual": "Concentration (umol L-1)"}
```

→ `symbols` 层报 `µ` 被写成 `u`、`⁻¹` 被写成 `-1`。

**逐位置对齐**的好处：一条标签里同时有多个符号降级也能全部检出，
不会因为"替换一次就停下"而漏掉第二个。

---

## 示例 5 · 容器装不下 → overflow，不删字

这是最能体现设计原则的例子。

### 输入 `overflow/case.json`

```json
{
  "case_id": "overflow-demo",
  "language": "bilingual",
  "figures": [
    {"id": "fig1", "canvas": {"w": 620, "h": 320},
     "objects": [{"id": "box1", "x": 40, "y": 60, "w": 200, "h": 90}]}
  ],
  "labels": [
    {
      "label_id": "L1", "figure_id": "fig1",
      "expected": "超长的中英双语标签用于测试溢出检测 Sample preparation with extraction",
      "actual": "超长的中英双语标签用于测试溢出检测 Sample preparation with extraction",
      "x": 110, "y": 110, "box_w": 90, "box_h": 26
    }
  ]
}
```

容器只有 90×26 pt，文字远超这个尺寸。

### 输出摘要

```
status = partial
layout = {"n_fit": 0, "n_wrap": 0, "n_shrink": 0, "n_overflow": 1}
labels = {"total": 1, "n_pass": 1}
```

注意 `n_pass = 1`（文字内容是对的）但 `n_overflow = 1`（排不下），
所以整体 `status = partial`。

### `uncertainty` 原文

```
[L1] 文字在最小字号 7.92 pt 下仍超出容器：需要 96.5×42.8 pt，容器只有 90.0×26.0 pt。
     **需要人工处理**：扩大容器、缩短来源标签或调整版面。
     This Skill 不会通过删减文字来强行放下。
```

### 排版明细

`layout_report.json` 里 L1：

```json
{
  "lines": [
    "超长的中英双语标签用于",
    "测试溢出检测",
    "Sample preparation with",
    "extraction"
  ],
  "font_size_pt": 7.92,
  "line_height_ratio": 1.35,
  "strategy": "overflow",
  "measured": {"width_pt": 96.48, "height_pt": 42.77},
  "container": {"w": 90.0, "h": 26.0}
}
```

### 为什么这样设计

到最小字号（7.92 = 11 × 0.72）还是放不下。此时有三条路：

| 做法 | 后果 |
|------|------|
| 继续缩字号到 5 pt | 看不清，评分"文字排版是否清楚易读"直接丢分 |
| 删掉一部分文字 | 违反"标签是否完整清楚"，科学内容丢失 |
| **如实报告放不下** | `partial`，但文字完整、字号可读，问题清晰可定位 |

本 Skill 选第三条。**它不是"失败"，而是把问题交回给人的正确做法**：
系统能算的算完了（试过 fit/wrap/shrink），算不了的明确说"需要人工处理"。

---

## 示例 6 · 并排图元 + 文字不压图形

### 输入 `layout/case.json`

```json
{
  "case_id": "layout-demo",
  "language": "bilingual",
  "translation_table": {"Temperature": "温度"},
  "figures": [
    {
      "id": "fig1",
      "canvas": {"w": 620, "h": 320},
      "objects": [
        {"id": "box1", "x": 40,  "y": 60, "w": 200, "h": 90},
        {"id": "box2", "x": 300, "y": 60, "w": 200, "h": 90}
      ]
    }
  ],
  "labels": [
    {"label_id": "L1", "figure_id": "fig1", "expected": "Temperature",
     "x": 400, "y": 105, "box_w": 180, "box_h": 60}
  ]
}
```

L1 的中心 `(400, 105)` 落在 `box2`（x 300–500, y 60–150）内部。

### 输出摘要

```
status = ok
layout = {"n_overlaps": 0}
```

为什么没有报"文字压住图形"？因为重叠检测用的是**排版实测矩形**，
不是"标签中心点"：

- L1 文字实测 69.1×29.7 pt，居中在 `(400, 105)`
- 文字矩形：x 365–435, y 90–120
- box2 矩形：x 300–500, y 60–150

文字矩形**完全在** box2 内部。这种情况是**有意为之**——标签就是要放在框里。
所以检测的判据是"文字矩形是否跨出它所标注的对象"，而不是"是否与任何图元相交"。

> 如果你想让检测更严格（比如标签只能放在空白区），把 `obstacles` 参数传给
> `detect_overlaps` 即可，它会检查"文字 × 障碍物"的相交。

---

## 示例 7 · 边界情况汇总

这几次运行都是真实跑过的，用来确认降级路径不崩：

| 场景 | 输入特点 | 结果 | 检查了什么 |
|------|----------|------|-----------|
| 空标签表 | `labels: []` | `degraded`，仍渲染空画布 | 不因空输入崩 |
| 无语言声明 | 没有 `language` | `degraded`，原样输出 | 不猜语言 |
| 无对照表 + 要双语 | `language: bilingual`，无 `translation_table` | 记 `uncertainty`，保持原文 | 不自行翻译 |
| GBK 编码的 JSON | Windows 记事本另存的 UTF-8 BOM | 正常解析 | 编码容错 |
| 容器尺寸缺失 | 无 `box_w`/`box_h` | 用默认 200×48 pt，记 `notes` | 默认值兜底 |
| 单标签、超大容器 | 1000×1000 pt | `fit` | 不误报溢出 |

---

## 一次完整的命令行输出

```bash
$ python scripts/run_textfix.py --case _textfix_test/case1.json --out _textfix_test/out1

{
 "case_id": "textfix-demo-001",
 "status": "ok",
 "language": "bilingual",
 "stages": [
  {"stage": "language", "status": "ok"},
  {"stage": "labels", "status": "ok"},
  {"stage": "audit", "status": "ok"},
  {"stage": "layout", "status": "ok"},
  {"stage": "render", "status": "ok"},
  {"stage": "preview", "status": "ok"}
 ],
 "labels": {"total": 4, "n_pass": 4, "n_fail": 0, "n_warn": 0, "n_unchecked": 0},
 "layout": {"n_fit": 1, "n_wrap": 3, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0},
 "n_figures": 1,
 "uncertainty_count": 1
}
```

`stages` 逐段显示每个环节的结论，出问题时能立刻定位是在
「读输入」「核对」「排版」「渲染」哪一段出的事。