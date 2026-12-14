# USAGE — 使用说明

## 0. 环境

- Python 3.10+（实测 3.12）
- 依赖：`python-pptx`（必需）、`Pillow`（读图片像素尺寸，可选）
- 渲染导出（可选）：LibreOffice CLI（`soffice`）或 WPS（`kwpsconvert`）。
  **没有渲染器也能跑**，只是 `render_report.json` 会如实标 `skipped`。

```bash
pip install -r requirements.txt
```

## 1. 准备输入

### 1.1 case.json

```json
{
  "case_id": "my-talk-001",
  "title": "论文标题（用于封面页）",
  "objective": "这次汇报要达成什么（会写进封面页讲稿）",
  "material_path": "paper.pdf",
  "template_path": "template.pptx",
  "target_slides": 9,
  "language": "zh",
  "body_pt": 18.0,
  "footer": "课题组组会 2026",
  "constraints": { "audience": "课题组", "duration_min": 12 },
  "images": {
    "Figure 1": "fig1.png",
    "Figure 2": "fig2.png"
  },
  "revisions_path": null
}
```

| 字段 | 必需 | 说明 |
|-|-|-|
| `case_id` | 是 | 结果里的案例标识 |
| `title` | 建议 | 封面页标题；缺省时从材料首行推断 |
| `material_path` | 建议 | 支持 `.pdf` / `.txt` / `.md` / `.tex`；相对路径按 `case.json` 所在目录解析 |
| `template_path` | **强烈建议** | `.pptx` 模板；缺省则用 python-pptx 默认模板，模板套用项无法通过 |
| `target_slides` | 否 | 目标页数，用于裁剪章节 |
| `language` | 否 | `zh` / `en`，影响提纲语言标注 |
| `body_pt` | 否 | 正文字号；缺省 18.0pt（会写进 `uncertainty`） |
| `footer` | 否 | 页脚文本；也可以写在 `constraints.footer` |
| `images` | 否 | 图号 → 图片文件。键需能认出图号（`Figure 2`、`Fig. 2`、`figure2` 都可） |
| `revisions_path` | 否 | 本题不处理修订，留空即可 |

### 1.2 模板要求

模板应当是**真实使用的是母版+版式**的 pptx，而不是"只有一页手画的内容"。
`probe_template.py` 会先把它读成结构清单，你能提前看到：

```bash
python scripts/probe_template.py --template template.pptx --out tpl.json
```

输出示例要点：

```
masters=1 layouts=11 theme='BohriumAcademic'
  'Title Slide'         title=1 body=0 sub=1
  'Title and Content'   title=1 body=1
  'Two Content'         title=1 body=2      ← 放图的页优先用这类
  'Comparison'          title=1 body=4      ← body 槽位多，但其中两个常是标题条
  'Picture with Caption' title=1 body=1
```

## 2. 一条命令跑完

```bash
python scripts/run_ppt.py \
    --case  /input/case.json \
    --work  /app/work \
    --out   /app/output
```

常用选项：

| 选项 | 作用 |
|-|-|
| `--template PATH` | 覆盖 `case.json` 里的模板路径 |
| `--body-pt N` | 覆盖正文字号 |
| `--skip-render` | 跳过导出（环境无渲染器时用；报告会标 skipped，不会标 pass） |
| `--max-seconds N` | 预算上限，只用于记录 |

跑完后看 `out/result.json` 的 `status` 与 `uncertainty`：

```bash
python -c "import json;d=json.load(open('out/result.json',encoding='utf-8'));print(d['status']);print(*d['uncertainty'],sep='\n')"
```

## 3. 分步跑（调试 / 只重跑其中一段）

```bash
# 0 探测模板骨架
python scripts/probe_template.py --template template.pptx --out work/tpl.json

# 1 材料 → 纯文本 → 提纲
python scripts/plan_slides.py --case case.json --material paper.pdf --out work/

# 2 字号阶梯（可单独复算，检查阶梯是否符合预期）
python scripts/type_scale.py --body-pt 18 --out work/type_scale.json

# 3 生成 deck（真占位符）
python scripts/fill_slots.py --plan work/outline.json --template template.pptx \
       --out out/ --body-pt 18 --footer "课题组组会 2026"

# 4 放图（需要 images.json：{"Figure 1": "fig1.png"}）
python scripts/place_figures.py --deck out/deck.pptx --outline work/outline.json \
       --images work/images.json --out out/

# 5 导出（有渲染器时）
python scripts/render_deck.py --deck out/deck.pptx --out out/

# 6 一致性 + 7 继承核验
python scripts/check_consistency.py --deck out/deck.pptx --out out/consistency_report.json
python scripts/verify_inheritance.py --template template.pptx --deck out/deck.pptx \
       --build-report out/build_report.json --out out/inheritance_report.json
```

> 注意：`fill_slots.py` 的 `--figure-pages` / `--figure-counts` 由 `run_ppt.py`
> 自动计算并传入。手工调用时若要放图，记得传 `--figure-pages`，否则图页会用
> 普通单栏版式，图可能没地方放（会被如实报告为"无可用图形区域"，不会压文字）。

## 4. 读报告

| 文件 | 你最该看什么 |
|-|-|
| `result.json` | `status`、`uncertainty`（未达成项全在这）、`evidence.page_level`（页级证据映射） |
| `build_report.json` | `overflow_pages`（溢出页）、`layout_degraded`（版式降级）、`fallbacks`、每页 `title_pt`/`title_fitted` |
| `visuals_report.json` | `items[].plan.scale`（缩放比）、`legibility_risk`、`mapping.unmapped_figure_refs`、`mapping.images_never_placed` |
| `render_report.json` | `backend`、`ok`、`pages_match`、字体回退告警 |
| `consistency_report.json` | 10 项逐项 `ok` 与 `violations`（带页码与具体值） |
| `inheritance_report.json` | 7 类硬证据 + `pages[]` 逐页问题清单 |

**状态语义**：`ok` = 全部达成；`partial` = 有可报告的问题但仍产出可用 deck
（如未渲染、溢出、版式降级）；`failed` = 关键步骤失败。

## 5. 常见问题

**Q：`status=partial`，`uncertainty` 说"导出渲染未成功"。**
A：环境没有 LibreOffice/WPS。装一个再跑 `render_deck.py`；或在有渲染器的机器上跑。
本 Skill 不会假装渲染过。

**Q：`overflow_pages` 里有页号。**
A：那一页正文估算高度超过占位符。按题面红线不降字号，请减少该页要点或拆页后重跑。
报告里有具体的 `overflow_pt` 和逐段估算，能定位是哪一条太长。

**Q：`visuals_report.json` 里有 `unmapped_figure_refs`。**
A：正文引用了某个图号，但 `images` 里没有对应文件。补上映射即可；对不上号的图
不会被猜着放上去，该页就是不放图。

**Q：`images_never_placed` 非空。**
A：提供了图但没有任何页的 evidence 引用它。要么补正文引用，要么把这张图从
`images` 里去掉——本 Skill 不强行塞图。

**Q：`inheritance_report.json` FAIL。**
A：说明 deck 的母版/版式继承链被破坏（常见于中途用其他工具另存过）。
用 `fill_slots.py` 重新从模板生成，不要手工改 deck 的母版。

**Q：中文字体在导出 PDF 后被替换。**
A：模板主题字体在渲染机上不存在。`render_report.json` 的字体告警会指出；
在渲染机安装对应字体（如 Source Han Sans/Serif）后重跑。

**Q：Windows 控制台打印中文/emoji 崩溃。**
A：设 `set PYTHONIOENCODING=utf-8`；脚本内部已做 `stdout.reconfigure`。

## 6. 自查

```bash
python scripts/selfcheck.py                 # 18 项合规 + 方法真实性检查
python scripts/selfcheck.py --adversarial   # 额外跑反证（需要 out/deck.pptx）
```

## 7. 限制

- 不做科研绘图美化：只把已有图表等比放进去，不改图本身；
- 不做科学结论生成：页级主张优先取原文句子，取不到时标 `heading_only` 供人复核；
- 不保证视觉审美评分；
- 无渲染器时无法证明 pptx↔PDF 一致性（会明确标注）；
- 正文字号缺省 18pt 是推定值，若模板有明确规范请用 `body_pt` 指定。