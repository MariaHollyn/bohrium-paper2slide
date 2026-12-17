# 字号阶梯、文本适配与溢出处理

对应 `scripts/type_scale.py` 与 `scripts/fill_slots.py` 的排版逻辑。

## 1. 字号阶梯从模板推断，不写死

`type_scale.py` 的取值顺序是**继承优先**：

1. 版式占位符的 `a:lstStyle/a:lvlNpPr/a:defRPr@sz`（层级 1–5）；
2. 母版的 `p:txStyles/p:titleStyle`（标题）或 `p:bodyStyle`（正文）；
3. 都取不到时，才用 case.json 的 `body_pt` 或包内缺省值。

算出的阶梯写成 `work/type_scale.json`，并进入 `build_report.json` 的
`scale.ladder`，例如：

```json
{"title":{"pt":32.4,"line_spacing":1.15,"bold":true},
 "body_l1":{"pt":18.0,"line_spacing":1.2,"space_before_pt":6.3},
 "body_l2":{"pt":16.0,"line_spacing":1.2,"space_before_pt":3.6},
 "body_l3":{"pt":14.3,"line_spacing":1.2,"space_before_pt":1.8},
 "caption":{"pt":13.0,"line_spacing":1.2,"space_before_pt":5.4}}
```

比例是显式声明的（`ratios`：title 1.8、section 1.44、level 0.89、
caption 0.72），所以**阶梯可复算**，不是逐页手调出来的结果。

## 2. 硬下限

阶梯带下限钳制：

| 项 | 下限 |
|---|---|
| `min_body_pt` | 12.0pt |
| `min_title_pt` | 由 `type_scale.py` 中的 `MIN_TITLE_PT` 定义 |

任何一级算出来低于下限就会被钳到下限，**不会为了塞内容把字压到不可读**。

## 3. 溢出怎么办：报告，而不是压字号

`fill_slots.py` 处理文本框内容时，若内容在给定框内放不下：

1. **不缩小字号硬塞**——这是本包的红线；
2. 把该页记入 `build_report.json` 的 `overflow_pages`；
3. 在 `fallbacks` / `warnings` 里写明原因与建议（缩短文案、拆页）；
4. 继续构建其余页，整体流程不中断。

这样交付出去的是"某几页需要人工过一眼"的诚实状态，
而不是"字号 8pt 但看起来塞进去了"的假成功。

## 4. 层级与缩进

正文层级（l1/l2/l3）各自有字号、行距与前间距，
**层级样式来自模板的 `lstStyle`**；模板没定义时按上面第 1 节回退，
并把回退来源写进报告。

## 5. 标题处理

- 标题使用标题占位符（见 `layout-and-theme.md` 的 `P3`）；
- 标题过长时收字号有 `MIN_TITLE_PT` 下限；
- 标题不做"自动换行到第二页"这类不可预期行为。

## 6. 边界

- 不做逐字级别的字宽测量（依赖渲染器度量），
  因此极端字体/极端语言混排下溢出判断可能与实际渲染有差异，
  这类页会被记进 `overflow_pages` 由人工确认；
- 不支持竖排文字与复杂脚本排版。