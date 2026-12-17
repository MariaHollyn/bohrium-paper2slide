# 输出契约（result.json）

`run_viz.py` 把结果写入 `OUT/result.json`。契约由平台在
`/input/case.json` 的 `output_contract.required_fields` 下发，
**不是提交者自己写死的清单**。

## 1. 契约如何被真正读取

`run_viz.py` 先读 case.json 里的 `output_contract.required_fields`，
再据它决定输出哪些顶部字段，并把核对结果写回 `result.json` 的
`output_contract` 段：

```json
{"required_fields": ["figures","chart_selection","figure_provenance","axis_checks"],
 "missing_fields": [], "coverage": 1.0}
```

`missing_fields` 是真实比对结果，不是恒为空；`coverage` 由必填字段满足比例算出。
平台若新增一个字段，这里会跟着变，不需要改代码。

## 2. 稳定核心字段

| 字段 | 含义 |
|---|---|
| `case_id` | 原样回填 case.json 的 case_id，用于平台对账 |
| `status` | `ok` / `partial` / `failed`，由各阶段结果汇总 |
| `main_result` | 主结论（图型选择与数据画像的一句话摘要） |
| `sources` | 数据来源记录（文件、行数、列数） |
| `evidence` | 支撑结论的证据条目 |
| `rendering` | `{status, backend, notes}`，如实反映渲染到哪一步 |
| `notes` | 过程说明（字体回退、降级原因等） |
| `change_log` | 本次运行做过哪些决策与降级 |
| `uncertainty` | **不确定项列表**，没有就空数组，不编造 |
| `output_contract` | 上面那段契约核对结果 |
| `generated_at` | 生成时间 |

## 3. 契约字段（默认四件套）

| 字段 | 结构 |
|---|---|
| `figures` | `{n_figures, n_rendered, files[], spec_files[], details[]}`，`details` 每项含 `figure_id/chart/status/file/spec_file/reason/backend` |
| `chart_selection` | 列表，每项 `{figure_id, chart, auxiliary, reason, cautions[], rule_id}` |
| `figure_provenance` | 列表，每项 `{figure_id, chart, source_rows, aggregation, x, y, group, data_file}` |
| `axis_checks` | 列表，每项 `{figure_id, status, summary{...}, checks[]}`，`checks` 内每条带 `check/status/detail/fix` |

## 4. 两个必须遵守的诚实性约定

1. **不谎报渲染**：`rendering.status` 与 `figures.n_rendered` 必须与实际
   落盘的图片数一致。某张图渲染失败时，`details` 里写 `status: degraded`
   并给出 `reason`，同时保留可复算的 `spec_file`，**不会假装成功**。
2. **不写死自证**：`all_present` 这类自证字段由真实比对得出，
   平台契约缺字段时会如实报出来。

## 5. 为什么按契约读而不是写死

写死字段清单的两个后果：契约一变就漏字段；而且"自证全部满足"
本身就是题面明确禁止的行为（不得捏造未完成的检查）。
本包的做法是**从 case.json 读契约、按契约产出、把核对结果回写**。