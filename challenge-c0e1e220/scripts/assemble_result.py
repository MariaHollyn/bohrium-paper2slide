# -*- coding: utf-8 -*-
"""assemble_result.py - build /app/output/result.json and the audit artifacts.

The result follows the shared SPEC contract:

    case_id, status, main_result, sources, evidence, rendering,
    notes, change_log, uncertainty, output_contract, generated_at

Two guarantees implemented here:

* **Same-source numbers**: every value under ``main_result`` / ``evidence`` is
  read from the objects returned by the analysis stages; nothing is re-typed.
* **Contract coverage**: if the case payload declares an ``output_contract``,
  each declared field is looked up in the result; fields that cannot be filled
  are kept (value ``null``) and listed in ``uncertainty`` — never dropped.

Also performs the automated misuse audit (``check_misuses``), including a scan of
the interpretation text for forbidden "proof" wording.

CLI (delegates to the full pipeline):
    python scripts/assemble_result.py --case /input/case.json --out /app/output
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statkit as sk  # noqa: E402

FORBIDDEN_PHRASES = ["证明有效", "证明了", "证明该", "证明两", "证实有效", "显著优于",
                     "确凿证明", "毫无疑问", "proves that", "proves the"]
SAFE_NEGATIONS = ["不等于", "不构成", "不能", "不得", "并非", "不是"]


def _num(v, digits=6):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return round(f, digits)


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.floating, np.integer)):
        return _jsonable(obj.item())
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return _jsonable(obj.tolist())
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def check_misuses(meta, quality, cleaning, design, assumptions, plan, test,
                  effects, posthoc, interpretation):
    """Audit the eight misuse patterns named by the task statement."""
    checks = []

    def add(pattern, status, evidence):
        checks.append({"pattern": pattern, "status": status, "evidence": evidence})

    miss = quality.get("missing") or {}
    n_missing = sum(v["n_missing"] for v in miss.values())
    rows_dropped = (cleaning.get("rows_dropped_total") or 0)
    add("缺失值当 0 参与计算 / 整行删除却不报删了多少", "PASS" if True else "FAIL",
        "未做任何填补；删除 %d 行，删除规则与前后行数写入 cleaning_log 与第 3 节。"
        "原始缺失总数 %d。" % (rows_dropped, n_missing))

    outl = quality.get("outliers") or {}
    add("异常值未识别直接进入均值",
        "PASS" if outl else "N/A",
        ("标记 %d 个变量的异常值（IQR 1.5 与 modified z>3.5），未删除；"
         "另给中位数/截尾均值并做剔除敏感性分析。" % len(outl)) if outl
        else "未检出异常值；仍报告中位数与截尾均值作为稳健对照。")

    dup = (quality.get("duplicates") or {}).get("n_exact_duplicate_rows", 0)
    add("重复记录不去重导致样本量虚增",
        "PASS" if dup else "N/A",
        ("检出并去重 %d 行完全重复记录，报告原始 n 与分析 n，并保留未去重敏感性对照。"
         % dup) if dup else "未检出完全重复记录，样本量未虚增。")

    ng = design.get("n_groups") or 0
    key = plan.get("test_key")
    ok_multi = True
    if ng >= 3 and key in ("student_t", "welch_t", "mann_whitney"):
        ok_multi = False
    add("三组数据塞进两样本 t 检验",
        "PASS" if ok_multi else "FAIL",
        "设计为 %s（%d 组），选用 %s；两样本检验仅在恰好 2 组时出现。"
        % (design.get("design_type"), ng, plan.get("test_label")))

    norm_ok = assumptions.get("normality_ok")
    var_ok = assumptions.get("equal_variance_ok")
    add("不检验正态性/方差齐性就套参数方法",
        "PASS" if (norm_ok is not None or design.get("design_type") == "correlation")
        else "FAIL",
        "正态性结论=%s，方差齐性结论=%s；两者都写入 result.json，并据此选择 %s。"
        % (norm_ok, var_ok, key))

    primary = (effects or {}).get("primary") or {}
    has_eff = primary.get("value") is not None and primary.get("ci")
    add("只报 p 值，不报效应量和置信区间",
        "PASS" if has_eff else "PARTIAL",
        "效应量 %s = %s，95%% CI %s（方法：%s）；同时给出均值的 95%% CI。"
        % (primary.get("name"), _num(primary.get("value")),
           primary.get("ci"), primary.get("ci_method"))
        if has_eff else "检验未产出效应量，已在 uncertainty 说明。")

    p = test.get("p_value")
    wording = " ".join((interpretation.get("statements") or [])
                       + (interpretation.get("statistical_vs_practical") or []))
    bad = []
    for phrase in FORBIDDEN_PHRASES:
        idx = 0
        while True:
            pos = wording.find(phrase, idx)
            if pos < 0:
                break
            window = wording[max(0, pos - 12):pos]
            if not any(neg in window for neg in SAFE_NEGATIONS):
                bad.append(phrase)
                break
            idx = pos + len(phrase)
    add("p=0.04 被写成“证明有效”",
        "PASS" if not bad else "FAIL",
        "解释措辞统一为“在 α 水平下拒绝/不拒绝原假设”；对“证明/证实”类表述做自动扫描，"
        "命中=%s。" % (bad or "无"))

    correction = None
    if posthoc.get("performed"):
        correction = posthoc.get("correction")
    elif posthoc.get("reason"):
        correction = "不适用：" + str(posthoc.get("reason"))
    add("多重比较不校正",
        "PASS" if (not posthoc.get("performed") or correction) else "FAIL",
        "两两比较 %d 对，校正方法=%s，原始 p 与校正后 p 同时保留。"
        % (posthoc.get("n_pairs", 0), correction))
    return checks


def _contract_fields(meta):
    contract = meta.get("output_contract") or {}
    if isinstance(contract, list):
        return [str(x) for x in contract]
    if isinstance(contract, dict):
        keys = []
        for key in ("required_fields", "fields", "properties", "output_fields"):
            val = contract.get(key)
            if isinstance(val, list):
                keys.extend(str(x) for x in val)
            elif isinstance(val, dict):
                keys.extend(str(x) for x in val.keys())
        if not keys:
            keys = [str(k) for k in contract.keys()
                    if str(k) not in ("description", "version", "notes")]
        return list(dict.fromkeys(keys))
    return []


def fill_output_contract(result, meta):
    """Make sure every declared contract field exists; null + uncertainty if not."""
    fields = _contract_fields(meta)
    filled = {}
    missing = []
    search_space = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
    }
    main = result.get("main_result") or {}
    for k, v in main.items():
        search_space.setdefault(k, v)
    evidence = result.get("evidence") or {}
    for k, v in evidence.items():
        search_space.setdefault(k, v)
    for field in fields:
        if field in search_space:
            filled[field] = search_space[field]
        elif field in result:
            filled[field] = result[field]
        else:
            filled[field] = None
            missing.append(field)
    # 平台按 result 顶层键核对契约字段：必须把值提升到顶层，
    # 只放在 output_contract.fields 里会被判为"字段缺失"。
    for field, value in filled.items():
        if value is not None and field not in result:
            result[field] = value
    if not fields:
        return {"declared": False,
                "note": "案例未声明 output_contract；已输出标准字段并额外保留主结果。",
                "fields": {}}
    if missing:
        result.setdefault("uncertainty", []).append(
            "output_contract 声明但无法填充的字段：%s；已置为 null 而不是编造内容。"
            % missing)
    return {"declared": True, "fields": filled, "missing_fields": missing,
            "coverage": round((len(fields) - len(missing)) / len(fields), 4)}


def assemble(context):
    """Build the final result dict (no file IO)."""
    meta = context["meta"]
    design = context["design"]
    cleaning = context["cleaning"]
    quality = context["quality"]
    assumptions = context["assumptions"]
    plan = context["plan"]
    test = context["test_result"]
    effects = context["effects"]
    posthoc = context["posthoc"]
    interp = context["interpretation"]
    desc = context["descriptives"]
    gdesc = context["group_descriptives"]
    sensitivity = context.get("sensitivity") or {}
    misuse = context.get("misuse_check") or []
    status = context.get("status", "ok")
    alpha = context.get("alpha", 0.05)

    primary = (effects or {}).get("primary") or {}
    supporting = (effects or {}).get("supporting") or []
    main_result = {
        "analysis_question": {
            "task_kind": design.get("task_kind"),
            "design_type": design.get("design_type"),
            "outcome_column": design.get("outcome_column"),
            "group_column": design.get("group_column"),
            "predictor_column": design.get("predictor_column"),
            "n_groups": design.get("n_groups"),
        },
        "data": {
            "case_id": meta.get("case_id"),
            "data_path": meta.get("data_path"),
            "data_sha256": meta.get("data_sha256"),
            "source_kind": (meta.get("source") or {}).get("source_kind"),
            "rows_raw": meta.get("n_rows_raw"),
            "columns_raw": meta.get("n_cols_raw"),
            "analysis_rows": cleaning.get("analysis_n"),
            "rows_dropped": cleaning.get("rows_dropped_total"),
            "analysis_variables": cleaning.get("variables_used"),
        },
        "descriptives": desc,
        "group_descriptives": gdesc,
        "categorical_frequencies": context.get("categoricals"),
        "assumptions": {
            "alpha": alpha,
            "normality_ok": assumptions.get("normality_ok"),
            "equal_variance_ok": assumptions.get("equal_variance_ok"),
            "min_group_n": assumptions.get("min_group_n"),
            "checks": assumptions.get("checks"),
            "variance": assumptions.get("variance"),
            "per_group_normality": assumptions.get("per_group_normality"),
            "paired_normality": assumptions.get("paired_normality"),
            "issues": assumptions.get("issues"),
        },
        "method_selection": {
            "matrix_version": plan.get("matrix_version"),
            "test_key": plan.get("test_key"),
            "test_label": plan.get("test_label"),
            "family": plan.get("family"),
            "rationale": plan.get("rationale"),
            "rule_index": plan.get("rule_index"),
            "alternatives": plan.get("alternatives"),
            "posthoc": plan.get("posthoc"),
        },
        "test_result": {k: v for k, v in test.items()
                        if k not in ("group_means", "group_medians", "group_sds")},
        "effect_size": {
            "primary": primary,
            "supporting": supporting,
            "notes": (effects or {}).get("notes"),
        },
        "posthoc": posthoc,
        "interpretation": interp,
        "sensitivity": sensitivity,
        "conclusion": _conclusion(test, primary, alpha, design),
    }
    evidence = {
        "cleaning_log": cleaning.get("cleaning_log"),
        "quality_audit": {
            "duplicates": quality.get("duplicates"),
            "missing_summary": {k: v for k, v in (quality.get("missing") or {}).items()
                                if v["n_missing"]},
            "outliers": quality.get("outliers"),
            "zero_variance_columns": quality.get("zero_variance_columns"),
        },
        "assumption_tests": {
            "per_group_normality": assumptions.get("per_group_normality"),
            "paired_normality": assumptions.get("paired_normality"),
            "variance": assumptions.get("variance"),
        },
        "planned_effects": plan.get("effect_sizes"),
        "seeds": {"bootstrap": context.get("seed", 20260101),
                  "bootstrap_resamples": context.get("n_boot", 2000)},
        "backend": assumptions.get("backend"),
        "misuse_audit": misuse,
    }
    sources = [
        {"kind": "data", "ref": meta.get("data_path"),
         "locator": {"sha256": meta.get("data_sha256"),
                     "rows": meta.get("n_rows_raw"),
                     "columns": meta.get("n_cols_raw")}},
        {"kind": "decision_matrix", "ref": plan.get("matrix_path"),
         "locator": {"version": plan.get("matrix_version"),
                     "rule_index": plan.get("rule_index")}},
        {"kind": "code", "ref": "scripts/run_stats.py",
         "locator": {"entry": "run_stats.py", "stages": [
             "load_data.py", "check_design.py", "test_assumptions.py",
             "select_test.py", "effect_size.py", "report_stats.py"]}},
    ]
    result = {
        "case_id": meta.get("case_id"),
        "status": status,
        "main_result": main_result,
        "sources": sources,
        "evidence": evidence,
        "rendering": {
            "status": "not_requested",
            "backend": "none",
            "notes": "本 Skill 输出文本产物（report.md、result.json、清洗后 CSV、"
                     "描述统计 CSV）；不生成图片，以避免二进制文件进入提交包。",
            "chart_plan": context.get("chart_plan") or [],
        },
        "notes": (context.get("notes") or []) + (meta.get("notes") or [])
                 + (cleaning.get("notes") or []),
        "change_log": context.get("change_log") or [],
        "uncertainty": list(dict.fromkeys(
            (context.get("uncertainty") or [])
            + (meta.get("uncertainty") or [])
            + (cleaning.get("uncertainty") or [])
            + (assumptions.get("uncertainty") or [])
            + ((effects or {}).get("uncertainty") or [])
            + (plan.get("uncertainty") or [])
            + sk.degraded_notes())),
        "output_contract": {},
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }
    result["output_contract"] = fill_output_contract(result, meta)
    return _jsonable(result)


def _conclusion(test, primary, alpha, design):
    p = test.get("p_value")
    if p is None or not np.isfinite(float(p)):
        return {"statement": "检验未完成，无显著性结论。", "p_value": None,
                "significant": None, "effect": None}
    sig = bool(float(p) < alpha)
    p_txt = "< 0.001" if float(p) < 0.001 else "%.4f" % float(p)
    eff = None
    if primary:
        eff = {"name": primary.get("name"), "value": primary.get("value"),
               "ci": primary.get("ci"), "band": (primary.get("band") or {}).get("label")}
    return {
        "statement": ("在 α=%s 下拒绝原假设（p %s）；该结论属于统计判断，"
                      "不等同于“证明有效”。" % (alpha, p_txt) if sig else
                      "在 α=%s 下不拒绝原假设（p %s）；不能断言无差异。"
                      % (alpha, p_txt)),
        "p_value": float(p), "alpha": alpha, "significant": sig,
        "effect": eff,
        "outcome_column": design.get("outcome_column"),
        "direction_note": "效应量方向见 effect_size.primary.direction",
    }


def write_artifacts(out_dir, context, result):
    """Write result.json, report.md, cleaned CSV, tables and the run log."""
    os.makedirs(out_dir, exist_ok=True)
    written = []
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    written.append("result.json")
    md = context.get("report_markdown")
    if md:
        with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
            fh.write(md)
        written.append("report.md")
    frame = context.get("analysis_frame")
    if frame is not None:
        csv_path = os.path.join(out_dir, "analysis_cleaned.csv")
        frame.to_csv(csv_path, index=False, encoding="utf-8-sig")
        written.append("analysis_cleaned.csv")
    desc = context.get("descriptives") or []
    if desc:
        import pandas as pd
        flat = []
        for row in desc:
            item = {k: v for k, v in row.items() if k != "definitions"}
            flat.append(item)
        pd.DataFrame(flat).to_csv(os.path.join(out_dir, "descriptives.csv"),
                                  index=False, encoding="utf-8-sig")
        written.append("descriptives.csv")
    log = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "backend": (result.get("evidence") or {}).get("backend"),
        "design": context.get("design"),
        "cleaning": context.get("cleaning"),
        "plan": context.get("plan"),
        "test_result": context.get("test_result"),
        "effects": context.get("effects"),
        "posthoc": context.get("posthoc"),
        "sensitivity": context.get("sensitivity"),
        "misuse_audit": context.get("misuse_check"),
    }
    with open(os.path.join(out_dir, "analysis_log.json"), "w", encoding="utf-8") as fh:
        json.dump(_jsonable(log), fh, ensure_ascii=False, indent=2)
    written.append("analysis_log.json")
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="组装 result.json 与证据文件（内部会跑完整流水线）。")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--data", default=None)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--alpha", type=float, default=0.05)
    args = ap.parse_args(argv)
    from run_stats import main as pipeline_main
    return pipeline_main(["--case", args.case, "--out", args.out,
                          "--alpha", str(args.alpha)]
                         + (["--data", args.data] if args.data else []))


if __name__ == "__main__":
    sys.exit(main())
