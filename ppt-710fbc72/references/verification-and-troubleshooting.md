# 运行、校验与排错

## 1. 一键运行

```bash
python scripts/run_ppt.py --case /input/case.json --out /app/output --work /app/work
```

常用参数：

| 参数 | 作用 |
|---|---|
| `--case` | case.json 路径（默认 `/input/case.json`） |
| `--template` | 模板 pptx；也可由 case.json 的 `template_path` 指定 |
| `--out` / `--work` | 产物目录 / 中间目录 |
| `--body-pt` | 正文字号；缺省从模板主题字号推断 |
| `--skip-render` | 跳过渲染；报告会**如实标 skipped 而不是 pass** |
| `--adopt-pdf` | 登记一份外部工具生成的 PDF，核对页数后写入渲染报告并注明来源 |
| `--max-seconds` | 时间预算 |

## 2. 两套自检

```bash
# 包完整性自检（提交前必跑，38 项）
python scripts/selfcheck.py

# 单独重跑全册一致性检查
python scripts/check_consistency.py --deck out/deck.pptx

# 单独重跑继承核验
python scripts/verify_inheritance.py --template template.pptx --deck out/deck.pptx
```

`selfcheck.py` 有 FAIL 时退出码为 1。它检查入口与 frontmatter、
result.json 契约字段、正文字号硬下限、图表等比不裁切、
"不降字号硬塞"红线、继承核验深度、一致性覆盖、缓存残留等。

## 3. 阶段排错定位

每个阶段的标准输出/错误都在 `work/logs/NN_<stage>.stdout.txt|stderr.txt`。
某一步失败时**先看对应 log**，再看该阶段的报告文件：

| 现象 | 看哪里 |
|---|---|
| 模板探测失败 | `work/logs/00_probe.*`，`template_structure.json` 是否存在 |
| 内容规划异常 | `work/logs/01_plan.*`、`work/outline.json` |
| 字号看起来不对 | `work/type_scale.json`、`build_report.json` 的 `scale` |
| 某页内容放不下 | `build_report.json` 的 `overflow_pages` |
| 检查不通过 | `consistency_report.json` 的 `violations`、`inheritance_report.json` 的 `pages[].issues` |
| 渲染没出图 | `render_report.json` 的 `ok`/`backend`/原因 |

## 4. 常见失败与处置

| 现象 | 原因 | 处置 |
|---|---|---|
| `layout_degraded` 页 | 模板缺所需版式或占位符命名不合规 | 在模板里补版式；报告已写明缺什么 |
| `overflow_pages` 非空 | 文案过长 | 缩短文案或拆页；**不要**靠压字号解决 |
| `inheritance` 不为 pass | 版式非模板来源 / 正文用文本框顶替 | 看 `pages[].issues` 定位到页与字段 |
| 渲染 `ok: false` | 本机无 WPS/LibreOffice CLI | 用 `--adopt-pdf` 登记外部导出的 PDF，或安装渲染器 |
| 中文字体被替换 | 目标机器缺字体 | 安装模板所需字体；渲染报告会体现差异 |

## 5. 提交前检查清单

1. `selfcheck.py` 退出码为 0；
2. 跑真实 case，`result.json` 的 `status` 为 `ok`（或降级有明确 `uncertainty`）；
3. `inheritance_report.json` 的 `status` 为 `pass`；
4. `consistency_report.json` 的 `counts.fail` 为 0；
5. `output_contract.missing_fields` 为空；
6. 包内无 `__pycache__` / `.pyc` / 二进制；
7. 文件数 ≤ 50、单文件 ≤ 500KB、总计 ≤ 2MB。