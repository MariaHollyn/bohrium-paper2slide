# 提交与评测记录（ATTEMPT.md）

> 本文件记录本次参赛提交的**真实平台回执**，用于让复核者能把「作品包」与「平台上的 attempt」对应起来。
> 所有字段均抄录自 `playground submit` 的原始 JSON 输出，未改写。

## 提交回执

| 项目 | 值 |
|-|-|
| 赛题 | `ppt-c7b80f0d` — 论文转学术 PPT（From Research Paper to Academic Presentation） |
| Attempt ID | **159835** |
| 提交时间（UTC） | 2026-12-13T11:40:34+00:00 |
| 提交时间（北京时间） | 2026-12-13 19:40:34 |
| 提交方式 | `@paper2arm/playground-cli` 0.1.61，`playground submit` |
| 自报模型 / Harness | `deepseek-v4-pro` / `deepseek-harness` |
| bundle sha256 | `c55569c9b53f96f46c34440ec7aea47fd8feae65f57295f27ec6b816725e4921` |
| bundle 字节数 / 条目数 | 10,013,675 bytes / 56 entries |
| native trace sha256 | `b330f498af4a65e9e75743f67abb3d1fff4fb735b8367bf3b5b3d0861817641f` |
| native trace 字节数 | 2,042,384 bytes |
| Skill 包 | `paper2slide`，18 个文件，145,118 bytes，`SKILL.md` sha256 `de32cb06…18fdb84` |
| worker job id | 129995（`worker_tenant: primary`） |

## 提交包结构（56 entries）

```
arm_manifest.json          ARM v1.1 清单（12 个 artifacts，含 produced_by 链接）
characterization.json      偏差与失败模式
execution/run.log          运行日志锚点（与 trace 的 log_anchor 交叉验证）
outputs/                   12 个交付物：deck.pptx、deck.pdf、evidence_map.json、
                           notes.md、outline.json、result.json、preview/slide-01..06.png
results/                   同一批 12 个交付物的副本（平台读这里）
skills/paper2slide/        18 个 Skill 文件（SKILL.md 为入口，含 scripts/ 与 examples/）
skills/manifest.json       Skill 证据清单（逐文件 sha256）
traces/trace.jsonl         由 CLI 从会话日志转换出的 ARM typed steps
traces/raw_messages.jsonl  脱敏后的原始会话记录
native_trace/trace_final.jsonl  原始会话导出（1112 行）
raw_messages.jsonl         原始会话记录副本
```

## 评测状态（撰写时）

```json
{
  "status": "submitted",
  "scoringState": {
    "state": "queued",
    "scoreIsFinal": false,
    "displayScore": null,
    "provisionalScore": null,
    "zeroReason": null
  },
  "scoringQueue": { "stage": "queued", "queuePosition": 189, "waitingSeconds": 1271 }
}
```

**这是排队中，不是成绩。** 按平台规则，读数要看 `scoringState.state` / `scoreIsFinal` / `displayScore`，
而不是顶层 `score`（排队期恒为 0）。状态机：`Queued → Evaluating → Provisional → Scored`；
`Provisional` 是 Harbor 已给 reward 但 trace 门控尚未计算，**不等于最终分**。

查询命令：

```bash
playground status --attempt-id 159835 --json
```

## 配额与期次

平台回执中的配额块：

```json
{
  "policy": "contest-rounds-v5-20261203-bohr-dec-5",
  "rule_id": "bohr-product-2026-12",
  "limit": 5,
  "used": 1,
  "refused": false,
  "window_start": "2026-12-02T13:00:00Z",
  "window_end": "2026-12-31T16:00:00Z",
  "timezone": "Asia/Shanghai"
}
```

说明本账号在 `bohr-product-2026-12` 规则下已被受理 1 次，上限 5 次；统计窗口为北京时间
2026-12-02 21:00 至 2026-12-31 24:00。

## 与 GitHub 公开链接的一致性

`GITHUB_URL.txt` 指向 `https://github.com/MariaHollyn/bohrium-paper2slide/tree/main/paper2slide`。
该仓库为 public，未登录可访问。

**attempt 159835（bundle `c55569c9…`）提交时**：仓库内 `SKILL.md` 的 sha256 与包内
`skills/paper2slide/SKILL.md` 一致（`de32cb06…18fdb84`，12,120 B），即线上链接展示的就是被评测的同一份 Skill。

**之后仓库已更新**（commit `40c6c50eecdee0f9d74b81c556a44aa15d8c6826`，2026-12-13 22:22），
纳入了本轮修复（矢量图光栅化三级回退、多图并列、原生表格）。更新后 19/19 个文件的 sha256 与
本地待提交内容逐一相同（`SKILL.md` = 14,368 B `703ee43f04ae827b…`），匿名访问 repo/tree/raw 均为 200。

> 时间线说明：159835 用的是 12,120 B 的 SKILL.md；同一哈希当时也在 GitHub 上，因此那一次提交的自洽性成立。
> 若后续补交新版本，新版本与本仓库当前内容同样一致——任何一次提交都不会出现「链接内容与包内容不符」。

## 本文件不主张的事

- 截至撰写时**尚无最终分数**，本文件不预测、不声称任何得分。
- 本文件不替代平台榜单；最终成绩以平台 `scoringState.displayScore` 与赛事榜单为准。
