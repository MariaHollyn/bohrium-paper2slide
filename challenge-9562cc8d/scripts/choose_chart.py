#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""choose_chart.py — 图型决策引擎（不依赖 matplotlib）。

给定数据形态（变量类型 + 分析意图 + 样本量），输出结构化的图型选择建议与理由。

用法：
    python scripts/choose_chart.py --data <data.csv> [--intent compare|dist|relation|composition|trend]
    python scripts/choose_chart.py --spec '{"vars": {...}}'

输出：JSON，含选择结果、理由、备选方案、风险提示。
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

# 变量类型
CONTINUOUS = "continuous"
CATEGORICAL = "categorical"
DATETIME = "datetime"
BINARY = "binary"

# 分析意图
INTENT_DIST = "distribution"      # 分布
INTENT_COMPARE = "comparison"     # 组间比较
INTENT_RELATION = "relationship"  # 关系
INTENT_COMPOSITION = "composition"  # 构成
INTENT_TREND = "trend"            # 趋势
INTENT_MATRIX = "matrix"          # 多变量相关结构

# 图型
CHART_BOX = "box"
CHART_VIOLIN = "violin"
CHART_BAR = "bar"
CHART_GROUPED_BAR = "grouped_bar"
CHART_STACKED_BAR = "stacked_bar"
CHART_SCATTER = "scatter"
CHART_LINE = "line"
CHART_HIST = "histogram"
CHART_DENSITY = "density"
CHART_HEATMAP = "heatmap"
CHART_PAIRPLOT = "pairplot"
CHART_STRIP = "strip"

# 决策规则表：每条含 条件、推荐图型、理由、注意事项
RULES = [
    # ---- 分布 ----
    {
        "id": "dist_cont_small_n",
        "when": {"intent": INTENT_DIST, "n_continuous": 1, "n_categorical": 0, "max_n": 30},
        "chart": CHART_STRIP,
        "reason": "单变量、样本量小（n≤30）：点图（strip）能保留每个观测值，比箱线图更诚实。",
        "cautions": ["样本量小时直方图的分箱高度依赖 bin 数选择，容易误导。"],
    },
    {
        "id": "dist_cont_medium",
        "when": {"intent": INTENT_DIST, "n_continuous": 1, "n_categorical": 0, "max_n": 500},
        "chart": CHART_HIST,
        "reason": "单变量、中等样本量：直方图展示分布形态（偏度、双峰、离群）。",
        "cautions": ["必须标注 bin 数与 bin 宽度；不同 bin 数会得出不同结论。"],
    },
    {
        "id": "dist_cont_large",
        "when": {"intent": INTENT_DIST, "n_continuous": 1, "n_categorical": 0, "max_n": None},
        "chart": CHART_DENSITY,
        "reason": "单变量、大样本（n>500）：核密度曲线比直方图更平滑，且不受 bin 边界影响。",
        "cautions": ["必须标注带宽（bandwidth）选择方式；带宽过大会掩盖多峰结构。"],
    },
    {
        "id": "dist_by_group",
        "when": {"intent": INTENT_DIST, "n_continuous": 1, "n_categorical": 1, "max_n": None},
        "chart": CHART_VIOLIN,
        "reason": "连续变量按组分组的分布：小提琴图同时展示密度形状与分位数，比箱线图信息更多。",
        "cautions": [
            "小提琴图的密度估计对样本量敏感：每组 n<20 时形状不可靠，建议叠加散点或改用箱线图+散点。",
        ],
        "fallback": CHART_BOX,
    },
    # ---- 组间比较 ----
    {
        "id": "compare_cont_by_cat",
        "when": {"intent": INTENT_COMPARE, "n_continuous": 1, "n_categorical": 1, "max_n": None},
        "chart": CHART_BOX,
        "reason": "组间比较（连续变量 × 分类变量）：箱线图展示中位数、四分位、离群值，是组间比较的标准图型。",
        "cautions": [
            "箱线图隐藏了组内分布形状与样本量：应在图注或图上标注每组 n。",
            "箱线图的中位数线容易被误读为均值，需在图注说明。",
        ],
    },
    {
        "id": "compare_cont_by_cat_large_groups",
        "when": {"intent": INTENT_COMPARE, "n_continuous": 1, "n_categorical": 1, "max_n": None,
                 "n_groups_min": 5},
        "chart": CHART_GROUPED_BAR,
        "reason": "多组（≥5）比较：当组数多且每组样本量足够时，条形图（含误差棒）比箱线图更紧凑。",
        "cautions": [
            "条形图必须从 0 起，否则会放大组间差异（这是最常见的误导性作图）。",
            "误差棒必须明确是 SD、SEM 还是 95% CI，三者含义不同。",
        ],
    },
    {
        "id": "compare_cat_by_cat",
        "when": {"intent": INTENT_COMPARE, "n_continuous": 0, "n_categorical": 2, "max_n": None},
        "chart": CHART_GROUPED_BAR,
        "reason": "两个分类变量的交叉比较：分组条形图展示每个类别组合的计数或比例。",
        "cautions": ["如果用比例而非计数，必须在图注写明分母。"],
    },
    # ---- 关系 ----
    {
        "id": "relation_two_cont",
        "when": {"intent": INTENT_RELATION, "n_continuous": 2, "n_categorical": 0, "max_n": None},
        "chart": CHART_SCATTER,
        "reason": "两个连续变量的关系：散点图是唯一能展示个体点分布、非线性、离群、簇结构的图型。",
        "cautions": [
            "若叠加回归线，必须同时报告拟合方法与样本量；不得只画线不报统计量。",
            "大样本时点会重叠，可用透明度（alpha）或 hexbin 缓解。",
        ],
    },
    {
        "id": "relation_two_cont_by_group",
        "when": {"intent": INTENT_RELATION, "n_continuous": 2, "n_categorical": 1, "max_n": None},
        "chart": CHART_SCATTER,
        "reason": "两个连续变量按分组的关系：散点图分色分组，可看出组间关系差异（如不同斜率）。",
        "cautions": ["分组回归线必须每组单独拟合，不得共用一条总体回归线。"],
    },
    {
        "id": "relation_multi_cont",
        "when": {"intent": INTENT_MATRIX, "n_continuous": 3, "n_categorical": 0, "max_n": None},
        "chart": CHART_PAIRPLOT,
        "reason": "多个连续变量的两两关系：配对散点图矩阵可一次性展示所有变量对的散点与边缘分布。",
        "cautions": ["变量数 >6 时图会过于拥挤，建议改用相关热图或分面。", "需标注相关系数及其方法（Pearson/Spearman）。"],
    },
    {
        "id": "relation_multi_corr",
        "when": {"intent": INTENT_MATRIX, "n_continuous": 5, "n_categorical": 0, "max_n": None},
        "chart": CHART_HEATMAP,
        "reason": "多变量相关结构：相关热图用颜色编码相关系数，比配对散点矩阵更紧凑。",
        "cautions": ["必须在色标上标注相关系数范围与方向；不得用发散色标而不标 0 点位置。"],
    },
    # ---- 构成 ----
    {
        "id": "composition_parts",
        "when": {"intent": INTENT_COMPOSITION, "n_continuous": 0, "n_categorical": 1, "max_n": None},
        "chart": CHART_BAR,
        "reason": "构成比较：条形图（从 0 起）展示各类别的计数或比例。",
        "cautions": [
            "如果各部分之和为 100%，用堆叠条形或饼图；饼图在类别 >5 时难以比较，建议用条形。",
            "条形图的类别排序会影响可读性，建议按值排序而非字母序。",
        ],
    },
    {
        "id": "composition_stacked",
        "when": {"intent": INTENT_COMPOSITION, "n_continuous": 0, "n_categorical": 2, "max_n": None},
        "chart": CHART_STACKED_BAR,
        "reason": "两部分构成（如某大类下各子类占比）：堆叠条形图展示组内构成。",
        "cautions": ["堆叠条形图中间段的比较不直观；若重点是中间段，改用分组条形。"],
    },
    # ---- 趋势 ----
    {
        "id": "trend_time",
        "when": {"intent": INTENT_TREND, "n_continuous": 1, "n_datetime": 1, "max_n": None},
        "chart": CHART_LINE,
        "reason": "时间趋势：折线图展示随时间的连续变化，点按时间排序连线。",
        "cautions": [
            "不得对时间点做平滑或插值而不标注；这会制造虚假的连续变化。",
            "时间轴必须按真实时间间隔缩放，不得等距排列不等间隔时间点。",
        ],
    },
    {
        "id": "trend_time_by_group",
        "when": {"intent": INTENT_TREND, "n_continuous": 1, "n_datetime": 1, "n_categorical": 1, "max_n": None},
        "chart": CHART_LINE,
        "reason": "分组时间趋势：多条折线（分组着色）展示不同组随时间的轨迹。",
        "cautions": ["必须标注每组的样本量随时间是否变化（缺失时间点会造成虚假趋势）。"],
    },
    # ---- 兜底 ----
    {
        "id": "fallback_single_cont",
        "when": {"intent": None, "n_continuous": 1, "n_categorical": 0, "max_n": None},
        "chart": CHART_HIST,
        "reason": "无法判定意图，但只有一个连续变量：直方图是最通用的分布展示。",
        "cautions": ["建议先明确分析意图（分布/比较/关系/构成/趋势）再选图型。"],
    },
    {
        "id": "fallback_two_cont",
        "when": {"intent": None, "n_continuous": 2, "n_categorical": 0, "max_n": None},
        "chart": CHART_SCATTER,
        "reason": "无法判定意图，但有两个连续变量：散点图是最通用的关系展示。",
        "cautions": ["建议先明确分析意图再选图型。"],
    },
    {
        "id": "fallback_cont_cat",
        "when": {"intent": None, "n_continuous": 1, "n_categorical": 1, "max_n": None},
        "chart": CHART_BOX,
        "reason": "无法判定意图，但有一个连续 + 一个分类变量：箱线图是最通用的分组分布展示。",
        "cautions": ["建议先明确分析意图再选图型。"],
    },
    {
        "id": "fallback_cat",
        "when": {"intent": None, "n_continuous": 0, "n_categorical": 1, "max_n": None},
        "chart": CHART_BAR,
        "reason": "无法判定意图，但只有一个分类变量：条形图展示计数或比例。",
        "cautions": ["条形图必须从 0 起。"],
    },
    # ---- 多变量组合（>=2 连续 + >=1 分类）----
    {
        "id": "multi_cont_with_cat_compare",
        "when": {"intent": INTENT_COMPARE, "n_continuous_min": 2, "n_categorical_min": 1, "max_n": None},
        "chart": CHART_BOX,
        "reason": "多连续变量 + 分类变量、意图为组间比较：为每个连续变量各出一张分组箱线图，"
                  "这是最直接、最不误导的组间比较方式。",
        "cautions": [
            "多张图必须共用同一 y 轴范围或明确标注各自范围，否则跨图比较会失真。",
            "每张图必须标注每组 n。",
        ],
    },
    {
        "id": "multi_cont_with_cat_relation",
        "when": {"intent": INTENT_RELATION, "n_continuous_min": 2, "n_categorical_min": 1, "max_n": None},
        "chart": CHART_SCATTER,
        "reason": "多连续变量 + 分类变量、意图为关系：按分类变量分色绘制主要变量对的散点图。",
        "cautions": ["分组回归线必须每组单独拟合，不得共用一条总体回归线。"],
    },
    {
        "id": "multi_cont_with_cat_dist",
        "when": {"intent": INTENT_DIST, "n_continuous_min": 2, "n_categorical_min": 1, "max_n": None},
        "chart": CHART_VIOLIN,
        "reason": "多连续变量 + 分类变量、意图为分布：为每个连续变量各出一张分组小提琴图。",
        "cautions": ["每组 n<20 时密度形状不可靠，建议改用箱线图+散点。"],
        "fallback": CHART_BOX,
    },
    {
        "id": "multi_cont_no_cat",
        "when": {"intent": None, "n_continuous_min": 3, "n_categorical": 0, "max_n": None},
        "chart": CHART_PAIRPLOT,
        "reason": "多个连续变量、无分类变量：配对散点图矩阵展示所有变量对的关系。",
        "cautions": ["变量数 >6 时图会拥挤，建议改用相关热图或分面。"],
    },
    {
        "id": "multi_cont_with_cat_generic",
        "when": {"intent": None, "n_continuous_min": 2, "n_categorical_min": 1, "max_n": None},
        "chart": CHART_BOX,
        "reason": "多连续变量 + 分类变量但意图不明：先出分组箱线图，这是信息损失最小的通用选择。",
        "cautions": ["建议明确分析意图（比较/分布/关系）以选更贴切的图型。"],
    },
    {
        "id": "generic_any",
        "when": {"intent": None, "n_continuous": None, "n_categorical": None, "max_n": None},
        "chart": CHART_HIST,
        "reason": "数据形态无法归入任何已知组合：回退到最通用的分布图。"
                  "请在 figure spec 中显式指定 chart 以获得更贴切的结果。",
        "cautions": ["规则表未能覆盖该数据形态，结果可能不理想。"],
    },
]


def _match(rule: dict, spec: dict) -> bool:
    """判断规则的条件是否与数据规格匹配。

    支持三种比较方式：
      - 精确匹配（如 n_continuous: 1）
      - 上限匹配（max_n: 500）→ 真实 n 必须 <= 上限
      - 下限匹配（n_continuous_min: 2 / n_categorical_min: 1 / n_groups_min: 5）→ 真实值必须 >= 下限
    """
    cond = rule["when"]
    for key, want in cond.items():
        if want is None:
            continue

        if key == "max_n":
            n = spec.get("n")
            if n is None or n > want:
                return False
            continue

        if key.endswith("_min"):
            base = key[:-4]  # 去掉 _min
            actual = spec.get(base)
            if actual is None or actual < want:
                return False
            continue

        actual = spec.get(key)
        if actual != want:
            return False
    return True


def score_rule(rule: dict, spec: dict) -> int:
    """规则匹配优先级：条件越多、越具体，优先级越高。"""
    cond = rule["when"]
    specificity = sum(1 for v in cond.values() if v is not None)
    return specificity


def choose(spec: dict) -> dict:
    """核心决策：按规则表匹配，返回结构化结果。"""
    matched = [r for r in RULES if _match(r, spec)]

    if not matched:
        return {
            "status": "no_rule_matched",
            "chart": CHART_HIST if spec.get("n_continuous", 0) >= 1 else CHART_BAR,
            "reason": f"数据形态未匹配任何规则：{json.dumps(spec, ensure_ascii=False)}。"
                      f"已回退到通用图型。建议明确分析意图。",
            "cautions": ["规则表可能需扩展以覆盖该数据形态。"],
            "spec": spec,
            "alternatives": [],
        }

    # 优先选最具体的（条件数量最多的）；同分时保持规则表顺序
    matched.sort(key=lambda r: -score_rule(r, spec))
    best = matched[0]

    alternatives = []
    for r in matched[1:4]:
        alternatives.append({
            "chart": r["chart"],
            "rule_id": r["id"],
            "why_not_chosen": f"规则 {best['id']} 更具体（匹配 {score_rule(best, spec)} 个条件 vs {score_rule(r, spec)} 个）",
        })

    # 如果推荐图型有条件性的备选（如小提琴图在小样本下换箱线图）
    cautions = list(best.get("cautions") or [])
    fallback = best.get("fallback")
    if fallback:
        cautions.append(f"样本量偏小时建议改用 {fallback}。")

    return {
        "status": "ok",
        "chart": best["chart"],
        "rule_id": best["id"],
        "reason": best["reason"],
        "cautions": cautions,
        "spec": spec,
        "alternatives": alternatives,
    }


# ---------------------------------------------------------------- 数据规格推断

def infer_spec_from_frame(df) -> dict:
    """从 DataFrame 推断数据规格（变量类型计数 + 样本量）。"""
    import pandas as pd  # noqa: F401

    spec = {
        "n": int(len(df)),
        "n_continuous": 0,
        "n_categorical": 0,
        "n_datetime": 0,
        "n_binary": 0,
        "n_groups": None,
        "columns": {},
    }

    for col in df.columns:
        s = df[col]
        nunique = int(s.nunique(dropna=True))
        nonnull = int(s.notna().sum())

        if nonnull == 0:
            spec["columns"][col] = {"type": "empty", "n_unique": 0}
            continue

        if pd.api.types.is_datetime64_any_dtype(s):
            t = "datetime"
        elif pd.api.types.is_bool_dtype(s):
            t = "binary"
        elif pd.api.types.is_numeric_dtype(s):
            if nunique <= 2:
                t = "binary"
            elif nunique <= 12 and (nunique / max(nonnull, 1)) < 0.05:
                t = "categorical"
            else:
                t = "continuous"
        else:
            # 尝试转数值 / 日期
            convert_num = pd.to_numeric(s, errors="coerce")
            if convert_num.notna().mean() > 0.95:
                if nunique <= 2:
                    t = "binary"
                elif nunique <= 12 and (nunique / max(nonnull, 1)) < 0.05:
                    t = "categorical"
                else:
                    t = "continuous"
            else:
                convert_dt = pd.to_datetime(s, errors="coerce", format="mixed")
                if convert_dt.notna().mean() > 0.95:
                    t = "datetime"
                elif nunique / max(nonnull, 1) < 0.001 or nunique == nonnull:
                    t = "id"
                elif nunique <= 30:
                    t = "categorical"
                else:
                    t = "text"

        spec["columns"][col] = {"type": t, "n_unique": nunique, "n_nonnull": nonnull}

        if t == "continuous":
            spec["n_continuous"] += 1
        elif t == "categorical":
            spec["n_categorical"] += 1
        elif t == "datetime":
            spec["n_datetime"] += 1
        elif t == "binary":
            spec["n_binary"] += 1

    # 分组数
    if spec["n_categorical"] >= 1:
        for col, info in spec["columns"].items():
            if info["type"] == "categorical":
                spec["n_groups"] = info["n_unique"]
                spec["group_column"] = col
                break

    return spec


def infer_intent(spec: dict) -> str:
    """从数据规格推断分析意图。"""
    nc = spec.get("n_continuous", 0)
    ncat = spec.get("n_categorical", 0)
    ndt = spec.get("n_datetime", 0)

    if ndt >= 1 and nc >= 1:
        return INTENT_TREND
    if nc >= 2 and ncat == 0:
        return INTENT_MATRIX if nc >= 3 else INTENT_RELATION
    if nc >= 1 and ncat >= 1:
        return INTENT_COMPARE
    if nc == 1 and ncat == 0:
        return INTENT_DIST
    if nc == 0 and ncat >= 1:
        return INTENT_COMPOSITION
    return INTENT_DIST


def main() -> int:
    ap = argparse.ArgumentParser(prog="choose_chart.py", description="图型决策引擎")
    ap.add_argument("--data", help="数据文件（CSV/TSV），用于自动推断规格")
    ap.add_argument("--spec", help="JSON 字符串：直接给定规格")
    ap.add_argument("--intent", choices=[INTENT_DIST, INTENT_COMPARE, INTENT_RELATION,
                                         INTENT_COMPOSITION, INTENT_TREND, INTENT_MATRIX],
                    help="强制指定分析意图（默认自动推断）")
    ap.add_argument("--out", help="输出 JSON 文件路径（默认打印到 stdout）")
    args = ap.parse_args()

    if args.spec:
        spec = json.loads(args.spec)
    elif args.data:
        import pandas as pd
        p = Path(args.data)
        try:
            df = pd.read_csv(p, sep=None, engine="python")
        except Exception:
            df = pd.read_csv(p)
        spec = infer_spec_from_frame(df)
        spec["intent"] = infer_intent(spec)
    else:
        ap.error("必须提供 --data 或 --spec")
        return 2

    if args.intent:
        spec["intent"] = args.intent
    elif "intent" not in spec:
        spec["intent"] = infer_intent(spec)

    result = choose(spec)

    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())