---
name: series-figure-style-unify
description: 为同一论文/汇报中的多张科研插图建立统一的样式令牌（配色、字体、线宽、节点形状、画布），按对象语义渲染为可编辑 SVG，并产出可复用的素材对应关系表与样式配置。新增或替换图稿时可继续沿用已确认的令牌，保证整套图视觉一致。适用于流程图、示意图、框架图、方法图系列的风格统一与素材复用。
---

# 系列图的素材复用与风格统一

## 这个 Skill 解决什么问题

一篇论文或一套汇报里往往有 5-10 张插图。它们可能出自不同时间、不同工具、不同人之手，于是：

- 同类对象画法不同（同样是"数据"，这张用平行四边形，那张用圆柱）
- 配色不统一（"主流程"在这张是深蓝，那张是绿）
- 字体不一致（一张 Arial 一张 Calibri，字号还差 1pt）
- 新增一张图时又要重新调一遍视觉细节

本 Skill 的做法是：**先把"长什么样"抽成一套显式的样式令牌（style tokens），再让所有图共用这套令牌渲染。**

令牌不是"建议"，是**唯一色彩与尺寸来源**——图里出现的每个颜色、每个字号、每个线宽都必须是某个令牌的值。这样一致性可以被机器检查，而不是靠肉眼。

## 什么时候用

**适用**：
- 同一论文/汇报的多张流程、示意、框架、方法图需要统一风格
- 已有图稿需要按指定的参考样式重绘
- 系列中新增一张图，要沿用已确认的样式
- 需要交付"可编辑"图稿（SVG，不转路径、不嵌位图）

**不适用**：
- 单张独立的、不与其他图构成系列的插图（一致性无从谈起）
- 需要生成位图/照片级素材（本 Skill 只产出矢量 SVG）
- 数据分析图表（柱状图、散点图等）——那是数据可视化 Skill 的范围
- 需要在图中绘制复杂的科学示意图（分子结构、解剖图）——本 Skill 提供的是节点-连线型结构图
- 科学内容的创造（本 Skill 严格保留输入给定的对象、文字与拓扑）

## 输入

`/input/case.json`（或 `task.md` 指向的文件），主要字段：

```json
{
  "case_id": "xxx",
  "title": "系列图总标题",
  "style": {
    "colors": {"primary": "#1F4E79", "secondary": "#2E75B6", "accent": "#C55A11"},
    "font_family": "Arial, Helvetica, sans-serif",
    "font_size": 11,
    "line_width": 1.6
  },
  "assets": {
    "sample_icon": {"path": "assets/sample.svg", "description": "样本图标", "kind": "icon"}
  },
  "figures": [
    {
      "id": "fig1",
      "title": "Figure 1. Sampling workflow",
      "rows": 2, "cols": 3,
      "objects": [
        {"id": "s1", "label": "Sample", "type": "terminal", "role": "primary", "asset": "sample_icon"}
      ],
      "edges": [{"from": "s1", "to": "s2"}]
    }
  ],
  "output_contract": {"required_fields": ["figures", "style_config", "asset_mapping"]}
}
```

字段别名都做了兼容（`figures`/`figure_specs`/`figs`/`artworks`、`objects`/`nodes`、`edges`/`links` 等）。

**对象的关键属性**：

| 属性 | 取值 | 作用 |
|------|------|------|
| `id` | 任意唯一字符串 | 边的端点引用 |
| `label` | 显示文字 | **必须原样保留，不得改写** |
| `type` | `process` / `decision` / `terminal` / `data` / `entity` / `note` | 决定形状 |
| `role` | `primary` / `secondary` / `accent` / `neutral` / `success` / `warning` / `error` | 决定颜色 |
| `asset` | 素材库的键名 | 记录素材对应关系 |
| `x`,`y`,`w`,`h` | 数字（可选） | 显式坐标；不提供则自动网格布局 |

## 输出

```
/app/output/
  figures/
    fig1.svg                 ← 可编辑矢量图（交付原件）
    fig2.svg
  style_config.json          ← 可复用样式令牌
  asset_map.json             ← 可复用素材对应关系
  consistency_report.json    ← 一致性检查报告
  result.json                ← 平台统一结果
```

### style_config.json

```json
{
  "config_version": "1.0",
  "created_from_case": "series-demo-001",
  "tokens": {
    "palette": {"primary": "#1F4E79", "secondary": "#2E75B6", ...},
    "type": {"font_family": "Arial, ...", "sizes": {"title": 15.9, "label": 11, ...}},
    "stroke": {"widths": {"thin": 1.04, "normal": 1.6, ...}, "arrow_size": 8},
    "marker": {"shapes": {"process": "rect", "decision": "diamond", ...},
               "sizes": {"normal": {"w": 110, "h": 46}}},
    "layout": {"canvas": {"w": 640, "h": 400}, "gap_x": 60, "gap_y": 50}
  },
  "token_sources": {"palette.primary": "style.colors.primary", ...}
}
```

**`token_sources` 的作用**：每个令牌值都能追溯它是从 case 的哪个字段来的，或者是否用了内置默认。这样"为什么这个蓝是 #1F4E79"永远有答案。

### asset_map.json

```json
{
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
  "objects_with_missing_asset": []
}
```

这张表是**新增图稿时的施工图**：新对象查表 → 同样的 `type` 用同样的 `shape_token`，同样的 `role` 用同样的 `color_token`，同样的语义用同一个 `asset`。

## 执行步骤

### 第 1 步 · 建立样式令牌

```bash
python scripts/style_engine.py --case /input/case.json --out style_config.json
```

- case 给了样式 → 归一化后覆盖默认令牌，并记录来源
- case 没给样式 → 用内置默认令牌，并在 `uncertainty` 中明确说明"未遵循外部指定视觉规范"
- 颜色支持 `#RRGGBB` / `#RGB` / `rgb(...)` / `[r,g,b]`（0-1 或 0-255）/ 常见颜色名
- 给了基准 `font_size`/`line_width` → 按比例派生 5 级字号 / 5 级线宽

**派生比例是固定公式，不是随手定的**：

| 层级 | 字号 | 线宽 |
|------|------|------|
| title / emphasis | ×1.45 | ×2.0 |
| subtitle / thick | ×1.18 | ×1.5 |
| label / normal | ×1.0 | ×1.0 |
| annotation / thin | ×0.82 | ×0.65 |
| caption / hairline | ×0.73 | ×0.4 |

**为什么必须派生而不是只存一个基准值**：图中本来就有层级（标题比标签大、主流程线比参考线粗）。只给一个基准值，渲染时每个地方还得各自乘系数——那就又回到"各调各的"了。派生一次并写进配置，层级关系也被固定下来。

### 第 2 步 · 渲染各图

```bash
python scripts/run_series.py --case /input/case.json --out /app/output
```

每张图：

1. 按 `rows`/`cols` 网格布局（或使用显式坐标）
2. **统一用最大的节点尺寸**，不因文字长短而忽大忽小
3. 画边（从节点边缘到边缘，不是中心到中心，避免箭头压住节点）
4. 画节点（形状由 `type` 决定，填充由 `role` 决定）
5. 文字颜色按底色亮度自动选黑/白（相对亮度 < 0.55 用白字）

### 第 3 步 · 生成素材对应关系

自动从 `assets` + 每个对象的 `asset` 字段建立映射，并检查：

- 对象引用了不存在的素材 → 记入 `objects_with_missing_asset` + `uncertainty`
- 声明了但没被任何对象使用的素材 → 记入 `assets_unused` + `uncertainty`（可能是漏了对象）

### 第 4 步 · 一致性检查

```bash
python scripts/check_consistency.py --out-dir /app/output/figures --style style_config.json
```

八项检查：

| 检查 | 判据 | 失败后果 |
|------|------|---------|
| `palette_conformance` | 图里每个颜色都在 palette 或其派生边框色内 | fail |
| `palette_coverage` | 系列图对主要角色的使用情况 | 信息项 |
| `font_conformance` | 字体族与令牌等价（大小写不敏感） | fail |
| `fontsize_conformance` | 每个字号都来自字号层级 | fail |
| `strokewidth_conformance` | 每个线宽都来自线宽层级（含 0.8 倍派生） | fail |
| `shape_conformance` | 各类对象都有形状定义 | warn |
| `canvas_consistency` | 各图画布尺寸一致 | warn |
| `object_count_preserved` | 每图对象数与原始一致 | fail |

**`palette_conformance` 为什么允许派生色**：节点边框用角色色加深 25%（`×0.75`）生成，这是同一语义色的合法变体。检查器把这个派生公式写死，只放行该公式算出的颜色——不是"随便什么颜色都放行"。

**`font_conformance` 为什么大小写不敏感**：CSS 字体族名本身大小写不敏感，`Arial` 与 `arial` 是同一字体。逐字符比对会误报。

### 第 5 步 · 复用（新增或替换图稿）

```bash
python scripts/run_series.py --case new_case.json \
    --reuse-style /app/output/style_config.json \
    --out /app/output_new
```

这时**不重新推导样式**，直接载入已确认的令牌。`result.json` 里 `style_origin` 会写 `"reused"`，可审计。

**这是本题的核心要求**：新增或替换图稿时，AI 应继续沿用已经确认的素材和样式规则，而不是重新发明一套。

## 可编辑性怎么保证

题面要求"可编辑的 SVG"。本 Skill 的做法：

1. **不用 `<image>` 嵌位图**——所有图形都是矢量图元
2. **不把文字转路径**——所有文字是 `<text>`，在编辑器里可直接改字
3. **不把整图展平成一个 `<path>`**——每个对象是独立的 `<g>`，可单独选中
4. **每个对象带语义标记**——`data-object-type` / `data-role`，便于脚本化再处理
5. **每个元素有 id**——`node-s1` / `edge-e1`，结构可追溯

```xml
<g id="node-s1" data-object-type="terminal" data-role="primary">
  <rect x="24" y="24" width="110" height="46" rx="6" ry="6"
        fill="#1F4E79" stroke="#173A5B" stroke-width="1.6"/>
  <text x="79" y="47" font-family="Arial, Helvetica, sans-serif"
        font-size="11" font-weight="400" fill="#FFFFFF"
        text-anchor="middle" dominant-baseline="central">Sample</text>
</g>
```

## 红线

1. **不改科学内容**：对象数量、`label` 文字、边的拓扑连接，一律原样保留。检查器会核对对象数量。
2. **不臆造素材**：对象引用的素材找不到时，如实记录在 `objects_with_missing_asset`，不静默替换成别的图标。
3. **不声称生成了没有的东西**：PNG 预览依赖 cairosvg，环境没有时不产出并明确说明，不假装有。
4. **样式来源必须可追溯**：每个令牌值记 `token_sources`；用内置默认时在 `uncertainty` 里明说。
5. **布局朝向保留**：给了 `rows`/`cols` 就按它排；给了显式坐标就用坐标，不擅自重排。

## 已知限制

- **只支持节点-连线型结构图**：流程、示意、框架、方法图。不支持自由曲线绘制、分子结构、地图。
- **无 PNG 预览能力**（本机无 cairosvg）：SVG 是交付原件，预览需在编辑器打开或另装转换器。
- **素材本身不会被复制进 SVG**：本 Skill 记录素材对应关系并标注到对象上，但不做素材图形的嵌入渲染。素材的实际绘制需在编辑器里完成，或由上游提供已渲染的素材。
- **复杂文字排版未实现**：不支持多行自动换行、文字旋转、沿路径排列。
- **边的路由是直线**：不做避障、不做正交折线。密集图中边可能穿过节点。
- **未在 Illustrator / Inkscape / Figma 实际打开验证**：SVG 结构符合规范，但未做软件实测。

## 依赖

- Python 3.10+
- 仅标准库（`xml.etree` / `json` / `math` / `re`）
- 可选：`cairosvg`（有则生成 PNG 预览）

无第三方依赖是刻意设计：样式检查在纯文本环境也能跑。

## 自查

```bash
python scripts/selfcheck.py --root .
```

或手工：

```bash
# 1. 每张图都有 SVG
ls /app/output/figures/*.svg

# 2. SVG 是可编辑的（有 text 元素、无 image 元素）
grep -c "<text " /app/output/figures/fig1.svg
grep -c "<image " /app/output/figures/fig1.svg   # 应为 0

# 3. 一致性检查通过
python scripts/check_consistency.py --out-dir /app/output/figures \
    --style /app/output/style_config.json

# 4. result.json 合法
python -c "import json; r=json.load(open('/app/output/result.json')); print(r['status'])"
```
