# 使用说明 — 科研绘图 · 文字修正与中英双语排版

本 Skill 的入口是 `SKILL.md`。本文说明**怎么调用、输入输出是什么、出错怎么办**。

---

## 1. 最快跑通

```bash
python scripts/run_textfix.py --case /input/case.json --out /app/output
```

平台上的标准路径就是上面这两个。本地测试换成自己的路径即可：

```bash
python scripts/run_textfix.py --case ./case.json --out ./out
```

跑完看终端最后一段 JSON 摘要：

```json
{
 "case_id": "textfix-demo-001",
 "status": "ok",
 "language": "bilingual",
 "stages": [{"stage": "language", "status": "ok"}, ...],
 "labels": {"total": 4, "n_pass": 4, "n_fail": 0},
 "layout": {"n_fit": 1, "n_wrap": 3, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0},
 "n_figures": 1,
 "uncertainty_count": 0
}
```

**先看 `uncertainty_count`**：不为 0 就说明有需要人工处理或需要如实报告的项，
逐条读 `result.json` 的 `uncertainty` 数组。

---

## 2. 输入长什么样

最小可用的 `case.json`：

```json
{
  "case_id": "demo",
  "language": "bilingual",
  "translation_table": {"Sample preparation": "样品制备"},
  "labels": [
    {
      "label_id": "L1",
      "expected": "Sample preparation",
      "actual": "Sample preperation",
      "x": 140, "y": 105,
      "box_w": 180, "box_h": 60
    }
  ]
}
```

这是最小子集：只修正文字、不渲染图元（没有 `figures` 时会自动建一张空画布）。

完整字段见 `SKILL.md` 的「输入」一节。这里补充三条实用说明：

### 2.1 字段名不固定也能跑

下面这些写法都接受（内部会归一）：

| 你写的 | 会被识别为 |
|--------|-----------|
| `labels` / `texts` / `annotations` / `label_table` | 标签表 |
| `figures` / `figure_specs` / `figs` / `artworks` | 图元定义 |
| `expected` / `correct` / `target_text` | 正确文字 |
| `actual` / `current` / `original_text` | 图里现有文字 |
| `box_w` / `max_width` / `available_width` | 容器宽 |
| `language` / `target_language` / `lang` / `output_language` | 语言要求 |
| `translation_table` / `glossary` / `term_map` / `translations` | 中英对照表 |

语言值也接受中文写法：`中文`/`cn`/`zh-cn` → `zh`；`英文`/`english` → `en`；
`双语`/`both`/`中英` → `bilingual`。

### 2.2 `expected` 是输出的唯一来源

`expected` 写什么，输出就是什么（双语补全的情况例外，见下）。
`actual` 只是"原来错在哪"的记录，用于核对报告，**不会**被当输出。

### 2.3 双语补全只在对照表精确命中时发生

要求 `bilingual`，而某条 `expected` 只有英文时：

- 拿这条英文去 `translation_table` 里**全等匹配**（忽略首尾空白）
- 命中 → 补成 `中文 英文`，`notes` 里写明"整条命中对照表：'X' → 'Y'"
- 未命中 → 保持英文，`uncertainty` 里点名"缺中文对照，未自行翻译"

**不要指望它猜译。** 这是题面约束：不要求 Skill 自行决定科学术语翻译。

---

## 3. 输出长什么样

```
/app/output/
  figures/fig1.svg          ← 交付原件
  label_audit.json          ← 四层核对明细
  layout_report.json        ← 排版决策与实测尺寸
  result.json               ← 平台统一结果
  preview/fig1.png          ← 可选（自检用，非交付件）
```

### 3.1 交付原件为什么是 SVG

SVG 里文字是 `<text>` 元素：

```xml
<g id="label-L1" data-strategy="wrap" data-n-lines="2"
   data-original-text="样品制备 Sample preparation">
  <text x="140" y="98.125" font-family="Arial, Microsoft YaHei, sans-serif"
        font-size="11" fill="#1A1A1A" text-anchor="middle">样品制备</text>
  <text x="140" y="111.875" ...>Sample preparation</text>
</g>
```

这意味着：

- 字体、字号、位置都能直接在编辑器里改
- 不转曲（不是 `<path>`）、不嵌位图（没有 `<image>`）
- `data-strategy` 记录它用了 `fit`/`wrap`/`shrink`/`overflow` 哪一级
- `data-original-text` 记录排版前的完整原文，方便追溯

### 3.2 `label_audit.json` 怎么读

```json
{
  "summary": {"total": 4, "n_pass": 4, "n_fail": 0, "n_warn": 0, "n_unchecked": 0,
              "by_layer_failures": {"exact_match": 0, "symbols": 0,
                                    "qualifiers": 0, "language": 0}},
  "entries": [...],
  "failed_labels": []
}
```

四个层级分别对应评分维度：

| 层 | 对应评分维度 |
|----|-------------|
| `exact_match` | 文字是否准确 |
| `symbols` | 数字、单位和科学符号是否准确 |
| `qualifiers` | 标签是否完整（限定语没被删） |
| `language` | 语言版本是否符合要求 |

`by_layer_failures` 里哪一项非 0，就去 `entries` 里找对应标签的 `issues`。

### 3.3 `layout_report.json` 怎么读

```json
{
  "placements": {
    "fig1": [
      {
        "label_id": "L1",
        "lines": ["样品制备", "Sample preparation"],
        "font_size_pt": 11.0,
        "line_height_ratio": 1.35,
        "strategy": "wrap",
        "measured": {"width_pt": 107.16, "height_pt": 29.7},
        "container": {"w": 180.0, "h": 60.0}
      }
    ]
  },
  "overlaps": [],
  "summary": {"n_fit": 1, "n_wrap": 3, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0}
}
```

`measured.height_pt = 29.7` 就是按 `font_size_pt × line_height_ratio × 行数` 算出来的
实际绘制高度（11 × 1.35 × 2 = 29.7）。渲染器用的就是这个值，所以
**测量高度 = 实际画出来的高度**，不会出现"检查说放得下、看起来却挤"。

### 3.4 `result.json` 的 `status`

| 值 | 终端退出码 | 含义 |
|----|-----------|------|
| `ok` | 0 | 全部通过，无 overflow、无重叠、无未核对项 |
| `partial` | 1 | 有内容漂移或排版降级，明细在 `uncertainty` |
| `failed` | 2 | 关键产物未产出（如渲染失败） |

---

## 4. 怎么读懂 `uncertainty`

`uncertainty` 是**必须逐条读**的。常见几类：

### 4.1 语言版本不符

```
[L1] 语言版本不符：要求 zh，实测 bilingual
```

案例要求中文，但该标签实际是双语。多半是 `expected` 本身写成了双语而案例要中文。
处理：确认案例的 `language`，把 `expected` 改成纯中文，或确认是不是案例写错了。

### 4.2 缺中文对照

```
[L4] 案例要求双语输出，但该标签的 expected 是纯英文且对照表中没有匹配项。
     本 Skill 不自行翻译，按原英文输出——需要案例补充中文对照。
```

**这不是失败，是如实报告。** 处理：在案例的 `translation_table` 里补上这条的中文。

### 4.3 排版溢出

```
[L1] 文字在最小字号 7.92 pt 下仍超出容器：需要 96.5×42.8 pt，容器只有 90.0×26.0 pt。
     **需要人工处理**：扩大容器、缩短来源标签或调整版面。
     本 Skill 不会通过删减文字来强行放下。
```

三种处理方式，按优先级：

1. **扩大容器**：改案例里的 `box_w`/`box_h`
2. **改位置**：调 `x`/`y`，找到更宽的地方
3. **改文案**：确认这条文案能不能用案例允许的简写（**不能删限定语**）

**不要**把 `box_h` 改到刚好卡住，留 10% 余量。

### 4.4 排版冲突

```
排版冲突：标签 L1 与 L2 重叠
排版冲突：标签 L3 压住了图形元素 box2
```

文字之间或文字与图形之间碰撞。处理：调 `x`/`y` 挪开，或缩小容器让文字更早换行。

### 4.5 未声明语言

```
case.json 未声明目标语言版本，无法判断输出应为中文/英文/双语。
本次按标签表的 expected 原文输出，未做任何语言转换。
```

案例没写 `language`。**Skill 不猜**。处理：补上 `language` 字段。

---

## 5. 常见任务配方

### 5.1 只修错字，不改语言

```json
{
  "case_id": "fix-typos",
  "language": "en",
  "labels": [
    {"label_id": "L1", "expected": "Temperature", "actual": "Temperture"},
    {"label_id": "L2", "expected": "Concentration (mg L⁻¹)", "actual": "Concentration (mg/l)"}
  ]
}
```

### 5.2 英文图 → 中英双语

```json
{
  "case_id": "to-bilingual",
  "language": "bilingual",
  "translation_table": {
    "Sample preparation": "样品制备",
    "Temperature": "温度"
  },
  "labels": [
    {"label_id": "L1", "expected": "Sample preparation", "actual": "Sample preperation"},
    {"label_id": "L2", "expected": "Temperature", "actual": "Temperature"}
  ]
}
```

`expected` 只有英文，靠 `translation_table` 补中文。

### 5.3 核对已生成的图稿（而不是修正）

```json
{
  "case_id": "verify-output",
  "language": "bilingual",
  "labels": [
    {"label_id": "L1", "mode": "verify",
     "expected": "样品制备 Sample preparation",
     "actual": "样品制备 Sample preparation"}
  ]
}
```

`mode: "verify"` 时，`actual` 是"待核对的实际输出"，必须等于 `expected`。

### 5.4 带图形，要重叠检测

```json
{
  "case_id": "with-shapes",
  "figures": [
    {"id": "fig1", "canvas": {"w": 620, "h": 320},
     "objects": [{"id": "box1", "x": 40, "y": 60, "w": 200, "h": 90}]}
  ],
  "labels": [
    {"label_id": "L1", "figure_id": "fig1", "expected": "Sample",
     "x": 140, "y": 105, "box_w": 180, "box_h": 60}
  ]
}
```

标签的 `x`,`y` 落在图元的矩形里时，会被判为"压住图形"。

---

## 6. 自检

### 6.1 包完整性自检

```bash
python scripts/selfcheck.py --root .
```

检查 11 项：frontmatter、必需文件、三段式、GitHub 链接、无二进制、体积上限、
无凭证泄漏、Python 语法、无占位符、contract 字段出口、红线（无自动翻译）。
最后打印 `PASS ✅` 或 `FAIL` 并给退出码。

### 6.2 手工核对清单

```bash
# 1. 有结果文件
ls out/result.json out/label_audit.json out/layout_report.json

# 2. SVG 是可编辑的（有 text、无 image）
grep -c "<text " out/figures/*.svg
grep -c "<image " out/figures/*.svg     # 应为 0

# 3. status 与 uncertainty 一致
python -c "import json;r=json.load(open('out/result.json'));print(r['status'],len(r['uncertainty']))"

# 4. output_contract 全覆盖
python -c "import json;r=json.load(open('out/result.json'));print(r['output_contract']['missing_fields'])"
```

### 6.3 排版引擎单测

```bash
python scripts/layout_engine.py
```

打印 4 个典型输入的排版决策，用来确认降级顺序没坏：

```
Sample                              → fit    11.0pt 39.9×13.8pt
Concentration of ... (mg L⁻¹)       → shrink  9.0pt 118.9×22.5pt
温度 Temperature                    → wrap   11.0pt 69.1×29.7pt
超长双语标签（90×26 容器）           → overflow 7.92pt 96.5×42.8pt
```

### 6.4 测量后端

```bash
python scripts/text_metrics.py
```

输出 `{"backend": "matplotlib-textpath", "available": true}` 或
`{"backend": "heuristic", ...}`。两个后端都能跑，只是精度不同。

---

## 7. 失败与降级行为

本 Skill 的设计原则是**宁可如实报告 `partial`，也不假装成功**。

| 情况 | 行为 | 结果 |
|------|------|------|
| 案例文件不存在 / JSON 非法 | 尝试 4 种编码后仍失败 | `failed`，退出码 2，写明路径 |
| 没有 `labels` | 不中断，仍渲染图形 | `degraded`，`uncertainty` 记录 |
| 没有 `language` | 不猜，原样输出 | `degraded`，`uncertainty` 记录 |
| 双语但无对照表 | 只用 `expected` 已有内容 | 纯英文标签记 `uncertainty` |
| 文字放不下 | `overflow`，不删字 | `partial` |
| 文字重叠 | 记冲突，不自动挪位置 | `partial` |
| matplotlib 不可用 | 退化启发式测量 | 结果照出，`measure_backend=heuristic` |
| PNG 预览失败 | 只记 `uncertainty` | **不**影响 SVG 交付件 |

最后一条值得强调：**PNG 只是自检辅助，不是交付件**。
即使预览渲染失败，SVG 和 `result.json` 也照常产出，`status` 不因预览失败而降级。

---

## 8. 平台运行时的路径约定

| 项目 | 路径 |
|------|------|
| 提交入口 | `/app/submission/SKILL.md` |
| Skill 挂载 | `/skills/weekly-skill` |
| 运行时输入 | `/input/case.json` 与 `task.md` |
| 工作目录 | `/app/work` |
| 结果目录 | `/app/output` |
| 结果元数据 | `/app/output/result.json` |

脚本默认参数就是这个路径，所以平台上**可以不带参数直接跑**：

```bash
python scripts/run_textfix.py
```

本地测试时再显式给 `--case` / `--out`。

---

## 9. 扩展：加新的符号修正规则

如果遇到新的科学符号写法问题，改 `scripts/label_audit.py` 里的符号对照表：

```python
SYMBOL_SUBSTITUTIONS = {
    "µ": ["u", "μ"],        # 微符号被写成字母 u
    "⁻¹": ["-1", "^-1"],    # 上标负一次幂被写成 -1
    ...
}
```

格式是 `正确符号: [常见的错误写法...]`。加一条即可，不用动主流程。
匹配时是按位置逐字对齐的，所以一条标签里同时有多个符号被降级也能全部检出。

但注意：**这只修正"写法"，不做语义翻译**。
如果新符号对应的是新术语，那必须走 `translation_table`。