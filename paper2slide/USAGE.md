# paper2slide — 使用与方法说明

本文件是 `SKILL.md` 的配套说明：完整调用步骤、输入输出、关键方法、适用范围、限制与失败处理。
另一位用户或 Agent 按本文件即可独立复现。

## 1. 30 秒上手

```bash
# 0) 环境自检（必跑第一步，结果决定后续能走哪条路）
python scripts/preflight_env.py

# 1) 抽取论文：正文、图注索引、章节定位
python scripts/extract_paper.py --pdf paper.pdf --out work/

# 2) 抽取插图（矢量图会如实报告 unavailable，不伪造）
python scripts/extract_figures.py --pdf paper.pdf --work work/

# 3) 写 outline.json / evidence_map.json / notes.md（Agent 依据 paper.json 生成）
#    格式见 §3；这一步是内容判断，不是脚本能替代的

# 4) 校验证据映射（发布前必跑，退出码即结论）
python scripts/check_evidence.py --evidence work/evidence_map.json \
    --paper work/paper.json --index work/figure_index.json \
    --out work/evidence_report.json

# 5) 生成可编辑 PPT（有模板必须传 --template）
python scripts/build_deck.py --outline work/outline.json \
    --evidence work/evidence_map.json --notes work/notes.md \
    --out out/deck.pptx --assets work/assets \
    --template template.pptx --style-lock work/style_lock.json

# 6) 导出 PDF + 逐页 PNG，并做几何/边距检查
python scripts/render_deck.py --pptx out/deck.pptx --out out/preview \
    --pdf out/deck.pdf --report work/render_report.json

# 7) 程序化检查渲染页（空白页、触边、内容占比）
python scripts/inspect_previews.py --previews out/preview --out work/inspect_report.json

# 8) 汇总：run_log（诚实记录）→ result.json
python scripts/write_run_log.py --out work/run_log.json --case /input/case.json \
    --paper work/paper.json --figure-index work/figure_index.json \
    --figure-assets work/figure_assets.json --evidence-report work/evidence_report.json \
    --render-report work/render_report.json --style-lock work/style_lock.json \
    --deck out/deck.pptx --notes out/notes.md
python scripts/assemble_result.py --case /input/case.json --out out/result.json \
    --evidence-report work/evidence_report.json --render-report work/render_report.json \
    --style-lock work/style_lock.json --deck out/deck.pptx --pdf out/deck.pdf \
    --preview-dir out/preview --run-log work/run_log.json --notes out/notes.md
```

## 2. 输入契约

| 位置 | 内容 | 说明 |
|-|-|-|
| `/input/case.json` | 案例输入 | 含 `case_id`；若带 `output_contract`，其字段会全量落到 `result.json.output_contract` |
| `/input/task.md` | 任务说明 | 页数上限、听众、时长、模板路径等约束从这里读 |
| 论文文件 | 实际 PDF | **必须读实际文件**，不能按文件名或领域先验推断内容 |
| 模板（可选） | `.pptx` 母版 | 有则必须套用其 layout/占位符，不得覆盖母版标题/页脚/配色 |

## 3. 中间产物格式

### `outline.json`

```json
{
  "case_id": "...",
  "spine": { "problem": "...", "approach": "...", "evidence": ["..."], "boundaries": ["..."] },
  "slides": [
    { "index": 2, "role": "figure", "title": "断言句而非名词短语",
      "bullets": ["要点一", "要点二"], "figure": "fig-01.png",
      "caption": "Fig. 1, p.3 — 图注", "support": "illustrative" }
  ],
  "constraints": { "max_slides": 12, "audience": "组会", "duration_min": 15 }
}
```

`role` 取值：`title` / `section` / `figure` / `table` / `content` / `closing`。

### `evidence_map.json`（核心产物）

```json
{
  "slides": [
    { "slide": 4,
      "claim": "WMT14 英德上 BLEU 达到 28.4",
      "support": "direct",
      "sources": [
        { "kind": "table", "ref": "Table 2", "strength": "direct",
          "locator": { "page": 8, "section": "6.1" },
          "quoted_value": "28.4", "unit": "BLEU",
          "verbatim": "WMT 2014" }
      ],
      "warnings": [] }
  ]
}
```

`support`：`direct`（真实实验数据）/ `indirect` / `illustrative`（示意图、概念图）/ `none`（无法定位，该页不得进主线）。

### `notes.md`

按页分块，标题形如 `Slide 4:` / `## 第4页`。每块建议三句：承接 → 强调 → 被问到。

## 4. 各脚本职责与判据

| 脚本 | 做什么 | 失败时会怎样 |
|-|-|-|
| `preflight_env.py` | 探测 python-pptx / Pillow / pypdf / WPS / LibreOffice / COM | 永不崩溃；打印实际可用路径，供后续决策 |
| `extract_paper.py` | 抽正文、图注、章节、编号索引 | 加密/扫描件 → 记 `warnings` 与 `empty_pages`，不虚构 |
| `extract_figures.py` | 抽每页位图，为图注建 `fig-NN.png` 别名 | 矢量图 → `extraction: "unavailable"` + 原因 |
| `check_evidence.py` | 6 类校验（见下） | 退出码 0/2/1 = 通过/仅警告/阻断 |
| `build_deck.py` | 按 outline 生成 pptx，套模板，写备注 | 溢出/字号过小/备注复述 → 写入 `style_lock.deviations` |
| `render_deck.py` | 导 PDF + PNG，查几何与边距 | 无后端 → `render_unavailable`，不静默跳过 |
| `inspect_previews.py` | 像素级检查空白页、触边、内容占比 | 报告 `limits`：不判断文字语义 |
| `write_run_log.py` | 汇总所有降级与不确定性 | 任意降级都会进 `warnings` |
| `assemble_result.py` | 生成 `result.json` | 缺失产物写 `null` + 原因，不填占位值 |

### `check_evidence.py` 的 6 项校验

| 检查 | 阻断条件 |
|-|-|
| `citation_exists` | 引用了论文里不存在的图/表编号 |
| `page_matches` | 引用的页码与该图注实际所在页不符 |
| `verbatim_in_source` | `quoted_value`/`verbatim` 在全文中找不到 |
| `evidence_strength` | `direct` 主张挂到 `illustrative` 来源（把示意图当实验数据） |
| `coverage` | 声明有来源但没给 sources |
| `unit_present` | 含数字的主张缺单位（仅警告） |

## 5. 异常处理矩阵

| 情况 | 实际发生什么 | 交付状态 |
|-|-|-|
| PDF 加密 | `extract_paper.py` 记 `pdf_encrypted`，不读 | `failed` |
| 扫描件（无文字层） | 全页 `chars=0`，记 `no_text_on_any_page` | `partial` 或 `failed`，绝不编原文 |
| 矢量图无法抽位图 | 该图 `unavailable`，deck 少图 | `partial` |
| 无导出后端 | `render_unavailable`，无 PDF/PNG | `partial` |
| 模板占位符不足 | 正文区新增文本框，记 `deviations` | 仍 `success`，偏差点可查 |
| 页数超限 | 截断尾部并记 `deviations`，不压字号 | `success` + 记录 |
| 图号/页码对不上 | `check_evidence` 阻断 | 修好后才能出 `success` |

**原则：降级必须留痕。** `status` 降级 + `uncertainty` 条目 + `run_log.warnings` 三处一致。

## 6. 依赖与版本

- Python 3.10+。本 Skill 在 3.12 上验证。
- 必需：`python-pptx >= 0.6.21`（验证于 1.0.2）、`Pillow >= 9`（验证于 12.3）。
- PDF 文本：优先环境提供的 `pdf-text-tool`；本地依次尝试 `pypdf`（验证于 6.21.4）→ 内置零依赖解析器 `pdf_text.py`。
- 导出：依次尝试 WPS CLI（`kwpsconvert ppt2pdf` / `ppt2photo`）→ LibreOffice `soffice --headless` → PowerPoint COM。
- 全部路径相对 Skill 根目录；不依赖作者个人文件或手工步骤。

## 7. 已知限制

1. **多栏复杂排版**：图注与正文的自动对齐可能失败；此时以人工确认的 `figure_index.json` 覆盖，并在 `run_log` 记录人工介入点。
2. **矢量图**：依赖 `pdf-render-tool` 才能栅格化；纯本地环境会报 `unavailable`。
3. **像素检查不判断语义**：`inspect_previews.py` 只能发现空白页、触边这类机械缺陷；页面结论是否有图表支撑由 `check_evidence.py` 与人工复核负责。
4. **WPS VIP**：WPS CLI 的 `ppt2pdf` 在部分版本需要登录 VIP；失败时会自动回退到 LibreOffice/COM，三路都失败才报 `render_unavailable`。
5. **不判断科学正确性**：本 Skill 只保证转述忠实、可追溯，不评价论文结论本身是否成立。