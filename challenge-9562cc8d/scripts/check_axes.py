#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_axes.py — 图型完整性与误导性检查（不依赖 matplotlib）。

检查维度：
  1. 轴截断：柱状图/面积图 y 轴是否从 0 起（不从 0 会放大差异）
  2. 对数轴：是否标注
  3. 误差表示：误差棒是否有明确定义（SD / SEM / 95% CI），不能混用
  4. 聚合层级：图上的统计量与底层数据是否一致（如"均值图"必须说明是均值）
  5. 样本量可见性：箱线图/小提琴图是否标注每组 n
  6. 时间轴：不等间隔时间点是否等距排列（会制造虚假趋势）
  7. 类别排序：条形图类别是否按值排序（影响可读性）
  8. 比例分母：比例图是否注明分母

用法：
    python scripts/check_axes.py --spec <figure_spec.json>
    python scripts/check_axes.py --spec '{"chart":"bar","y_range":[10,50],...}'
    python scripts/check_axes.py --data data.csv --chart hist

输出：JSON，含每项检查的 pass/fail/warn 与修复建议。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# 需要 y 轴从 0 起的图型（面积编码，截断会放大差异）
ZERO_BASELINE_CHARTS = {
    "bar", "grouped_bar", "stacked_bar", "area", "histogram",
    "violin", "box",  # 箱线图虽非面积，但截断会夸大离散度
}

# 位置编码的图型（散点/折线）可以截断轴，但必须标注
POSITION_CHARTS = {"scatter", "line", "strip"}

# 误差类型
VALID_ERROR_TYPES = {"sd", "sem", "ci95", "ci68", "ci90", "iqr", "range", "none", "unknown"}


class Checker:
    def __init__(self) -> None:
        self.results: list[dict] = []

    def add(self, name: str, status: str, detail: str, fix: str = "") -> None:
        self.results.append({"check": name, "status": status, "detail": detail, "fix": fix})

    # ---------- 各检查 ----------

    def check_zero_baseline(self, spec: dict) -> None:
        chart = spec.get("chart")
        y_range = spec.get("y_range")
        if chart not in ZERO_BASELINE_CHARTS:
            self.add("zero_baseline", "n/a", f"图型 {chart} 不使用面积编码，不要求 0 基线。")
            return
        if not y_range or y_range[0] is None:
            self.add("zero_baseline", "unknown",
                     "未提供 y_range，无法确认 y 轴是否从 0 起。",
                     "在 figure_spec 中提供 y_range=[min, max]，或显式设置 y 轴下限为 0。")
            return
        try:
            ymin = float(y_range[0])
        except (TypeError, ValueError):
            self.add("zero_baseline", "fail", f"y_range 下限不可解析：{y_range[0]}")
            return
        if ymin > 0:
            self.add("zero_baseline", "fail",
                     f"图型 {chart} 是面积编码，但 y 轴下限为 {ymin} > 0。"
                     f"这会放大差异，属于误导性作图。",
                     "把 y 轴下限设为 0，或改用点图/箱线图等位置编码图型。")
        elif ymin < 0:
            self.add("zero_baseline", "warn",
                     f"y 轴下限为 {ymin} < 0。若数据非负，请确认是否有必要展示负区间。")
        else:
            self.add("zero_baseline", "pass", "y 轴从 0 起，无截断放大。")

    def check_position_chart_truncation(self, spec: dict) -> None:
        chart = spec.get("chart")
        if chart not in POSITION_CHARTS:
            return
        y_range = spec.get("y_range")
        broken = spec.get("axis_broken") or spec.get("broken_axis")
        if broken:
            self.add("position_truncation", "warn",
                     "检测到断轴（broken axis）。断轴会改变视觉比例，必须显著标注。",
                     "在图上明确标出断轴符号，并在图注说明截断区间的实际范围。")
            return
        if y_range and y_range[0] is not None:
            try:
                ymin = float(y_range[0])
            except (TypeError, ValueError):
                return
            if ymin > 0:
                self.add("position_truncation", "warn",
                         f"位置编码图型（{chart}）y 轴从 {ymin} 起。可以接受，"
                         f"但图注必须说明截断，避免读者误判相对距离。",
                         "在图注写明 y 轴未从 0 开始；或加上 0 参考线。")
                return
        self.add("position_truncation", "pass", "无断轴，无未标注截断。")

    def check_log_scale(self, spec: dict) -> None:
        scales = spec.get("axis_scale") or {}
        x_log = scales.get("x") == "log"
        y_log = scales.get("y") == "log"
        if not (x_log or y_log):
            self.add("log_scale", "n/a", "未使用对数轴。")
            return
        axis = [a for a, v in (("x", x_log), ("y", y_log)) if v]
        annotated = spec.get("log_scale_annotated", False)
        if annotated:
            self.add("log_scale", "pass", f"{'/'.join(axis)} 轴为对数刻度，已标注。")
        else:
            self.add("log_scale", "fail",
                     f"{'/'.join(axis)} 轴使用对数刻度但未标注。对数轴会压缩大值、"
                     f"拉伸小值，读者若按线性刻度解读会严重误判。",
                     "在轴标签上写「log scale」或使用 10^k 刻度标签。")

    def check_error_bars(self, spec: dict) -> None:
        has_error = spec.get("error_bars")
        if not has_error:
            self.add("error_bars", "n/a", "图中无误差棒。")
            return
        etype = (spec.get("error_type") or "unknown").lower()
        if etype not in VALID_ERROR_TYPES:
            self.add("error_bars", "fail",
                     f"误差棒类型 '{etype}' 不在认可列表中：{sorted(VALID_ERROR_TYPES)}。",
                     "明确指定 error_type 为 sd/sem/ci95 等，并在图注写明。")
            return
        if etype in {"unknown", "none"}:
            self.add("error_bars", "fail",
                     "有误差棒但未定义其含义（SD / SEM / 95% CI 含义完全不同）。",
                     "在图注写明误差棒代表 SD、SEM 还是 95% CI，并说明 n。")
            return
        # 检查是否混用
        mixed = spec.get("error_types_mixed")
        if mixed:
            self.add("error_bars", "fail",
                     "同一图中混用了多种误差定义。",
                     "统一为一种误差类型，或明确分隔不同面板。")
            return
        self.add("error_bars", "pass", f"误差棒类型明确：{etype}。")

    def check_aggregation(self, spec: dict) -> None:
        agg = spec.get("aggregation")
        chart = spec.get("chart")
        if chart in {"scatter", "strip", "line"}:
            self.add("aggregation", "n/a", f"图型 {chart} 展示个体点，无聚合。")
            return
        if not agg:
            self.add("aggregation", "fail",
                     f"图型 {chart} 会聚合数据，但未说明聚合方式（均值/中位数/计数/比例）。",
                     "在 figure_spec 中提供 aggregation 字段，并在图注说明。")
            return
        # 检查是否有 "n" 或样本量信息
        n_note = spec.get("n_per_group")
        if chart in {"box", "violin", "grouped_bar"} and not n_note:
            self.add("aggregation", "warn",
                     f"聚合方式为 {agg}，但未提供每组样本量。"
                     f"组间样本量差异大时，均值/中位数图会误导。",
                     "在图上或图注标注每组 n。")
            return
        self.add("aggregation", "pass", f"聚合方式明确：{agg}。")

    def check_time_axis(self, spec: dict) -> None:
        chart = spec.get("chart")
        if chart != "line":
            self.add("time_axis", "n/a", "非折线图，无需检查时间轴。")
            return
        has_time = spec.get("x_type") == "datetime" or spec.get("x_time")
        if not has_time:
            self.add("time_axis", "n/a", "x 轴非时间，无需检查。")
            return
        equal_spacing = spec.get("x_equal_spacing")
        if equal_spacing:
            intervals = spec.get("x_intervals_unequal")
            if intervals:
                self.add("time_axis", "fail",
                         "时间点间隔不等，但按等距排列。这会制造虚假的均匀趋势。",
                         "按真实时间间隔设置 x 轴比例（matplotlib 用真实 datetime 类型）。")
                return
        smoothed = spec.get("smoothed") or spec.get("interpolated")
        if smoothed and not spec.get("smoothing_annotated"):
            self.add("time_axis", "fail",
                     "折线经过平滑/插值但未标注。平滑会制造虚假的连续变化。",
                     "在图注写明平滑方法（如移动平均窗口），或改画原始折线。")
            return
        self.add("time_axis", "pass", "时间轴按真实间隔，无未标注平滑。")

    def check_category_order(self, spec: dict) -> None:
        chart = spec.get("chart")
        if chart not in {"bar", "grouped_bar"}:
            self.add("category_order", "n/a", f"图型 {chart} 无需检查类别排序。")
            return
        order = spec.get("category_order")
        if order in {"by_value", "value_sorted", "sorted"}:
            self.add("category_order", "pass", "类别按值排序，便于比较。")
        elif order in {"by_frequency", "natural", "alphabetical", "given"}:
            self.add("category_order", "warn",
                     f"类别排序方式为 {order}。若目的是比较大小，按值排序更易读。",
                     "建议按值升序或降序排列条形。")
        else:
            self.add("category_order", "unknown", "未说明类别排序方式。")

    def check_proportion_denominator(self, spec: dict) -> None:
        is_prop = spec.get("is_proportion") or spec.get("y_percent")
        if not is_prop:
            self.add("proportion_denominator", "n/a", "非比例图。")
            return
        denom = spec.get("denominator")
        if not denom:
            self.add("proportion_denominator", "fail",
                     "比例图未注明分母。同一比例在不同分母下含义完全不同。",
                     "在图注写明分母（如「占全部 120 例的百分比」）。")
            return
        self.add("proportion_denominator", "pass", f"分母明确：{denom}")

    def check_axis_labels(self, spec: dict) -> None:
        missing = []
        if not spec.get("x_label"):
            missing.append("x_label")
        if not spec.get("y_label"):
            missing.append("y_label")
        if not spec.get("unit_x") and not spec.get("unit_y"):
            missing.append("单位（x 或 y 至少一个）")
        if missing:
            self.add("axis_labels", "warn",
                     f"缺少：{', '.join(missing)}。轴标签与单位缺失会让图无法独立理解。",
                     "补齐 x_label / y_label 与单位。")
        else:
            self.add("axis_labels", "pass", "轴标签与单位齐全。")

    # ---------- 汇总 ----------

    def run(self, spec: dict) -> dict:
        self.check_zero_baseline(spec)
        self.check_position_chart_truncation(spec)
        self.check_log_scale(spec)
        self.check_error_bars(spec)
        self.check_aggregation(spec)
        self.check_time_axis(spec)
        self.check_category_order(spec)
        self.check_proportion_denominator(spec)
        self.check_axis_labels(spec)

        n_pass = sum(1 for r in self.results if r["status"] == "pass")
        n_fail = sum(1 for r in self.results if r["status"] == "fail")
        n_warn = sum(1 for r in self.results if r["status"] == "warn")
        n_na = sum(1 for r in self.results if r["status"] in {"n/a", "unknown"})

        overall = "pass"
        if n_fail > 0:
            overall = "fail"
        elif n_warn > 0:
            overall = "warn"

        return {
            "status": overall,
            "summary": {
                "n_pass": n_pass,
                "n_fail": n_fail,
                "n_warn": n_warn,
                "n_not_applicable": n_na,
                "total": len(self.results),
            },
            "checks": self.results,
            "blocking_issues": [r for r in self.results if r["status"] == "fail"],
            "figure_spec": spec,
        }


def main() -> int:
    ap = argparse.ArgumentParser(prog="check_axes.py", description="图表完整性/误导性检查")
    ap.add_argument("--spec", help="figure spec 的 JSON 字符串")
    ap.add_argument("--spec-file", help="figure spec 的 JSON 文件路径")
    ap.add_argument("--out", help="输出 JSON 路径")
    args = ap.parse_args()

    if args.spec_file:
        spec = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
    elif args.spec:
        spec = json.loads(args.spec)
    else:
        ap.error("必须提供 --spec 或 --spec-file")
        return 2

    result = Checker().run(spec)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["status"] != "fail" else 1


if __name__ == "__main__":
    sys.exit(main())