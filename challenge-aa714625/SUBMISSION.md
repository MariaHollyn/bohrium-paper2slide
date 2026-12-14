# 提交说明 — 科研绘图·规范导出与文件检查

## 好任务

### 适用对象与场景

这道题面向**图稿交付**环节：图在作图软件里画好了，现在要按期刊/会议的技术规格导出，并且要能证明"交付的这个文件确实符合规格"。

适用对象：
- 期刊/会议投稿的作者，需要按格式要求导出图稿
- 数据可视化工程师，需要批量按不同规格产出图文件
- 需要 preflight 报告作为交付凭证的团队

典型输入：
- 技术要求配置 JSON（文件名、格式、物理尺寸、分辨率、色彩模式、压缩方式、字体、透明度、线宽、文件大小限制）
- 提供 `make_figure()` 的 Python 作图脚本（平台随案例给出）

期望产出：
- 按 `file_name` 指定名称与格式导出的真实图文件（TIFF/PDF/EPS）
- `preflight.json`：逐项 `required` / `measured` / `pass`，加 `all_pass` 汇总
- `result.json`：平台统一约定结果

**明确不处理**：
- 新增科学数据分析或重新设计图稿内容（从已有作图脚本进入）
- 图像编辑（修图、合成、去噪、抠图）
- 图型选择与可视化设计（那是可视化 Skill 的事）
- 印刷校色（CMYK 只做数值转换，不做 ICC 特性文件转换）
- 在外部软件中实际渲染验证（本 Skill 不做，也绝不声称做）

### 为什么这个任务值得做

图稿导出最常见的失败**不是导出报错**，而是：

- 导出"成功"，但物理尺寸不对（tight bbox 裁掉了留白）
- 导出"成功"，但 dpi 标签是 72（预览正常，印出来糊）
- 导出"成功"，但 PDF 里字体没嵌入（别人打开变宋体，或直接丢字）
- 导出"成功"，但画面被裁掉边缘（文字缺一半）
- 导出"成功"，报告说"都符合"——**但没人真的读过那个文件**

最后一条是最要命的。所以本题的真正难点不是"调出导出参数"，而是**对真实生成的文件做属性实测，并且如实报告**。

这也是题面划出的红线：
- 预检报告必须基于真实文件检查
- 没在某个外部软件实际运行，绝不能声称"已验证该软件兼容"
- 对内嵌位图或栅格化输出，不得把改文件头 dpi 标签或插值放大谎称为"恢复原生高分辨率细节"

## 好作品

### 入口与各文件分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。含有效 frontmatter，写明六步流程、字段清单、能力边界、异常处理 |
| `export_artwork.py` | **固定入口脚本**。签名 `export_artwork.py <要求.json> <作图脚本.py> <输出目录>`。编排解析→载入→导出→实测→预检→汇总 |
| `scripts/read_requirements.py` | 要求解析：字段别名归一、单位换算、格式/色彩/压缩归一化、校验 |
| `scripts/inspect_file.py` | **文件实测核心**。按 magic 嗅探格式，逐属性读取真实文件 |
| `scripts/selfcheck.py` | 包自检（14 项） |

### 主要步骤与判断规则

**第 1 步 · 解析要求**

同一含义的多种字段名都认（`physical_width` / `width_inch` / `width` / `fig_width`），单位统一换算到英寸，格式别名归一（`tif`→`tiff`、`ps`→`eps`），色彩模式归一（`GRAY`/`GREY`/`GRAYSCALE`→`L`），压缩归一（`uncompressed`/`raw`→`none`、`zip`→`deflate`）。

校验会抓出矛盾要求：**矢量格式（PDF/EPS）要求 dpi**——这说明文档需内嵌位图或栅格化，会明确提示。

**第 2 步 · 载入图稿**

三级回退：`make_figure()` → `plt.gcf()` → 模块内 Figure 实例。

**第 3 步 · 导出**

| 格式 | 路径 | 关键控制 |
|------|------|---------|
| TIFF | matplotlib 渲染 → Pillow 转模式 → 写 TIFF | dpi 标签、compression tag、色彩模式 |
| PDF | matplotlib 矢量后端 | rcParams `pdf.fonttype=42`（TrueType 子集嵌入） |
| EPS | matplotlib 矢量后端 | 字形转 Type 3 内联 |
| PNG | matplotlib | dpi |

**尺寸优先原则**：`tight_bbox` 裁剪留白会改变物理尺寸。要求同时给出精确尺寸时，优先保证尺寸并关闭 tight，冲突写入 uncertainty。这是实际测试中发现并修复的真实缺陷。

**第 4 步 · 实测真实文件**（本 Skill 的核心）

格式嗅探优先于扩展名（读 magic number：`II*\0` / `MM\0*` / `%PDF-` / `%!PS-`）。扩展名与真实格式不符时按真实格式检查并记录。

各格式实测能力：

| 指标 | TIFF | PDF | EPS |
|------|------|-----|-----|
| 物理尺寸 | 像素 ÷ dpi | MediaBox / 72 | BoundingBox / 72 |
| dpi | TIFF dpi 标签 | 不适用 | 不适用 |
| 颜色模式 | Pillow `im.mode` | 内容流色彩空间 | setcmykcolor/setrgbcolor |
| 压缩 | TIFF compression tag | — | — |
| 字体嵌入 | — | FontDescriptor 的 FontFile* 逐个查 | /FontFile、/FontType 3/42、Resource-Font 块 |
| 矢量保留 | — | 路径操作符计数 | moveto/lineto/stroke 计数 |
| 透明度 | alpha 通道 + 是否真用 | ExtGState /CA /ca | — |
| 画面非空 | 像素极差 + 标准差 | 文字绘制操作符数 | 绘制操作符总数 |

**第 5 步 · 生成 preflight**

每项 `required` / `measured` / `pass` / `applicable` / `note`。容差：尺寸 ±0.02 in、dpi ±0.5、像素 ±2 px。

**第 6 步 · 汇总 result.json**

### 五条能力边界（写进输出）

1. 不声称软件兼容——`limitation` 里明确写"未在 Illustrator/Photoshop/InDesign 实际打开"
2. 不把改 dpi 标签说成提高分辨率——像素数与 dpi 分开实测，物理尺寸 = 像素÷dpi 会暴露问题
3. 不把插值放大说成恢复细节——本 Skill 不做任何放大/插值
4. CMYK 如实标注精度——TIFF 走 Pillow 数值换算（非印刷校色），PDF 标为不适用
5. 实测值绝不用要求值顶替——文件生成失败时 measured 一律 `null`

### 如何调用

```bash
python export_artwork.py requirements.json figure_script.py /app/output
```

单独使用各模块：

```bash
# 只看要求解析结果
python scripts/read_requirements.py --req requirements.json

# 只检查一个已有文件
python scripts/inspect_file.py --file fig.tif --out insp.json
```

### 如何复用到新案例

1. 平台给新的 requirements.json + 作图脚本，直接调用主入口
2. 字段名变了不用改代码——别名表已覆盖常见写法（`physical_width`/`width_inch`/`width`/`fig_width` 等）
3. 单位变了不用改代码——cm/mm/pt/inch 自动换算
4. 要检查新属性：在 `inspect_file.py` 对应格式函数里加一行，preflight 里加一个 check

## 好效果

### 实际做过的验证

本机无 matplotlib，先验证降级路径，再安装 matplotlib 后做真实导出验证。

**环境搭建**：从清华镜像下载 wheel 离线安装 matplotlib 3.10.7 + 依赖（fonttools 4.69.1 / contourpy 1.4.0 / kiwisolver 1.4.9 / cycler / pyparsing / packaging）。

**测试用图稿**（`figure_a.py`）：3.5×2.5 in 画布，三条正弦曲线（alpha/beta/gamma），带 xlabel/ylabel/title/legend。

### 六组实测结果

| 案例 | 格式 | 要求 | all_pass | 实测关键值 | 文件大小 |
|------|------|------|---------|-----------|---------|
| TIFF-600dpi-LZW | tiff | 3.5×2.5 in, 600 dpi, RGB, LZW, ≤20MB | ✅ **True** | 3.500×2.500 in, dpi=600, 2100×1500 px, RGB, 8-bit, lzw | 203,388 B |
| PDF-7x4.5 | pdf | 7.0×4.5 in, RGB, 嵌入字体, 允许透明, ≤5MB | ✅ **True** | 7.000×4.500 in, 1/1 字体嵌入, 矢量 237 路径操作, 21 文字操作 | 15,630 B |
| EPS-12x8cm | eps | 12×8 cm, RGB, 嵌入字体 | ✅ **True** | 4.736×3.153 in（cm→in 换算正确）, Type3 字体内嵌, 39 路径操作 | 26,164 B |
| CMYK-300dpi | tiff | 3.0×2.0 in, 300 dpi, **CMYK**, 无压缩, ≤1MB | ❌ False | 3.000×2.000 in, **CMYK 生效**, 但 2.16 MB > 1 MB 限制 | 2,160,194 B |
| GRAY-PDF-mm | pdf | 100 mm 宽, L, tight_bbox, margin | ✅ **True** | 3.937 in（=100mm 精确）, tight 与尺寸冲突已处理 | 15,320 B |
| no-make_figure | pdf | 同 PDF 案例，脚本无 make_figure | ✅ **True** | 走 `plt.gcf()` 回退，7.000×4.500 in | 10,250 B |

**integration 检查**：三种格式退出码均为 0，`all_pass=True`。

### 修复过的四个真实缺陷

**缺陷 1：PDF 导出直接崩溃**

```
FigureCanvasPdf.print_pdf() got an unexpected keyword argument 'pdf.fonttype'
```

原因：`pdf.fonttype` 被当成 `savefig()` 关键字参数传入，但它必须走 `rcParams`。
修复：改为 `with plt.rc_context({"pdf.fonttype": 42, "pdf.compression": 6})`。

**缺陷 2：压缩方式检查永远失败**

TIFF 实测 `compression = "tag_tiff_lzw"`，而要求是 `"lzw"`。Pillow 有时返回字符串而非整数 tag。
修复：加归一化，剥离 `tiff_` 前缀并映射 `adobe_deflate`→`deflate`。

**缺陷 3：EPS 字体嵌入被误判为未嵌入**

初版只查 `/FontFile*`。但 matplotlib 的 EPS 后端把 TrueType **转成 Type 3 字体**，字形以 PostScript procedure 内联定义——这是**完全内嵌**，不依赖任何外部字体文件。文件里有 `/FontType 3` 和 `%!PS-Adobe-3.0 Resource-Font` 块，只是没有 `/FontFile`。

修复：识别四种嵌入形式——`/FontFile*`、`/FontType 3`（字形内联）、`/FontType 42`、Resource-Font 块。只有"有字体声明但无任何嵌入形式"才判未嵌入。

这是很有价值的一次修复：**如果按初版逻辑，一个真实嵌入的 EPS 会被误报为不合格**。

**缺陷 4：PDF 矢量检测失败**

初版用行首/行尾锚定的正则匹配路径操作符，PDF 内容流实际格式不匹配（且 pypdf 的 `page.get_contents()` 有状态——重复调用后 `get_data()` 返回 `None`）。结果 `path_ops=None`，误判"图被整体栅格化"。

修复两点：
1. 不用 `page.get_contents()`，改为直接从 `/Contents` 读并手工解码（处理单个流与流数组两种情况）
2. 正则改为算子集合的 token 计数，不再依赖行首/行尾锚定

修复后正确检出 237 个路径操作 + 21 个文字绘制操作。

**缺陷 5：CMYK 永远不生效**

`_apply_color_mode` 的 if/elif 链写错了：`target_mode in {"RGB", "CMYK"}` 分支里先判断 `im.mode == "RGBA"` 转 RGB，`elif target_mode == "CMYK"` 永远走不到。

修复：拆成两段独立判断——先统一去 alpha，再按目标模式转。

### 仍会失败或有局限的情况

1. **CMYK 文件可能超大小限制**：无压缩的 300 dpi CMYK TIFF 有 2.16 MB，超过 1 MB 限制。这是**真实超限**，如实判 fail，不会为了 all_pass 而悄悄换压缩方式。
2. **PDF 的 CMYK 无法断言**：PDF 是页面描述格式，颜色模式需逐对象检查。本 Skill 把此项标为 `applicable: false`，不假装通过也不假装失败。
3. **EPS 能否在特定 RIP 渲染取决于该 RIP**：本 Skill 只做结构检查（`%!PS-Adobe` 头、BoundingBox、showpage、字体内嵌、路径/位图操作符）。
4. **画面完整性只能间接判断**：用像素极差、标准差、绘制操作符数、文字操作符数判断非空。**无法逐字符证明所有标注都未被裁切**——`limitation` 里明确写了。
5. **line_width 只记录不逐条验证**：要求值写入 preflight 的 `required`，但没有逐条检查图中每条线的实际线宽。

### 未做的事（诚实说明）

- 未在 Adobe Illustrator / Photoshop / InDesign / Ghostscript 中实际打开生成的文件。**不声称任何软件兼容性**。
- 未做印刷校色（ICC 特性文件转换）。
- 未在平台正式案例上运行（正式案例评测时注入，本地不可见）。
- 未做基础 Agent 对照实验，不编造"快 X%"之类数字。
- 未支持多页文档/整本排版（只处理单图）。
- 未做图像放大/插值（这是能力边界，不是缺陷）。

### 空文件/失败场景的诚实报告

无 matplotlib 时（安装前的测试）：

```json
{"status": "failed", "reason": "No module named 'matplotlib'"}
```

此时 `preflight.json` 里所有 `measured` 为 `null`，`inspection_errors` 写「目标文件未生成或不可读，无任何实测数据」，`method` 字段写：

> 本文件无任何实测值——文件生成失败时，所有 measured 一律为 null，绝不使用要求值冒充制造实测值。

这是本 Skill 最重要的一条设计原则。