# 自测基线（self-baseline）

本文件记录本 Skill 在**固定本地样例**上的一次真实运行结果，
作为可复现性基线。它不是与竞品的公平对照，也不声称任何"增益分数"。

## 1. 基线运行

| 项 | 值 |
|---|---|
| 命令 | `python scripts/run_ppt.py --case _e2e710/case.json --out _run710/out --work _run710/work` |
| case | `_e2e710/case.json`（英文论文素材 9 页目标 + 指定模板 + 3 张图） |
| case_id | `ppt710-e2e-001` |
| 模板 | `_e2e710/template.pptx`（主题 `BohriumAcademic`） |
| python-pptx | 1.0.2 |
| 渲染后端 | `wps` |

## 2. 基线结果（真实数字）

| 指标 | 值 |
|---|---|
| `status` | `ok` |
| `n_slides` | 8 |
| `template_used` | `true` |
| `inheritance` | `pass` |
| 一致性 `total/pass/fail/warn` | `10 / 10 / 0 / 0` |
| `render_backend` / `render_ok` | `wps` / `true` |
| `hard_fail` | `false` |
| `n_warnings` / `n_uncertainty` | `0` / `0` |
| 耗时 | 5.1 秒 |

产物：`deck.pptx`、`deck.pdf`、`render/slide-01..08.png`、
`result.json`、`build_report.json`、`consistency_report.json`、
`inheritance_report.json`、`render_report.json`、`visuals_report.json`。

## 3. 继承硬证据（本次实际通过项）

`inheritance_report.json` 的 `checks` 全部 `ok: true`：

| 代码 | 检查 | 实际值 |
|---|---|---|
| `P5a` | 主题名一致 | tpl 与 deck 均为 `BohriumAcademic` |
| `P5b` | 主题 major 字体一致 | `Source Han Serif SC` |
| `P5c` | 主题 minor 字体一致 | `Source Han Sans SC` |
| `P5d` | 主题色板一致 | 6/6 |
| `P5e` | 主题部件字节级一致 | 哈希相同 `5c5434502383` |
| `P6` | 画布尺寸一致 | `12191695 x 6858000` EMU |
| `P7` | 母版部件与数量一致 | `slideMaster1.xml` |
| `P1` | 逐页版式部件来自模板 | 8 页检查完毕 |
| `P3` | 每页标题落在标题占位符 | 8 页 |
| `P4` | 正文使用占位符而非文本框顶替 | 无降级页 |

## 4. 一致性检查（10 项全过）

`C1` 页码连续、`C2` 页脚一致、`C3` 同行版式标题位置一致、
`C4` 同行版式标题字号一致、`C5` 正文字号不低于下限且全册统一、
`C6` 所有元素在画布内、`C7` 字号阶梯自洽、`C8` 无残留空占位符、
`C9` 每页有讲稿备注、`C10` 图表编号连续且不跨页重号——
本次 `n_violations_total = 0`。

## 5. 图表放置（等比、不裁切）

`visuals_report.json` 中每项 `crop: null`，`aspect_preserved: true`。
示例（Figure 1）：原图 800x600 → 目标容器 98.8x329.02 pt，
`scale = 1568.45`，`letterbox_y_emu = 3237421`（宁可留白也不裁切），
`fits: true`，`legibility_risk: false`。

## 6. 如何复现

1. 准备 Python 3.9+、`python-pptx 1.0.2` 与 `requirements.txt` 中的依赖；
2. 在包根目录执行上面的命令；
3. 核对 `_run710/out/result.json`：`status=ok`、`inheritance=pass`、
   `consistency.fail=0`、`render_ok=true`；
4. 若有差异，从 `work/logs/` 对应阶段日志定位。

## 7. 边界（不夸大）

- 这是**单样例**基线，不构成统计意义上的质量证明；
- 不包含与基础 Agent 的 A/B 对照，因此不能为"使用增益"提供证据；
- 渲染依赖本机 WPS；在无渲染器的环境里，同一命令的 `render_ok` 会为
  `false` 并如实标 `skipped`，基线数字随之变化——这不是回归，
  是环境差异，报告里能看出来。