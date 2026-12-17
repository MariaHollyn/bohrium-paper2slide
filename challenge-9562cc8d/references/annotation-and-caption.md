# 标注、单位与图例

科研图要能**脱离正文独立被读懂**。本包把这件事拆成两类：
一是规格里必须填的字段，二是在产物里必须留痕的溯源信息。

## 1. 轴标目与单位

每张图的 `figure_spec` 里都有 `x_label` 与 `y_label`，
生成时优先使用数据字典（case.json 的 `data_dictionary`）里声明的
`description` 与 `unit`，拼成 `名称 (单位)` 的形式。

单位缺失会被 `check_axes.py` 的 `axis_labels` 检查报 `warn`，
并给出修复建议——**不会静默放过**。

## 2. 图例

- 单系列图不出图例（避免无信息图例）；
- 分组图（散点分组着色、分组条形）生成图例，图例文字直接取分组列的真实取值，
  不使用 `Group 1/2/3` 之类的占位；
- 相关系数矩阵热图带色标（`colorbar`），色标旁写明相关系数类型。

## 3. 误差线与样本量

- 误差线必须声明类型，取值限定在 `sd / sem / ci95 / ci68 / ci90 / iqr / range`；
- 箱线图与分组条形图必须标出每组样本量 n（写入 `figure_spec.n_per_group`，
  并在图上以 `n=…` 标注）；
- 若图中没有误差线，`check_axes.py` 该条记 `n/a`，不记为通过。

## 4. 标题与说明文字

图标题描述**这张图回答什么问题**，而不是重复变量名。
更长的解释不塞进图里，而是放进 `result.json` 的 `notes` /
`chart_selection[].reason`，让图保持干净、说明可被审阅。

## 5. 溯源字段（`figure_provenance`）

每张图都留一条溯源记录：

```json
{"figure_id":"fig1","chart":"box","source_rows":18,"aggregation":"distribution",
 "x":null,"y":"temperature","group":"group","data_file":null}
```

- `source_rows`：参与这张图的实际行数；
- `aggregation`：图上统计量的口径（原始分布 / 均值 / 计数……）；
- `x`/`y`/`group`：变量绑定；
- `data_file`：数据来源文件（内联数据时为 `null`，不伪造路径）。

这张记录使得"图上的每个元素对应哪一列、多少行、什么聚合口径"
都可以被逐条追查，而不是只能信一句"已生成"。

## 6. 边界

- 不自动生成"数据来源"式的长脚注，避免把正文该说的话塞进图里；
- 中文标签依赖系统字体；找不到中文字体时会回退英文标签并在
  `notes` 里写明，而不是画出方框还声称正常。