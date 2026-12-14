# 变更记录 — 系列图的素材与风格统一 Skill

## v1.0.0 — 2026-12-14（首次提交）

### 新增

- **主入口** `scripts/run_series.py`：编排读 case → 建令牌 → 渲染 → 素材映射 → 一致性检查 → 汇总
- **样式引擎** `scripts/style_engine.py`：11 种配色角色 + 5 级字号 + 5 级线宽的令牌体系，颜色五写法归一（hex3/hex6/rgb/数组/颜色名），6 类样式字段别名，令牌来源追溯
- **SVG 渲染** `scripts/svg_render.py`：6 种形状图元（rect / roundrect / diamond / ellipse / parallelogram / note），文字亮度自适应黑/白，边从节点边缘裁剪
- **一致性检查** `scripts/check_consistency.py`：8 项检查（配色符合、配色覆盖、字体、字号、线宽、形状、画布、对象数）
- **完整文档**：SKILL.md、USAGE.md、EXAMPLES.md、SUBMISSION.md

### 关键设计决策

| 决策 | 理由 |
|------|------|
| **颜色用"角色→颜色"映射，不在代码里写死** | 同类对象跨图用错颜色这个错误在结构上不可能发生——它们查同一个键 |
| **字号/线宽派生 5 级并写进配置** | 只给基准值的话，渲染时每处各自乘系数，系数成了新的隐性规则，还是"各调各的" |
| **SVG 文字保持 `<text>`，不转路径** | 题面要求"可编辑"；转路径后无法改字 |
| **每个对象独立 `<g>` + `data-object-type`/`data-role`** | 可单独选中 + 语义可追溯 + 脚本化再处理可行 |
| **`token_sources` 记录每个令牌的来源** | "为什么这个蓝是 #1F4E79"永远有答案；用默认值时也能看出 |
| **`--reuse-style` 显式标记 `style_origin: reused`** | 题面核心要求"新增/替换图稿继续沿用已确认规则"，需要可审计 |
| **对象数量作为科学内容完整性的代理指标** | 少一个/多一个节点都说明拓扑被改了 |
| **无第三方依赖（除可选 cairosvg）** | 样式检查在纯文本环境也能跑 |
| **边从节点边缘裁剪而非中心到中心** | 避免箭头压住节点 |
| **文字颜色按底色亮度自动选黑/白** | 深色填充配白字、浅色配黑字，不用手工指定 |
| **统一用最大节点尺寸** | 不因文字长短而忽大忽小，视觉更整齐 |

### 实际修复的四个缺陷

**缺陷 1：`palette_conformance` 把边框色误判为越界色**

初版只允许 palette 里的颜色。但节点边框是用角色色加深 25% 生成的（`_darken(fill, 0.75)`），于是每个节点的 stroke 都被判为"越界色"，3 张图报了 14 处：

```
fig1.svg: ['#173A5B', '#225888', '#94440D', '#3F6228']
fig2.svg: ['#173A5B', '#225888', '#94440D', '#3F6228', '#A37A14', '#696969']
```

修复：把派生公式也纳入允许集——对 palette 每个颜色算出 `×0.75` 的加深值一并放行。**只放行这一个公式算出的颜色**，不是"随便什么颜色都放过"。

**缺陷 2：`font_conformance` 永远失败（列表未拆）**

SVG 里 `font-family="Arial, Helvetica, sans-serif"` 是一个逗号分隔的列表字符串，但检查器把它当成一个整体族名，与令牌拆开后的集合比对，永远不匹配：

```
fig1.svg: ['arial, helvetica, sans-serif']
```

修复：解析时按逗号拆成单个族名分别记录。

**缺陷 3：`font_conformance` 仍然失败（大小写）**

拆开后还是不对：XML 解析取值得到 `arial`（小写），令牌是 `Arial`（大写）。逐字符比对失败。

修复：加 `_norm_family()` 做大小写不敏感 + 去引号 + 压空白归一。

**这是正确做法而非"放松检查"**：CSS 字体族名本身大小写不敏感，`Arial` 与 `arial` 是同一字体。逐字符比对是检查器的错误。

**缺陷 4：`object_count_preserved` 永远失败（背景被当成对象）**

初版数所有 `rect`/`polygon`/`ellipse`/`circle` 元素。但背景是一个 `<rect>`，于是每张图都多算 1 个：

```
fig1.svg: {'expected': 6, 'actual': 7}
fig2.svg: {'expected': 6, 'actual': 7}
fig3.svg: {'expected': 4, 'actual': 5}
```

修复：只数带 `data-object-type` 的 `<g>` 组——这才是语义对象。背景 rect 是画布，不是对象。

**还有一个非 bug 的调整**：`palette_coverage` 原本在单图复用场景下会 warn（新图只用 3 个角色，而系列共有 11 个）。但这不构成问题——单张图不必用满所有角色。改为信息项，且只统计令牌里真实定义的角色。

### 验证

**验证 1：三图系列（series-demo-001）**

- 3 张流程图，16 个对象，14 条边，3 个素材
- `status=ok  consistency=pass  origin=case  contract coverage=1.0`
- 八项检查全通过
- 产出：3 个 SVG（3,662 / 4,001 / 2,526 B）+ style_config + asset_map + consistency_report + result.json
- 派生值验算全部对应：11×1.45=15.95→15.9，11×0.73=8.03→8.0，1.6×0.65=1.04，1.6×0.4=0.64

**验证 2：新增图稿复用（series-demo-002-newfig）**

- 1 张新图，case 里**完全没有 style 字段**
- `--reuse-style` 指向验证 1 的 style_config.json
- `status=ok  consistency=pass  origin=reused  contract coverage=1.0`
- 产出与验证 1 完全同一套颜色/字体/字号/线宽
- 同时如实抓到"引用了未声明素材 database_icon"，写入 uncertainty

**可编辑性实测**：

```
<text 元素: 12
<image 元素: 0
data-object-type 组: 6
<g id= 组: 11
```

### 已知限制

- 只支持节点-连线型结构图（流程/示意/框架/方法），不支持自由曲线、分子结构、地图
- 不嵌入素材图形本身（只记录对应关系，素材绘制需上游提供或编辑器完成）
- 无 PNG 预览（本机无 cairosvg）
- 边是直线，不做避障/正交路由，密集图可能穿节点
- 不支持多行文字自动换行
- 不支持文字旋转、沿路径排列
- 未在 Illustrator / Inkscape / Figma 实际打开验证
- 未在平台正式案例上运行

## 后续计划（未实现）

- 边的正交路由与避障
- 多行文字自动换行（按节点宽度断行）
- 素材的真实嵌入渲染（读 SVG 素材并内联为 `<symbol>`）
- PNG 预览（需装 cairosvg，或实现纯 Python 光栅化）
- SVG 输出转 PDF/EPS（与规范导出 Skill 联动）
- 主题变体（同一套结构产出深色/浅色两版）
- 与数据可视化 Skill 联动（图表也用同一套 palette）