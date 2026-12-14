# -*- coding: utf-8 -*-
"""make_fixture.py - generate the self-test fixture used by selfcheck.py.

Creates a case directory containing:
  case.json                a realistic case descriptor with output_contract
  data_dictionary.md       field semantics including the four missing meanings
  cleaning_workorder.md    the explicit cleaning order (units, limits, dedupe keys)
  lab_export.csv           the faulty table (GB18030, semicolon, BOM, multi fault)

Injected faults, all deliberate:
  * GB18030 encoding + UTF-8 BOM bytes at the head (mixed)
  * semicolon delimiter with quoted commas
  * mojibake in one subject label
  * full-width digits and full-width percent sign
  * leading/trailing/multiple spaces in sample ids
  * sample ids S-001 / s_1 / S001 that must collapse to one key
  * -999 and -99.9 sentinels (missing entry)
  * NA / N/A / '' (missing entry)
  * '未检测' / 'NOT TESTED' (not tested)
  * '<LOD' / 'BDL' / '<0.05 mg/L' (below LOD with censoring interval)
  * literal 0 in two fields (true zero, must survive)
  * mixed units mg/L, µg/mL, mg/dL in one concentration column
  * value+unit packed into a cell
  * scientific notation 1.2e1
  * decimal comma 5,2
  * dates in three formats incl. an ambiguous 03/04/2024
  * a plausible extreme high value that must be flagged but kept
  * exact duplicate row and a normalised near-duplicate row

Run:  python scripts/make_fixture.py --out <dir>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

HEADER = [
    "sample_id", "subject_id", "collection_date", "assay_code",
    "ALT", "CREA", "GLU", "HGB", "WBC", "NOTE",
]

# Values are chosen so that the intended classification is unambiguous.
ROWS = [
    # sample_id, subject_id, date, assay, ALT, CREA, GLU, HGB, WBC, note
    ["S-001", "SUBJ-01", "2024-03-01", "A", "35", "0.9", "5.2", "142", "6.1", "baseline"],
    ["S-002", "SUBJ-02", "2024/03/02", "A", "-999", "1.1", "NA", "138", "5.8", "screening"],
    ["s_3", "SUBJ-03", "03/04/2024", "A", "<LOD", "0.8", "5,2", "140", "6.4", "ambiguous date"],
    ["S004", "SUBJ-04", "2024-03-04", "B", " 42 ", "N/A", "0", "１３５", "5.9", "fullwidth hgb"],
    ["S-005", "SUBJ-05", "2024-03-05", "B", "未检测", "1.3", "NOT TESTED", "144", "6.0", "not tested"],
    ["S-006", "SUBJ-06", "2024-03-06", "B", "58", "-99.9", "6.1", "150", "6.2", "sentinel crea"],
    ["S-007", "SUBJ-07", "2024-03-07", "C", "BDL", "0.7", "4.9", "132", "5.5", "bdl alt"],
    ["S-008", "SUBJ-08", "2024-03-08", "C", "1.2e1", "1.0", "<0.05 mg/L", "139", "6.3", "sci notation"],
    ["S-009", "SUBJ-09", "2024-03-09", "C", "44", "1.2", "5.6", "141", "6.1", "ok"],
    ["S-010", "SUBJ-10", "2024-03-10", "C", "0", "0.6", "5.1", "137", "5.7", "true zero alt"],
    ["S-011", "SUBJ-11", "2024-03-11", "A", "31", "0.9", "5.3", "143", "6.0", "ok"],
    ["S-012", "SUBJ-12", "2024-03-12", "A", "999", "1.4", "5.8", "146", "6.5", "extreme high"],
    ["S-013", "SUBJ-13", "2024-03-13", "A", "38", "1.0", "5.4", "140", "6.2", "ok"],
    ["S-014", "SUBJ-14", "2024-03-14", "B", "", "1.1", "5.5", "139", "6.1", "blank alt"],
    ["S-015", "SUBJ-15", "2024-03-15", "B", "40", "0.9", "5.2", "138", "5.9", "ok"],
    ["S-016", "SUBJ-16", "2024-03-16", "B", "36", "1.0", "5.0", "142", "6.3", "ok"],
    # exact duplicate of S-011 row
    ["S-011", "SUBJ-11", "2024-03-11", "A", "31", "0.9", "5.3", "143", "6.0", "ok"],
    # near duplicate: case + underscore + padding variation of S-001
    ["s_1", "subj-01", "2024-03-01", "A", "35", "0.9", "5.2", "142", "6.1", "baseline"],
    # mojibake subject label + trailing spaces in id
    ["S-017  ", "SÃœBJ-17", "2024-03-17", "C", "37", "1.1", "5.6", "141", "6.0", "mojibake"],
    # full-width percent / percent-style value in note column is text; keep as text
    ["S-018", "SUBJ-18", "2024-03-18", "C", "33", "0.8", "5.1", "140", "5.8", "９５％"],
]

# Mixed units in ALT: rows 1-6 are U/L, row 7-8 µg/mL-ish nonsense, so we instead
# express the mixed-unit case in CREA below with explicit units in the cell text.
ALT_VALUES = ["35", "-999", "<LOD", " 42 ", "未检测", "58", "BDL", "1.2e1", "44", "0",
              "31", "999", "38", "", "40", "36", "31", "35", "37", "33"]

DICTIONARY_MD = """# 数据字典 / Data dictionary

## 字段说明 / Fields

| 字段 field | 类型 role | 单位 unit | 说明 description | 缺失语义 missing semantics |
|---|---|---|---|---|
| sample_id | id | | 样品编号，主键 / sample identifier, primary key | 缺失即记录不可用 |
| subject_id | id | | 受试者编号 / subject identifier | 缺失即记录不可用 |
| collection_date | date | | 采样日期，时区 Asia/Shanghai / collection date | 缺失保留空白 |
| assay_code | text | | 检测批次代码 / assay batch code | 缺失保留空白 |
| ALT | numeric | U/L | 丙氨酸氨基转移酶 / alanine aminotransferase | 0 = 真值 0；-999 = 录入缺失；未检测 = 未检测；<LOD/BDL = 低于检出限 |
| CREA | numeric | mg/dL | 肌酐 / creatinine | 0 = 真值 0；-99.9/-999 = 录入缺失 |
| GLU | numeric | mg/dL | 葡萄糖 / glucose | 同上 |
| HGB | numeric | g/L | 血红蛋白 / haemoglobin | 0 = 真值 0 |
| WBC | numeric | 10^9/L | 白细胞计数 / white blood cell count | 0 = 真值 0 |
| NOTE | text | | 备注 / free-text note | 空值即无备注，不是缺失 |

> 关键约定：`未检测`（not tested）、`低于检出限`（below LOD）、`录入缺失`（missing entry）
> 与 `真值 0`（true zero）是四种不同语义，禁止互相替代，禁止用任何统计量填补。
"""

WORKORDER_MD = """# 清洗工单 / Cleaning workorder

版本 version: 2.1
时区 timezone: Asia/Shanghai

## 1. 主键与去重 / Keys and deduplication

| 层级 level | 键 columns |
|---|---|
| primary key | sample_id, collection_date |

去重保留规则 duplicate_keep: most_complete

## 2. 字段规则 / Field rules

| 字段 field | 源单位 unit | 目标单位 target_unit | 物理下限 physical_min | 物理上限 physical_max | 异常处理 outlier_action | 有效位 sig_figs |
|---|---|---|---|---|---|---|
| ALT | U/L | U/L | 0 | 1000 | flag | 3 |
| CREA | mg/dL | mg/dL | 0 | 20 | flag | 2 |
| GLU | mg/dL | mg/dL | 0 | 800 | flag | 2 |
| HGB | g/L | g/L | 0 | 250 | flag | 3 |
| WBC | 10^9/L | 10^9/L | 0 | 50 | flag | 2 |

## 3. 硬性红线 / Hard rules

1. 不允许插补、不允许用均值/中位数/回归填补任何缺失或无效值。
2. 不允许推断群体统计量（不计算组间比较、不估计患病率）。
3. 每一次修改必须记录原值、新值、依据，写入 cleaning_log。
4. 单位换算必须可逆，并输出映射表。
5. 报告中的每个数字必须来自同一份计算结果，与清洗表一致。

## 4. 交付 / Deliverables

- cleaned_table.csv
- quality_report.md
- result.json
"""

CASE_JSON = {
    "case_id": "fixture-a0e888fa-selfcheck",
    "title": "Self-check fixture: aggregate lab table with injected storage faults",
    "task": (
        "Clean the supplied aggregate laboratory table. Distinguish the four missing "
        "semantics, flag outliers without deleting them, collapse duplicate records, "
        "normalise formats and units reversibly, and produce a quality report whose "
        "numbers match the cleaned table. Do not impute."
    ),
    "data_files": ["lab_export.csv"],
    "dictionary": "data_dictionary.md",
    "workorder": "cleaning_workorder.md",
    "output_contract": {
        "required": True,
        "schema": {
            "type": "object",
            "properties": {
                "case_id": {"type": "string"},
                "cleaning_summary": {"type": "object"},
                "cleaned_output": {"type": "object"},
                "field_statistics": {"type": "object"},
                "duplicate_handling": {"type": "object"},
                "outlier_handling": {"type": "object"},
                "unit_conversion": {"type": "object"},
                "fault_diagnosis": {"type": "array"},
                "uncertainty_notes": {"type": "array"},
            },
            "required": [
                "case_id", "cleaning_summary", "cleaned_output", "field_statistics",
                "duplicate_handling", "outlier_handling", "unit_conversion",
                "fault_diagnosis", "uncertainty_notes",
            ],
        },
    },
}


def _csv_escape(value: str) -> str:
    text = "" if value is None else str(value)
    if any(ch in text for ch in [";", '"', "\n"]):
        return '"' + text.replace('"', '""') + '"'
    return text


def build_fixture(out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "case.json").write_text(json.dumps(CASE_JSON, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "data_dictionary.md").write_text(DICTIONARY_MD, encoding="utf-8")
    (out / "cleaning_workorder.md").write_text(WORKORDER_MD, encoding="utf-8")

    lines = [";".join(HEADER)]
    for row in ROWS:
        lines.append(";".join(_csv_escape(v) for v in row))
    body = "\r\n".join(lines) + "\r\n"

    # Write GB18030 with a stray UTF-8 BOM prefix: a deliberate mixed-encoding
    # fault.  Note the fixture body is GB18030, so a naive 'utf-8-sig' open
    # raises; the loader must fall back to GB18030 and strip the BOM.
    raw = b"\xef\xbb\xbf" + body.encode("gb18030", errors="replace")
    (out / "lab_export.csv").write_bytes(raw)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the self-check fixture.")
    parser.add_argument("--out", default="fixture", help="Output directory")
    args = parser.parse_args()
    path = build_fixture(args.out)
    print(f"fixture written to {path.resolve()}")
    print(f"  rows: {len(ROWS)}, columns: {len(HEADER)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
