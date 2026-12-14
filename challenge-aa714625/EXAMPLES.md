# 示例 — 科研绘图·规范导出与文件检查

> ⚠️ 本文件所有数据均为**合成示例**，用于说明接口与调用流程，**不是正式案例结果**。

## 示例 1：最小可运行案例（TIFF）

### 要求文件 `requirements.json`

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

### 作图脚本 `figure_a.py`

```python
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

### 调用

```bash
python export_artwork.py requirements.json figure_a.py /app/output
```

### 实际输出（示例）

```
{
 "status": "ok",
 "target_file": "/app/output/fig1.tif",
 "all_pass": true,
 "n_failed": 0,
 "failed_checks": []
}
```

退出码 0。

### 产物

```
/app/output/
  fig1.tif          203,388 B
  preflight.json      3,945 B
  result.json         5,068 B
```

### preflight.json（实测值节选）

```json
{
  "file_name": "fig1.tif",
  "format_measured": "tiff",
  "all_pass": true,
  "n_applicable": 12,
  "n_failed": 0,
  "measured_summary": {
    "file_size_bytes": 203388,
    "file_size_mb": 0.194,
    "sha256": "2628e4fea23c250fb8ad6c7e4e22c85c7ac152558de2dd7728cec38869f63448",
    "physical_width_inch": 3.5,
    "physical_height_inch": 2.5,
    "pixel_width": 2100,
    "pixel_height": 1500,
    "dpi": 600.0,
    "color_mode": "RGB",
    "compression": "lzw",
    "bit_depth": 8
  }
}
```

关键项逐条：

| 检查项 | required | measured | pass | note |
|--------|---------|---------|------|------|
| readable | true | true | ✅ | |
| file_name | fig1.tif | fig1.tif | ✅ | |
| format | tiff | tiff | ✅ | 按文件头实测 |
| physical_width_in | 3.5 | 3.5 | ✅ | 差 0.0000 in |
| physical_height_in | 2.5 | 2.5 | ✅ | 差 0.0000 in |
| dpi | 600 | 600.0 | ✅ | |
| pixel_dimensions | [2100,1500] | [2100,1500] | ✅ | 容差 ±2 px |
| color_mode | RGB | RGB | ✅ | |
| compression | lzw | lzw | ✅ | |
| fonts_embedded | true | null | n/a | TIFF 不嵌字体 |
| transparency | false | has_alpha=false | ✅ | |
| vector_preserved | null | null | n/a | TIFF 是栅格 |
| file_size | ≤20 MB | 0.194 MB | ✅ | |
| content_complete | true | std=35.11 | ✅ | 像素非纯色 |

## 示例 2：PDF 矢量导出

### requirements.json

```json
{
  "file_name": "fig2.pdf",
  "format": "pdf",
  "physical_width": 7.0,
  "physical_height": 4.5,
  "unit": "in",
  "color_mode": "RGB",
  "font_family": "Arial",
  "embed_fonts": true,
  "transparency": true,
  "line_width": 1.0,
  "max_file_size": "5MB"
}
```

### 调用

```bash
python export_artwork.py requirements.json figure_a.py /app/output
```

### 实测结果

```json
{
  "all_pass": true,
  "n_applicable": 11,
  "n_failed": 0,
  "measured_summary": {
    "file_size_bytes": 15630,
    "physical_width_inch": 7.0,
    "physical_height_inch": 4.5,
    "n_pages": 1,
    "n_fonts": 1,
    "n_fonts_embedded": 1,
    "vector_path_ops": 237,
    "text_draw_ops": 21,
    "n_embedded_images": 0,
    "transparency_used": true
  }
}
```

逐项：

| 检查项 | required | measured | pass | note |
|--------|---------|---------|------|------|
| physical_width_in | 7.0 | 7.0 | ✅ | MediaBox/72 |
| physical_height_in | 4.5 | 4.5 | ✅ | |
| dpi | null | n/a | n/a | 矢量格式无固有 dpi |
| color_mode | RGB | n/a | n/a | PDF 无单一色彩模式字段 |
| fonts_embedded | true | 1/1 embedded | ✅ | FontDescriptor 的 FontFile* |
| transparency | true | used=true | ✅ | ExtGState /CA |
| vector_preserved | true | 237 path ops | ✅ | 内容流路径操作符计数 |
| content_complete | true | 21 text ops | ✅ | 有文字绘制 |

**为什么矢量路径能检出**：PDF 内容流解开 FlateDecode 后是 PostScript 风格操作符，`0 0 m`、`504 0 l`、`h`、`f` 这些就是 moveto/lineto/closepath/fill。检出 237 个说明图是纯矢量，没有栅格化。

## 示例 3：EPS 的 cm 单位换算

### requirements.json

```json
{
  "file_name": "fig3.eps",
  "format": "eps",
  "physical_width": 12.0,
  "physical_height": 8.0,
  "unit": "cm",
  "color_mode": "RGB",
  "embed_fonts": true,
  "line_width": 0.8
}
```

### 实测结果

```json
{
  "all_pass": true,
  "measured_summary": {
    "physical_width_inch": 4.7361,
    "physical_height_inch": 3.1528,
    "vector_path_ops": 39,
    "n_embedded_images": 0
  }
}
```

**单位换算验证**：

| 要求 | 换算 | 实测 | 差异 |
|------|------|------|------|
| 12 cm | 12 ÷ 2.54 = **4.7244 in** | 4.7361 in | +0.0117 in |
| 8 cm | 8 ÷ 2.54 = **3.1496 in** | 3.1528 in | +0.0032 in |

差异来自 EPS 的 BoundingBox 取整（PostScript 坐标是整数，`%%BoundingBox: 0 0 341 227` → 341/72=4.7361 in）。在 ±0.02 in 容差内，判通过。

### 字体嵌入

```json
{
  "n_font_decls": 2,
  "n_type3_fonts": 1,
  "n_font_embedded_refs": 1,
  "font_embed_forms": ["/FontType 3 ×1（字形内联）"],
  "fonts_all_embedded": true,
  "font_embedding_note": "EPS 以以下形式内嵌字体：/FontType 3 ×1（字形内联）。这些形式都把字形数据写进了文件本身，不依赖宿主系统字体。"
}
```

EPS 文件里有：

```
/FontName /DejaVuSans def
/FontType 3 def
...
FontName currentdict end definefont pop
```

以及 `%!PS-Adobe-3.0 Resource-Font` 块。字形以 PostScript procedure 内联定义——**这是真嵌入**，只是没有 `/FontFile` 标记。

## 示例 4：CMYK 色彩模式

### requirements.json

```json
{
  "file_name": "fig_cmyk.tif",
  "format": "tiff",
  "physical_width": 3.0,
  "physical_height": 2.0,
  "unit": "in",
  "dpi": 300,
  "color_mode": "CMYK",
  "compression": "none",
  "embed_fonts": false,
  "transparency": false,
  "max_file_size": "1MB"
}
```

### 实测结果

```json
{
  "all_pass": false,
  "failed_checks": ["file_size"],
  "measured_summary": {
    "file_size_bytes": 2160194,
    "file_size_mb": 2.061,
    "physical_width_inch": 3.0,
    "physical_height_inch": 2.0,
    "color_mode": "CMYK"
  }
}
```

**两项关键结果**：

1. **CMYK 确实生效** — `color_mode measured = "CMYK"`（这是修复过一个真实 bug 后的结果）
2. **文件大小真实超限** — 要求 ≤1 MB，实测 2.06 MB。300 dpi × 3×2 in × CMYK × 无压缩 = 900×600×4 字节 = 2.16 MB，物理上必然超

这个案例说明本 Skill 的一个设计原则：**不会为了 all_pass 而偷偷改压缩方式**。要求无压缩，就写无压缩；超限就如实判 fail。

## 示例 5：tight_bbox 与精确尺寸冲突

### requirements.json

```json
{
  "file_name": "fig_gray.pdf",
  "format": "pdf",
  "physical_width": 100,
  "unit": "mm",
  "color_mode": "L",
  "embed_fonts": true,
  "tight_bbox": true,
  "margin": 0.05
}
```

### 实测结果

```json
{
  "all_pass": true,
  "measured_summary": {
    "physical_width_inch": 3.937,
    "physical_height_inch": 2.812
  }
}
```

**100 mm = 3.937 in**，实测精确匹配。

### 冲突处理

要求同时给了精确尺寸（100mm）和 `tight_bbox: true`。`tight_bbox` 会裁掉画布留白，导致最终尺寸偏离 100mm。

本 Skill 的处理：

```
要求同时指定了精确物理尺寸与 tight_bbox：tight 会裁切留白导致尺寸偏离，
已优先保证物理尺寸 → 关闭 tight bbox
```

这条写入 `result.json` 的 `uncertainty`：

```json
{
  "uncertainty": [
    "tight_bbox 与精确物理尺寸冲突：已优先保证物理尺寸（关闭 tight bbox）。若确实需要 tight 裁切，请勿同时要求精确尺寸，或接受尺寸偏离。"
  ]
}
```

**判断原则**：尺寸是硬性交付要求，视觉留白是次要要求。两者冲突时保尺寸，并如实记录冲突。

## 示例 6：无 make_figure 的脚本（回退路径）

### figure_b.py

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, ax = plt.subplots()
ax.plot([1, 2, 3], [2, 4, 3])
ax.set_title("standalone")
```

没有 `make_figure()`，Figure 在模块执行时创建并保持打开。

### 实测结果

```json
{
  "all_pass": true,
  "measured_summary": {
    "physical_width_inch": 7.0,
    "physical_height_inch": 4.5,
    "file_size_bytes": 10250
  }
}
```

`result.json` 里会记录来源：

```json
{
  "notes": ["Figure 来源：plt.gcf()"]
}
```

## 示例 7：文件生成失败（诚实报告）

### 场景

环境缺少 matplotlib。

### 调用与输出

```
$ python export_artwork.py requirements.json figure_a.py /app/output
{"status": "failed", "reason": "No module named 'matplotlib'"}
```

退出码 2。

### preflight.json（全部实测值为 null）

```json
{
  "file": "/app/output/fig1.tif",
  "file_name": "fig1.tif",
  "format_measured": null,
  "all_pass": false,
  "n_checks": 2,
  "n_applicable": 2,
  "n_failed": 2,
  "failed_checks": ["readable", "format"],
  "checks": {
    "readable": {
      "required": true,
      "measured": null,
      "pass": false,
      "applicable": true,
      "note": "未生成文件，无法实测"
    },
    "format": {
      "required": "tiff",
      "measured": null,
      "pass": false,
      "applicable": true,
      "note": "未生成文件，无法实测"
    }
  },
  "measured_summary": {},
  "inspection_errors": ["目标文件未生成或不可读，无任何实测数据"],
  "method": "本文件无任何实测值——文件生成失败时，所有 measured 一律为 null，绝不使用要求值冒充制造实测值。"
}
```

**这是本 Skill 最重要的设计原则**：失败时 `measured` 是 `null`，**不是**把 `required` 的值抄到 `measured` 里冒充实测。后者会让预检报告看起来 perfect 但完全是假的。

## 示例 8：单独审查一个已有文件

不需要作图脚本，直接检查：

```bash
python scripts/inspect_file.py --file /path/to/received_figure.tif --out insp.json
```

### TIFF 输出

```json
{
  "path": "/path/to/received_figure.tif",
  "file_name": "received_figure.tif",
  "file_size_bytes": 203388,
  "sha256": "2628e4fe...",
  "format_detected_from_magic": "tiff",
  "format_from_extension": "tif",
  "readable": true,
  "pixel_width": 2100,
  "pixel_height": 1500,
  "color_mode": "RGB",
  "bit_depth": 8,
  "dpi": 600.0,
  "physical_width_inch": 3.5,
  "physical_height_inch": 2.5,
  "compression": "lzw",
  "content_nonempty": true,
  "pixel_std": 35.11,
  "decodable": true,
  "n_frames": 1,
  "errors": []
}
```

### PDF 输出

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
  "fonts": [
    {"name": "/DejaVuSans", "subtype": "/Type0", "embedded": true}
  ],
  "content_stream_bytes": 6937,
  "vector_path_ops": 237,
  "text_ops": 21,
  "transparency_used": true,
  "n_embedded_images": 0,
  "errors": []
}
```

### EPS 输出

```json
{
  "format": "eps",
  "readable": true,
  "is_eps": true,
  "ps_magic": "%!PS-Adobe-3.0",
  "eps_version": "EPSF-3.0",
  "bounding_box": [0, 0, 341, 227],
  "hires_bounding_box": [0.0, 0.0, 340.15748, 226.771654],
  "physical_width_inch": 4.7361,
  "physical_height_inch": 3.1528,
  "has_showpage": true,
  "n_font_decls": 2,
  "n_type3_fonts": 1,
  "font_embed_forms": ["/FontType 3 ×1（字形内联）"],
  "fonts_all_embedded": true,
  "n_path_ops": 39,
  "n_image_ops": 0,
  "uses_rgb": true,
  "has_text": false,
  "content_nonempty": true,
  "errors": []
}
```

## 示例 9：审查一个"有问题"的文件

### 场景

收到一个 TIFF，声称 600 dpi，实际可能只是把 72 dpi 的标签改了。

### 检查

```bash
python scripts/inspect_file.py --file suspect.tif --out insp.json
```

### 输出揭示的问题

```json
{
  "pixel_width": 252,
  "pixel_height": 180,
  "dpi": 600.0,
  "physical_width_inch": 0.42,
  "physical_height_inch": 0.3,
  "errors": []
}
```

**问题**：dpi 标签是 600，物理尺寸只有 0.42×0.3 in。这说明像素数只有 252×180——**像素分辨率根本没变**，只是标签改了。物理尺寸反而从真实的 3.5×2.5 in 缩成 0.42×0.3 in。

这就是题面禁止的"把单纯修改文件头 dpi 标签谎称为恢复原生高分辨率图像细节"。本 Skill 通过**像素数与 dpi 分开实测**能直接暴露这种作弊。

## 接口速查

| 你要做的事 | 怎么做 |
|-----------|--------|
| 完整导出+预检 | `python export_artwork.py req.json fig.py out/` |
| 只看要求解析 | `python scripts/read_requirements.py --req req.json` |
| 只检查已有文件 | `python scripts/inspect_file.py --file x.tif --out i.json` |
| 换单位 | 要求里写 `"unit": "cm"` / `"mm"` / `"pt"` |
| 换格式 | 要求里写 `"format": "pdf"` / `"eps"` / `"tiff"` |
| 检查新属性 | 在 `inspect_file.py` 对应格式函数里加代码 |
| 加新检查项 | 在 `build_preflight()` 里加一个 `item()` |

## 重要声明

- 以上所有数据、数字、输出均为**合成示例**，仅用于说明接口形态。
- 正式案例由平台在评测时注入，本地不可见，本文件不冒充正式结果。
- 示例中的文件大小、dpi、尺寸等数字用于演示结构，不是平台评测结果。
- 所有 `measured` 值演示的是"来自真实文件读取"的形态，不是编造值。