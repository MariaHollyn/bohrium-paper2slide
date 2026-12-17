# 自测基线（self-baseline）

本文件记录本 Skill 在**固定本地样例**上的一次真实运行结果，
作为可复现性基线。它不是与竞品的公平对照，也不声称任何"增益分数"。

## 1. 基线运行

| 项 | 值 |
|---|---|
| 命令 | `python scripts/run_viz.py --case _viz_test/case.json --out _run9562/out --work _run9562/work` |
| case | `_viz_test/case.json`（18 行 CSV，2 个类别列 + 3 个连续列） |
| case_id | `viz-demo-001` |
| intent | `comparison`（自动推断） |
| matplotlib | 3.10.7 |

## 2. 基线结果（真实数字）

| 指标 | 值 |
|---|---|
| `status` | `ok` |
| `n_figures` | 7 |
| `n_rendered` | 7 |
| `uncertainty_count` | 0 |
| 进程退出码 | 0 |

阶段状态：`load=ok`、`profile=ok`、`decide=ok`、`render=ok`、`axis_check=ok`。

产物：`result.json`、`chart_decisions.json`、`figures/` 下 7 张图各自的 `.pdf` 与 `.png`。

## 3. 这条基线曾经抓到的问题（重要）

同一命令在修复前的结果是：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| `status` | `partial` | `ok` |
| `n_rendered` | 4 / 7 | 7 / 7 |
| `uncertainty_count` | 1（"3/7 张图未能渲染"） | 0 |
| 退出码 | 1 | 0 |

原因：`make_charts.py` 的箱线图分支调用了
`ax.boxplot(data, ticklabels=labels, ...)`，而 `Axes.boxplot` 没有
`ticklabels` 参数（旧版名为 `labels`，matplotlib 3.9+ 为 `tick_labels`），
导致**所有箱线图记录渲染失败**，只留下 spec。修复方式是画完图后用
`ax.set_xticks(...)` + `ax.set_xticklabels(...)` 标注，
与同文件 violin 分支保持一致，跨版本可用。

这条记录说明基线的作用：**它能把"看起来跑通了"的降级状态暴露成数字差异**。

## 4. 如何复现

1. 准备 Python 3.9+ 与 `requirements.txt` 中的依赖；
2. 在包根目录执行上面的命令；
3. 打开 `_run9562/out/result.json`，核对 `status` 为 `ok`、
   `figures.n_rendered == figures.n_figures`、`uncertainty` 为空数组；
4. 若 `status` 为 `partial`，看 `figures.details[].reason` 定位是哪张图、
   什么异常。

## 5. 边界（不夸大）

- 这是**单样例**基线，不构成统计意义上的质量证明；
- 不包含与基础 Agent 的 A/B 对照，因此不能为"使用增益"提供证据；
- 它能证明的是：给定固定输入，本包可稳定产出完整 7 张图与一致的契约字段。