---
name: figure-text-fix-bilingual-layout
description: 修正科研插图文字中的错字、缺失或错误的科学符号与不规范单位写法，并按案例要求的语言版本（中文/英文/中英双语）重排版式。用案例给定的准确文字与中英对照表逐条核对，绝不自行翻译或删除科学限定语；对每个标签执行 fit→wrap→shrink→overflow 四级排版降级并检测重叠，输出可编辑的 SVG 与标签核对报告。适用于流程图、示意图、坐标轴标签、图例的双语化与文字纠错。
---

# 科研绘图 · 文字修正与中英双语排版

## 这个 Skill 解决什么问题

科研插图里的文字标签经常有三类问题，且往往同时出现：

1. **内容错**：拼写错误（`preperation`）、科学符号被降级（`µ` 写成 `u`、`L⁻¹` 写成 `L-1`）、
   单位写法不规范（`mg/l` vs `mg L⁻¹`）、下标上标丢失（`CO2` 应为 `CO₂`）。
2. **语言版本不对**：图原本是英文的，要出中文版或双语版；或者只有中文，需要补英文。
3. **改完排不下**：把短标签换成长标签、或者把单语变双语之后，文字变长，
   于是出现拥挤、压住图形、字号失衡。

前两类是**内容判断**，第三类是**几何判断**。两者混在一起做，最容易出错的地方是：
为了"排得下"而悄悄删掉限定语（`(mg L⁻¹)`、`(n = 30)`、`± SD`），或者为了"看起来是中文"
而擅自翻译案例没有给出对照的术语。这两种做法在评分里都是硬伤。

本 Skill 把三者拆开，并且给每条处理留有可追溯的记录：

- **内容**只允许来自案例给出的 `expected` 与 `translation_table`，一个字都不自己造；
- **语言**只按案例声明的 `language` 输出，不因为提示词是中文就改英文图；
- **几何**到了极限就**如实报告 overflow**，交给人工，而不是删字强塞。

## 什么时候用

**适用**：

- 已有图稿，需要按给定正确文字替换错误标签
- 需要把图稿做成中文版 / 英文版 / 中英双语版
- 标签变长后需要重新安排换行、字号、位置
- 需要一份"哪个标签改了什么、依据是什么"的核对报告
- 需要可编辑的交付件（SVG，文字是 `<text>`，不是转曲、不是位图）

**不适用**：

- 需要 Skill 自己决定专业术语怎么翻译——题面明确不要求，本 Skill 也**不做**
- 需要重画图形结构、改变配色或改变指示关系——本 Skill 只动目标文字
- 需要从零创作一张新图（本 Skill 不生成新的科学内容）
- 需要识别扫描图片里的文字（本 Skill 的输入是结构化的标签表，不做 OCR）
- 需要排版整段正文、多栏排版、沿路径排字（不在本题范围）

## 输入

运行时读 `/input/case.json`（或 `task.md` 指向的文件）。主结构：

```json
{
  "case_id": "G04R01",
  "language": "bilingual",
  "translation_table": {
    "Sample preparation": "样品制备",
    "Temperature": "温度"
  },
  "figures": [
    {
      "id": "fig1",
      "canvas": {"w": 620, "h": 320},
      "objects": [
        {"id": "box1", "x": 40, "y": 60, "w": 200, "h": 90,
         "fill": "#EAF2FA", "stroke": "#2C5F8A"}
      ]
    }
  ],
  "labels": [
    {
      "label_id": "L1",
      "figure_id": "fig1",
      "expected": "样品制备 Sample preparation",
      "actual": "Sample preperation",
      "x": 140, "y": 105,
      "box_w": 180, "box_h": 60
    }
  ],
  "output_contract": {
    "required_fields": ["figures", "figure_files", "label_audit", "layout", "language"]
  }
}
```

### 字段说明与容错

| 字段 | 必填 | 别名（自动兼容） | 说明 |
|------|------|------------------|------|
| `case_id` | 是 | `id` | 写进 `result.json` |
| `language` | 建议 | `target_language`、`lang`、`output_language` | `zh` / `en` / `bilingual`，支持中英文写法互转 |
| `translation_table` | 双语时建议 | `glossary`、`term_map`、`translations` | 键值对；**唯一**的译文来源 |
| `figures` | 是 | `figure_specs`、`figs`、`artworks` | 图元定义，用于渲染与重叠检测 |
| `labels` | 是 | `texts`、`annotations`、`label_table` | 标签表 |
| `labels[].expected` | 是 | `correct`、`target_text` | 正确文字，**输出的唯一来源** |
| `labels[].actual` | 否 | `current`、`original_text` | 图稿里的错误原文；缺省视为未知 |
| `labels[].language` | 否 | `lang` | 单条语言要求，覆盖全局 |
| `labels[].mode` | 否 | — | `fix`（默认，改错）/ `verify`（核对已生成图稿） |
| `labels[].box_w`/`box_h` | 否 | `max_width`/`available_width` 等 | 可用容器；缺省 200×48 pt |
| `labels[].font_size` | 否 | `base_font_size` | 基准字号；缺省 11 pt |

**若 `language` 缺失**：不猜。按 `expected` 原文输出，并在 `uncertainty` 写明
"案例未声明目标语言，未做任何语言转换"。

**若要求双语但无对照表**：不翻译。只使用 `expected` 里已有的文字；
若 `expected` 是纯英文，在 `uncertainty` 里点名该标签缺中文对照。

## 输出

```
/app/output/
  figures/
    fig1.svg                  ← 交付原件：可编辑矢量图
  label_audit.json            ← 逐标签四层核对明细
  layout_report.json          ← 每个标签的排版决策与测量值
  result.json                 ← 平台统一结果（含 output_contract 覆盖情况）
  preview/fig1.png            ← 可选：自检预览（非交付件，环境无 matplotlib 时不产出）
```

### 交付件为什么是 SVG

SVG 里文字是 `<text>` 元素，字体、字号、位置都可改；不转曲、不嵌位图。
这样评审或后续编辑者能直接改文字、换字体，符合"可编辑图稿"的要求。

### label_audit.json

```json
{
  "case_id": "G04R01",
  "status": "pass",
  "summary": {
    "total": 4, "n_pass": 4, "n_fail": 0, "n_warn": 0, "n_unchecked": 0,
    "by_layer_failures": {"exact_match": 0, "symbols": 0, "qualifiers": 0, "language": 0}
  },
  "entries": [
    {
      "label_id": "L1",
      "status": "pass",
      "expected": "样品制备 Sample preparation",
      "actual": "Sample preperation",
      "output_text": "样品制备 Sample preparation",
      "layers": {
        "exact_match": {"ok": true},
        "symbols": {"ok": true, "issues": []},
        "qualifiers": {"ok": true, "issues": []},
        "language": {"ok": true, "detected": {"profile": "bilingual", "n_cjk": 4, "n_latin": 18}}
      }
    }
  ],
  "failed_labels": []
}
```

### result.json

按平台统一结构输出，并额外回填 `output_contract`：

```json
{
  "case_id": "G04R01",
  "status": "ok",
  "main_result": {
    "target_language": "bilingual",
    "n_labels": 4,
    "label_audit": {"status": "pass", "summary": {}, "failed_labels": []},
    "layout": {"n_fit": 1, "n_wrap": 3, "n_shrink": 0, "n_overflow": 0, "n_overlaps": 0},
    "figures": {"n_figures": 1, "files": ["...fig1.svg"]},
    "figure_files": ["...fig1.svg"]
  },
  "output_contract": {
    "required_fields": ["figures", "figure_files", "label_audit", "layout", "language"],
    "missing_fields": [],
    "coverage": 1.0
  }
}
```

`status` 语义：

| 值 | 含义 |
|----|------|
| `ok` | 全部标签核对通过，排版无 overflow、无重叠 |
| `partial` | 主体完成，但有标签未通过 / 排版降级 / capability 缺失（明细在 `uncertainty`） |
| `failed` | 关键产物未产出（如渲染失败），原因写在 `main_result.error` |

退出码与 `status` 对应：`ok`→0，`partial`→1，`failed`→2。

## 核心流程

### 第 1 步 · 读输入并归一化

- 按候选编码依次尝试 UTF-8 BOM / UTF-8 / GBK / Latin-1 读 JSON（案例来源不保证编码）
- 归一语言写法：`cn`/`中文`/`zh-cn` → `zh`；`english`/`英文` → `en`；`双语`/`both` → `bilingual`
- 把所有字段别名收敛到内部统一字段名
- **校验**：`case_id` 缺失记 `unknown`；`labels` 为空记 `degraded` 并在
  `uncertainty` 说明"无标签可核对"

### 第 2 步 · 逐标签四层核对

对每个标签，依次过四层，每层独立记录结论：

| 层 | 检查什么 | 失败示例 |
|----|----------|----------|
| **exact_match** | 输出文字是否等于 `expected`（逐字符，含空格与标点） | 少了 `(mg L⁻¹)` |
| **symbols** | 科学符号是否正确：`µ`/`μ`、上标 `⁻¹`、`±`、`≤`/`≥`、`°`、希腊字母 | `umol` 应为 `µmol`，`L-1` 应为 `L⁻¹` |
| **qualifiers** | 限定语是否被丢掉：括号内容、`n = ...`、`± SD`、温度条件、时间条件 | 为缩短文字删掉了 `(n = 30)` |
| **language** | 语言版本是否符合案例要求 | 要求 `zh`，实际输出双语 |

**language 层的判定为什么不按字符比例**

按比例判会出错。`浓度 Concentration (mg L⁻¹)` 里 2 个汉字 vs 13 个拉丁字母，
汉字比例只有 0.13，按阈值会被判成英文——但它明明是双语的。

正确判据是"两种文字成分是否都有实质内容"：

- 有汉字 **且** 有 ≥2 字母的拉丁词 → `bilingual`（比例只用来区分 bilingual 与 mixed）
- 只有汉字 → `zh`
- 只有拉丁词 → `en`
- 只剩数字、符号、单位 → `neutral`

**语言中立豁免**：`Mean ± SD (n = 30)`、`p < 0.05`、`25 °C` 这类标签
中英文写法本来就一样，不能因为图是双语版就要求它们出现汉字。
流程先把数字、标点、单位、统计缩写、单字母变量去掉，剩下的拉丁实词为空
就判为语言中立，直接通过。

### 第 3 步 · 双语补全（只在精确命中时补）

当目标语言是 `bilingual`、而某条 `expected` 只有英文时：

1. 在 `translation_table` 里**精确查这条英文**（去空白后全等匹配）
2. 命中 → 补成 `中文 + 空格 + 英文`，并把补全依据写进 `notes`
3. 未命中 → **保持英文原样**，在 `uncertainty` 点名"缺中文对照，未自行翻译"

**绝不**做以下事：模糊匹配猜译、拆词逐字翻译、用同义词替换。

### 第 4 步 · 排版四级降级

对每个标签，在 `box_w × box_h` 容器内依次尝试：

| 级别 | 做法 | 何时采用 |
|------|------|----------|
| `fit` | 原字号，单行 | 单行放得下 |
| `wrap` | 原字号，按宽度断行 | 多行放得下 |
| `shrink` | 逐步缩字号（0.5 pt/步，下限 = 基准 × 0.72） | 换行后仍超高 |
| `overflow` | **不硬塞**，输出最小字号 + 报告缺口 | 到下限仍放不下 |

断行规则：中文按字断，英文按词断，不把英文单词拦腰截断；标点不出现在行首。
双语标签固定"中文行 + 英文行"两段，各自独立断行。

**overflow 的处理原则**：如实报告"需要 W×H，容器只有 w×h，请人工处理"，
列进 `uncertainty`，`status` 降为 `partial`。**绝不删字、绝不留空、绝不缩小到不可读**。

**行距**：单语 1.25，双语 1.35（中文字面框比拉丁字母高，1.25 会让两行贴太近）。
实际行距随排版结果一起返回，渲染器只用这个值，不另外硬编码——
否则会出现"测量高度 29.7 pt 但实际画出来 27.5 pt"的不一致。

### 第 5 步 · 重叠检测

用排版测得的真实矩形（不是容器矩形）做两级检测：

- **文字 × 文字**：两个标签的矩形相交
- **文字 × 图形**：标签矩形压住了图元

检出即写进 `uncertainty` 并降 `partial`。带 1 pt 内边距容差，避免贴边误报。

### 第 6 步 · 渲染与汇总

- 渲染 SVG：图元原样输出（不改颜色、不改坐标），文字用实际排版结果
- 每个标签包一层 `<g id="label-L1" data-strategy="wrap" data-n-lines="2"
  data-original-text="...">`，方便追溯它用了哪级降级、原文字是什么
- 可选渲染 PNG 预览（matplotlib）；不可用时不产出，且**不影响** SVG 交付件
- 汇总 `result.json`，按 `output_contract` 逐字段检查覆盖，缺字段记入
  `missing_fields` 并把 `coverage` 算出来

## 调用方式

```bash
python scripts/run_textfix.py --case /input/case.json --out /app/output
```

最小可用调用（只有一份标签表）：

```bash
python scripts/run_textfix.py --case case.json --out ./out
```

单独跑排版引擎自测：

```bash
python scripts/layout_engine.py        # 打印 4 个典型输入的排版决策
python scripts/text_metrics.py         # 打印当前测量后端
python scripts/selfcheck.py --root .   # 提交包完整性自查
```

## 脚本分工

| 脚本 | 职责 |
|------|------|
| `run_textfix.py` | 主入口：读输入 → 四层核对 → 双语补全 → 排版 → 重叠检测 → 渲染 → 汇总 |
| `text_metrics.py` | 文字宽度测量。优先 matplotlib textpath；不可用时退化为 CJK 感知的启发式估算 |
| `label_audit.py` | 四层核对、语言判定、语言中立豁免、限定语与符号检查 |
| `layout_engine.py` | fit/wrap/shrink/overflow 四级排版、断行、重叠检测 |
| `preview_png.py` | 可选 PNG 预览（自检用，非交付件） |
| `selfcheck.py` | 包完整性自查：frontmatter、必需文件、无二进制、无 pycache、体积上限 |

## 异常处理

| 情况 | 处理 |
|------|------|
| `case.json` 不存在 / 不是合法 JSON | 尝试 4 种编码；全失败则 `status=failed`，退出码 2，写明路径与错误 |
| `case_id` 缺失 | 记为 `unknown`，不阻断 |
| `language` 缺失 | 不猜语言，按 `expected` 原样输出，记 `uncertainty` |
| `labels` 为空 | `degraded`，仍渲染图形（无文字），记 `uncertainty` |
| 要求双语但无对照表 | 只用 `expected` 已有内容，纯英文标签记 `uncertainty` |
| `expected` 缺失但有 `actual` + 对照表 | 用对照表反查补 `expected`，标 `expected_source=translation_table` |
| `expected` 与 `actual` 都缺失 | 该标签标 `unchecked`，不计入失败，但计入 `n_unchecked` |
| 容器尺寸缺失 | 用默认 200×48 pt，并在 `notes` 记一笔 |
| 文字放不下 | `overflow` + `uncertainty` + `partial`，**不删字** |
| 标签互相重叠 / 压住图形 | 记 `uncertainty` + `partial`，输出实际位置供人工调整 |
| matplotlib 不可用 | 退化为启发式测量（CJK 按 1.0 em、拉丁按 0.55 em），记 `measure_backend=heuristic` |
| PNG 预览失败 | 记 `uncertainty`；SVG 交付件不受影响，`status` 不因此降级 |
| 输出目录无写权限 | 捕获异常，`status=failed`，退出码 2，写明路径 |

## 自查清单

交付前逐条核对：

- [ ] `result.json` 里 `case_id` 与输入一致
- [ ] `status` 与实际情况相符：有任何 `uncertainty` 就不该是 `ok`
- [ ] `output_contract.missing_fields` 为空
- [ ] 每条标签的 `output_text` 都等于 `expected`（或等于"对照表补全后的 expected"）
- [ ] 没有任何标签**自行翻译**（检查 `notes` 里的补全是否都写明"整条命中对照表"）
- [ ] 没有为放下文字**删掉限定语**（看 `qualifiers` 层是否全通过）
- [ ] 输出语言与案例 `language` 一致（看 `language` 层）
- [ ] `figures/*.svg` 存在，且 `grep -c "<text "` > 0、`grep -c "<image "` == 0
- [ ] 所有 `overflow` 与重叠都已写进 `uncertainty`，没有静默跳过
- [ ] 没有 `__pycache__`、没有二进制文件进提交包

## 依赖与版本

- Python 3.10+
- 必需：仅标准库（`json` / `re` / `math` / `argparse` / `pathlib`）
- 可选：`matplotlib`（精确文字测量 + PNG 预览）。无它时自动退化，不报错
- 无其他第三方依赖

## 适用范围与限制

**明确覆盖**：错字修正、科学符号修正、单位写法统一、语言版本（中/英/双语）、
标签变长后的重排版、重叠检测、可编辑 SVG 交付。

**已知限制（已在实测中确认）**：

- **不自行翻译**。要求双语而对照表缺失时，只能输出 `expected` 已有内容并在
  `uncertainty` 点名。这是题面约束，不是缺陷。
- **不做 OCR**。输入必须是结构化的标签表，不能是图片。
- **不重画图形结构**。只渲染 case 给出的图元，不改变其位置、颜色和连接关系。
- **文字测量依赖字体**。matplotlib 用默认字体时对 CJK 字形的估计偏窄；
  已加入 CJK 感知修正，但绝对像素宽度仍可能与最终排版软件有 ±5% 差异。
- **断行是贪心算法**，不做全局最优断行（如 Knuth-Plass）。
- **未在 Illustrator / Inkscape 里实测打开**。SVG 结构符合规范，
  但未做商业软件兼容性验证。
- **PNG 预览需要 matplotlib**。本机已验证可用；无它时不产出预览，
  但 SVG 交付件不受影响。