# -*- coding: utf-8 -*-
"""quality_report.py - compute per-field statistics ONCE and render report.md.

The numbers in `quality_payload` are the numbers used by result.json; the markdown
report is a view over the same payload so the two can never disagree.
"""

from __future__ import annotations

import datetime as _dt
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from common import EXIT_OK, ensure_dir, format_decimal, jsonable, norm_cell, write_text

CATEGORY_LABELS = {
    "VALID": "有效值 valid",
    "TRUE_ZERO": "真实零值 true zero",
    "MISSING_ENTRY": "缺失未录入 missing entry",
    "NOT_TESTED": "未检测 not tested",
    "BELOW_LOD": "低于检出限 below LOD",
    "INVALID": "无效值 invalid",
}

_NUMERIC = (int, float, np.integer, np.floating)


def _is_number(value: Any) -> bool:
    return isinstance(value, _NUMERIC) and not isinstance(value, bool) and math.isfinite(float(value))


def _percent(part: float, whole: float) -> float:
    return round(100.0 * part / whole, 4) if whole else 0.0


def _cell(value: Any) -> str:
    """Escape a value for a markdown table cell."""
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _describe(record: Any, series: pd.Series) -> dict[str, Any]:
    values = [v for v in series.tolist() if _is_number(v)]
    arr = np.asarray(values, dtype=float) if values else np.asarray([], dtype=float)
    payload: dict[str, Any] = {
        "role": record.role,
        "source_unit": record.source_unit,
        "target_unit": record.target_unit,
        "dimension": record.dimension,
        "n_total": record.n_total,
        "n_present_raw": record.n_present,
        "n_missing_total": record.missing_total,
        "missing_rate": record.missing_rate,
        "semantics_counts": record.semantics_counts,
        "n_cleaned_blank": record.n_cleaned_blank,
        "n_usable_kept": record.n_usable_kept,
        "n_changed": record.n_changed,
        "n_outliers": record.n_outliers,
        "outlier_counts": record.outlier_counts,
        "outlier_action": record.outlier_action,
        "outlier_thresholds": record.outlier_thresholds,
        "n_capped": record.n_capped,
        "n_removed": record.n_removed,
        "n_converted": record.n_converted,
        "n_conversion_refused": record.n_conversion_refused,
        "n_format_repairs": record.n_format_repairs,
        "rule_source": record.rule_source,
        "notes": record.notes,
    }
    if arr.size:
        payload.update({
            "n_valid_final": int(arr.size),
            "min": float(arr.min()),
            "max": float(arr.max()),
            "mean": float(arr.mean()),
            "median": float(np.median(arr)),
            "std": float(arr.std(ddof=1)) if arr.size > 1 else 0.0,
            "q1": float(np.percentile(arr, 25)),
            "q3": float(np.percentile(arr, 75)),
            "iqr": float(np.percentile(arr, 75) - np.percentile(arr, 25)),
            "p05": float(np.percentile(arr, 5)),
            "p95": float(np.percentile(arr, 95)),
        })
    return payload


def build_quality_payload(run: Any, mapping_index: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute every number the report needs. Called exactly once."""
    fields: dict[str, dict[str, Any]] = {}
    for col in run.cleaned_frame.columns:
        name = str(col)
        if name.endswith("__qc") or name in ("source_file", "source_row"):
            continue
        record = run.field_records.get(name)
        if record is None:
            continue
        fields[name] = _describe(record, run.cleaned_frame[col])

    total_missing = sum(f["n_missing_total"] for f in fields.values())
    total_cells = sum(f["n_total"] for f in fields.values())
    anomalous = [
        {"field": name, "kind": "missing_rate_high", "value": f["missing_rate"]}
        for name, f in fields.items() if f["missing_rate"] and f["missing_rate"] > float(run.settings.get("missing_rate_alert", 0.3))
    ]
    all_missing = [name for name, f in fields.items() if f["n_total"] and f["n_usable_kept"] == 0]
    dup = run.duplicate_result
    payload = {
        "generated_at": run.finished_at or _dt.datetime.now().isoformat(timespec="seconds"),
        "case_id": run.case_id,
        "status": run.status,
        "shape_in": {"rows": run.n_rows_in, "columns": run.source_frame.shape[1]},
        "shape_out": {"rows": run.n_rows_out, "columns": run.cleaned_frame.shape[1]},
        "input_files": run.input_files,
        "load": run.load_reports,
        "duplicates": None if dup is None else dup.to_dict(),
        "fields": fields,
        "overview": {
            "n_fields": len(fields),
            "n_missing_cells_total": total_missing,
            "overall_missing_rate": round(total_missing / total_cells, 6) if total_cells else 0.0,
            "n_fields_all_missing": all_missing,
            "unit_conversion_fields": list(run.unit_mappings.keys()),
            "unit_mapping_reversible": (mapping_index or {}).get("all_reversible", True),
            "n_faults": len(run.fault_report.faults) if run.fault_report is not None else 0,
            "n_clean_log_rows": len(run.cleaning_log),
            "n_uncertainty": len(run.uncertainty),
        },
        "anomalies": anomalous,
        "notes": run.notes,
        "change_log": run.change_log,
        "uncertainty": run.uncertainty,
    }
    return jsonable(payload)


def write_quality_report(run: Any, payload: dict[str, Any], out_dir: Path) -> str:
    out_dir = ensure_dir(out_dir)
    lines: list[str] = []
    add = lines.append
    add("# 数据质量报告 / Data Quality Report")
    add("")
    add(f"- 案例 case_id：`{payload['case_id']}`")
    add(f"- 生成时间 generated_at：{payload['generated_at']}")
    add(f"- 清洗状态 status：**{payload['status']}**")
    add(f"- 输入 in：{payload['shape_in']['rows']} 行 × {payload['shape_in']['columns']} 列 → "
        f"输出 out：{payload['shape_out']['rows']} 行 × {payload['shape_out']['columns']} 列")
    add(f"- 输入文件 input files：{', '.join(f'`{Path(p).name}`' for p in payload['input_files'])}")
    add("")

    # 1 summary
    add("## 1. 执行摘要 / Executive summary")
    add("")
    overview = payload["overview"]
    add(f"- 设备/流程故障扫描：{overview['n_faults']} 项（详见 `fault_report.json`）")
    dup = payload["duplicates"]
    if dup:
        add(f"- 重复记录：{dup['n_groups']} 组，删除 {dup['n_rows_dropped']} 行，策略 `{dup['policy']}`")
    else:
        add("- 重复记录：未发现重复组")
    add(f"- 缺失/删除/无效单元格合计：{overview['n_missing_cells_total']}，"
        f"整体缺失率 {_percent(overview['n_missing_cells_total'], payload['shape_in']['rows'] * overview['n_fields']):.2f}%")
    add(f"- 执行单位换算的字段：{len(overview['unit_conversion_fields'])}"
        + (f"（{', '.join(overview['unit_conversion_fields'])}）" if overview["unit_conversion_fields"] else ""))
    add(f"- 清洗日志条目：{overview['n_clean_log_rows']}（`cleaning_log.csv`）")
    add("")

    # 2 field inventory
    add("## 2. 字段清单与缺失分布 / Field inventory")
    add("")
    add("| 字段 field | 语义角色 role | 单位 unit | 有效 valid | 真实零 true-zero | 缺失未录入 | 未检测 | 低于检出限 | 无效 invalid | 总缺失率 |")
    add("|---|---|---|---|---|---|---|---|---|---|")
    for name, field in payload["fields"].items():
        counts = field["semantics_counts"]
        add(f"| {name} | {field['role']} | {field['source_unit'] or '-'} | "
            f"{field['n_valid_final'] if 'n_valid_final' in field else field['n_present_raw']} | "
            f"{counts.get('TRUE_ZERO', 0)} | {counts.get('MISSING_ENTRY', 0)} | {counts.get('NOT_TESTED', 0)} | "
            f"{counts.get('BELOW_LOD', 0)} | {counts.get('INVALID', 0)} | "
            f"{100 * field['missing_rate']:.1f}% |")
    add("")
    add("> 缺失语义来自 `references/missing_semantics.json` + 字段规则；未声明的空值按 MISSING_ENTRY 处理并列入不确定性。")
    add("")

    # 3 duplicates
    add("## 3. 重复检测 / Duplicates")
    add("")
    if dup and dup["n_groups"]:
        add(f"检测口径：精确重复 → 规范化重复 → 模糊主键重复（阈值 {dup.get('fuzzy_threshold')}）→ 内容指纹。")
        add("")
        add("| # | 层级 tier | 保留行 kept | 删除行 dropped | 匹配率 | 决定理由 |")
        add("|---|---|---|---|---|---|")
        for idx, group in enumerate(dup["groups"][:30], start=1):
            add(f"| {idx} | {group['tier']} | {group['kept_index']} | {', '.join(map(str, group['dropped_index']))} | "
                f"{group.get('match_ratio', '-')} | {group['reason']} |")
        if len(dup["groups"]) > 30:
            add(f"| ... | 其余 {len(dup['groups']) - 30} 组见 `duplicate_report.json` | | | | |")
    else:
        add("未发现重复记录。")
    if dup and dup.get("notes"):
        for note in dup["notes"]:
            add(f"- {note}")
    add("")

    # 4 fault scan
    add("## 4. 存储/编码故障扫描 / Fault scan")
    add("")
    if run.fault_report is not None and run.fault_report.faults:
        faults = run.fault_report.faults
        add("| # | 故障类型 category | 严重度 | 字段 | 行 | 原始值 | 现象 | 建议动作 |")
        add("|---|---|---|---|---|---|---|---|")
        for index, fault in enumerate(faults[:80], start=1):
            add(f"| {index} | {fault.fault_type} | {fault.severity} | {fault.column} | "
                f"{fault.row if fault.row is not None else '-'} | `{_cell(fault.raw_value)}` | "
                f"{_cell(fault.detail)} | {fault.suggested_action} |")
        if len(faults) > 80:
            add(f"| ... | 其余 {len(faults) - 80} 条见 `fault_report.json` | | | | | | |")
        if run.fault_report.global_findings:
            add("")
            add("表级发现 / table-level findings：")
            for finding in run.fault_report.global_findings:
                add(f"- **{finding.get('type')}** ({finding.get('severity')}): {finding.get('detail')}")
    else:
        add("未发现可识别的存储/编码故障。")
    add("")

    # 5 outliers
    add("## 5. 异常值诊断（仅标记，未删改） / Outlier diagnostics")
    add("")
    add("| 字段 | 方法 method | 下界 lower | 上界 upper | 异常数 | 处理 |")
    add("|---|---|---|---|---|---|")
    for name, field in payload["fields"].items():
        thresholds = field.get("outlier_thresholds") or {}
        if not thresholds or thresholds.get("method") in (None, "none"):
            continue
        add(f"| {name} | {thresholds.get('method')} | {thresholds.get('lower')} | {thresholds.get('upper')} | "
            f"{field['n_outliers']} | {field['outlier_action']} |")
    add("")
    add("> 默认仅标记并保留原值（outlier_action=flag）；只有 workorder 明确要求时才盖帽/剔除。")
    add("")

    # 6 unit conversion
    add("## 6. 单位换算 / Unit conversion")
    add("")
    if overview["unit_conversion_fields"]:
        add("| 字段 | 源单位 | 目标单位 | 换算值数 | 拒绝数 | 可逆 |")
        add("|---|---|---|---|---|---|")
        for name, field in payload["fields"].items():
            if name not in overview["unit_conversion_fields"]:
                continue
            add(f"| {name} | {field['source_unit']} | {field['target_unit']} | {field['n_converted']} | "
                f"{field['n_conversion_refused']} | {overview['unit_mapping_reversible']} |")
        add("")
        add("> 换算使用精确有理数运算（Fraction），f⁻¹(f(x))=x 误差 < 1e-9；逐行明细：`unit_mappings/*.json`。")
    else:
        add("本次无需换算（workorder 未指定目标单位或单位一致）。")
    add("")

    # 7 change log
    add("## 7. 清洗改动摘要 / Change summary")
    add("")
    if payload["change_log"]:
        for item in payload["change_log"]:
            add(f"- {item}")
    else:
        add("无改动。")
    add("")

    # 8 uncertainty
    add("## 8. 不确定性与人工复核 / Uncertainty")
    add("")
    if payload["uncertainty"]:
        for item in payload["uncertainty"]:
            add(f"- {item}")
    else:
        add("无未决不确定项。")
    add("")

    # 9 readme
    add("## 9. 复现说明 / Reproduction")
    add("")
    add("1. 本目录内运行：`python scripts/run_cleaning.py --case /input/case.json --out /app/output --work /app/work`")
    add("2. 数值口径：`result.json` 中 `field_statistics` 与本节统计来自同一份 `quality_payload`，保证一致。")
    add("3. 原始值可回溯：`cleaning_log.csv` 逐条记录 行号/原值/清洗值/规则/理由；"
        "`source_row` 列保留原表行号。")
    add("4. 缺失不填补：任何空单元格都只允许来自 缺失未录入/未检测/低于检出限/无效值，"
        "严禁用均值/中位数/回归插补。")
    add("")

    path = out_dir / "quality_report.md"
    write_text(path, "\n".join(lines) + "\n")
    payload_path = out_dir / "quality_payload.json"
    write_text(payload_path, __import__("json").dumps(payload, ensure_ascii=False, indent=2))
    return str(path)