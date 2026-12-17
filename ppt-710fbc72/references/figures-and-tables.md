# 图表与表格：等比缩放、放置与引用

对应 `scripts/fit_visuals.py`、`scripts/place_figures.py` 与
`check_consistency.py` 的 `C10` 检查。

## 1. 两条红线

1. **不拉伸变形**：按 `min(容器宽/图宽, 容器高/图高)` 等比缩放，
   `aspect_preserved` 必须为 `true`；
2. **不裁切**：`crop` 恒为 `null`。宁可留白（letterbox），
   也不把坐标轴、图例、误差线切掉。

## 2. 缩放与放置的判定过程

`fit_visuals.py` 对每张图算出：

| 字段 | 含义 |
|---|---|
| `src_px` | 原图像素尺寸 |
| `container_emu` | 目标占位区（来自模板的图片/图表占位符） |
| `scale` | 采用的等比缩放系数 |
| `src_aspect` / `dst_aspect` | 原图与目标宽高比 |
| `aspect_preserved` | 宽高比是否保持 |
| `letterbox_x_emu` / `letterbox_y_emu` | 因等比产生的留白 |
| `crop` | 恒为 `null`（不裁切） |
| `fits` | 是否完全放入 |
| `min_legible_scale` / `legibility_risk` | 缩放后是否小到看不清 |

`legibility_risk` 是这里最实用的一项：**图虽然放进去了，但缩得太小读不出数据**
是真实汇报里的常见事故，因此单独标出来，而不是只报"放置成功"。

## 3. 容器来自模板

`container_source` 记录图片框是从哪来的，例如
`figure_slot:FigureSlot 1`，表示使用了模板中的图片占位符，
而不是在页面上随便找个空白区域贴图。这与 `layout-and-theme.md`
里"真继承"的要求一致。

## 4. 图注与编号

- 图注（caption）放在图片框下方独立矩形（`caption_rect_emu`），
  不覆盖图片；
- `check_consistency.py` 的 `C10` 检查**图表编号连续且不跨页重号**；
- 正文里的"Figure N"引用与图上编号必须一致，由 `C10` 与
  内容规划阶段共同保证。

## 5. 多图同页

同页多图时记录 `column_index` 与 `n_same_page`，
按列等宽排布，每张图各自等比缩放——
不会为了对齐而把某张图拉伸到与邻图同宽。

## 6. 报告

`visuals_report.json` 的 `items` 每项含
`{figure, page, image, status, container_source, column_index, n_same_page, container_emu, plan{...}, caption, caption_rect_emu}`，
逐图可复核。

## 7. 边界

- 不做图片内容识别（不知道图里画的是什么），因此"图放对了地方"
  是按规划阶段的数据绑定判断的，不保证语义正确；
- 不处理透明通道与 CMYK 印刷要求的转换；
- 图片分辨率过低时会标 `legibility_risk`，但不自动替换素材。