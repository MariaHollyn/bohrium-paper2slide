# paper2slide — 论文转学术 PPT

`paper2slide` 是一个可被 Agent 调用的 Skill：把一篇论文（PDF/文本，可选 `.pptx` 模板）
转成**可编辑**的学术汇报 PPT，并为每一页保留**可回溯的论文证据映射**与不重复页面文字的讲解备注。

> 本仓库为「玻尔高校挑战赛 · 北化分站赛 第二期 · 学术 PPT 赛道」赛题
> 《论文转学术 PPT》（`ppt-c7b80f0d`）的参赛作品。

## 作品位置

- 作品目录：[`paper2slide/`](paper2slide)
- Skill 本体：[`paper2slide/SKILL.md`](paper2slide/SKILL.md)
- 使用说明：[`paper2slide/USAGE.md`](paper2slide/USAGE.md)
- 提交说明：[`paper2slide/SUBMISSION.md`](paper2slide/SUBMISSION.md)
- 最小示例：[`paper2slide/EXMPLE.md`](paper2slide/EXMPLE.md)
- 可运行脚本：[`paper2slide/scripts/`](paper2slide/scripts)

## 它能做什么

论文是连续叙述，PPT 是页级离散表达，两者之间是一次**结构重写**而非格式转换。
本 Skill 的六步流程：主线抽取 → 页结构分层 → **证据挂载** → 讲解备注 → 套模板 → 渲染校验。
其中证据挂载由 `scripts/check_evidence.py` 做机器校验（引用存在性、页码一致、数值原文可查、
证据强度、来源覆盖、单位齐全），任一阻断即失败——从机制上杜绝「引用了论文里不存在的图」。

硬性约束：仅依赖 `python-pptx` / `Pillow` / `pypdf` / 标准库；无导出后端、矢量图不可抽、
模板占位符不足等情况一律降级为 `partial`/`failed` 并留痕，**不伪装成功**。
