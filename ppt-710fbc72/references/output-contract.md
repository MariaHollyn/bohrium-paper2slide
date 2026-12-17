# 输出契约与各报告字段

`run_ppt.py` 在输出目录（`--out`）写一组相互独立、可交叉核对的报告。

## 1. `result.json`（汇总）

| 字段 | 含义 |
|---|---|
| `case_id` | 原样回填 case.json 的 case_id |
| `status` | `ok` / `partial` / `failed` |
| `main_result` | 一句话结论（页数、模板是否采用、继承与一致性结论） |
| `sources` | 素材与模板来源记录 |
| `evidence` | 支撑结论的证据条目 |
| `rendering` | `{status, backend, ...}`，如实反映渲染状态 |
| `notes` | 过程说明（字体回退、降级原因等） |
| `change_log` | 本次运行的关键决策与降级 |
| `uncertainty` | 不确定项数组，没有就是空数组 |
| `output_contract` | 契约核对结果（见下节） |
| `generated_at` | 生成时间 |

## 2. `output_contract` 段

```json
{"required_fields": [], "missing_fields": [], "coverage": 1.0,
 "all_present": true, "source": "not_provided_by_case"}
```

- `required_fields` 来自 `/input/case.json` 的 `output_contract.required_fields`；
- case 未下发契约时 `source` 明确写 `not_provided_by_case`，
  **不假装收到了契约**；
- `all_present` 由真实比对得出，不是写死的 `true`；
- 契约里出现新字段时会跟着产出，不需要改代码。

## 3. `build_report.json`（构建明细）

| 字段 | 含义 |
|---|---|
| `template_used` | 实际使用的模板路径 |
| `deck_path` / `n_slides` | 产物路径与页数 |
| `slide_size` | 画布尺寸（EMU 与 pt） |
| `scale` | 字号阶梯：`base_body_pt`、`ratios`、`ladder`、`floors` |
| `pages` | 逐页明细（版式、占位符、元素数等） |
| `overflow_pages` | 内容放不下的页（**不压字号**，交人工确认） |
| `layout_degraded` | 无法用模板版式、改为降级排版的页 |
| `fallbacks` | 每处降级的原因 |
| `warnings` / `status` | 警告与总体状态 |

## 4. `consistency_report.json`（全册一致性，10 项）

| 代码 | 检查 |
|---|---|
| `C1` | 页码连续且与页序一致 |
| `C2` | 页脚全册一致 |
| `C3` | 同版式标题位置一致 |
| `C4` | 同版式标题字号一致 |
| `C5` | 正文字号不低于下限且全册统一 |
| `C6` | 所有元素在画布内 |
| `C7` | 字号阶梯自洽 |
| `C8` | 无残留空占位符 |
| `C9` | 每页有讲稿备注 |
| `C10` | 图表编号连续且不跨页重号 |

结构：`{checks[], counts{total,pass,fail,warn}, status, n_violations_total, n_slides}`。
每项含 `n_checked`、`n_violations` 与 `violations` 明细——
**有违规会具体到页**，不是只给一个总分。

## 5. `inheritance_report.json`（继承硬证据）

见 `layout-and-theme.md`：`checks`（P1–P7，全册级）+
`pages`（逐页版式来源、占位符使用、issues）。

## 6. `render_report.json`（渲染）

`{deck, backend, ok, pdf, pngs[], seconds, ...}`。
渲染后端实际可用时 `backend` 为 `wps` 等具体值；不可用时
`ok` 为 `false` 并给出原因，**不会把 skipped 写成 pass**。

## 7. `visuals_report.json`（图表放置）

见 `figures-and-tables.md`：`items[]` 逐图记录等比缩放、留白、
`crop: null`、图注矩形与可读性风险。

## 8. 交叉核对关系

这几份报告不是各自独立的自说自话：

- `result.json` 的 `rendering` 与 `render_report.json` 必须一致；
- `result.json` 的 `main_result` 里的页数/一致性结论必须能在
  `build_report.json` 与 `consistency_report.json` 里找到对应数字；
- `visuals_report.json` 里的页号必须落在 `build_report.json` 的页范围内。

任一不一致即视为缺陷，而不是"报告口径不同"。