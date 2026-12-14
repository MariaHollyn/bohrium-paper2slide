# 使用说明 — 科研绘图·规范导出与文件检查

## 环境要求

| 依赖 | 版本 | 必需 | 用途 |
|------|------|------|------|
| Python | 3.10+ | 是 | 运行环境 |
| matplotlib | ≥3.5（验证于 3.10.7） | 是 | 载入图稿、导出各格式 |
| Pillow | ≥9（验证于 12.3.0） | 是 | TIFF 属性读写、渲染缓冲 |
| pypdf | ≥3（验证于 6.21.4） | 是 | PDF 结构解析、字体嵌入检查 |

安装：

```bash
pip install -r requirements.txt
```

## 快速开始

平台固定调用方式：

```bash
python export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

实例：

```bash
python export_artwork.py requirements.json figure_script.py /app/output
```

### 退出码

| 码 | 含义 |
|----|------|
| 0 | 导出成功且预检 all_pass=true |
| 1 | 导出成功但预检有未通过项（status=partial） |
| 2 | 失败（无法导出或文件不可读） |

## 单独使用各模块

### 只看要求解析结果

```bash
python scripts/read_requirements.py --req requirements.json
```

输出规范化后的所有字段、每个字段的来源、校验问题：

```json
{
  "normalized": {
    "fields": {
      "file_name": {"value": "fig1.tif", "source": "file_name", "provided": true},
      "format": {"value": "tiff", "source": "format", "provided": true},
      "width_inch": {"value": 3.5, "source": "physical_width", "provided": true},
      "height_inch": {"value": 2.5, "source": "physical_height", "provided": true},
      "dpi": {"value": 600, "source": "dpi", "provided": true},
      "color_mode": {"value": "RGB", "source": "color_mode", "provided": true},
      "compression": {"value": "lzw", "source": "compression", "provided": true},
      "max_file_size_mb": {"value": 20.0, "source": "max_file_size", "provided": true}
    },
    "provided_keys": ["color_mode", "compression", "dpi", ...]
  },
  "validation": {"ok": true, "issues": []}
}
```

### 只检查一个已有文件

```bash
python scripts/inspect_file.py --file /path/to/fig.tif --out insp.json
```

输出该文件的全部实测属性。TIFF 示例：

```json
{
  "format": "tiff",
  "readable": true,
  "pixel_width": 2100,
  "pixel_height": 1500,
  "color_mode": "RGB",
  "bit_depth": 8,
  "dpi": 600.0,
  "physical_width_inch": 3.5,
  "physical_height_inch": 2.5,
  "compression": "lzw",
  "compression_raw_tag": "tiff_lzw",
  "content_nonempty": true,
  "pixel_std": 35.11,
  "errors": []
}
```

PDF 示例：

```json
{
  "format": "pdf",
  "readable": true,
  "n_pages": 1,
  "physical_width_inch": 7.0,
  "physical_height_inch": 4.5,
  "n_fonts": 1,
  "n_fonts_embedded": 1,
  "fonts_all_embedded": true,
  "fonts": [{"name": "/DejaVuSans", "subtype": "/Type0", "embedded": true}],
  "vector_path_ops": 237,
  "text_ops": 21,
  "transparency_used": true,
  "n_embedded_images": 0,
  "errors": []
}
```

EPS 示例：

```json
{
  "format": "eps",
  "readable": true,
  "is_eps": true,
  "physical_width_inch": 4.7361,
  "physical_height_inch": 3.1528,
  "has_vector_graphics": true,
  "n_path_ops": 39,
  "n_font_decls": 2,
  "n_type3_fonts": 1,
  "font_embed_forms": ["/FontType 3 ×1（字形内联）"],
  "fonts_all_embedded": true,
  "uses_rgb": true,
  "has_showpage": true,
  "content_nonempty": true,
  "errors": []
}
```

**单独检查的价值**：审查别人交付的文件时，不需要作图脚本，直接跑这一个脚本即可。

## 输入格式

### requirements.json

```json
{
  "file_name": "fig1.tif",
  "format": "tiff",
  "physical_width": 3.5,
  "physical_height": 2.5,
  "unit": "in",
  "dpi": 600,
  "color_mode": "RGB",
  "compression": "lzw",
  "font_family": "Arial",
  "embed_fonts": true,
  "transparency": false,
  "line_width": 1.0,
  "max_file_size": "20MB"
}
```

### 字段别名对照表

同类含义的多种写法都认：

| 语义 | 认哪些字段名 |
|------|-------------|
| 文件名 | `file_name`, `fileName`, `filename`, `output_name`, `outputName`, `name` |
| 格式 | `format`, `file_format`, `fileFormat`, `target_format`, `targetFormat`, `export_format` |
| 宽度 | `physical_width`, `physicalWidth`, `width_inch`, `width_inches`, `width_in`, `width`, `fig_width`, `figure_width` |
| 高度 | `physical_height`, `physicalHeight`, `height_inch`, `height_inches`, `height_in`, `height`, `fig_height`, `figure_height` |
| 单位 | `unit`, `size_unit`, `sizeUnit`, `dimension_unit`, `dimensionUnit` |
| 分辨率 | `dpi`, `resolution`, `resolution_dpi`, `resolutionDpi`, `ppi`, `density` |
| 色彩模式 | `color_mode`, `colorMode`, `colorspace`, `color_space`, `colorSpace`, `mode`, `colour_mode` |
| 压缩 | `compression`, `compress`, `compression_type`, `compressionType` |
| 字体族 | `font_family`, `fontFamily`, `font`, `fonts` |
| 字体嵌入 | `embed_fonts`, `embedFonts`, `font_embedded`, `fontEmbedded`, `font_embed` |
| 透明度 | `transparency`, `alpha`, `transparent`, `allow_transparency`, `allowTransparency` |
| 线宽 | `line_width`, `lineWidth`, `linewidth`, `min_line_width`, `line_width_pt` |
| 大小限制 | `max_file_size`, `maxFileSize`, `max_size`, `file_size_limit`, `fileSizeLimit`, `max_size_mb` |
| 紧致裁切 | `tight_bbox`, `tightBbox`, `tight_layout`, `tightLayout` |
| 边距 | `margin`, `margins`, `padding`, `bbox_inches_pad` |

### 单位换算

| 单位 | 换算 |
|------|------|
| `in` / `inch` / `inches` | ×1 |
| `cm` | ÷2.54 |
| `mm` | ÷25.4 |
| `pt` / `point` / `points` | ÷72 |
| `px` | **不能直接换算**（需 dpi），会记录警告 |

### 配色模式归一

| 写法 | 归一为 |
|------|--------|
| `RGB` | RGB |
| `RGBA` | RGBA |
| `CMYK` | CMYK |
| `GRAY` / `GREY` / `GRAYSCALE` / `L` | L |
| `1` / `BINARY` | 1 |

### 压缩归一

| 写法 | 归一为 |
|------|--------|
| `none` / `uncompressed` / `raw` | none |
| `lzw` / `tiff_lzw` | lzw |
| `deflate` / `zip` / `adobe_deflate` / `tiff_deflate` | deflate |
| `packbits` / `pack_bits` | packbits |
| `jpeg` / `jpg` | jpeg |

## 作图脚本要求

脚本须提供 `make_figure()` 函数，返回 matplotlib Figure：

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def make_figure():
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    ax.plot([1, 2, 3], [2, 4, 3])
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude (mV)")
    return fig
```

**回退顺序**（脚本没有 `make_figure` 也能跑）：
1. `make_figure()` 返回值
2. `plt.gcf()`（脚本执行后仍打开的 Figure）
3. 模块内的 Figure 实例

**注意**：脚本内自带的 `savefig` 会被忽略——本 Skill 以自己的导出参数为准，避免尺寸/dpi 被脚本覆盖。

## 输出说明

```
<输出目录>/
  fig1.tif          ← 按 file_name 命名的真实文件
  preflight.json    ← 预检报告
  result.json       ← 平台统一结果
```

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
    "format": {
      "required": "tiff",
      "measured": "tiff",
      "pass": true,
      "applicable": true,
      "note": "按文件头实测：tiff（不是靠扩展名）"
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
    },
    "pixel_dimensions": {
      "required": [2100, 1500],
      "measured": [2100, 1500],
      "pass": true,
      "applicable": true,
      "note": "容差 ±2 px"
    },
    "color_mode": {
      "required": "RGB",
      "measured": "RGB",
      "pass": true,
      "applicable": true,
      "note": ""
    },
    "compression": {
      "required": "lzw",
      "measured": "lzw",
      "pass": true,
      "applicable": true,
      "note": ""
    },
    "fonts_embedded": {
      "required": true,
      "measured": null,
      "pass": true,
      "applicable": false,
      "note": "tiff 不内嵌字体（栅格化），此项不适用"
    },
    "transparency": {
      "required": false,
      "measured": {"has_alpha": false, "alpha_used": null},
      "pass": true,
      "applicable": true,
      "note": ""
    },
    "content_complete": {
      "required": true,
      "measured": {"content_nonempty": true, "text_ops": null, "pixel_std": 35.11},
      "pass": true,
      "applicable": true,
      "note": "以像素方差判断画面非空；不能证明所有文字都未裁切（见 limitation）"
    }
  },
  "measured_summary": {
    "file_size_bytes": 203388,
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
  "method": "全部 measured 值来自对实际生成文件的读取...",
  "limitation": [...],
  "generated_at": "2026-12-14T20:57:19+08:00"
}
```

### `applicable: false` 的含义

矢量格式（PDF/EPS）没有固有 dpi。此时该项：

```json
{
  "required": 600,
  "measured": "n/a（矢量格式）",
  "pass": true,
  "applicable": false,
  "note": "矢量格式没有固有 dpi；该要求对本文件不适用"
}
```

**不是**假装满足（measured 不是编的 600），**也不是**直接判失败。

## 验证记录（实际运行）

### 环境

本机最初无 matplotlib，从清华镜像离线安装 matplotlib 3.10.7 + fonttools 4.69.1 + contourpy 1.4.0 + kiwisolver 1.4.9 + cycler 0.12.1 + pyparsing 3.2.5 + packaging 25.0。

### 测试用图稿

```python
# figure_a.py — 3.5×2.5 in 画布，三条正弦曲线
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

def make_figure():
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    x = np.linspace(0, 10, 50)
    for i, lbl in enumerate(["alpha", "beta", "gamma"]):
        ax.plot(x, np.sin(x) + i, label=lbl, linewidth=1.0)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude (mV)")
    ax.set_title("Synthetic test figure")
    ax.legend(frameon=False)
    return fig
```

### 六组实测结果

| 案例 | 格式 | 要求 | all_pass | 实测关键值 | 大小 |
|------|------|------|---------|-----------|------|
| TIFF-600dpi-LZW | tiff | 3.5×2.5 in, 600 dpi, RGB, LZW, ≤20MB | ✅ True | 3.500×2.500 in, 600 dpi, 2100×1500 px, RGB, 8-bit, lzw | 203 KB |
| PDF-7x4.5 | pdf | 7.0×4.5 in, RGB, 嵌入字体, 允许透明, ≤5MB | ✅ True | 7.000×4.500 in, 1/1 字体嵌入, 237 路径操作, 21 文字操作 | 15.6 KB |
| EPS-12x8cm | eps | 12×8 cm, RGB, 嵌入字体 | ✅ True | 4.736×3.153 in, Type3 内嵌, 39 路径操作 | 26.2 KB |
| CMYK-300dpi | tiff | 3.0×2.0 in, 300 dpi, CMYK, 无压缩, ≤1MB | ❌ False | 3.000×2.000 in, CMYK 生效, 但 2.16MB > 1MB | 2.16 MB |
| GRAY-PDF-mm | pdf | 100 mm 宽, L, tight_bbox, margin | ✅ True | 3.937 in（=100mm）, tight 冲突已处理 | 15.3 KB |
| no-make_figure | pdf | 同 PDF，脚本无 make_figure | ✅ True | 走 plt.gcf() 回退，7.000×4.500 in | 10.3 KB |

### integration 检查

三种格式退出码均为 0，`all_pass=True`：

```
Fmt  Exit Dir
TIFF    0 out
PDF     0 out_pdf
EPS     0 out_eps
```

### 产物

每个案例输出 3 个文件：目标图文件 + `preflight.json`（约 4-6 KB）+ `result.json`（约 5-9 KB）。

## 自查方法

```bash
# 1. preflight 存在且有 all_pass
python -c "
import json
p = json.load(open('out/preflight.json'))
assert 'all_pass' in p, 'preflight 缺 all_pass'
assert 'checks' in p, 'preflight 缺 checks'
print('all_pass:', p['all_pass'], ' failed:', p['failed_checks'])
"

# 2. 每个 check 都有 required/measured/pass
python -c "
import json
p = json.load(open('out/preflight.json'))
for k, v in p['checks'].items():
    for f in ('required', 'measured', 'pass'):
        assert f in v, f'{k} 缺 {f}'
print('check 结构 OK:', len(p['checks']), '项')
"

# 3. 实测值不是要求值的复制（抽查 dpi 与尺寸）
python -c "
import json
p = json.load(open('out/preflight.json'))
ms = p['measured_summary']
print('文件大小:', ms['file_size_bytes'], 'B')
print('物理尺寸:', ms['physical_width_inch'], 'x', ms['physical_height_inch'], 'in')
assert ms['file_size_bytes'] > 0, '文件大小为 0'
"

# 4. limitation 含"未在外部软件验证"
python -c "
import json
p = json.load(open('out/preflight.json'))
assert any('外部软件' in x for x in p.get('limitation', [])), '缺软件兼容性免责声明'
print('免责声明 OK')
"

# 5. result.json 合法
python -c "import json; r=json.load(open('out/result.json')); print('status:', r['status'])"
```

## 常见问题

**Q: all_pass=false 怎么办？**
A: 看 `failed_checks` 列表，再到 `checks` 里看对应项的 `required` / `measured` / `note`。`note` 里通常写了具体差异（如"期望 lzw，实测 tag_tiff_lzw"）。这是真实不合格，不要试图掩盖。

**Q: 为什么某些项 `applicable: false`？**
A: 该要求对目标格式不适用。例如矢量格式（PDF/EPS）没有固有 dpi；TIFF 是栅格格式不内嵌字体。此时 `pass: true` 但 `measured` 会写明"不适用"而非编一个值。

**Q: CMYK 转出来的颜色准吗？**
A: 不准（相对印刷校色而言）。Pillow 做的是 RGB→CMYK 数值直接换算，没有 ICC 特性文件转换。`uncertainty` 里会明确记录这条限制。若需要印刷级 CMYK，需用有 ICC 的色彩管理工具。

**Q: PDF 的 CMYK 能检查吗？**
A: 不能可靠检查。PDF 是页面描述格式，颜色模式需逐对象检查，本 Skill 把此项标为 `applicable: false`，不假装通过也不假装失败。

**Q: EPS 的字体算嵌入了吗？**
A: matplotlib 把 TrueType 转成 Type 3 字体，字形以 PostScript procedure 内联定义在文件里。**这是真嵌入**（不依赖外部字体文件），只是没有 `/FontFile` 标记。检查器识别四种嵌入形式：`/FontFile*`、`/FontType 3`、`/FontType 42`、Resource-Font 块。

**Q: tight_bbox 为什么被关掉了？**
A: `tight_bbox` 会裁掉留白，导致最终物理尺寸偏离要求值。当要求同时指定了精确尺寸和 tight 时，本 Skill 优先保证尺寸，并把冲突写入 `uncertainty`。

**Q: 脚本里自带 savefig 会冲突吗？**
A: 不会。本 Skill 以自己的导出参数为准，脚本自带的输出会被忽略（避免尺寸/dpi 被脚本覆盖）。

**Q: 没有 make_figure 的脚本能跑吗？**
A: 能。回退顺序：`make_figure()` → `plt.gcf()` → 模块内 Figure 实例。

**Q: 能检查多页 PDF 吗？**
A: 只检查第一页。多页文档/整本排版不在本 Skill 范围内。

**Q: line_width 检查了吗？**
A: 只记录要求值到 preflight 的 `required`，**没有**逐条检查图中每条线的实际线宽。这是已知限制。

## 适用范围与限制

**适用**：
- TIFF / PDF / EPS / PNG 规范导出与预检
- 物理尺寸、dpi、色彩模式、压缩、字体嵌入、透明度、矢量保留、文件大小检查
- 已有文件的独立审查（不需要作图脚本）

**不适用**：
- 数据分析、图型设计、科学内容修改
- 图像编辑（修图/合成/去噪）
- 印刷校色（不做 ICC 转换）
- 外部软件渲染验证（不做，也不声称）
- 多页文档/整本排版

**已知限制**：
- PDF 的 CMYK 无法可靠断言
- EPS 只能做结构检查，能否在特定 RIP 渲染取决于该 RIP
- 画面完整性只能间接判断（像素方差 + 操作符计数），无法逐字符验证未裁切
- matplotlib 的 EPS Type 3 字体内联是真嵌入，但不是 Type1/TrueType 形式
- line_width 只记录要求值，不逐条验证
- 未在 Illustrator / Photoshop / InDesign / Ghostscript 中实际打开验证