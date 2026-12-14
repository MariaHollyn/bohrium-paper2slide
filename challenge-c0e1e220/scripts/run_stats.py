# -*- coding: utf-8 -*-
"""run_stats.py - main entry point of the statistical-analysis skill.

Pipeline (each stage writes its own evidence; nothing is skipped):

    load_data        -> read case.json / CSV / Excel / SQLite, hash the source
    check_design     -> data-quality audit + design detection (groups/paired/corr)
    resolve frame    -> logged cleaning (dedupe, listwise deletion, singleton levels)
    report_stats     -> descriptive statistics with units and definitions
    test_assumptions -> normality / variance / independence gate
    select_test      -> decision matrix -> test choice -> execute -> post-hoc
    effect_size      -> effect size matched to the test, with CI
    sensitivity      -> re-run after dropping duplicates / outliers
    interpret        -> cautious wording, significance vs practical meaning
    assemble_result  -> result.json (+ report.md, cleaned CSV, analysis_log.json)

Usage:
    python scripts/run_stats.py --case /input/case.json --out /app/output
    python scripts/run_stats.py --data data.csv --out ./out

Exit codes: 0 = ok/partial, 2 = failed (result.json still written).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statkit as sk  # noqa: E402
from load_data import load_case_data  # noqa: E402
from check_design import (audit_quality, infer_design, resolve_analysis_frame,  # noqa: E402
                          group_arrays)
from test_assumptions import run_assumptions  # noqa: E402
from select_test import choose_test, run_test, run_posthoc  # noqa: E402
from effect_size import compute_effects  # noqa: E402
from report_stats import (describe_numeric, describe_groups, describe_categoricals,  # noqa: E402
                          build_interpretation, build_report, build_chart_plan)
from assemble_result import (assemble, write_artifacts, check_misuses,  # noqa: E402
                             _jsonable)

SEED = 20260101
N_BOOT = 2000


def _analyze_variant(frame, design, alpha, matrix_path=None):
    """Run the assumption->choice->test->effects chain on a frame variant."""
    sk.reset_notes()
    assumptions = run_assumptions(frame, design, alpha)
    plan = choose_test(design, assumptions, matrix_path, alpha)
    if plan.get("status") != "ok":
        return {"status": "failed", "plan": plan,
                "error": plan.get("error")}
    test = run_test(frame, design, plan, alpha)
    effects = compute_effects(frame, design, plan, test, alpha)
    return {"status": test.get("status", "failed"), "assumptions": assumptions,
            "plan": plan, "test_result": test, "effects": effects}


def _outlier_mask(frame, column):
    v = pd.to_numeric(frame[column], errors="coerce")
    arr = v.dropna().to_numpy(dtype=float)
    if arr.size < 8:
        return pd.Series(False, index=frame.index)
    q1, q3 = np.quantile(arr, [0.25, 0.75])
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    return (v < lo) | (v > hi)


def sensitivity_analyses(raw_df, df, design, alpha, matrix_path, quality,
                         base_test, base_effects, seed=SEED, n_boot=N_BOOT):
    """Re-run key robustness variants and summarise their effect on conclusions."""
    out = {}
    out["seed"] = seed
    out["n_boot"] = n_boot
    df = df.copy()
    # (a) without exact-duplicate removal (uses the raw table, same cleaning rules)
    n_dup = (quality.get("duplicates") or {}).get("n_exact_duplicate_rows", 0)
    if n_dup:
        vars_used = [v for v in [design.get("group_column"),
                                 design.get("outcome_column"),
                                 design.get("predictor_column")]
                     if v and v in raw_df.columns]
        variant = raw_df.dropna(subset=vars_used).reset_index(drop=True) if vars_used \
            else raw_df.copy()
        if design.get("group_column") and design["group_column"] in variant.columns:
            variant[design["group_column"]] = variant[design["group_column"]].astype(str)
        res = _analyze_variant(variant, design, alpha, matrix_path)
        if res.get("status") == "ok":
            p = res["test_result"].get("p_value")
            eff = (res.get("effects") or {}).get("primary") or {}
            out["without_deduplication"] = {
                "label": "不去重（保留 %d 行重复记录）" % n_dup,
                "n_used": int(len(variant)),
                "p_value": p,
                "effect": {"name": eff.get("name"), "value": eff.get("value"),
                           "ci": eff.get("ci")},
                "summary": ("n=%d，p=%s，效应量=%s；与主分析（n=%d，p=%s）%s。"
                            % (len(variant), _fmt(p), _fmt(eff.get("value")),
                               len(df), _fmt(base_test.get("p_value")),
                               "结论方向一致" if _same_conclusion(
                                   p, base_test.get("p_value"), alpha)
                               else "结论方向不一致，需人工判断")),
            }
        else:
            out["without_deduplication"] = {
                "label": "不去重敏感性分析",
                "summary": "未能完成：%s" % res.get("error", "未知原因"),
            }
    # (b) outliers removed from the outcome
    out_col = design.get("outcome_column")
    if out_col and out_col in df.columns:
        mask = _outlier_mask(df, out_col)
        n_out = int(mask.sum())
        if n_out and n_out < 0.3 * len(df):
            variant = df.loc[~mask].reset_index(drop=True)
            res = _analyze_variant(variant, design, alpha, matrix_path)
            if res.get("status") == "ok":
                p = res["test_result"].get("p_value")
                eff = (res.get("effects") or {}).get("primary") or {}
                out["without_outliers"] = {
                    "label": "剔除 %d 个 IQR 异常值后" % n_out,
                    "n_used": int(len(variant)),
                    "p_value": p,
                    "effect": {"name": eff.get("name"), "value": eff.get("value"),
                               "ci": eff.get("ci")},
                    "summary": ("n=%d，p=%s，效应量=%s；与主分析 %s。"
                                % (len(variant), _fmt(p), _fmt(eff.get("value")),
                                   "结论方向一致" if _same_conclusion(
                                       p, base_test.get("p_value"), alpha)
                                   else "结论方向不一致，异常值可能主导结果")),
                }
            else:
                out["without_outliers"] = {
                    "label": "剔除异常值敏感性分析",
                    "summary": "未能完成：%s" % res.get("error", "未知原因")}
        elif n_out:
            out["without_outliers"] = {
                "label": "剔除异常值敏感性分析",
                "summary": "异常值占 %.1f%%（>30%%），剔除后不再代表原总体，未执行。"
                           % (100.0 * n_out / len(df)),
            }
    if not out.get("without_outliers") and not out.get("without_deduplication"):
        out["note"] = "未触发去重/异常值敏感性分析（无重复记录或异常值过少）。"
    return out


def _fmt(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "NA"
    if not np.isfinite(f):
        return "NA"
    return "%.4g" % f


def _same_conclusion(p_new, p_base, alpha):
    return bool(p_new is not None and p_base is not None
                and np.isfinite(float(p_new)) and np.isfinite(float(p_base))
                and ((float(p_new) < alpha) == (float(p_base) < alpha)))


def run_pipeline(case_path=None, data_path=None, out_dir="/app/output",
                 alpha=0.05, matrix_path=None, seed=SEED, n_boot=N_BOOT,
                 max_rows=None, strict_case=False):
    """Execute the full pipeline; always returns a result dict."""
    sk.reset_notes()
    context = {"alpha": alpha, "seed": seed, "n_boot": n_boot,
               "status": "failed", "change_log": [], "notes": [],
               "uncertainty": []}
    try:
        df, meta = load_case_data(case_path, data_path, max_rows=max_rows,
                                  strict_case=strict_case)
    except Exception as exc:
        result = {
            "case_id": _fallback_case_id(case_path),
            "status": "failed",
            "main_result": {},
            "sources": [{"kind": "data", "ref": str(case_path or data_path),
                         "locator": {}}],
            "evidence": {"error": "%s: %s" % (type(exc).__name__, exc),
                         "trace": traceback.format_exc(limit=3)},
            "rendering": {"status": "not_requested", "backend": "none",
                          "notes": "无数据可分析。"},
            "notes": ["数据加载失败，未进行任何统计计算。"],
            "change_log": [],
            "uncertainty": ["无法读取输入数据：%s" % exc],
            "output_contract": {"declared": False, "fields": {}},
            "generated_at": _now(),
        }
        _write_result(out_dir, result)
        return result

    context["meta"] = meta
    context["notes"] += meta.get("notes") or []
    context["uncertainty"] += meta.get("uncertainty") or []
    try:
        quality = audit_quality(df, meta)
        design = infer_design(df, meta, quality)
        frame, cleaning = resolve_analysis_frame(df, meta, quality, design)
        design = cleaning["design"]
        context.update({"quality": quality, "design": design,
                        "cleaning": cleaning, "analysis_frame": frame})
        context["notes"] += quality.get("notes") or []
        context["uncertainty"] += quality.get("uncertainty") or []
        context["uncertainty"] += cleaning.get("uncertainty") or []
        context["change_log"] = [
            "清洗：%s（影响 %s 行）" % (item.get("step"), item.get("rows_affected"))
            for item in cleaning.get("cleaning_log") or []
        ]

        descriptives = describe_numeric(frame, meta)
        gdesc = describe_groups(frame, design, meta)
        categoricals = describe_categoricals(frame, design)
        supported = {"two_groups_independent", "multi_group_independent",
                     "paired_two_conditions", "correlation"}
        no_inference_reason = None
        if design.get("design_type") not in supported:
            no_inference_reason = ("识别到的设计类型为 %r，无法进行组间/关联推断"
                                   "（可能只有单一组别或缺少可比较变量）。"
                                   % design.get("design_type"))
        elif design.get("design_type") == "correlation" and not design.get("predictor_column"):
            no_inference_reason = "相关分析缺少第二个数值变量，无法计算相关系数。"
        if no_inference_reason:
            context.update({"descriptives": descriptives,
                            "group_descriptives": gdesc,
                            "categoricals": categoricals,
                            "assumptions": {"checks": [], "issues": [no_inference_reason],
                                            "uncertainty": [no_inference_reason],
                                            "backend": sk.backend_info(),
                                            "normality_ok": None,
                                            "equal_variance_ok": None},
                            "plan": {"status": "not_run", "rationale": [no_inference_reason]},
                            "test_result": {"status": "not_run",
                                            "error": no_inference_reason},
                            "effects": {"primary": None, "supporting": [],
                                        "notes": [], "uncertainty": []},
                            "posthoc": {"performed": False,
                                        "reason": no_inference_reason}})
            context["status"] = "partial"
            context["uncertainty"].append(no_inference_reason)
            context["chart_plan"] = build_chart_plan(design, quality,
                                                     context["assumptions"], {})
            context["interpretation"] = build_interpretation(
                meta, design, context["assumptions"], context["plan"],
                context["test_result"], context["effects"], context["posthoc"], alpha)
            context["misuse_check"] = check_misuses(
                meta, quality, cleaning, design, context["assumptions"],
                context["plan"], context["test_result"], context["effects"],
                context["posthoc"], context["interpretation"])
            context["report_markdown"] = build_report({
                "meta": meta, "design": design, "quality": quality,
                "cleaning": cleaning, "descriptives": descriptives,
                "group_descriptives": gdesc, "categoricals": categoricals,
                "assumptions": context["assumptions"],
                "plan": context["plan"], "test_result": context["test_result"],
                "effects": context["effects"], "posthoc": context["posthoc"],
                "interpretation": context["interpretation"], "sensitivity": {},
                "alpha": alpha, "status": "partial",
                "uncertainty": context["uncertainty"], "n_boot": n_boot,
                "seed": seed, "misuse_check": context["misuse_check"],
                "chart_plan": context["chart_plan"],
            })
            result = assemble(context)
            written = write_artifacts(out_dir, context, result)
            result["evidence"]["artifacts"] = written
            _write_result(out_dir, result)
            return result
        assumptions = run_assumptions(frame, design, alpha)
        plan = choose_test(design, assumptions, matrix_path, alpha)
        if plan.get("status") != "ok":
            raise RuntimeError("检验方法选择失败：%s" % plan.get("error"))
        test = run_test(frame, design, plan, alpha)
        if test.get("status") != "ok":
            raise RuntimeError("检验执行失败：%s" % test.get("error"))
        posthoc = run_posthoc(frame, design, plan, alpha)
        effects = compute_effects(frame, design, plan, test, alpha)
        context.update({"descriptives": descriptives, "group_descriptives": gdesc,
                        "categoricals": categoricals,
                        "assumptions": assumptions, "plan": plan,
                        "test_result": test, "posthoc": posthoc, "effects": effects})
        context["chart_plan"] = build_chart_plan(design, quality, assumptions, test)
        context["uncertainty"] += assumptions.get("uncertainty") or []
        context["uncertainty"] += plan.get("uncertainty") or []
        context["uncertainty"] += (effects or {}).get("uncertainty") or []

        # ---- status decision ----
        status = "ok"
        p_val = test.get("p_value")
        if p_val is None or not np.isfinite(float(p_val)):
            status = "partial"
            context["uncertainty"].append(
                "检验统计量/p 值不可计算（如某组方差为 0、样本过少），只报告描述统计与方法。")
        if assumptions.get("normality_ok") is None:
            status = "partial"
            context["uncertainty"].append(
                "正态性无法判定（样本量过小或检验不可用），方法选择按非参数兜底。")
        if not sk.HAS_SCIPY:
            status = "partial"
            context["uncertainty"].append(
                "运行环境缺少 scipy：分布函数、正态性与方差齐性检验均使用 numpy/标准库"
                "纯实现替代（详见上文降级说明），数值与 scipy 参考实现存在末位差异。")
        if (plan.get("matrix_version") or "").startswith("builtin"):
            status = "partial"
        if (quality.get("missing") or {}) and max(
                (v["rate"] or 0) for v in quality["missing"].values()) > 0.5:
            status = "partial"
            context["uncertainty"].append("存在缺失率超过 50% 的列，相关推断需谨慎。")
        if (assumptions.get("min_group_n") is not None
                and assumptions["min_group_n"] < 5):
            status = "partial"
            context["uncertainty"].append(
                "最小组样本量 n=%d（<5），检验结果不稳定，只能作为探索性结论。"
                % assumptions["min_group_n"])
        context["status"] = status
        context["uncertainty"] = list(dict.fromkeys(context["uncertainty"]))

        sensitivity = sensitivity_analyses(df, frame, design, alpha, matrix_path,
                                           quality, test, effects, seed, n_boot)
        context["sensitivity"] = sensitivity

        interpretation = build_interpretation(meta, design, assumptions, plan, test,
                                              effects, posthoc, alpha)
        context["interpretation"] = interpretation
        misuse = check_misuses(meta, quality, cleaning, design, assumptions, plan,
                               test, effects, posthoc, interpretation)
        context["misuse_check"] = misuse

        report_md = build_report({
            "meta": meta, "design": design, "quality": quality,
            "cleaning": cleaning, "descriptives": descriptives,
            "group_descriptives": gdesc, "categoricals": categoricals,
            "assumptions": assumptions,
            "plan": plan, "test_result": test, "effects": effects,
            "posthoc": posthoc, "interpretation": interpretation,
            "sensitivity": sensitivity, "alpha": alpha, "status": status,
            "uncertainty": context["uncertainty"],
            "n_boot": n_boot, "seed": seed,
            "misuse_check": misuse, "chart_plan": context["chart_plan"],
        })
        context["report_markdown"] = report_md

        result = assemble(context)
        written = write_artifacts(out_dir, context, result)
        result["evidence"]["artifacts"] = written
        _write_result(out_dir, result)
        return result
    except Exception as exc:
        result = {
            "case_id": meta.get("case_id"),
            "status": "partial" if context.get("test_result") else "failed",
            "main_result": {
                "design": context.get("design"),
                "data": {"case_id": meta.get("case_id"),
                         "data_path": meta.get("data_path"),
                         "data_sha256": meta.get("data_sha256"),
                         "rows_raw": meta.get("n_rows_raw")},
                "error": "%s: %s" % (type(exc).__name__, exc),
                "partial_descriptives": context.get("descriptives"),
            },
            "sources": [{"kind": "data", "ref": meta.get("data_path"),
                         "locator": {"sha256": meta.get("data_sha256")}}],
            "evidence": {"trace": traceback.format_exc(limit=5),
                         "backend": sk.backend_info()},
            "rendering": {"status": "not_requested", "backend": "none",
                          "notes": "分析中途失败，未生成报告。"},
            "notes": ["流水线在 %s 阶段失败。" % type(exc).__name__],
            "change_log": context.get("change_log") or [],
            "uncertainty": [str(exc)] + context.get("uncertainty", []),
            "output_contract": {"declared": False, "fields": {}},
            "generated_at": _now(),
        }
        _write_result(out_dir, result)
        return result


def _now():
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _write_result(out_dir, result):
    """Persist result.json; never let a bad output path mask a real failure."""
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "result.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(_jsonable(result), fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def _fallback_case_id(case_path):
    """Best-effort case_id when loading failed before the payload was parsed."""
    if case_path and os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig") as fh:
                payload = json.load(fh)
            for key in ("case_id", "caseId", "id"):
                val = payload.get(key) if isinstance(payload, dict) else None
                if isinstance(val, (str, int)) and str(val).strip():
                    return str(val)
        except (OSError, ValueError):
            pass
    if case_path:
        return os.path.basename(os.path.dirname(os.path.abspath(case_path))) or "unknown-case"
    return "unknown-case"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="统计分析与结果解读主入口：读数据 → 清洗核查 → 假设检验 → 选检验 → "
                    "效应量+CI → 解释 → result.json。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--case", default="/input/case.json", help="case.json 路径")
    ap.add_argument("--data", default=None, help="直接指定数据文件（覆盖自动发现）")
    ap.add_argument("--out", default="/app/output", help="输出目录")
    ap.add_argument("--alpha", type=float, default=0.05, help="显著性水平")
    ap.add_argument("--matrix", default=None, help="检验选择矩阵 JSON 路径")
    ap.add_argument("--seed", type=int, default=SEED, help="bootstrap 随机种子")
    ap.add_argument("--n-boot", type=int, default=N_BOOT, help="bootstrap 重抽样次数")
    ap.add_argument("--max-rows", type=int, default=None, help="最大读取行数（调试用）")
    args = ap.parse_args(argv)
    argv_all = sys.argv[1:] if argv is None else list(argv)
    # An explicitly typed --case that does not exist is a path error, not an
    # invitation to scan the folder; keep the lenient fallback only for the
    # default /input/case.json (portable runs where the platform mounts data).
    strict_case = any(a == "--case" or a.startswith("--case=") for a in argv_all)
    result = run_pipeline(args.case, args.data, args.out, args.alpha, args.matrix,
                          args.seed, args.n_boot, args.max_rows,
                          strict_case=strict_case)
    main_result = result.get("main_result") or {}
    test = main_result.get("test_result") or {}
    primary = ((main_result.get("effect_size") or {}).get("primary") or {})
    summary = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "design": (main_result.get("analysis_question") or {}),
        "test": {"key": (main_result.get("method_selection") or {}).get("test_key"),
                 "label": test.get("test"),
                 "statistic": test.get("statistic"),
                 "df": test.get("df", test.get("df1")),
                 "p_value": test.get("p_value")},
        "effect": {"name": primary.get("name"), "value": primary.get("value"),
                   "ci": primary.get("ci")},
        "conclusion": (main_result.get("conclusion") or {}).get("statement"),
        "artifacts": (result.get("evidence") or {}).get("artifacts"),
        "uncertainty_count": len(result.get("uncertainty") or []),
        "uncertainty": result.get("uncertainty"),
        "output_contract": result.get("output_contract"),
    }
    text = json.dumps(_jsonable(summary), ensure_ascii=False, indent=2)
    # A non-UTF-8 console (e.g. Windows cp936) must not turn a successful run
    # into a non-zero exit: degrade the *display* encoding, never the result.
    try:
        print(text)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        sys.stdout.write(text.encode(enc, errors="replace").decode(enc, "replace"))
        sys.stdout.write("\n")
    return 0 if result.get("status") in ("ok", "partial") else 2


if __name__ == "__main__":
    sys.exit(main())
