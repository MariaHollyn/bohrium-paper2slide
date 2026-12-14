# 示例

七个从简到繁的例子，每个都写清"输入长什么样、命令是什么、产出里该看什么"。

---

## 例 1：最小可用 —— 纯文本进，pptx 出

**输入** `paper.txt`（节选，够生成 7 页）：

```
Graph Neural Networks for Molecular Property Prediction

Abstract
We present a message-passing network for molecular property prediction.
On QM9 it reduces mean absolute error by 23% versus the strongest baseline.

1. Introduction
Molecular property prediction underpins drug discovery. Descriptor-based
methods generalize poorly to unseen scaffolds.

2. Method
Each molecule is encoded as a graph with 6 message-passing layers.

3. Experiments
We train on 110k molecules and compare against four baselines (Table 1).

4. Results
The model reaches a mean absolute error of 0.048 on QM9.

5. Conclusion
Message passing gives consistent gains on both benchmarks.
```

**命令**：

```bash
mkdir -p /tmp/demo && cd /tmp/demo
cat > case.json <<'EOF'
{"case_id": "demo-1", "material_path": "paper.txt", "target_slides": 7}
EOF
python scripts/run_ppt.py --case case.json --work work --out out
```

**产出该看什么**：

- `out/deck.pptx`：7 页，每页标题是一条真实结论（不是"方法介绍"这种空标题）
- `out/result.json` → `evidence.page_evidence_map`：每页引用了哪个章节号、哪个数字
- `out/check_report.json`：C1–C4、R1–R3 应为 pass/warn，C5/C6 为 skip（没模板、
  没渲染器）

预期 `status`：`partial`（因为没有模板也没有渲染器，这两项如实标 skip）。

---

## 例 2：用真实 PDF 论文

**输入**：`resnet.pdf`（He et al., Deep Residual Learning，双栏，12 页）

**命令**：

```bash
python scripts/plan_deck.py --material resnet.pdf --target-slides 8 --out work/
```

**产出该看什么**：

`work/outline.json` 的 `material_warnings`：

```
"删除 120 行跨页重复的页眉/页脚/页码",
"修复 45 处 PDF 连字丢失（如 'bene ted' → 'benefited'）",
"文本疑似来自双栏排版，抽取后左右栏可能交错，句子顺序不可靠..."
```

以及每页的 `assertion_source` 全是 `sentence_with_layout_risk`——意思是这些
主张虽然取自原文，但句子边界不可信，**必须人工复核**。

这正是设计意图：不假装双栏提取没问题，而是把风险写成结构化字段。

---

## 例 3：套用指定模板

**模板特征**（本例自建，便于机器验证）：主题名 `BohriumAcademic`、
minor 字体 `Source Han Sans SC`、major 字体 `Source Han Serif SC`、
accent1 = `1F4E79`、16:9 画布。

**命令**：

```bash
python scripts/build_deck.py --outline work/outline.json --out out/ \
    --template custom_template.pptx

python scripts/verify_template.py \
    --template custom_template.pptx --deck out/deck.pptx \
    --out work/template_check.json
```

**产出该看什么**：

`verify_template` 的 13 项全 PASS：

```
[PASS] 主题名一致               tpl='BohriumAcademic' deck='BohriumAcademic'
[PASS] minor 字体一致           tpl='Source Han Sans SC' deck='Source Han Sans SC'
[PASS] major 字体一致           tpl='Source Han Serif SC' deck='Source Han Serif SC'
[PASS] 主题色 accent1 一致      tpl=1F4E79 deck=1F4E79
...
[PASS] 画布尺寸沿用模板         tpl=(12191695, 6858000) deck=(12191695, 6858000)
[PASS] 所有页的版式都来自模板   7 页
结果：PASS  模板继承关系已验证
```

**反证**（证明这个 PASS 有判别力）：把**没套模板**的 deck 拿去校验：

```
[FAIL] 主题名一致               tpl='BohriumAcademic' deck='Office Theme'
[FAIL] minor 字体一致           tpl='Source Han Sans SC' deck='Calibri'
[FAIL] 主题色 accent1 一致      tpl=1F4E79 deck=4F81BD
...
结果：FAIL  -> 主题名一致; minor 字体一致; ...; 画布尺寸沿用模板
```

---

## 例 4：图片等比插入，不裁不拉伸

**输入**：`fig2.png` 是 800×600（4:3），要放进 16:9 页面的右半栏。

**命令**：

```bash
cat > work/images.json <<'EOF'
{"Figure 2": "/abs/path/fig2.png"}
EOF
python scripts/attach_visuals.py \
    --deck out/deck.pptx --outline work/outline.json \
    --build-report out/build_report.json \
    --images work/images.json --out out/
```

**产出该看什么**：

`out/visuals_report.json`：

```json
{
 "n_pictures": 1,
 "placed": [{
   "page": 6, "kind": "figure", "ref": "Figure 2",
   "pixel": [800, 600],
   "aspect_preserved": true,
   "scale": 1.4722
 }],
 "skipped": [{"page": 5, "ref": "Table 1",
              "reason": "未提供表格数据（只有编号引用，无法还原内容）"}]
}
```

三个关键点：

1. `aspect_preserved: true` —— 4:3 的图放进容器后仍是 4:3，没有拉伸
2. `skipped` 里明确写了为什么 Table 1 没放：只有编号、没有表格数据。
   **不编造表格内容**
3. 有要点的页，`attach_visuals` 会把正文占位符收窄到左栏，图只占右栏——
   避免图压住文字

---

## 例 5：迭代改稿 + 逐页 diff + 可回退

**输入** `revisions.json`（故意混入 3 条非法指令）：

```json
[
 {"op": "retitle", "page": 2, "text": "分子性质预测的关键瓶颈"},
 {"op": "add_bullet", "page": 3, "text": "描述符方法在未见骨架上的泛化有限。"},
 {"op": "set_notes", "page": 4, "text": "这页别念公式，直接说为什么把分子当成图更有希望。"},
 {"op": "retitle", "page": 88, "text": "越界"},
 {"op": "nonexistent_op", "page": 1},
 {"op": "remove_bullet", "page": 5, "index": 99}
]
```

**命令**：

```bash
python scripts/revise_deck.py --deck out/deck.pptx \
    --revisions revisions.json --out out/
```

**产出该看什么**：

`revision_report.json`：

```json
{
 "n_revisions_requested": 6,
 "n_revisions_applied": 3,
 "n_revisions_rejected": 3,
 "change_log": [
   {"step": 1, "op": "retitle", "page": 2,
    "detail": "第 2 页标题改为 '分子性质预测的关键瓶颈'",
    "revert_hint": "retitle page=2 text='Deep Learning for Molecular Property Prediction'"},
   {"step": 2, "op": "add_bullet", "page": 3,
    "detail": "第 3 页加一条要点（3→4 条）",
    "revert_hint": "remove_bullet page=3 index=4"}
 ],
 "rejected": [
   {"step": 4, "op": "retitle", "reason": "页号越界或缺失：page=88"},
   {"step": 5, "op": "nonexistent_op",
    "reason": "不支持的指令类型 'nonexistent_op'，可用：['add_bullet', ...]"},
   {"step": 6, "op": "remove_bullet", "reason": "index 越界：99（共 3 条）"}
 ],
 "diff": {
   "n_pages_before": 7, "n_pages_after": 7, "n_changed_pages": 3,
   "changed": [
     {"page": 2, "changed_fields": [
       {"field": "title", "before": "Deep Learning for...", "after": "分子性质预测的关键瓶颈"}]}
   ],
   "unchanged_pages": [1, 5, 6, 7]
 }
}
```

四个关键点：

1. **3 条非法指令全部被拒并给原因**，没有静默忽略
2. **每条成功改动都带可执行的 `revert_hint`**，照着跑一次就还原
3. **`diff` 定位到页和字段**，不是"文件变了"这种无用信息
4. `versions/v0.pptx` 与 `v1.pptx` 都存着，随时可拿回旧版

**注意**：上面的例子里 `retitle` 把英文标题改成了中文，而要点还是英文，导致
R3 报出"单页中英混排"。这**是预期行为**——检查器如实报告了混排。实际操作时
应同时改要点，或用 `set_bullets` 一并替换。

---

## 例 6：端到端 + 渲染核验

**完整 case.json**：

```json
{
 "case_id": "demo-full",
 "title": "Deep Learning for Molecular Property Prediction",
 "objective": "向计算化学组汇报图神经网络在分子性质预测上的进展",
 "material_path": "material.txt",
 "target_slides": 7,
 "language": "en",
 "constraints": {"audience": "计算化学研究者", "duration_min": 12},
 "template_path": "custom_template.pptx",
 "revisions_path": "revisions.json",
 "images": {"Figure 2": "fig2.png"}
}
```

**命令**：

```bash
python scripts/run_ppt.py --case case.json --work work --out out

# 若环境有渲染器，run_ppt 会自动渲染；否则用外部工具渲染后登记：
python scripts/render_deck.py --deck out/deck.pptx --out out/ \
    --adopt-pdf /path/to/rendered.pdf --backend dsh-document-render
```

**产出该看什么**：

`out/result.json` 顶层：

```json
{
 "case_id": "demo-full",
 "status": "partial",
 "main_result": {
   "n_slides": 7,
   "template_used": ".../custom_template.pptx",
   "template_check_status": "pass",
   "check_status": "warn",
   "check_counts": {"pass": 7, "warn": 1, "fail": 0, "skipped": 1},
   "render": {"backend": "dsh-document-render", "ok": true,
              "n_pdf_pages": 7, "pages_match": true},
   "revision": {"n_applied": 4, "n_rejected": 1, "n_changed_pages": 4}
 },
 "notes": {"pipeline": [...每步状态...], "warnings": [...]},
 "uncertainty": {
   "rejected_revisions": [{"step": 5, "reason": "页号越界或缺失：page=88"}],
   "font_substitution": [
     "模板指定字体 'Source Han Sans SC' 在本机字体库里没有直接命中..."
   ],
   "items_needing_human_review": ["第 5 页 Table 1"]
 }
}
```

`status=partial` 的原因逐条在 `notes.warnings` 里：图表缺数据、修订被拒、
无原生渲染器。**没有一个问题是藏起来的**。

---

## 例 7：只用核验器，检查自己手改的稿子

场景：你用 PowerPoint 手工改了一版，想知道有没有改坏。

```bash
python scripts/check_deck.py \
    --deck my_edited_deck.pptx \
    --template company_template.pptx \
    --out /tmp/check
```

（不传 `--outline` 和 `--material` 时，C2/C3/R1/R2 会因缺少比对基准而 skip，
C1/C4/C5/R3 仍会实检。）

**输出**：

```
[PASS] C1 论文主线  10 页，4 页主张含结论性表述
[SKIP] C2 页结构  没有提纲，无法核对页角色
[SKIP] C3 图表引用  没有提纲，无编号引用可核
[WARN] C4 讲解逻辑  8/10 页有讲稿
        · 以下页没有讲稿：[3, 7]
[PASS] C5 模板约束  主题 'BohriumAcademic'，11 个版式，核验 13 项
[SKIP] C6 导出渲染  输出目录没有 PDF/PNG 渲染件
[SKIP] R1 数字对齐  没有原文文本，无法核对数字
[PASS] R2 不静默丢弃  没有 evidence_missing 页
[PASS] R3 语言一致性  目标语言 未指定，10 页
```

关键：**skip 是 skip，不是 pass**。四项 skip 表示"这些维度这次没查"，
不能对客户说"全部检查通过"。

---

## 附：一次完整的手工流程（不用 run_ppt）

```bash
# 1. 规划
python scripts/plan_deck.py --material paper.pdf --target-slides 9 --out work/

# 2. 人工审一遍提纲（重点看 assertion_source=heading_only 的页）
#    必要时改 work/outline.json 的 assertion/bullets

# 3. 构建（套模板）
python scripts/build_deck.py --outline work/outline.json \
    --template tpl.pptx --out out/

# 4. 看溢出与念稿
python -c "import json;d=json.load(open('out/build_report.json'));\
print('overflow:',d['overflow_pages']);print('echo:',d['notes_echo_pages'])"

# 5. 插图
python scripts/attach_visuals.py --deck out/deck.pptx \
    --outline work/outline.json --build-report out/build_report.json \
    --images work/images.json --out out/

# 6. 核验模板继承
python scripts/verify_template.py --template tpl.pptx --deck out/deck.pptx

# 7. 渲染 + 核验
python scripts/render_deck.py --deck out/deck.pptx --out out/
python scripts/check_deck.py --deck out/deck.pptx --outline work/outline.json \
    --material paper.pdf --template tpl.pptx --out out/

# 8. 改稿（有评审意见时）
python scripts/revise_deck.py --deck out/deck.pptx \
    --revisions work/revisions.json --out out/

# 9. 重新核验改后版本（改了就要重查，不能拿旧报告）
python scripts/check_deck.py --deck out/deck.pptx --outline work/outline.json \
    --material paper.pdf --template tpl.pptx --out out/
```