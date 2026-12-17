# 版式、母版与主题继承

本题的核心不是"生成幻灯片"，而是**在别人给定的模板里排版**。
"看起来像模板"不值分，值分的是**结构上真的继承**。

## 1. 什么叫"真继承"

一页幻灯片的继承链是：

```
slide.xml --r:id--> slideLayoutN.xml --r:id--> slideMasterM.xml --r:id--> themeK.xml
```

真正的继承意味着：

1. 每页的 `slideLayout` 部件**来自模板文件**，而不是新建默认版式；
2. 标题落在**标题占位符**（`p:ph type="title"/"ctrTitle"`）里，而不是画个文本框冒充；
3. 正文落在**内容占位符**里，而不是用文本框顶替；
4. 主题名、主题字体、主题色板、母版部件与模板**字节级/字段级一致**；
5. 画布尺寸与模板一致（不缩放画布来迁就内容）。

## 2. `verify_inheritance.py` 检查什么

它把上面的每一条都变成可判定的检查，写进 `inheritance_report.json`：

| 代码 | 检查 | 判定方式 |
|---|---|---|
| `P5a` | 主题名一致 | 比对 `theme.xml` 的 `a:theme@name` |
| `P5b` | 主题 major 字体一致 | 比对 `majorFont` 的 latin/ea 字体 |
| `P5c` | 主题 minor 字体一致 | 比对 `minorFont` |
| `P5d` | 主题色板一致 | 逐色比对 6 个主题色 |
| `P5e` | 主题部件字节级一致 | 部件哈希相同 |
| `P6` | 画布尺寸一致 | 比对 `sldSz` 的 cx/cy |
| `P7` | 母版部件与数量一致 | 比对 `/ppt/slideMasters/*` 列表 |
| `P1` | 逐页版式部件来自模板 | 每页 layout partname 必须存在于模板 |
| `P3` | 每页标题落在标题占位符 | 检查标题形状的 `p:ph` 类型 |
| `P4` | 正文使用占位符而非文本框顶替 | 统计每页文本占位符 vs 文本框 |

`P3`/`P4` 是**防"套壳画文本框"**的关键：即使主题一致，
如果把所有内容都画成自由文本框，模板的排版规则（位置、层级、字号继承）
就全部失效了，这种稿子在真实单位里是不可维护的。

## 3. 报告结构

```json
{"status": "pass",
 "checks": [{"code":"P5a","name":"主题名一致","ok":true,"detail":"tpl='BohriumAcademic' deck='BohriumAcademic'"}],
 "pages":  [{"page":1,"layout_name":"Title Slide",
             "layout_partname":"/ppt/slideLayouts/slideLayout1.xml",
             "ok":true,"issues":[],"n_text_placeholders":1,"n_textboxes":2}]}
```

- `checks` 是**全册级**证据（主题、母版、画布）；
- `pages` 是**逐页级**证据（版式来源、占位符使用、issues）；
- `detail` 里带上实际比对到的值，可以被人工复核，不是只给布尔值。

## 4. 检查不过怎么办

- 若某页版式不在模板里 → 该页记 `issues`，`status` 不为 `pass`；
- 若正文只能用文本框 → 同样记为降级页（`layout_degraded`），
  并在 `build_report.json` 的 `fallbacks` 写明原因；
- **绝不通过"改报告"让检查变绿**：报告的每一项都由实际 pptx 解析得出。

## 5. 边界

- 继承核验只验**结构继承**（部件、占位符、主题、画布），
  不验视觉美观；
- 模板若本身缺版式或占位符命名不合规，本包会如实报告缺什么，
  而不是硬造一个版式出来。