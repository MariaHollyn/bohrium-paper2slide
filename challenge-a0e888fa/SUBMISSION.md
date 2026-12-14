# 提交说明 — 科研数据清洗与处理 Skill

## 好任务

这道题解决的是科研数据处理链条上**最容易出错、又最容易被糊弄**的一环：把仪器导出、手工转录、多来源汇总的脏表格，变成可分析、可复核的表。

**为什么值得做**：科研数据进入分析前往往要走一段很脏的路——列名是缩写、缺失值有的写空格有的写 `-999`、同一样品在三个表里出现三次且单位一处 `mg/L` 一处 `μg/mL`、异常值可能是真实高值也可能是加样失误、质量报告最后一页的数字和清洗后的表对不上。这类事单看都不难，但在真实课题里必须一次做对、反复做对，并且让别人也能核对。

**适用对象与场景**：实验室/LIMS 导出表格、多来源数据合并、投稿前的数据整理、需要交付数据质量报告的场合。

**典型输入**：CSV / TSV / XLSX / SQLite + 数据字典（字段语义、单位、允许范围）+ 清洗工单（明确处理指令）。

**期望产出**：清洗后的表（CSV + XLSX）、逐操作变更日志、字段级质量报告（数字与表严格一致）、故障清单、重复组明细、可反算的单位映射表。

**明确不处理**：
- 不做统计推断（不计算显著性、置信区间、效应量）——本题组织方明确要求"不要推断群体统计"
- 不做数值插补（不对缺失值用均值/中位数/插值填补）——同一条红线
- 不处理图像、PDF 表格、扫描件（需先 OCR）
- 不做建模、不出图

## 好作品

Skill 用**五段式流水线 + 全程留痕**把清洗流程固定下来。

### 入口与分工

| 文件 | 职责 |
|------|------|
| `SKILL.md` | 入口。含 YAML frontmatter，写明硬性红线、输入输出契约、五步流程、异常处理、自查清单 |
| `scripts/load_table.py` | 读文件：编码嗅探（utf-8/utf-8-sig/gbk/latin-1）、分隔符检测、BOM 处理、多 sheet 选择 |
| `scripts/detect_faults.py` | 故障扫描：11 类存储/编码故障逐字段检测（乱码、数值伪装文本、单位混入、日期错位、十进制逗号、全角字符、前后空格、sentinel 负值、精度截断、BOM、单位在表头） |
| `scripts/missing_semantics.py` | **本题核心**。四类缺失语义分类器：NOT_TESTED / BELOW_LOD / ENTRY_MISSING / TRUE_ZERO，按字典与 token 表判定，输出判定依据 |
| `scripts/dedupe.py` | 重复识别：精确重复 + 近似重复（主键归一化后比较，含大小写/空格/单位/前导零），保留策略 most_complete/earliest/first |
| `scripts/convert_units.py` | 单位换算：从 `reference/unit_conversions.json` 读表，保留原值列，**强制可反算验证** |
| `scripts/quality_report.py` | 生成质量报告（md + json 同源），内置一致性断言（报告数字 ⇔ 清洗表） |
| `scripts/assemble_result.py` | 按 `output_contract` 汇总 result.json，缺字段时报错 |
| `scripts/run_cleaning.py` | 主入口，编排全流程 |
| `reference/missing_tokens.json` | 缺失标记字典（可扩展） |
| `reference/unit_conversions.json` | 单位换算表（可扩展，含 factor/offset） |

### 主要步骤与判断规则

**第 1 步 读字典与工单** — 不读就清洗等于盲改。字典和工单原样存档到 `/app/work/00_inputs/`。

**第 2 步 识别故障** — 11 类故障逐字段扫描，每条记录 `{field, fault_type, n_affected, examples, disposition}`。

**第 3 步 缺失语义分类** — 按优先级判定：
1. `BELOW_LOD`：出现 `<LOD` / `<LOQ` / `BDL` / `ND` / `n.d.` 等带比较符或缩写 → 标记 censored，**保留比较符原文**
2. `ENTRY_MISSING`：`-999` / `-9999` / `999` 等且超出字典范围 → 标记为疑似 sentinel
3. `NOT_TESTED`：空 / `NA` / `N/A` / `-` → 标记缺失
4. `TRUE_ZERO`：值为 0 且在允许范围内 → **保留为 0**

**第 4 步 分字段处理** — 按 id/numeric/categorical/date/text 五种角色分别处理；异常值三档判定（physical_violation 必标无效 / statistical_outlier 保留但标记 / plausible_high 保留）；**绝不删除异常行、绝不盖帽**（除非 workorder 明确要求并记录）。

**第 5 步 质量报告** — 内置断言确保报告数字与清洗表一致，断言失败直接抛异常，不产出错误报告。

### 如何调用

```bash
python scripts/run_cleaning.py \
  --case /input/case.json \
  --out /app/output \
  --work /app/work
```

可选参数：
- `--respect-workorder-imputation`：**默认关闭**。只有工单明确要求数值填补时才加此参数，且会在 uncertainty 中高亮标注
- `--skip-xlsx`：不写 Excel 副本

### 如何复用到新案例

1. 新案例只需提供 `case.json`（含 `data_files` / `dictionary` / `workorder` / `output_contract`）
2. 如遇新的缺失标记写法，扩展 `reference/missing_tokens.json`
3. 如遇新的单位，扩展 `reference/unit_conversions.json`（必须填 factor，线性换算另填 offset）
4. 如字典字段命名不同，无需改代码——所有字段都从字典动态读取

## 好效果

### 实际做过的验证

用自建 fixture（`_selfcheck/fixture/`）做了端到端验证：

**Fixture 构成**：
- `lab_export.csv`：18 行 × 10 列的化验室汇总表，人为注入 8 类故障
- `data_dictionary.md`：字段语义、单位、允许范围
- `cleaning_workorder.md`：清洗工单
- `case.json`：完整 output_contract

**注入的故障**：
1. UTF-8 BOM 头
2. 数值列中混入带单位字符串（`12 mg/L`）
3. 缺失值三种写法混用（`''` / `NA` / `-999`）
4. `<LOD` 检出限标记
5. 真值 `0`（与缺失共存，用于验证不误判）
6. 全角数字 `１２．５`
7. 首尾空格 padding
8. 两条近似重复记录（样品编号大小写不同 + 单位写法不同）

**验证结果**（`_selfcheck/out/` 下实际产物）：

| 检查项 | 结果 |
|--------|------|
| 四类缺失语义分开计数 | ✅ `missing_semantics` 中 VALID / NOT_TESTED / BELOW_LOD / ENTRY_MISSING / TRUE_ZERO 分别计数，真值 0 未被误判为缺失 |
| 重复识别 | ✅ 识别 2 组重复，删除 2 行，主键 `['sample_id', 'collection_date']`，策略 `most_complete` |
| 故障识别 | ✅ 识别 8 条故障，`fault_report.json` 逐条含类型与处置 |
| 清洗操作留痕 | ✅ 34 条操作记录，每条含原值→新值→依据 |
| 质量报告一致性 | ✅ 内置断言通过，报告数字与 `cleaned_table.csv` 可复算 |
| 单位映射可反算 | ✅ `unit_mappings/index.json` 中 `all_reversible: true` |
| result.json 合法性 | ✅ 合法 JSON，`case_id` 与 output_contract 九个必填字段齐全 |

**运行命令**：
```bash
python scripts/run_cleaning.py \
  --case _selfcheck/fixture/case.json \
  --out _selfcheck/out \
  --work _selfcheck/work
```

### 仍会失败或有局限的情况

1. **无数据字典时**：字段角色靠推断（可转 float 比例、唯一值数、日期正则匹配），识别准确率下降。推断依据写入 `field_statistics[*].notes`，但可能把编码型数值字段误判为类别字段。
2. **近似重复的容差判定**：有字典时用字典指定的容差；无字典时用 1% 相对差。可能漏判（差异 >1% 的真重复）或误判（差异 <1% 的不同样品）。
3. **单位换算表未覆盖的单位**：不猜测，标记 `unit_conversion_refused`，保留原值。需要人工扩展 `unit_conversions.json`。
4. **编码彻底损坏**：三种编码都失败时用 `errors='replace'` 读入并标记所有替换字符位置，但原字符无法恢复，status 降为 `partial`。
5. **超大文件**：>50 万行时建议分块处理，当前实现一次性载入内存。
6. **未实际测试**：本 Skill 未在真实仪器导出文件上验证过，只在自建 fixture 上验证。不同仪器厂商的导出格式差异（尤其是日期格式和单位写法）可能需要扩展字典。

### 未做的事（诚实说明）

- 未声称"已验证与某软件兼容"——本 Skill 不涉及外部软件兼容性。
- 未做任何性能基准测试（无"比基线快 X%"之类的数字）。
- 未在平台正式案例上运行（正式案例在评测时注入，本地不可见）。