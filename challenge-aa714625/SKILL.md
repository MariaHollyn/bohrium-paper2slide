---
name: scientific-export-preflight
description: Export scientific figures to TIFF/PDF/EPS at an exact physical size, resolution, color mode, compression and font-embedding requirement, then inspect the real output file attribute by attribute and emit preflight.json with required/measured/pass per item. Use when a figure must be delivered to a journal spec and needs proof that the delivered file actually meets it, rather than a claim that it should.
---

# 科研绘图·规范导出与文件检查

把一个 matplotlib 图稿，按给定的技术要求导出成真实文件，然后**逐个属性读取那个真实文件**，产出 `preflight.json`。

## 这个 Skill 解决什么问题

科研图在作图软件里预览正常，导出后却出问题：

- 边缘文字被裁、特殊符号缺失、文件打不开
- 物理尺寸、分辨率、颜色模式、字体、线宽不符合期刊要求
- 更麻烦的是：**报告说"都符合"，但没人真的读过那个文件**

本 Skill 的核心不是"导出"，而是**导出之后用解析器实测**。每一条 `measured` 都来自真实读取：

| 指标 | TIFF 怎么测 | PDF 怎么测 | EPS 怎么测 |
|------|-----------|-----------|-----------|
| 物理尺寸 | 像素数 ÷ dpi 标签 | MediaBox / 72 | BoundingBox / 72 |
| 分辨率 | 读 TIFF dpi 标签 | 不适用（矢量） | 不适用（矢量） |
| 颜色模式 | Pillow `im.mode` | 内容流色彩空间 | `setcmykcolor`/`setrgbcolor` 操作符 |
| 压缩 | TIFF compression tag | 不适用 | 不适用 |
| 字体嵌入 | 不适用（已栅格化） | 逐个读 FontDescriptor 的 FontFile* | `/FontFile`、`/FontType 3/42`、Resource-Font 块 |
| 矢量保留 | 不适用 | 内容流路径操作符计数 | `moveto`/`lineto`/`stroke` 操作符计数 |
| 透明度 | alpha 通道 + 是否真用了 | ExtGState 的 /CA /ca | 不适用 |
| 画面非空 | 像素极差与标准差 | 文字绘制操作符数 | 绘制操作符总数 |

## 何时使用 / 何时不用

**使用**：
- 图稿要交付期刊/会议，有明确的格式规格
- 需要证明"交付的文件确实符合规格"
- 需要 preflight 报告（required / measured / pass / all_pass）
- 需要判断导出的 PDF/EPS 是否真的保留了矢量和字体嵌入

**不用**：
- 需要新增数据分析或重新设计科学内容（本 Skill 从已有作图脚本进入）
- 需要配色方案设计、图型选择（用可视化 Skill）
- 需要图像编辑（修图、抠图、合成）
- 需要检验图稿的科学正确性

## 输入契约

```
<要求.json>       ← 技术要求配置
<作图脚本.py>     ← 提供 make_figure() 返回 matplotlib Figure
<输出目录>        ← 目标输出目录
```

### 调用方式（平台固定，不可更改）

```bash
python export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

### 要求.json 支持的字段

字段名容错：同一含义的多个写法都认（`physical_width` / `width_inch` / `width` / `fig_width` 等）。

| 字段（及别名） | 类型 | 说明 |
|---------------|------|------|
| `file_name` / `filename` / `output_name` | str | 目标文件名（含扩展名） |
| `format` / `file_format` / `target_format` | str | `tiff` / `pdf` / `eps` / `png`（缺失时从文件名扩展名推导） |
| `physical_width` / `width_inch` / `width` | float | 物理宽度 |
| `physical_height` / `height_inch` / `height` | float | 物理高度 |
| `unit` / `size_unit` | str | `in` / `cm` / `mm` / `pt`（默认 `in`） |
| `dpi` / `resolution` / `ppi` | int | 分辨率（矢量格式不适用） |
| `color_mode` / `colorspace` / `mode` | str | `RGB` / `RGBA` / `CMYK` / `L` / `1` |
| `compression` / `compress` | str | `none` / `lzw` / `deflate` / `packbits` / `jpeg` |
| `font_family` / `font` / `fonts` | str 或 list | 字体族 |
| `embed_fonts` / `font_embedded` | bool | 是否要求嵌入字体 |
| `transparency` / `alpha` | bool | 是否允许透明度 |
| `line_width` / `linewidth` | float | 线宽（pt） |
| `max_file_size` / `max_size` | num 或 str | 文件大小上限（`"20MB"` / `1048576` 等） |
| `tight_bbox` / `tight_layout` | bool | 是否裁切留白 |
| `margin` / `padding` | float | 边距（inch） |

## 输出契约

写入 `<输出目录>/`：

| 文件 | 内容 | 完成标准 |
|------|------|---------|
| `<file_name>` | 按要求的真实图文件（TIFF/PDF/EPS/PNG） | 能被标准解析器打开 |
| `preflight.json` | 逐项 required/measured/pass + all_pass 汇总 | **所有 measured 来自真实文件读取** |
| `result.json` | 平台统一约定结果 | 合法 JSON，含 case_id |

### preflight.json 结构

```json
{
  "file": "/out/fig1.tif",
  "file_name": "fig1.tif",
  "format_measured": "tiff",
  "all_pass": true,
  "n_checks": 13,
  "n_applicable": 12,
  "n_failed": 0,
  "failed_checks": [],
  "checks": {
    "readable": {
      "required": true,
      "measured": true,
      "pass": true,
      "applicable": true,
      "note": ""
    },
    "physical_width_in": {
      "required": 3.5,
      "measured": 3.5,
      "pass": true,
      "applicable": true,
      "note": "容差 ±0.02 in；实际差 0.0000 in"
    },
    "dpi": {
      "required": 600,
      "measured": 600.0,
      "pass": true,
      "applicable": true,
      "note": "容差 ±0.5；实际 600.0"
    }
  },
  "measured_summary": {
    "file_size_bytes": 203388,
    "file_size_mb": 0.194,
    "sha256": "2628e4fe...",
    "physical_width_inch": 3.5,
    "physical_height_inch": 2.5,
    "pixel_width": 2100,
    "pixel_height": 1500,
    "dpi": 600.0,
    "color_mode": "RGB",
    "compression": "lzw",
    "bit_depth": 8
  },
  "inspection_errors": [],
  "method": "全部 measured 值来自对实际生成文件的读取；未经外部软件打开验证，不声称软件兼容性",
  "limitation": [...],
  "generated_at": "2026-12-14T20:57:19+08:00"
}
```

**inapplicable 项的处理**：矢量格式没有原生 dpi，此项 `applicable: false`、`pass: true`、`note` 写明"矢量格式没有固有 dpi"。**不是**假装满足，也**不是**直接判失败。

## 核心流程（六步）

### 第 1 步 · 解析要求（`scripts/read_requirements.py`）

- 字段别名归一（同一含义 5-6 种写法都认）
- 单位换算（cm/mm/pt/inch → inch）
- 格式别名归一（`tif`→`tiff`、`ps`→`eps`）
- 颜色模式归一（`GRAY`/`GREY`/`GRAYSCALE`→`L`）
- 压缩归一（`uncompressed`/`raw`→`none`、`zip`→`deflate`）
- 文件大小解析（`"20MB"` / `20971520` / `20` 都成）
- 校验：必需字段、取值范围、**矢量格式带 dpi 的矛盾要求**（会提示并记录）

### 第 2 步 · 载入作图纸稿

按优先级取 Figure：
1. 调用 `make_figure()`（平台约定）
2. `plt.gcf()`（脚本执行后仍打开的 Figure）
3. 模块内的 Figure 实例（兜底）

### 第 3 步 · 导出

| 格式 | 导出路径 | 控制点 |
|------|---------|--------|
| TIFF | matplotlib 渲染 PNG 缓冲 → Pillow 转目标色彩模式 → 写 TIFF | dpi、compression tag、色彩模式 |
| PDF | matplotlib 纯矢量后端 | rcParams `pdf.fonttype=42`（TrueType 子集嵌入）、`pdf.compression=6` |
| EPS | matplotlib 纯矢量后端 | 字形转 Type 3 内联 |
| PNG | matplotlib | dpi |

**尺寸优先原则**：`tight_bbox` 会裁掉留白改变物理尺寸。当要求同时给出精确尺寸与 tight 时，**优先保证尺寸**（关闭 tight），并把冲突写入 `uncertainty`。这是本 Skill 做过的一个真实修复。

### 第 4 步 · 实测真实文件（`scripts/inspect_file.py`）

**格式嗅探优先于扩展名**（读 magic number）：
- `II*\0` / `MM\0*` → TIFF
- `%PDF-` → PDF
- `%!PS-` → EPS

扩展名与真实格式不符时记录并**按真实格式检查**。

### 第 5 步 · 逐项对比生成 preflight

每项 `required` / `measured` / `pass` / `applicable` / `note`。

容差：
- 物理尺寸 ±0.02 in
- dpi ±0.5
- 像素尺寸 ±2 px
- 其余精确匹配

### 第 6 步 · 汇总 result.json

## 能力边界（写进输出，绝不隐瞒）

这几条是本赛题的明确红线，也是本 Skill 的设计原则：

1. **不声称软件兼容**：未在 Adobe Illustrator / Photoshop / InDesign 实际打开，`limitation` 里明确写明。preflight 只做文件结构检查。
2. **不把改 dpi 标签说成提高分辨率**：TIFF 的 dpi 标签只是元数据。`pixel_width`/`pixel_height` 和 `dpi` 分开实测，物理尺寸 = 像素 ÷ dpi。若原图像素不足，改标签只会让物理尺寸变小，`physical_width_in` 检查会暴露这一点。
3. **不把插值放大说成恢复细节**：本 Skill 不做任何放大/插值。像素数就是像素数。
4. **CMYK 如实标注精度**：TIFF 走 Pillow 的 RGB→CMYK 数值换算（非印刷校色）；PDF 无法从内容流可靠断言整体 CMYK，此项标为 `applicable: false`。`uncertainty` 里写明。
5. **画面完整性有上限**：用像素方差、绘制操作符数、文字操作符数**间接**判断非空。无法逐字符证明所有标注都未被裁切——`limitation` 里明确写。
6. **实测值绝不用要求值顶替**：文件生成失败时，所有 `measured` 一律 `null`，绝不填要求值冒充。

## 异常处理

| 情况 | 处置 | 记录 |
|------|------|------|
| 要求 JSON 不可读 | status=failed | `uncertainty` |
| 缺少 file_name / format | 记录警告，用兜底名 | `uncertainty` |
| 作图脚本不存在 | status=failed | `uncertainty` |
| 脚本无 make_figure 也无 Figure | status=failed，preflight 写 null | `uncertainty` |
| `make_figure()` 抛异常 | status=failed | traceback 摘要 |
| 导出失败 | status=failed，preflight 写 null | `uncertainty` |
| 导出成功但文件不可读 | status=failed | `inspection_errors` |
| 某属性测不到（如无 dpi 标签） | 该项 pass=false，note 说明 | preflight checks |
| 预检未全通过 | status=partial | `failed_checks` |
| tight_bbox 与精确尺寸冲突 | 优先尺寸，关 tight | `uncertainty` |

## 自查清单

- [ ] 目标文件按 `file_name` 命名、格式与要求一致
- [ ] `preflight.json` 含 required / measured / pass，且有 `all_pass`
- [ ] **每个 measured 都能追溯到真实读取**（`method` 字段说明）
- [ ] 文件生成失败时 measured 为 null，不是要求值
- [ ] 矢量格式的 dpi 标为 `applicable: false` 而非假通过或假失败
- [ ] `limitation` 含"未在外部软件验证"这一条
- [ ] 图像内容非空检查已执行
- [ ] `result.json` 合法且含 case_id
- [ ] 包内无二进制文件

## 依赖与版本

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| matplotlib | ≥3.5（验证于 3.10.7） | 是 | 载入图稿、导出各格式 |
| Pillow | ≥9（验证于 12.3.0） | 是 | TIFF 属性读写、渲染缓冲 |
| pypdf | ≥3（验证于 6.21.4） | 是 | PDF 结构解析、字体嵌入检查 |
| numpy | ≥1.23（验证于 2.3.5） | 否 | 作图脚本常用（由脚本本身引入） |

## 适用范围与限制

**适用**：
- TIFF / PDF / EPS / PNG 规范导出
- 物理尺寸、dpi、色彩模式、压缩、字体嵌入、透明度、矢量保留、文件大小检查
- preflight 报告生成

**不适用**：
- 数据分析、图型设计、科学内容修改
- 图像编辑（修图/合成/去噪）
- 印刷校色（CMYK 仅是数值转换，不做 ICC 特性文件转换）
- 在外部软件中的渲染验证（本 Skill 不做，也不声称）
- 多页文档/整本排版（只处理单图）

**已知限制**：
- PDF 的 CMYK 无法可靠断言（`applicable: false`）
- EPS 只能做结构检查，能否在特定 RIP 正确渲染取决于该 RIP
- 画面完整性只能间接判断（像素方差 + 操作符计数），无法逐字符验证未裁切
- matplotlib 的 EPS 后端用 Type 3 字体内联字形；这是**真嵌入**（字形数据在文件内），但不是 Type1/TrueType 嵌入形式
- line_width 只记录要求值，未逐条检查图中每条线的实际线宽
- 未在平台正式案例上运行过