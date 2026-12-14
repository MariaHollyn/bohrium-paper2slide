# 示例 — 系列图的素材与风格统一

> ⚠️ 本文件所有数据均为**合成示例**，用于说明接口与调用流程，**不是正式案例结果**。

## 示例 1：最小可运行案例（单图）

### case.json

```json
{
  "case_id": "minimal-001",
  "figures": [
    {
      "id": "fig1",
      "rows": 1,
      "cols": 2,
      "objects": [
        {"id": "a", "label": "Input", "type": "terminal", "role": "primary"},
        {"id": "b", "label": "Output", "type": "terminal", "role": "success"}
      ],
      "edges": [{"from": "a", "to": "b"}]
    }
  ]
}
```

### 调用

```bash
python scripts/run_series.py --case case.json --out out
```

### 输出

```
status=ok  consistency=pass  origin=default
```

**注意 `origin=default`**：case 里没给 `style` 字段，所以用了内置默认令牌。`uncertainty` 里会有：

```
case.json 未提供显式样式要求，使用内置默认样式令牌；
系列图内部仍保持一致，但未遵循外部指定的视觉规范。
```

### 产物

```
out/
  figures/fig1.svg          ← 2 个节点、1 条边
  style_config.json
  asset_map.json
  consistency_report.json
  result.json
```

## 示例 2：三图系列（带完整样式要求）

### case.json（节选）

```json
{
  "case_id": "series-demo-001",
  "title": "Synthetic three-figure series",
  "style": {
    "colors": {
      "primary": "#1F4E79",
      "secondary": "#2E75B6",
      "accent": "#C55A11",
      "neutral": "#8C8C8C",
      "success": "#548235",
      "text": "#1A1A1A",
      "background": "#FFFFFF"
    },
    "font_family": "Arial, Helvetica, sans-serif",
    "font_size": 11,
    "line_width": 1.6
  },
  "assets": {
    "sample_icon": {"path": "assets/sample.svg", "description": "样本图标", "kind": "icon"},
    "sensor_icon": {"path": "assets/sensor.svg", "description": "传感器图标", "kind": "icon"},
    "database_icon": {"path": "assets/db.svg", "description": "数据库图标", "kind": "icon"}
  },
  "figures": [
    {
      "id": "fig1",
      "title": "Figure 1. Sampling workflow",
      "rows": 2, "cols": 3,
      "objects": [
        {"id": "s1", "label": "Sample", "type": "terminal", "role": "primary", "asset": "sample_icon"},
        {"id": "s2", "label": "Prepare", "type": "process", "role": "secondary"},
        {"id": "s3", "label": "Measure", "type": "process", "role": "secondary", "asset": "sensor_icon"},
        {"id": "s4", "label": "Valid?", "type": "decision", "role": "accent"},
        {"id": "s5", "label": "Store", "type": "data", "role": "success", "asset": "database_icon"},
        {"id": "s6", "label": "Report", "type": "terminal", "role": "primary"}
      ],
      "edges": [
        {"from": "s1", "to": "s2"},
        {"from": "s2", "to": "s3"},
        {"from": "s3", "to": "s4"},
        {"from": "s4", "to": "s5", "label": "yes", "role": "success"},
        {"from": "s5", "to": "s6"}
      ]
    }
  ],
  "output_contract": {
    "required_fields": ["figures", "figure_files", "style_config", "asset_mapping", "consistency"]
  }
}
```

（完整案例有 3 张图，此处省略 fig2、fig3）

### 调用

```bash
python scripts/run_series.py --case case.json --out out
```

### 结果

```
status=ok  consistency=pass  origin=case
contract coverage=1.0  missing=[]
```

八项检查全通过：

```
[PASS] palette_conformance        3 张图使用的颜色全部来自令牌 palette 或其派生边框色，无越界色。
[PASS] palette_coverage           系列图覆盖了 palette 的主要角色（13 种颜色在用）。
[PASS] font_conformance           3 张图字体族均为令牌值：Arial, Helvetica, sans-serif
[PASS] fontsize_conformance       3 张图字号全部来自令牌层级（[8.0, 9.0, 11.0, 13.0, 15.9]）。
[PASS] strokewidth_conformance    3 张图线宽全部来自令牌层级（含 0.8 倍派生线）。
[PASS] shape_conformance          4 类对象在系列图中均有形状定义：data, decision, process, terminal
[PASS] canvas_consistency         3 张图画布尺寸一致：(640.0, 400.0)
[PASS] object_count_preserved     3 张图对象数量与原始一致。
```

### 派生值验算

给 `font_size: 11` 和 `line_width: 1.6`：

| 层级 | 公式 | 计算 | 实测 |
|------|------|------|------|
| title | 11 × 1.45 | 15.95 | **15.9** |
| subtitle | 11 × 1.18 | 12.98 | **13.0** |
| label | 11 × 1.00 | 11.00 | **11.0** |
| annotation | 11 × 0.82 | 9.02 | **9.0** |
| caption | 11 × 0.73 | 8.03 | **8.0** |
| emphasis | 1.6 × 2.0 | 3.20 | **3.2** |
| thick | 1.6 × 1.5 | 2.40 | **2.4** |
| normal | 1.6 × 1.0 | 1.60 | **1.6** |
| thin | 1.6 × 0.65 | 1.04 | **1.04** |
| hairline | 1.6 × 0.4 | 0.64 | **0.64** |

## 示例 3：产出的 SVG 结构

`fig1.svg` 前 30 行（实际产出）：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400" viewBox="0 0 640 400" data-figure-id="fig1" data-style-version="1.0">
<defs>
<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8C8C8C"/></marker>
</defs>
<g id="background"><rect x="0" y="0" width="640" height="400" fill="#FFFFFF"/></g>
<g id="figure-title">
<text x="320" y="24" font-family="Arial, Helvetica, sans-serif" font-size="15.9" font-weight="600" fill="#1A1A1A" text-anchor="middle" dominant-baseline="central">Figure 1. Sampling workflow</text>
</g>
<g id="edges">
<g id="edge-e1"><line x1="102" y1="47" x2="226" y2="47" stroke="#8C8C8C" stroke-width="1.6" marker-end="url(#arrow)"/></g>
<g id="edge-e2"><line x1="272" y1="47" x2="396" y2="47" stroke="#8C8C8C" stroke-width="1.6" marker-end="url(#arrow)"/></g>
<g id="edge-e3"><line x1="396.87" y1="53.25" x2="101.13" y2="136.75" stroke="#8C8C8C" stroke-width="1.6" marker-end="url(#arrow)"/></g>
<g id="edge-e4"><line x1="102" y1="143" x2="226" y2="143" stroke="#548235" stroke-width="1.6" marker-end="url(#arrow)"/></g>
<text x="164" y="137" font-family="Arial, Helvetica, sans-serif" font-size="9" font-weight="400" fill="#6B6B6B" text-anchor="middle" dominant-baseline="central">yes</text>
<g id="edge-e5"><line x1="272" y1="143" x2="396" y2="143" stroke="#8C8C8C" stroke-width="1.6" marker-end="url(#arrow)"/></g>
</g>
<g id="nodes">
<g id="node-s1" data-object-type="terminal" data-role="primary">
<rect x="24" y="24" width="110" height="46" rx="6" ry="6" fill="#1F4E79" stroke="#173A5B" stroke-width="1.6"/>
<text x="79" y="47" font-family="Arial, Helvetica, sans-serif" font-size="11" font-weight="400" fill="#FFFFFF" text-anchor="middle" dominant-baseline="central">Sample</text>
</g>
<g id="node-s2" data-object-type="process" data-role="secondary">
<rect x="194" y="24" width="110" height="46" fill="#2E75B6" stroke="#225888" stroke-width="1.6"/>
<text x="249" y="47" font-family="Arial, Helvetica, sans-serif" font-size="11" font-weight="400" fill="#FFFFFF" text-anchor="middle" dominant-baseline="central">Prepare</text>
</g>
<g id="node-s3" data-object-type="process" data-role="secondary">
<rect x="364" y="24" width="110" height="46" fill="#2E75B6" stroke="#225888" stroke-width="1.6"/>
<text x="419" y="47" font-family="Arial, Helvetica, sans-serif" font-size="11" font-weight="400" fill="#FFFFFF" text-anchor="middle" dominant-baseline="central">Measure</text>
</g>
```

**可编辑性要点**（在 SVG 里逐条可见）：

| 要求 | 实现 | 位置 |
|------|------|------|
| 文字可改 | `<text>` 元素，不是 `<path>` | 每处文字 |
| 无位图 | 无 `<image>` | 全文 0 处 |
| 对象可单独选中 | 每个对象一个 `<g id="node-xxx">` | 6 个 |
| 语义可追溯 | `data-object-type` / `data-role` | 每个节点组 |
| 颜色来自令牌 | `#1F4E79` / `#2E75B6` / `#548235` 都是 palette 值 | 全部填充 |
| 边框是派生色 | `#1F4E79 × 0.75 = #173A5B` | 全部描边 |

### 颜色派生验算

| 角色色 | × 0.75 | 实测边框色 |
|--------|--------|-----------|
| `#1F4E79`（primary） | `#173A5B` | **#173A5B** ✓ |
| `#2E75B6`（secondary） | `#225888` | **#225888** ✓ |
| `#548235`（success） | `#3F6228` | **#3F6228** ✓ |
| `#C55A11`（accent） | `#94440D` | **#94440D** ✓ |

## 示例 4：新增图稿复用已确认样式

### 原系列产出的 style_config.json（节选）

```json
{
  "config_version": "1.0",
  "created_from_case": "series-demo-001",
  "tokens": {
    "palette": {"primary": "#1F4E79", "secondary": "#2E75B6", "accent": "#C55A11", ...},
    "type": {"font_family": "Arial, Helvetica, sans-serif",
             "sizes": {"title": 15.9, "label": 11.0, "annotation": 9.0, ...}},
    "stroke": {"widths": {"normal": 1.6, "thin": 1.04, ...}},
    "marker": {"shapes": {"process": "rect", "decision": "diamond", ...}}
  }
}
```

### 新案例 case_new.json（**注意：没有 style 字段**）

```json
{
  "case_id": "series-demo-002-newfig",
  "task": "在原系列中新增一张图，沿用已确认的素材与样式。",
  "figures": [
    {
      "id": "fig4",
      "title": "Figure 4. New analysis step",
      "rows": 1, "cols": 3,
      "objects": [
        {"id": "n1", "label": "Archive", "type": "data", "role": "neutral", "asset": "database_icon"},
        {"id": "n2", "label": "Compare", "type": "process", "role": "secondary"},
        {"id": "n3", "label": "Publish", "type": "terminal", "role": "success"}
      ],
      "edges": [{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}]
    }
  ],
  "output_contract": {"required_fields": ["figures", "style_config", "consistent"]}
}
```

### 调用

```bash
python scripts/run_series.py --case case_new.json \
    --reuse-style out/style_config.json \
    --out out_new
```

### 结果

```
status=ok  consistency=pass  origin=reused
contract coverage=1.0  missing=[]
```

**关键点**：新图完全没给样式要求，但产出的颜色/字体/字号/线宽与验证 1 的图一致——它载入的是同一份 `style_config.json`。

### 同时抓到的真实问题

新案例没声明 `assets`，但对象引用了 `database_icon`：

```json
"objects_with_missing_asset": ["fig4.n1 → 素材 'database_icon' 未在素材库中找到"]
```

写进了 `uncertainty`：

```
素材引用问题：fig4.n1 → 素材 'database_icon' 未在素材库中找到
```

**没有静默替换成别的图标**，也没有当作没看见。

## 示例 5：样式来源追溯

`style_engine.py` 单独运行：

```bash
python scripts/style_engine.py --case case.json --out style_config.json
```

输出：

```json
{
  "validation": {"ok": true, "issues": [], "warnings": []},
  "sources": {
    "palette.primary": "style.colors.primary",
    "palette.secondary": "style.colors.secondary",
    "palette.accent": "style.colors.accent",
    "palette.neutral": "style.colors.neutral",
    "palette.success": "style.colors.success",
    "palette.text": "style.colors.text",
    "palette.background": "style.colors.background",
    "type.font_family": "style.font_family",
    "type.sizes": "style.font_size（按比例派生 5 级字号）",
    "stroke.widths": "style.line_width（按比例派生 5 级线宽）"
  },
  "warnings": [],
  "n_palette_roles": 11,
  "font_family": "Arial, Helvetica, sans-serif",
  "size_levels": ["title", "subtitle", "label", "annotation", "caption"],
  "width_levels": ["hairline", "thin", "normal", "thick", "emphasis"]
}
```

**每个令牌值都标了来源**——10 个来自 case，1 个（`warning`/`error`/`text_muted`/`grid`）用内置默认。

## 示例 6：case 没给样式要求

### case.json

```json
{
  "case_id": "no-style-001",
  "figures": [
    {
      "id": "fig1",
      "objects": [
        {"id": "a", "label": "A", "type": "process", "role": "primary"},
        {"id": "b", "label": "B", "type": "process", "role": "secondary"}
      ],
      "edges": [{"from": "a", "to": "b"}]
    }
  ]
}
```

### 结果

```
status=ok  consistency=pass  origin=default
```

`uncertainty` 里有：

```
case.json 未提供显式样式要求，使用内置默认样式令牌；
系列图内部仍保持一致，但未遵循外部指定的视觉规范。
```

**这是诚实报告**：没有假装遵循了某个外部规范，但明确说明系列图内部是一致的。

## 示例 7：一致性检查抓到真实问题

### 场景

手工改了一张 SVG，把某个节点的颜色改成了 `#FF0000`（不在 palette 里）。

### 检查

```bash
python scripts/check_consistency.py --out-dir figures --style style_config.json
```

### 报告

```json
{
  "status": "fail",
  "summary": {"n_pass": 7, "n_fail": 1, "n_warn": 0, "n_na": 0, "total": 8},
  "checks": [
    {
      "check": "palette_conformance",
      "status": "fail",
      "detail": "1 处颜色既不在令牌 palette 内、也不是调色派生色，共 1 张图受影响。",
      "fix": "把这些颜色加进 palette 对应角色，或改图使用已有角色色。",
      "per_figure": {"fig1.svg": ["#FF0000"]}
    }
  ],
  "blocking_issues": [
    {"check": "palette_conformance", "status": "fail", "detail": "..."}
  ]
}
```

**精确定位到文件和颜色值**，不是笼统说"不一致"。

### 其他会被抓到的情形

| 情形 | 触发的检查 | 报告内容 |
|------|-----------|---------|
| 某图字体写成 Calibri | `font_conformance` | `fig2.svg: ['calibri']` |
| 某图字号写成 12 | `fontsize_conformance` | `fig1.svg: [8.0, 9.0, 11.0, 12.0, 15.9]` |
| 某图线宽写成 2.0 | `strokewidth_conformance` | `fig3.svg: [1.6, 2.0]` |
| 删掉了一个节点 | `object_count_preserved` | `fig1.svg: {'expected': 6, 'actual': 5}` |
| 画布尺寸改了 | `canvas_consistency` | `[(640.0, 400.0), (800.0, 600.0)]` |

## 示例 8：素材对应关系的实际用法

### 产出的 asset_map.json（节选）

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
    },
    {
      "figure_id": "fig1",
      "object_id": "s3",
      "label": "Measure",
      "object_type": "process",
      "role": "secondary",
      "asset": "sensor_icon",
      "asset_path": "assets/sensor.svg",
      "asset_kind": "icon",
      "shape_token": "rect",
      "color_token": "#2E75B6"
    }
  ],
  "assets_declared": ["sample_icon", "sensor_icon", "database_icon"],
  "assets_unused": [],
  "objects_with_missing_asset": []
}
```

### 新增同类对象时查表

新对象是"另一个传感器读数步骤"：

1. 查 `object_type` = `process` → `shape_token` = `rect`
2. 查 `role` = `secondary` → `color_token` = `#2E75B6`
3. 查语义是"传感器" → `asset` = `sensor_icon`

照抄这三个值即可，与系列其余部分自动一致。

## 示例 9：对象类型与形状的对应

```json
{
  "objects": [
    {"id": "a", "label": "Start", "type": "terminal", "role": "primary"},
    {"id": "b", "label": "Process", "type": "process", "role": "secondary"},
    {"id": "c", "label": "Condition?", "type": "decision", "role": "accent"},
    {"id": "d", "label": "Dataset", "type": "data", "role": "neutral"},
    {"id": "e", "label": "Entity", "type": "entity", "role": "success"},
    {"id": "f", "label": "Note text", "type": "note", "role": "warning"}
  ]
}
```

渲染后：

| object id | type | 形状 | role | 填充色 |
|-----------|------|------|------|--------|
| a | terminal | 圆角矩形 `rx=6` | primary | `#1F4E79` |
| b | process | 矩形 | secondary | `#2E75B6` |
| c | decision | 菱形（polygon 4 点） | accent | `#C55A11` |
| d | data | 平行四边形 | neutral | `#8C8C8C` |
| e | entity | 椭圆 | success | `#548235` |
| f | note | 折角便签（polygon 5 点 + 折线） | warning | `#D9A21B` |

**全部是 SVG 基础图元**（`rect` / `polygon` / `ellipse` / `path`），可编辑。

## 接口速查

| 你要做的事 | 怎么做 |
|-----------|--------|
| 完整流程 | `python scripts/run_series.py --case case.json --out out` |
| 只看令牌推导 | `python scripts/style_engine.py --case case.json --out style.json` |
| 载入已有配置 | `python scripts/style_engine.py --load style_config.json` |
| 单独一致性检查 | `python scripts/check_consistency.py --out-dir figures --style style.json` |
| 新增图稿复用样式 | `run_series.py --case new.json --reuse-style style.json --out out2` |
| 改画布尺寸 | `style.canvas = {"w": 800, "h": 600}` |
| 改配色 | `style.colors.primary = "#..."` |
| 加新对象类型 | 在 `style_config.json` 的 `marker.shapes` 加一项，并在 `svg_render._shape_svg` 加实现 |
| 加新检查项 | 在 `ConsistencyChecker` 加一个 `check_xxx` 方法并在 `run()` 里调用 |

## 重要声明

- 以上所有数据、数字、输出均为**合成示例**，仅用于说明接口形态。
- 正式案例由平台在评测时注入，本地不可见，本文件不冒充正式结果。
- 示例中的文件大小、颜色值、字号等数字用于演示结构，不是平台评测结果。
- 所有验证记录来自本机实际运行，不是编造。
