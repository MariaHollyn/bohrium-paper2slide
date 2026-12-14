# 变更记录 — 科研绘图·规范导出与文件检查 Skill

## v1.0.0 — 2026-12-14（首次提交）

### 新增

- **固定入口** `export_artwork.py`：签名 `<要求.json> <作图脚本.py> <输出目录>`，编排解析→载入→导出→实测→预检→汇总六步
- **要求解析** `scripts/read_requirements.py`：15 类字段的别名归一（每类 3-6 种写法）、4 种单位换算、格式/色彩/压缩归一化、矛盾要求校验
- **文件实测** `scripts/inspect_file.py`：三种格式的逐属性实测
  - TIFF：Pillow 读像素/dpi/色彩模式/位深/压缩 tag/alpha 实际使用
  - PDF：pypdf 读 MediaBox/字体嵌入（逐 FontDescriptor 查 FontFile*）/内容流路径与文字操作符/透明 ExtGState/位图 XObject
  - EPS：纯文本解析 `%!PS-Adobe` 头/BoundingBox/showpage/四种字体嵌入形式/路径与位图操作符/色彩空间操作符
- **preflight 生成**：13 项检查，每项 required/measured/pass/applicable/note，含 all_pass 汇总
- **包自检** `scripts/selfcheck.py`：14 项检查
- **完整文档**：SKILL.md、USAGE.md、EXAMPLES.md、SUBMISSION.md

### 关键设计决策

| 决策 | 理由 |
|------|------|
| **所有 measured 来自真实文件读取** | 这是赛题红线：预检必须基于真实文件。文件生成失败时 measured 一律 null，绝不用要求值顶替 |
| **格式嗅探优先于扩展名**（读 magic number） | 有人会改扩展名。按真实格式检查才可靠，不符时记录并仍按真实格式检查 |
| **矢量格式的 dpi 标为 applicable:false** | 不假装满足（不编 measured），也不假装失败（不直接判 pass=false） |
| **不声称软件兼容** | `limitation` 里明确写"未在 Illustrator/Photoshop/InDesign 实际打开" |
| **不做任何放大/插值** | 题面禁止把插值说成恢复高分辨率。像素数就是像素数，dpi 标签与像素分开实测 |
| **CMYK 如实标注精度** | TIFF 走 Pillow 数值换算（非印刷校色）；PDF 标 applicable:false。不假装是真 CMYK 工作流 |
| **像素数与 dpi 分开检查 + 物理尺寸交叉验证** | 改 dpi 标签的作弊会立刻暴露：物理尺寸 = 像素÷dpi 会异常缩小 |
| **tight_bbox 与精确尺寸冲突时保尺寸** | 尺寸是硬性交付要求；冲突写入 uncertainty 而不静默取舍 |
| **画面完整性间接判断 + 明写局限** | 像素方差+操作符计数能判"非空"，但无法逐字符证明未裁切，`limitation` 里明说 |

### 实际修复的五个缺陷

测试过程中发现并修复了五个真实 bug。这部分最有价值，因为每个都是"看起来对但实际错"的情况。

**缺陷 1：PDF 导出直接崩溃**

```
FigureCanvasPdf.print_pdf() got an unexpected keyword argument 'pdf.fonttype'
```

`pdf.fonttype` 被当成 `savefig()` 关键字参数传入，但它必须走 `rcParams`。
修复：改为 `with plt.rc_context({"pdf.fonttype": 42, "pdf.compression": 6})`。

**缺陷 2：压缩方式检查永远失败**

TIFF 实测 `compression = "tag_tiff_lzw"`，而要求是 `"lzw"`。Pillow 有时返回字符串而非整数 tag。
修复：加归一化，剥离 `tiff_` 前缀并映射 `adobe_deflate`→`deflate`。

**缺陷 3：EPS 字体嵌入误判**（影响最大）

初版只查 `/FontFile*`。但 matplotlib 的 EPS 后端把 TrueType **转成 Type 3 字体**，字形以 PostScript procedure 内联定义——这是**完全内嵌**，不依赖外部字体文件。文件里有 `/FontType 3` 和 `%!PS-Adobe-3.0 Resource-Font` 块，只是没有 `/FontFile`。

**如果按初版逻辑，一个真实嵌入的 EPS 会被误报为不合格。**

修复：识别四种嵌入形式——`/FontFile*`、`/FontType 3`（字形内联）、`/FontType 42`、Resource-Font 块。只有"有字体声明但无任何嵌入形式"才判未嵌入。

**缺陷 4：PDF 矢量检测失败**

两个原因叠加：
1. 正则用行首/行尾锚定，PDF 内容流的实际格式不匹配
2. **pypdf 的 `page.get_contents()` 有状态**——重复调用后流对象被释放，`get_data()` 返回 `None`（不是空字节）

结果 `path_ops=None`，误判"图被整体栅格化"。

修复：
1. 不用 `page.get_contents()`，直接读 `/Contents` 并手工解码（处理单个流与流数组两种情况）
2. 正则改为算子集合的 token 计数，不依赖行首/行尾

修复后正确检出 237 个路径操作 + 21 个文字绘制操作。

**缺陷 5：CMYK 永远不生效**

`_apply_color_mode` 的 if/elif 链写错：

```python
elif target_mode in {"RGB", "CMYK"}:
    if im.mode == "RGBA":
        im = im.convert("RGB")      # ← 这里把 RGBA 转掉了
    elif target_mode == "CMYK":      # ← 永远走不到
        im = im.convert("CMYK")
```

修复：拆成两段独立判断——先统一去 alpha，再按目标模式转。

### 验证

从清华镜像离线安装 matplotlib 3.10.7 + 6 个依赖后，做六组实测：

| 案例 | 格式 | all_pass | 关键实测值 |
|------|------|---------|-----------|
| TIFF-600dpi-LZW | tiff | ✅ True | 3.500×2.500 in, 600 dpi, 2100×1500 px, RGB, 8-bit, lzw, 203 KB |
| PDF-7x4.5 | pdf | ✅ True | 7.000×4.500 in, 1/1 字体嵌入, 237 路径操作, 21 文字操作, 15.6 KB |
| EPS-12x8cm | eps | ✅ True | 4.736×3.153 in（cm→in 换算正确）, Type3 内嵌, 39 路径操作, 26.2 KB |
| CMYK-300dpi | tiff | ❌ False | 3.000×2.000 in, **CMYK 生效**, 但 2.06 MB > 1 MB 限制（真实超限） |
| GRAY-PDF-mm | pdf | ✅ True | 3.937 in（=100mm 精确）, tight 与尺寸冲突已处理, 15.3 KB |
| no-make_figure | pdf | ✅ True | 走 plt.gcf() 回退, 7.000×4.500 in, 10.3 KB |

**integration 检查**：三种格式退出码均为 0。

**验证项**：物理尺寸精确（3.5/7.0/4.736 in）✅、dpi 实测（600）✅、像素尺寸精确（2100×1500）✅、色彩模式实测（RGB/CMYK）✅、压缩实测（lzw）✅、字体嵌入实测（PDF 1/1，EPS Type3）✅、矢量保留实测（PDF 237 ops，EPS 39 ops）✅、透明度实测（PDF true）✅、单位换算（12cm→4.7361in）✅、画面非空（pixel_std=35.11）✅、失败场景 measured 为 null ✅

### 已知限制

- 无 matplotlib 时完全不可用（作图脚本本身需要它）
- PDF 的 CMYK 无法可靠断言（applicable:false）
- EPS 只能做结构检查，能否在特定 RIP 渲染取决于该 RIP
- 画面完整性只能间接判断（像素方差 + 操作符计数），无法逐字符验证未裁切
- line_width 只记录要求值，不逐条验证图中每条线的实际线宽
- 未在 Illustrator/Photoshop/InDesign/Ghostscript 实际打开验证
- 未做印刷校色（不做 ICC 特性文件转换）
- 未在平台正式案例上运行

## 后续计划（未实现）

- Ghostscript 渲染回读（若环境有 gs，可把 EPS 渲染成位图做真实画面完整性检查）
- ICC 色彩管理（CMYK 真转换）
- 逐条线宽检查（解析内容流里的 `w` 操作符）
- 逐字符文字完整性检查（解析 Tj/TJ 的 glyph 位置与页面边界）
- 多页 PDF / 整本排版
- 图像分辨率真实性检测（识别插值放大痕迹，如边缘梯度分析）