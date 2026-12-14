# 提交说明 — 系列图的素材与风格统一

## 好任务

### 适用对象与场景

这道题面向**系列图的视觉一致性维护**：一篇论文或一套汇报里有多张插图，需要它们看起来像"一个人画的"，并且新增或替换其中一张时能继续沿用已经确认的视觉规则。

适用对象：
- 论文作者：投稿前统一全部插图的配色、字体、线宽、节点画法
- 课题组：多人协作画图，需要一套共享的样式规范
- 汇报制作者：把不同来源的示意图整合成一套视觉统一的系列

典型输入：
- 多张图稿的对象定义（对象 id、显示文字、对象类型、语义角色）
- 可用素材清单（图标、节点素材及其路径与用途）
- 参考样式要求（配色、字体、字号、线宽、画布尺寸）
- 案例可能指定需要保留的科学内容与对象数量

期望产出：
- 按统一令牌渲染的**可编辑 SVG**（不是位图、文字不转路径）
- **可复用的样式配置**（令牌 + 每个令牌的来源）
- **可复用的素材对应关系表**（对象 → 素材 → 角色 → 形状 → 颜色）
- 一致性检查报告
- `result.json`

**明确不处理**：
- 单张独立插图（没有系列，一致性无从谈起）
- 数据可视化图表（柱状图、散点图、热图）——属于数据可视化 Skill
- 照片级/位图素材生成
- 复杂科学示意图（分子结构、解剖图、地图）
- 科学内容的创造或改写

### 为什么这个任务值得做

系列图不一致是**投稿被退回的常见原因之一**，但很少有人系统处理它。因为：

1. **它不是"某一张图不好"，而是"几张图放在一起不协调"**。单独看每张都没问题，合起来才暴露。
2. **它靠肉眼很难稳定判断**。这张的蓝是 `#1F4E79`，那张是 `#2E75B6`，差一点点，说不清哪里不对，但就是不像一套。
3. **它随每次新增图稿而复发**。补一张图，前面统一好的东西又要重新对一遍。
4. **它难以委托**。"帮我统一一下风格"这句话，接收方不知道具体要改什么。

把视觉规则抽成**显式令牌**之后，这四件事同时被解决：不一致变成可检测的（颜色不在 palette 里就是错）、可定位的（哪个文件哪个元素）、可预防的（新增图直接载入同一份配置）。

这也呼应题面的能力边界："本题重点考察系列图的一致性保持与规则复用，不要求 Skill 自行创造科学内容"——所以本 Skill 的核心不是"画得好看"，而是"**画得一样，并且能证明一样**"。

## 好作品

### 入口与文件分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。frontmatter + 五步流程 + 令牌体系 + 可编辑性保证 + 五条红线 |
| `scripts/run_series.py` | **主入口**。编排：读 case → 建令牌 → 渲染 → 素材映射 → 一致性检查 → 汇总 |
| `scripts/style_engine.py` | 样式令牌：从 case 提取并归一化，派生 5 级字号/线宽，校验，存取配置 |
| `scripts/svg_render.py` | SVG 渲染：6 种形状图元、文字亮度自适应、边裁剪、画布计算 |
| `scripts/check_consistency.py` | 8 项一致性检查 |
| `scripts/selfcheck.py` | 包自检 |

### 令牌体系的设计

**核心决策：颜色不直接写在代码里，而是"角色 → 颜色"的映射。**

```json
"palette": {
  "primary":   "#1F4E79",
  "secondary": "#2E75B6",
  "accent":    "#C55A11",
  "neutral":   "#8C8C8C",
  "success":   "#548235",
  "warning":   "#D9A21B",
  "error":     "#C0392B",
  "text":      "#1A1A1A",
  "background":"#FFFFFF"
}
```

渲染时只写 `role="primary"`，由渲染器查表拿颜色。这样：

- "主流程在这张图是深蓝、那张图是绿"这个错误**在结构上不可能发生**——它们查的是同一个键
- 换配色只需改配置一处，全部图跟着变
- 检查器可以判"这个颜色是不是令牌里的"——因为颜色只有有限几个合法值

同样的思路用在字号（5 级）、线宽（5 级）、形状（6 类对象）。

### 字号与线宽为什么要派生 5 级

只给一个基准字号（如 11pt）是不够的——图中本来就有层级：标题要比标签大，标注要比标签小。如果渲染时每处各自乘系数，那系数就成了新的隐性规则，还是各调各的。

所以本 Skill 在建立令牌时**一次派生好 5 级**，写进配置：

| 层级 | 字号倍率 | 线宽倍率 |
|------|---------|---------|
| title / emphasis | ×1.45 | ×2.0 |
| subtitle / thick | ×1.18 | ×1.5 |
| label / normal | ×1.0 | ×1.0 |
| annotation / thin | ×0.82 | ×0.65 |
| caption / hairline | ×0.73 | ×0.4 |

11pt 基准 → 15.9 / 13.0 / 11.0 / 9.0 / 8.0
1.6px 基准 → 3.2 / 2.4 / 1.6 / 1.04 / 0.64

层级关系被固定下来，且可审计。

### 可编辑性怎么保证

题面明确要求"可编辑的 SVG"。很多方案会在这里失手——导出时把文字转成路径、把整图展平成一个 path、或者干脆嵌一张位图。

本 Skill 的五条保证：

1. **不用 `<image>` 嵌位图** —— 全部是矢量图元
2. **文字保持 `<text>`** —— 编辑器里可直接改字
3. **每个对象独立 `<g>`** —— 可单独选中、移动、删除
4. **带语义标记** `data-object-type` / `data-role` —— 脚本化再处理可行
5. **每个元素有 id** —— `node-s1` / `edge-e1`，结构可追溯

实际产出的 SVG：

```xml
<g id="node-s1" data-object-type="terminal" data-role="primary">
  <rect x="24" y="24" width="110" height="46" rx="6" ry="6"
        fill="#1F4E79" stroke="#173A5B" stroke-width="1.6"/>
  <text x="79" y="47" font-family="Arial, Helvetica, sans-serif"
        font-size="11" font-weight="400" fill="#FFFFFF"
        text-anchor="middle" dominant-baseline="central">Sample</text>
</g>
```

### 八项一致性检查

| 检查 | 判据 | 级别 |
|------|------|------|
| `palette_conformance` | 每个颜色在 palette 或其派生边框色内 | fail |
| `palette_coverage` | 系列图对主要角色的覆盖 | 信息项 |
| `font_conformance` | 字体族与令牌等价（大小写不敏感） | fail |
| `fontsize_conformance` | 每个字号来自字号层级 | fail |
| `strokewidth_conformance` | 每个线宽来自线宽层级（含 0.8 倍派生） | fail |
| `shape_conformance` | 各类对象有形状定义 | warn |
| `canvas_consistency` | 各图画布尺寸一致 | warn |
| `object_count_preserved` | 每图对象数与原始一致 | fail |

**最后一项是本题红线的技术落实**：题面要求"原有科学内容以及案例指定需要保留的部分是否完整维持、未被篡改"。对象数量是科学内容完整性的最直接代理指标——少一个节点、多一个节点都说明拓扑被改了。

### 复用机制

```bash
python scripts/run_series.py --case new_case.json \
    --reuse-style /app/output/style_config.json \
    --out /app/output_new
```

载入已确认的令牌，**不重新推导样式**。`result.json` 的 `style_origin` 标记为 `"reused"`，可审计这次是"沿用"而不是"新建"。

这是题面"新增或替换图稿时，AI 也应能按照这个 Skill，继续沿用已经确认的素材和样式规则"的直接实现。

## 好效果

### 实际做过的验证

用合成案例 `series-demo-001`：**3 张流程图，6+6+4 = 16 个对象，14 条边，3 个素材声明**。

案例给的样式要求：7 个角色色、字体 Arial、基准字号 11、基准线宽 1.6。

### 验证 1：三图系列完整流程

```
status=ok  consistency=pass  origin=case
contract coverage=1.0  missing=[]
checks: all pass (8/8)
```

产出：

| 文件 | 大小 |
|------|------|
| `figures/fig1.svg` | 3,662 B |
| `figures/fig2.svg` | 4,001 B |
| `figures/fig3.svg` | 2,526 B |
| `style_config.json` | 2,525 B |
| `asset_map.json` | 4,596 B |
| `consistency_report.json` | 3,129 B |
| `result.json` | 14,183 B |

八项检查全部通过：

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

令牌来源可追溯（10 个令牌全部标注了来自 case 的哪个字段）：

```json
"token_sources": {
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
}
```

派生值验算：11 × 1.45 = **15.95**（实测 15.9）、11 × 0.73 = **8.03**（实测 8.0）、1.6 × 0.65 = **1.04**（实测 1.04）、1.6 × 0.4 = **0.64**（实测 0.64）——公式与产出完全对应。

### 验证 2：新增图稿复用已确认样式

新建单图案例 `series-demo-002-newfig`（3 个对象），带 `--reuse-style` 指向验证 1 产出的 `style_config.json`：

```
status=ok  consistency=pass  origin=reused
contract coverage=1.0  missing=[]
checks: all pass (8/8)
```

**关键验证点**：新图没有给任何样式要求（case 里连 `style` 字段都没有），但产出的 SVG 与验证 1 的图**完全同一套颜色、字体、字号、线宽**——因为它载入的就是同一份令牌。这就是"复用"的实际含义。

同时如实抓到一条真实问题：新案例没有声明 `assets`，但对象引用了 `database_icon`：

```json
"objects_with_missing_asset": ["fig4.n1 → 素材 'database_icon' 未在素材库中找到"]
```

这条写进了 `uncertainty`，没有被静默忽略。

### 修复过的四个真实缺陷

**缺陷 1：`palette_conformance` 把边框色误判为越界色**

初版只允许 palette 里的颜色。但节点边框是用角色色加深 25% 生成的（`_darken(fill, 0.75)`），于是每个节点的 stroke 都被判为"越界色"，3 张图报了 14 处。

修复：把派生公式也纳入允许集——对 palette 每个颜色算出 `×0.75` 的加深值一并放行。**只放行这一个公式算出的颜色，不是随便什么颜色都放过。**

**缺陷 2：`font_conformance` 永远失败**

SVG 里 `font-family="Arial, Helvetica, sans-serif"` 是一个逗号分隔的列表字符串，但检查器把它当成一个整体族名，与令牌拆开后的集合比对，永远不匹配。

修复：解析时按逗号拆成单个族名分别记录。

**缺陷 3：`font_conformance` 仍是失败（大小写）**

拆开后还是不对：XML 解析取值得到 `arial`（小写），令牌是 `Arial`（大写）。逐字符比对失败。

修复：加 `_norm_family()` 做大小写不敏感 + 去引号 + 压空白归一。**这是正确做法**——CSS 字体族名本身大小写不敏感，`Arial` 与 `arial` 是同一字体，逐字符比对是检查器的错。

**缺陷 4：`object_count_preserved` 永远失败**

初版数所有 `rect`/`polygon`/`ellipse`/`circle` 元素。但背景是一个 `<rect>`，于是每张图都多算 1 个（期望 6 实际 7，期望 4 实际 5）。

修复：只数带 `data-object-type` 的 `<g>` 组——这才是语义对象。背景 rect 是画布，不是对象。

### 仍会失败或有局限的情况

1. **不嵌入素材图形**：本 Skill 记录"哪个对象用哪个素材"并写进 `asset_map.json`，但不把素材图形画进 SVG。素材的实际绘制需上游提供已渲染的素材，或在编辑器里完成。**这是设计边界，不是缺陷**——题面要求的是"素材对应关系"可复用，映射表已交付。
2. **无 PNG 预览**：本机无 cairosvg，未产出 PNG。`uncertainty` 里每张图都明确记录"未生成 PNG 预览"。SVG 本身是可编辑交付原件，不受影响。
3. **边是直线**：不做避障与正交路由。密集图中边可能穿过节点（本次测试的 3 图案例中，fig1 的 s3→s4 边跨越了行，视觉上可接受）。
4. **只支持节点-连线型结构图**：不支持自由曲线、分子结构、地图。
5. **多行文字不支持**：长标签不自动换行，会溢出节点。测试案例的标签都较短。
6. **未在 Illustrator / Inkscape / Figma 实际打开验证**：SVG 结构符合 W3C 规范（`<text>`、`<rect>`、`<line>`、`<marker>` 都是标准元素），但未做软件实测。**不声称任何软件兼容性**。

### 未做的事（诚实说明）

- 未在平台正式案例上运行（正式案例评测时注入，本地不可见）
- 未做基础 Agent 对照实验，不编造"提升 X%"之类数字
- 未支持自由形状绘制、图像嵌入、复杂排版
- 未做 SVG 到 PDF/EPS 的转换（那是规范导出 Skill 的范围）
