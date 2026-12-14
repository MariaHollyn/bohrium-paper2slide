# -*- coding: utf-8 -*-
"""make_example.py — 生成一份"脏"的合成实验数据，用于端到端自测与 EXAMPLES 演示。

刻意注入的缺陷（与 SKILL.md「异常处理」一一对应）：
1. 缺失值：数值列若干空值、分类列空值
2. 异常值：若干极端值（例如强度 9999、负值）
3. 完全重复记录：2 行
4. 单位混杂：同列出现 "35.5 MPa" / "35500 kPa" / "5100 psi"
5. 类型混杂：数值列里混入 "N/A" / "—" / "约 40"
6. 空行与全空列
7. 编码：可选 gbk 输出以验证编码嗅探

用法：
    python scripts/make_example.py --out examples/synthetic_demo --encoding gbk
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import random
import sys

HEADERS = ["sample_id", "mix_type", "curing_days", "strength_mpa", "slump_mm",
           "water_kg_m3", "note_col", "batch"]


def build_rows(n: int = 60, seed: int = 7) -> list[list[str]]:
    rng = random.Random(seed)
    rows = []
    rng2 = random.Random(seed + 1)
    for i in range(1, n + 1):
        mix = rng2.choice(["A", "B", "C"])
        base = {"A": 42.0, "B": 36.0, "C": 48.0}[mix]
        days = rng2.choice([7, 14, 28, 28, 28])
        strength = base + rng2.gauss(0, 4.0) + (days - 28) * 0.25
        slump = rng2.gauss(120, 18)
        water = rng2.gauss(180, 12)
        # 单位混杂：整列以 MPa 为主，个别用 kPa / psi 表达同一物理量
        roll = rng2.random()
        if roll < 0.10:
            strength_txt = "%.1f kPa" % (strength * 1000.0)
        elif roll < 0.18:
            strength_txt = "%.0f psi" % (strength * 145.038)
        else:
            strength_txt = "%.2f" % strength
        # 缺失与脏值
        if i in (7, 23):
            strength_txt = ""
        if i == 31:
            strength_txt = "N/A"
        if i == 44:
            strength_txt = "约 41"
        if i == 52:
            strength_txt = "9999"          # 极端异常
        if i == 58:
            strength_txt = "-12.5"         # 物理不可能
        if i == 19:
            slump = "—"
        if i == 35:
            slump = None
        rows.append([
            "S%03d" % i, mix, str(days), strength_txt,
            "" if slump is None else ("%.1f" % slump if isinstance(slump, float) else slump),
            "%.1f" % water, "", rng2.choice(["B1", "B2"]),
        ])
    # 2 条完全重复
    rows.append(list(rows[0]))
    rows.append(list(rows[1]))
    # 全空行 + 全空列已在 HEADERS 中体现 note_col
    rows.append([""] * len(HEADERS))
    return rows


def write_csv(path: str, rows: list[list[str]], encoding: str = "utf-8") -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with io.open(path, "w", encoding=encoding, newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADERS)
        writer.writerows(rows)


def write_case(path: str, case_id: str = "demo-synthetic-001") -> None:
    payload = {
        "case_id": case_id,
        "task": "对合成混凝土强度实验记录做完整多步骤分析：导入→字段核对→清洗→统计→可视化→报告。",
        "inputs": [{"path": "concrete_dirty.csv", "kind": "csv", "name": "concrete_dirty"}],
        "data_dictionary": {
            "sample_id": {"description": "试件编号（主键）", "role": "id"},
            "mix_type": {"description": "配合比类型", "role": "group", "unit": ""},
            "curing_days": {"description": "养护龄期", "unit": "day"},
            "strength_mpa": {"description": "抗压强度", "unit": "MPa"},
            "slump_mm": {"description": "坍落度", "unit": "mm"},
            "water_kg_m3": {"description": "用水量", "unit": "kg/m^3"},
            "batch": {"description": "批次", "role": "group"},
        },
        "cleaning_policy": {
            "missing_numeric": "median",
            "missing_categorical": "mode",
            "duplicates": "keep_first",
            "outliers": "flag",
            "outlier_method": "iqr",
            "outlier_k": 1.5,
        },
        "output_contract": {
            "required_fields": ["case_id", "status", "cleaned_data", "statistics",
                                "figures", "report", "cleaning_log", "uncertainty"]
        },
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    import json

    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def write_task(path: str) -> None:
    text = (
        "# 合成演示任务（示例，非正式案例）\n\n"
        "对 `concrete_dirty.csv` 完成多步骤数据分析：\n\n"
        "1. 导入并核对字段（含缺失、重复、单位混杂）。\n"
        "2. 清洗并逐步记录影响行数。\n"
        "3. 按 `mix_type` 分组比较 `strength_mpa`，先检验前提再选检验方法。\n"
        "4. 输出图件与 Markdown 报告，正文数字必须来自结果对象。\n"
    )
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成合成脏数据与配套 case.json（用于自测/示例）")
    parser.add_argument("--out", default="examples/synthetic_demo", help="输出目录")
    parser.add_argument("--rows", type=int, default=60, help="生成行数（不含重复/空行）")
    parser.add_argument("--encoding", default="utf-8", choices=["utf-8", "gbk", "gb18030"],
                        help="CSV 编码（gbk 可验证编码嗅探）")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    rows = build_rows(args.rows, args.seed)
    write_csv(os.path.join(out, "concrete_dirty.csv"), rows, args.encoding)
    write_case(os.path.join(out, "case.json"))
    write_task(os.path.join(out, "task.md"))
    print(json_dumps({"status": "ok", "out": out, "rows": len(rows), "encoding": args.encoding}))
    return 0


def json_dumps(obj) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)


if __name__ == "__main__":
    sys.exit(main())
