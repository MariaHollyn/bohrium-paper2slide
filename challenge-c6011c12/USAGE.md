# 使用说明 — 系列图的素材与风格统一

## 环境要求

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| cairosvg | 任意 | 否 | 生成 PNG 预览（没有也能跑，SVG 是交付原件） |

**无第三方 Python 依赖**（除可选 cairosvg）。样式引擎与一致性检查只用标准库，纯文本环境可用。

## 快速开始

平台固定调用方式：

```bash
python scripts/run_series.py --case /input/case.json --out /app/output
```

### 退出码

| 码 | 含义 |
|----|------|
| 0 | 全部成功，一致性检查通过 |
| 1 | 部分成功（渲染降级或一致性有实质问题） |
| 2 | 失败（case 无法解析或渲染全失败） |

## 完整调用链

```bash
# 1. 只用样式引擎看令牌推导结果
python scripts/style_engine.py --case /input/case.json --out style_config.json

# 2. 完整流程
python scripts/run_series.py --case /input/case.json --out /app/output

# 3. 单独对已有 SVG 做一致性检查
python scripts/check_consistency.py --out-dir /app/output/figures \
    --style /app/output/style_config.json --out report.json

# 4. 新增图稿时复用已确认样式
python scripts/run_series.py --case new_case.json \
    --reuse-style /app/output/style_config.json --out /app/output_new

# 5. 载入配置查看令牌
python scripts/style_engine.py --load style_config.json
```

## 输入格式

### case.json 顶层

| 字段 | 类型 | 必需 | 说明 |
|------|------|------|------|
| `case_id` | str | 是 | 写入 result.json |
| `title` | str | 否 | 系列总标题 |
| `task` | str | 否 | 任务说明（写入 notes） |
| `style` | obj | 否 | 样式要求（见下） |
| `assets` | obj/arr | 否 | 素材库 |
| `figures` | arr | 是 | 图稿定义 |
| `output_contract` | obj | 否 | 契约字段 |

**图稿字段别名**：`figures` / `figure_specs` / `figs` / `artworks` 都认。也支持 `{fig1: {...}, fig2: {...}}` 的字典形式，以及只有单个图稿时顶层直接给 `objects`。

### style 字段

| 语义 | 认哪些键名 |
|------|-----------|
| 配色 | `palette` / `colors` / `colour_scheme` / `color_scheme` / `colors_palette` |
| 字体族 | `font_family` / `font` / `fontFamily` / `fonts` / `typeface` |
| 基准字号 | `font_size` / `fontSize` / `base_font_size` / `text_size` |
| 基准线宽 | `line_width` / `lineWidth` / `stroke_width` / `strokeWidth` |
| 背景色 | `background` / `background_color` / `bg` / `canvas_color` |
| 画布 | `canvas` / `canvas_size` / `figure_size` / `size` |

### 配色支持的写法

| 写法 | 示例 | 结果 |
|------|------|------|
| 六位十六进制 | `"#1F4E79"` | `#1F4E79` |
| 三位缩写 | `"#18C"` | `#1188CC` |
| rgb() | `"rgb(31,78,121)"` | `#1F4E79` |
| 数组 0-1 | `[0.12, 0.31, 0.47]` | `#1F4F78` |
| 数组 0-255 | `[31, 78, 121]` | `#1F4E79` |
| 颜色名 | `"navy"` | `#000080` |

配色可以是字典（角色→颜色）或列表（按固定角色序分配）。**推荐字典形式**，列表形式会生成不确定度提示。

### figures[] 每项

```json
{
  "id": "fig1",
  "title": "Figure 1. Sampling workflow",
  "rows": 2,
  "cols": 3,
  "objects": [...],
  "edges": [...]
}
```

### objects[] 每个对象

| 字段 | 必需 | 说明 |
|------|------|------|
| `id` | 推荐 | 唯一标识；缺省自动生成 `fig1-obj1` |
| `label` | 推荐 | 显示文字，**原样保留** |
| `type` | 否 | `process`（默认）/ `decision` / `terminal` / `data` / `entity` / `note` |
| `role` | 否 | `primary`（默认）/ `secondary` / `accent` / `neutral` / `success` / `warning` / `error` |
| `asset` | 否 | 素材库键名 |
| `x`,`y` | 否 | 显式坐标（给了就不走网格） |
| `w`,`h` | 否 | 显式尺寸 |
| `size` | 否 | `small` / `normal` / `large` |

**对象类型 → 形状**：

| type | 形状 | 适用 |
|------|------|------|
| `process` | 矩形 | 处理步骤 |
| `decision` | 菱形 | 判断分支 |
| `terminal` | 圆角矩形 | 起止 |
| `data` | 平行四边形 | 数据/存储 |
| `entity` | 椭圆 | 实体 |
| `note` | 折角便签 | 注释 |

### edges[] 每条边

| 字段 | 必需 | 说明 |
|------|------|------|
| `from` / `to` | 是 | 对象 id（`source`/`target` 也认） |
| `label` | 否 | 边上的标注（如 yes/no） |
| `role` | 否 | 颜色角色，默认 `neutral` |
| `dash` | 否 | `solid`（默认）/ `dashed` / `dotted` / `dashdot` |
| `arrow` | 否 | 是否带箭头，默认 `true` |

### assets

字典形式：

```json
"assets": {
  "sample_icon": {"path": "assets/sample.svg", "description": "样本图标", "kind": "icon"}
}
```

数组形式也认：

```json
"assets": [{"name": "sample_icon", "path": "assets/sample.svg", "kind": "icon"}]
```

### output_contract

```json
"output_contract": {"required_fields": ["figures", "figure_files", "style_config", "asset_mapping", "consistency"]}
```

**认得的字段名**：`figures`、`figure_files`、`style_config`、`asset_map`、`asset_mapping`、`materials`、`consistency`、`consistency_report`、`consistent`、`style_consistent`、`style_origin`、`uncertainty`、`rendering`、`sources`。

认不出的字段会被填 `{"status": "not_produced", "note": ...}` 并记入 `uncertainty`——**不会**假装产出了。

## 输出说明

```
/app/output/
  figures/
    fig1.svg
    fig2.svg
  style_config.json
  asset_map.json
  consistency_report.json
  result.json
```

### style_config.json

```json
{
  "config_version": "1.0",
  "created_from_case": "series-demo-001",
  "tokens": {
    "version": "1.0",
    "palette": {"primary": "#1F4E79", ...},
    "type": {
      "font_family": "Arial, Helvetica, sans-serif",
      "font_family_cjk": "Microsoft YaHei, ...",
      "sizes": {"title": 15.9, "subtitle": 13.0, "label": 11.0, "annotation": 9.0, "caption": 8.0},
      "weights": {"title": "600", "label": "400", "annotation": "400"}
    },
    "stroke": {
      "widths": {"hairline": 0.64, "thin": 1.04, "normal": 1.6, "thick": 2.4, "emphasis": 3.2},
      "arrow_size": 8,
      "dash_patterns": {"solid": "", "dashed": "6,4", "dotted": "2,3", "dashdot": "8,3,2,3"}
    },
    "marker": {
      "shapes": {"process": "rect", "decision": "diamond", "terminal": "roundrect", ...},
      "sizes": {"small": {"w": 70, "h": 34}, "normal": {"w": 110, "h": 46}, "large": {"w": 150, "h": 58}},
      "corner_radius": 6
    },
    "layout": {"canvas": {"w": 640, "h": 400}, "padding": 24, "gap_x": 60, "gap_y": 50}
  },
  "token_sources": {"palette.primary": "style.colors.primary", ...},
  "usage": {...}
}
```

**`token_sources` 每个键是一条审计线索**：这个值从 case 的哪个字段来，或者是否用了内置默认。

### asset_map.json

```json
{
  "case_id": "series-demo-001",
  "generated_at": "2026-12-14T21:10:00+08:00",
  "mapping": [
    {
      "figure_id": "fig1",
      "object_id": "s1",
      "label": "Sample",
      "object_type": "terminal",
      "role": "primary",
      "asset": "sample_icon",
      "asset_path": "assets/sample.svg",
      "asset_kind": "icon",
      "shape_token": "roundrect",
      "color_token": "#1F4E79"
    }
  ],
  "assets_declared": ["sample_icon", "sensor_icon", "database_icon"],
  "assets_unused": [],
  "objects_with_missing_asset": [],
  "n_objects": 16,
  "n_assets": 3
}
```

**怎么用它**：新增对象时查这张表——同 `object_type` 用同 `shape_token`，同 `role` 用同 `color_token`，同语义用同一个 `asset`。

### consistency_report.json

```json
{
  "status": "pass",
  "summary": {"n_pass": 8, "n_fail": 0, "n_warn": 0, "n_na": 0, "total": 8},
  "checks": [
    {
      "check": "palette_conformance",
      "status": "pass",
      "detail": "3 张图使用的颜色全部来自令牌 palette 或其派生边框色，无越界色。",
      "fix": ""
    }
  ],
  "blocking_issues": [],
  "n_figures": 3
}
```

`status` 取值：`pass`（全通过）/ `warn`（有提示）/ `fail`（有实质不一致）。

### result.json

```json
{
  "case_id": "series-demo-001",
  "status": "ok",
  "main_result": {
    "style_origin": "case",
    "style_config": {...},
    "figures_declared": [...],
    "asset_map": {...},
    "figures": {...},
    "consistency": {...}
  },
  "sources": [],
  "evidence": {"stages": [...]},
  "rendering": {"status": "ok", "backend": "svg", "notes": "..."},
  "notes": [...],
  "change_log": [...],
  "uncertainty": [...],
  "output_contract": {...},
  "generated_at": "..."
}
```

`status` 取值：`ok` / `partial` / `failed`。

## 验证记录（实际运行）

### 环境

Python 3.12.14，无 cairosvg（PNG 预览不可用，已如实记录）。无第三方依赖。

### 验证 1：三图系列

案例：`series-demo-001`，3 张流程图，16 个对象，14 条边，3 个素材。

```bash
python scripts/run_series.py --case case.json --out out
```

结果：

```
status=ok  consistency=pass  origin=case
contract coverage=1.0  missing=[]
```

八项一致性检查全通过。产出 7 个文件：

| 文件 | 大小 |
|------|------|
| `fig1.svg` | 3,662 B |
| `fig2.svg` | 4,001 B |
| `fig3.svg` | 2,526 B |
| `style_config.json` | 2,525 B |
| `asset_map.json` | 4,596 B |
| `consistency_report.json` | 3,129 B |
| `result.json` | 14,183 B |

退出码 0。

### 验证 2：新增图稿复用样式

案例：`series-demo-002-newfig`，1 张新图，**case 里完全没给 style 字段**：

```bash
python scripts/run_series.py --case case_new.json \
    --reuse-style out/style_config.json --out out_new
```

结果：

```
status=ok  consistency=pass  origin=reused
contract coverage=1.0  missing=[]
```

**关键验证点**：新图没有样式要求，但产出的 SVG 与验证 1 完全同一套颜色/字体/字号/线宽——载入的是同一份配置。

同时如实抓到 `fig4.n1` 引用了未声明的素材 `database_icon`，写入 `uncertainty`。

退出码 0。

### SVG 可编辑性实测

```bash
$ grep -c "<text " out/figures/fig1.svg
12
$ grep -c "<image " out/figures/fig1.svg
0
$ grep -c 'data-object-type' out/figures/fig1.svg
6
$ grep -c '<g id=' out/figures/fig1.svg
11
```

12 个文字元素都是 `<text>`（不是路径）、0 个位图、6 个语义对象组、11 个具名组。

## 自查方法

```bash
# 1. 每张图都有 SVG 且非空
for f in /app/output/figures/*.svg; do
  test -s "$f" || echo "EMPTY: $f"
done

# 2. SVG 是可编辑的
python -c "
import glob, re
for p in glob.glob('/app/output/figures/*.svg'):
    s = open(p, encoding='utf-8').read()
    assert '<text ' in s, f'{p} 无文字元素'
    assert '<image ' not in s, f'{p} 含位图，不可编辑'
    assert 'data-object-type' in s, f'{p} 无语义标注'
    print(f'{p}: OK')
"

# 3. 一致性检查
python scripts/check_consistency.py --out-dir /app/output/figures \
    --style /app/output/style_config.json

# 4. result.json 合法
python -c "
import json
r = json.load(open('/app/output/result.json'))
assert r['case_id'], 'case_id 缺失'
assert r['status'] in ('ok','partial','failed')
print('status:', r['status'])
print('contract coverage:', r['output_contract']['coverage'])
"

# 5. 令牌来源可追溯
python -c "
import json
c = json.load(open('/app/output/style_config.json'))
print('palette roles:', len(c['tokens']['palette']))
print('sources:', len(c.get('token_sources', {})))
assert len(c['tokens']['palette']) >= 6, '配色角色太少'
"

# 6. 素材映射完整
python -c "
import json
m = json.load(open('/app/output/asset_map.json'))
print('mapped objects:', m['n_objects'])
print('missing assets:', m['objects_with_missing_asset'])
print('unused assets:', m['assets_unused'])
"
```

## 常见问题

**Q: case 没给样式要求怎么办？**
A: 用内置默认令牌，并在 `uncertainty` 里明确写"未遵循外部指定视觉规范，系列图内部仍保持一致"。不假装遵循了某个规范。

**Q: 配色只给了列表没给角色名怎么办？**
A: 按固定角色序 `[primary, secondary, accent, neutral, success, warning, error]` 分配，并生成提示说明这个假设。建议改用字典形式。

**Q: 新增图稿时怎么保证沿用原样式？**
A: 用 `--reuse-style style_config.json`。`result.json` 里 `style_origin` 会标为 `"reused"`。

**Q: 一致性检查报 fail 怎么办？**
A: 看 `blocking_issues`，每项都有 `detail`（具体哪里不一致）和 `fix`（怎么改）。常见原因：颜色不在 palette、字号不在层级、字体族不一致、对象数被改动。

**Q: 为什么 `palette_conformance` 放行 `_darken` 生成的颜色？**
A: 节点边框用角色色加深 25% 生成（`#1F4E79` → `#173A5B`），这是同一语义色的合法变体。检查器把这个派生公式写死，只放行按该公式算出的颜色。

**Q: 为什么字体检查不区分大小写？**
A: CSS 字体族名本身大小写不敏感，`Arial` 与 `arial` 是同一字体。逐字符比对会误报。

**Q: 为什么没有 PNG 预览？**
A: 需要 cairosvg。本机未安装，因此不产出 PNG 并如实记录。SVG 本身是可编辑交付原件，装 cairosvg 后会自动生成。

**Q: 对象数量检查为什么这么重要？**
A: 这是"科学内容未被篡改"的最直接代理指标。少一个节点、多一个节点都说明拓扑被改了。这是本题红线。

**Q: 能不能画非节点-连线型的图？**
A: 不能。本 Skill 只支持流程、示意、框架、方法这类节点-连线结构。自由曲线、分子结构、地图都不支持。

**Q: 边穿过节点怎么办？**
A: 边是直线，不做避障。可以通过调 `rows`/`cols` 或给显式坐标来避开。已知限制。

**Q: 长标签溢出节点怎么办？**
A: 不支持自动换行。可以缩短标签、加宽节点（`w`）、或用 `size: "large"`。

**Q: 能改画布尺寸吗？**
A: 能。case 的 `style.canvas` 给 `{"w": 800, "h": 600}`；或改 `style_config.json` 的 `layout.canvas` 后复用。

## 适用范围与限制

**适用**：
- 同一论文/汇报的多张流程、示意、框架、方法图统一风格
- 按指定参考样式重绘已有图稿
- 系列中新增/替换图稿，沿用已确认样式
- 交付可编辑 SVG（文字不转路径、不嵌位图）

**不适用**：
- 单张独立插图
- 数据可视化图表（柱状图、散点图、热图）
- 照片级/位图素材生成
- 复杂科学示意图（分子结构、解剖图、地图）
- 科学内容的创造或改写

**已知限制**：
- 只支持节点-连线型结构图
- 不嵌入素材图形本身（只记录对应关系）
- 无 PNG 预览（缺 cairosvg）
- 边是直线，不做避障/正交路由
- 不支持多行文字自动换行
- 不支持文字旋转、沿路径排列
- 未在 Illustrator / Inkscape / Figma 实际打开验证
- 画布尺寸不一致时只 warn，不强制统一（有些系列本来就允许尺寸不同）