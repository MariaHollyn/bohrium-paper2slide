# 运行、校验与排错

## 1. 一键运行

```bash
python scripts/run_viz.py --case /input/case.json --out /app/output --work /app/work
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--case` | case.json 路径（默认 `/input/case.json`） |
| `--out` | 产物目录（默认 `/app/output`） |
| `--work` | 中间目录 |
| `--intent` | 强制分析意图：distribution/comparison/relationship/composition/trend/matrix |
| `--no-render` | 只出规格不绘图，用于快速验证决策链 |
| `--json` | 只输出摘要 JSON |

## 2. 阶段与状态

输出里的 `stages` 会逐段报告：

| 阶段 | 脚本 | 失败时表现 |
|---|---|---|
| `load` | run_viz.py | 数据读不到 → `status: failed` |
| `profile` | choose_chart.py | 列表头/类型异常 → 记入 `notes` |
| `decide` | choose_chart.py | 无法匹配规则 → 回退并写 `uncertainty` |
| `render` | make_charts.py | 单图失败 → `degraded`，整体 `partial` |
| `axis_check` | check_axes.py | 输出逐项 pass/warn/fail 与修复建议 |

## 3. 两套自检

```bash
# 包完整性自检（提交前必跑）
python scripts/selfcheck.py

# 单图轴完整性检查
python scripts/check_axes.py --spec figures/fig1_spec.json
python scripts/check_axes.py --data data.csv --chart hist
```

`selfcheck.py` 检查 18 项：入口与 frontmatter、output_contract 真实读取、
样例、限制说明、GitHub 链接、无二进制与缓存、文件数与体积上限、
凭证泄漏、Python 语法、占位符残留等。**有 FAIL 时退出码为 1。**

## 4. 常见失败与处置

| 现象 | 原因 | 处置 |
|---|---|---|
| `render: degraded`，`reason` 提到渲染 API 参数错误 | 所用 matplotlib 版本与绘图调用不匹配 | 按 `reason` 里的参数名核对；本包已把箱线图刻度改用 `set_xticklabels`，跨版本可用 |
| 中文显示为方框 | 系统无中文字体 | 安装中文字体；或在 `notes` 已声明回退英文标签 |
| `axis_checks` 大量 `unknown` | 规格未提供 `y_range`/误差类型 | 在 `figure_spec` 补 `y_range` 与 `error_type` |
| 类别标签互相压字 | 类别过多或标签过长 | 减少类别、合并稀有类别，或旋转标签 |
| `status: failed` 在 `load` 阶段 | 数据文件路径或编码不对 | 核对 `inputs[].path`；编码异常按 GBK/UTF-8 探测 |
| 输出缺契约字段 | 未按 `output_contract` 产出 | 看 `output_contract.missing_fields` 直接定位 |

## 5. 提交前检查清单

1. `selfcheck.py` 退出码为 0；
2. 跑一遍真实 case，`status` 为 `ok`（或对降级有明确 `uncertainty`）；
3. `output_contract.missing_fields` 为空；
4. 包内无 `__pycache__` / `.pyc` / 二进制；
5. 文件数 ≤ 50、单文件 ≤ 500KB、总计 ≤ 2MB。