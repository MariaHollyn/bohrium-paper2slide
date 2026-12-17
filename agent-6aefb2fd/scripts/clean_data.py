# -*- coding: utf-8 -*-
"""clean_data.py — 清洗引擎：缺失值、异常值、重复记录、类型/单位转换，每步留痕。

核心原则
--------
* **每步一条记录**：`{step, rule, reason, affected_rows, affected_values, before, after}`，
  写进 `cleaning_log`，并最终落到 `result.json`。
* **默认保守**：缺失值只在缺失率 ≤ 阈值时填补（数值→中位数，分类→众数），
  超过阈值只标记不填补；异常值默认**只标记不删除**（flag），除非策略显式要求 winsorize。
* **不做静默替换**：单位转换、类型强转都记录转换前后样例与失败计数。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

import common
import profile_schema as prof_mod
import stats_compat as sc

# 默认策略（可被 case.json 的 cleaning_policy 覆盖）
DEFAULT_POLICY = {
    "missing_numeric": "median",        # median | mean | drop | none
    "missing_categorical": "mode",      # mode | constant | drop | none
    "missing_threshold": 0.5,           # 缺失率超过该值的列不填补，只标记
    "missing_row_drop_threshold": 0.9,  # 一行缺失比例超过该值时删除整行
    "duplicates": "keep_first",         # keep_first | drop_all | none
    "outliers": "flag",                 # flag | winsorize | drop | none
    "outlier_method": "iqr",            # iqr | mad | zscore
    "outlier_k": 1.5,
    "unit_normalize": True,
    "type_coerce": True,
    "max_outlier_drop_rate": 0.10,      # 删除异常值不得超过该比例，超过则降级为旗标
}

# 单位换算表（只处理同物理量的常见换算；未知单位不猜测）
UNIT_FACTORS = {
    # 压力 / 应力
    "pa": ("Pa", 1.0), "kpa": ("Pa", 1e3), "mpa": ("Pa", 1e6), "gpa": ("Pa", 1e9),
    "psi": ("Pa", 6894.757), "ksi": ("Pa", 6.894757e6), "bar": ("Pa", 1e5),
    # 长度
    "nm": ("m", 1e-9), "um": ("m", 1e-6), "μm": ("m", 1e-6), "mm": ("m", 1e-3),
    "cm": ("m", 1e-2), "m": ("m", 1.0), "km": ("m", 1e3), "in": ("m", 0.0254),
    # 质量
    "ug": ("kg", 1e-9), "μg": ("kg", 1e-9), "mg": ("kg", 1e-6), "g": ("kg", 1e-3),
    "kg": ("kg", 1.0), "t": ("kg", 1e3), "lb": ("kg", 0.4535924),
    # 时间
    "ms": ("s", 1e-3), "s": ("s", 1.0), "sec": ("s", 1.0), "min": ("s", 60.0),
    "h": ("s", 3600.0), "hr": ("s", 3600.0), "day": ("s", 86400.0),
    # 体积
    "ul": ("L", 1e-6), "μl": ("L", 1e-6), "ml": ("L", 1e-3), "l": ("L", 1.0),
    # 浓度
    "mg/l": ("mg/L", 1.0), "g/l": ("mg/L", 1e3), "ug/ml": ("mg/L", 1.0),
    "mol/l": ("mol/L", 1.0), "mmol/l": ("mol/L", 1e-3), "umol/l": ("mol/L", 1e-6),
}
UNIT_ALIASES = {
    "kg/m3": ("kg/m^3", 1.0), "kg/m^3": ("kg/m^3", 1.0), "kgm3": ("kg/m^3", 1.0),
    "g/cm3": ("kg/m^3", 1000.0), "g/cm^3": ("kg/m^3", 1000.0),
    "n/mm2": ("Pa", 1e6), "n/mm^2": ("Pa", 1e6),
    "°c": ("degC", 1.0), "degc": ("degC", 1.0), "c": ("degC", 1.0),
    "k": ("K", 1.0), "kelvin": ("K", 1.0),
    "%": ("%", 1.0), "percent": ("%", 1.0),
}

# 单位换算必须按 **倍率** 做，不能按物理量分组名做。
# MPa / kPa / psi 的物理量分组都是 Pa，但相对基准（Pa）的倍率分别是
# 1e6 / 1e3 / 6894.757；若拿组名当单位标识比较，三者会被当成同一种单位，
# 换算就会被整列跳过，留下 470 倍量纲差的值，均值/中位数/IQR 全部失真。
# 因此下面用「书写形式」计数、用倍率相除换算、用分组判定是否同物理量。

# 书写形式的展示名（仅用于日志可读性，不参与换算）
UNIT_PRETTY = {
    "pa": "Pa", "kpa": "kPa", "mpa": "MPa", "gpa": "GPa", "psi": "psi", "ksi": "ksi", "bar": "bar",
    "nm": "nm", "um": "μm", "μm": "μm", "mm": "mm", "cm": "cm", "m": "m", "km": "km", "in": "in",
    "ug": "μg", "μg": "μg", "mg": "mg", "g": "g", "kg": "kg", "t": "t", "lb": "lb",
    "ms": "ms", "s": "s", "sec": "sec", "min": "min", "h": "h", "hr": "hr", "day": "day",
    "ul": "μL", "μl": "μL", "ml": "mL", "l": "L",
    "mg/l": "mg/L", "g/l": "g/L", "ug/ml": "μg/mL", "mol/l": "mol/L",
    "mmol/l": "mmol/L", "umol/l": "μmol/L",
    "kg/m3": "kg/m^3", "kg/m^3": "kg/m^3", "g/cm3": "g/cm^3", "g/cm^3": "g/cm^3",
    "n/mm2": "N/mm^2", "n/mm^2": "N/mm^2", "°c": "°C", "degc": "°C", "c": "°C",
    "k": "K", "kelvin": "K", "%": "%", "percent": "%",
}

# 混杂单位识别：形如 "35.5 MPa" / "35,5MPa" / "3.2e4 psi"
VALUE_UNIT_RE = re.compile(
    r"^\s*([+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*([A-Za-z%°μµ/^0-9\.\-]{0,12})\s*$")


def _resolve_unit(u: str) -> tuple[str, float, str]:
    """把单位书写形式解析为 (物理量分组, 相对基准的倍率, 展示名)。

    分组相同即可换算；倍率用于 `值 × 源倍率 / 目标倍率`。
    未识别的单位返回 ("", 1.0, "")——不猜测、不硬换。
    """
    key = (u or "").strip().lower().replace(" ", "")
    if not key:
        return "", 1.0, ""
    spec = UNIT_FACTORS.get(key) or UNIT_ALIASES.get(key)
    if not spec:
        return "", 1.0, ""
    group, factor = spec
    return group, float(factor), UNIT_PRETTY.get(key, key)


def _parse_value_with_unit(text) -> tuple[float | None, str]:
    """从字符串里拆出数值和单位，如 '35.5 MPa' → (35.5, 'mpa')。"""
    if text is None:
        return None, ""
    s = str(text).strip().replace("\u2212", "-").replace("\u00a0", " ")
    if not s:
        return None, ""
    m = VALUE_UNIT_RE.match(s)
    if not m:
        return None, ""
    num_txt = m.group(1).replace(",", ".")
    try:
        val = float(num_txt)
    except ValueError:
        return None, ""
    return val, m.group(2).strip()


def _safe_float(v):
    return prof_mod._to_float(v)


# ---------------------------------------------------------------------------
# 单步清洗动作
# ---------------------------------------------------------------------------


def _dist_summary(values: list[float]) -> dict:
    vals = [v for v in values if v is not None and not (isinstance(v, float) and v != v)]
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    mean = sum(s) / len(s)
    return {
        "n": len(s),
        "min": round(s[0], 6), "max": round(s[-1], 6),
        "mean": round(mean, 6),
        "median": round(sc.quantile(s, 0.5), 6),
        "sd": round(math.sqrt(sum((x - mean) ** 2 for x in s) / (len(s) - 1)), 6) if len(s) > 1 else None,
    }


def _expected_unit(column: str, data_dictionary: dict | None) -> tuple[str, float, str]:
    """从数据字典取该列声明的目标单位 → (分组, 倍率, 展示名)。取不到返回空三元组。"""
    if not isinstance(data_dictionary, dict):
        return "", 1.0, ""
    meta = data_dictionary.get(column)
    if not isinstance(meta, dict):
        # 大小写/下划线不敏感兜底匹配
        key = str(column).lower().replace("_", "")
        for k, v in data_dictionary.items():
            if isinstance(v, dict) and str(k).lower().replace("_", "") == key:
                meta = v
                break
    if not isinstance(meta, dict):
        return "", 1.0, ""
    raw = ""
    for field in ("unit", "units", "uom"):
        v = meta.get(field)
        if isinstance(v, str) and v.strip():
            raw = v.strip()
            break
    if not raw:
        return "", 1.0, ""
    return _resolve_unit(raw)


def coerce_types(df, policy: dict, log: list, data_dictionary: dict | None = None) -> tuple[object, list]:
    """类型强转 + 单位归一（一次扫描完成，保证单位信息不被提前丢失）。

    对每个"看起来是数值"的 object 列：
      1. 逐值剥离单位后缀并解析数值；
      2. 按**书写形式**统计出现的单位（mpa / kpa / psi 各算一种），换算时按**倍率**相除，
         绝不按物理量分组名比较——MPa 与 kPa 的物理量分组都是 Pa，但倍率差 1000 倍；
         目标单位优先取数据字典（case.json 的 data_dictionary.<col>.unit）声明，
         其次取出现频次最高的书写形式。字典声明才是"这一列本应是什么单位"的权威来源；
      3. 不同物理量的值（如应力列里混入长度单位）绝不硬换：保留原值并逐条告警；
      4. 无法解析的非空值计为失败并置缺失（绝不静默丢弃）。
    """
    import pandas as pd

    warnings = []
    do_coerce = policy.get("type_coerce", True)
    do_units = policy.get("unit_normalize", True)
    if not do_coerce:
        log.append({"step": "type_coerce", "rule": "policy=disabled", "affected_rows": 0,
                    "affected_values": 0, "detail": "策略关闭，未做类型强转"})
        return df, warnings
    for c in list(df.columns):
        s = df[c]
        typ = prof_mod.infer_type(s)
        if typ["type"] not in ("integer", "float"):
            continue
        if pd.api.types.is_numeric_dtype(s):
            continue
        raw_pairs = []
        failed = 0
        unitless = 0
        # 按“书写形式”计数（mpa / kpa / psi 各算一种），不能按物理量分组计数，
        # 否则 MPa+kPa 会被看成“只有一种单位”而跳过换算。
        units_seen: dict[str, int] = {}
        for v in s.tolist():
            if v is None or (isinstance(v, float) and v != v) or str(v).strip() == "":
                raw_pairs.append((None, ""))
                continue
            val, unit = _parse_value_with_unit(v)
            if val is None:
                val = _safe_float(v)
                unit = ""
            if val is None:
                failed += 1
                raw_pairs.append((None, ""))
                continue
            if unit:
                key = unit.strip().lower().replace(" ", "")
                units_seen[key] = units_seen.get(key, 0) + 1
            else:
                unitless += 1
            raw_pairs.append((val, unit))

        # 目标单位：优先数据字典声明，其次取出现频次最高的书写形式。
        exp_group, exp_factor, exp_display = _expected_unit(str(c), data_dictionary)
        # 每种书写形式各自的分组与倍率（换算按倍率相除，不按分组名比较）
        form_meta: dict[str, tuple[str, float, str, int]] = {}
        for form, cnt in units_seen.items():
            grp, fac, disp = _resolve_unit(form)
            form_meta[form] = (grp, fac, disp or form, cnt)

        target_form, target_group, target_factor, target_display = "", "", 1.0, ""
        if exp_group:
            target_form, target_group, target_factor = "dictionary", exp_group, exp_factor
            target_display = exp_display
        elif form_meta:
            best = max(form_meta.items(), key=lambda kv: kv[1][3])
            target_form = best[0]
            target_group, target_factor, target_display = best[1][0], best[1][1], best[1][2]

        # 判断是否需要换算：
        #   a) 同列存在 ≥2 种书写形式（MPa 与 kPa 都归 Pa 分组，但倍率不同 → 必须换算）；
        #   b) 同列既有裸值又有带单位值，而带单位值不等于目标单位（裸值按目标单位解读）。
        forms_with_value = [f for f, m in form_meta.items() if m[3] > 0]
        need_convert = False
        if do_units and len(forms_with_value) >= 2:
            need_convert = True
        elif do_units and len(forms_with_value) == 1 and unitless and target_factor:
            only_form = forms_with_value[0]
            only_grp, only_fac, only_disp, _ = form_meta[only_form]
            if only_grp != target_group or abs(only_fac - target_factor) > 1e-12:
                need_convert = True
                warnings.append(
                    "列 %r 同时存在无单位裸值（%d 个，按目标单位 %r 解读）与 %r 单位值（%d 个），"
                    "已按目标单位统一换算。" % (c, unitless, target_display, only_disp, form_meta[only_form][3]))
        unit_action = "single_or_none"
        if need_convert:
            unit_action = "converted_to:%s" % target_display
        elif len(forms_with_value) >= 2:
            unit_action = "mixed_but_disabled"
            warnings.append("列 %r 存在多种单位 %s，但 unit_normalize 策略关闭，未换算。" % (c, units_seen))

        parsed, converted, kept_uncomparable = [], 0, 0
        for val, unit in raw_pairs:
            if val is None:
                parsed.append(None)
                continue
            if need_convert and unit:
                grp, fac, disp = _resolve_unit(unit)
                if grp and grp == target_group and fac:
                    parsed.append(val * fac / target_factor)
                    converted += 1
                    continue
                if grp and target_group and grp != target_group:
                    # 不同物理量：绝不硬换，保留原值并逐条告警（不静默）
                    kept_uncomparable += 1
                    warnings.append("列 %r 的值 %r 单位 %r 与目标单位 %r 不是同一物理量，未换算。"
                                    % (c, val, disp or unit, target_display))
            parsed.append(val)
        new_s = pd.Series(parsed, index=df.index, dtype="float64")
        before_nulls = int(s.isna().sum())
        before_stats = _dist_summary([v for v, _ in raw_pairs if v is not None])
        df[c] = new_s
        after_nulls = int(df[c].isna().sum())
        log.append({
            "step": "type_coerce_and_unit",
            "column": str(c),
            "rule": ("解析为数值（剥离单位后缀）" +
                     ("；同列多单位按倍率换算到 %r" % target_display if need_convert else "")),
            "reason": "推断类型=%s，但 pandas dtype=%s" % (typ["type"], s.dtype),
            "affected_rows": int(s.notna().sum()),
            "affected_values": int(new_s.notna().sum()),
            "unit_converted_values": int(converted),
            "unit_action": unit_action,
            "target_unit": target_display or None,
            "target_unit_source": target_form or None,
            "expected_unit_from_dictionary": exp_display or None,
            "unitless_values": int(unitless),
            "uncomparable_values": int(kept_uncomparable),
            "units_seen": units_seen,
            "failed_values": failed,
            "nulls_before": before_nulls,
            "nulls_after": after_nulls,
            "before": before_stats,
            "after": _dist_summary(df[c].dropna().tolist()),
            "sample_before": [str(v) for v in s.dropna().head(3).tolist()],
            "sample_after": [None if v is None else round(float(v), 6) for v in new_s.dropna().head(3).tolist()],
        })
        if failed:
            warnings.append("列 %r 有 %d 个非空值无法解析为数值，已置为缺失（记录在 cleaning_log）。" % (c, failed))
    return df, warnings


def handle_missing(df, policy: dict, log: list) -> tuple[object, list]:
    """缺失值处理：按列策略填补或删除；超阈值列只标记。"""
    import pandas as pd

    warnings = []
    thr = float(policy.get("missing_threshold", 0.5))
    row_thr = float(policy.get("missing_row_drop_threshold", 0.9))
    n_before = len(df)
    # 1) 整行缺失过多 → 删除
    if df.shape[1] > 0:
        row_missing_rate = df.isna().mean(axis=1)
        drop_idx = row_missing_rate[row_missing_rate > row_thr].index
        if len(drop_idx) > 0:
            df = df.drop(index=drop_idx)
            log.append({
                "step": "missing_values", "action": "drop_rows",
                "rule": "删除缺失比例 > %.0f%% 的整行" % (row_thr * 100),
                "reason": "这些行几乎无有效信息，保留会污染统计",
                "affected_rows": int(len(drop_idx)), "affected_values": int(
                    row_missing_rate[row_missing_rate > row_thr].sum() * df.shape[1]) if df.shape[1] else 0,
                "rows_before": n_before, "rows_after": int(len(df)),
            })
            warnings.append("删除了 %d 行缺失比例超过 %.0f%% 的记录（已记录行索引）。" % (len(drop_idx), row_thr * 100))
    # 2) 逐列处理
    for c in list(df.columns):
        s = df[c]
        n_miss = int(s.isna().sum())
        if n_miss == 0:
            continue
        rate = n_miss / max(1, len(s))
        is_num = pd.api.types.is_numeric_dtype(s)
        typ = prof_mod.infer_type(s)
        strategy = policy.get("missing_numeric" if is_num else "missing_categorical", "median")
        if rate > thr:
            log.append({
                "step": "missing_values", "column": str(c), "action": "flag_only",
                "rule": "缺失率 %.1f%% > 阈值 %.0f%%，不填补" % (rate * 100, thr * 100),
                "reason": "高缺失列填补会引入严重偏差；保留缺失并在分析中按列排除",
                "affected_rows": 0, "affected_values": 0, "missing_rate": round(rate, 6),
            })
            warnings.append("列 %r 缺失率 %.1f%% 超过阈值，未填补（分析时按可用样本处理）。" % (c, rate * 100))
            continue
        fill_value = None
        if strategy in ("none", "drop", "flag"):
            log.append({"step": "missing_values", "column": str(c), "action": "flag_only",
                        "rule": "policy=%s，不填补" % strategy,
                        "reason": "策略要求保留缺失", "affected_rows": 0, "affected_values": 0,
                        "missing_rate": round(rate, 6)})
            continue
        if is_num:
            vals = s.dropna().astype(float)
            if len(vals) == 0:
                continue
            if strategy == "mean":
                fill_value = float(vals.mean())
            else:
                fill_value = float(vals.median())
                strategy = "median"
        else:
            modes = s.dropna().astype(str).value_counts()
            if len(modes) == 0:
                continue
            if len(modes) > 1 and modes.iloc[0] == modes.iloc[1]:
                # 众数并列：不做任意选择
                log.append({"step": "missing_values", "column": str(c), "action": "flag_only",
                            "rule": "众数并列（%r 与 %r 同频），无法唯一确定" % (modes.index[0], modes.index[1]),
                            "reason": "避免任意选择引入偏差", "affected_rows": 0, "affected_values": 0,
                            "missing_rate": round(rate, 6)})
                warnings.append("列 %r 众数并列，未填补。" % c)
                continue
            fill_value = str(modes.index[0])
            strategy = "mode"
        before = _dist_summary(s.dropna().tolist()) if is_num else {
            "n": int(s.notna().sum()), "top": str(s.dropna().astype(str).value_counts().head(1).to_dict())}
        df[c] = s.fillna(fill_value)
        after = _dist_summary(df[c].dropna().tolist()) if is_num else {
            "n": int(df[c].notna().sum()), "top": str(df[c].dropna().astype(str).value_counts().head(1).to_dict())}
        log.append({
            "step": "missing_values", "column": str(c), "action": "fill",
            "rule": ("数值列以%s填补" % ("中位数" if strategy == "median" else "均值")) if is_num
                    else "分类列以众数填补",
            "reason": "缺失率 %.1f%% <= 阈值 %.0f%%，填补成本低于丢弃信息" % (rate * 100, thr * 100),
            "fill_value": round(fill_value, 8) if isinstance(fill_value, float) else fill_value,
            "affected_rows": int(n_miss), "affected_values": int(n_miss),
            "missing_rate": round(rate, 6), "before": before, "after": after,
        })
    return df, warnings


def handle_duplicates(df, policy: dict, log: list) -> tuple[object, list]:
    """重复记录处理：完全重复行去重；不做模糊匹配（避免误删）。"""
    warnings = []
    mode = policy.get("duplicates", "keep_first")
    n_before = len(df)
    dup_mask = df.duplicated(keep="first")
    n_dup = int(dup_mask.sum())
    if n_dup == 0:
        log.append({"step": "duplicates", "rule": "完全重复行判定（所有列相同）",
                    "reason": "检查是否有完全重复记录", "found": 0,
                    "affected_rows": 0, "affected_values": 0,
                    "rows_before": n_before, "rows_after": n_before})
        return df, warnings
    if mode == "none":
        log.append({"step": "duplicates", "rule": "policy=none", "reason": "策略关闭",
                    "found": n_dup, "affected_rows": 0, "affected_values": 0,
                    "rows_before": n_before, "rows_after": n_before})
        return df, warnings
    if mode == "drop_all":
        df = df.drop_duplicates(keep=False)
        action = "删除所有参与重复的行"
    else:
        df = df.drop_duplicates(keep="first")
        action = "保留首次出现，删除后续重复"
    log.append({
        "step": "duplicates", "action": action,
        "rule": "以全部列作为判定键（完全重复）",
        "reason": "完全重复记录通常是录入/导出重复，重复计入会放大样本量",
        "found": n_dup, "affected_rows": n_dup, "affected_values": n_dup * max(1, int(df.shape[1])),
        "rows_before": n_before, "rows_after": int(len(df)),
        "example_kept": df.head(2).to_dict("records") if mode != "drop_all" else [],
    })
    warnings.append("发现 %d 条完全重复记录，已按 %s 处理。" % (n_dup, mode))
    return df, warnings


def handle_outliers(df, policy: dict, log: list) -> tuple[object, list]:
    """异常值：默认只做旗标（新增 `_flag` 列），winsorize 时记录截断前后分位数。"""
    import pandas as pd

    warnings = []
    mode = policy.get("outliers", "flag")
    method = policy.get("outlier_method", "iqr")
    k = float(policy.get("outlier_k", 1.5))
    max_drop = float(policy.get("max_outlier_drop_rate", 0.10))
    if mode == "none":
        log.append({"step": "outliers", "rule": "policy=none", "reason": "策略关闭",
                    "affected_rows": 0, "affected_values": 0})
        return df, warnings
    total_rows_before = len(df)
    flagged_total = 0
    for c in list(df.columns):  # 快照列名：flag 模式会新增列，不能边遍历边改
        if not pd.api.types.is_numeric_dtype(df[c]):
            continue
        vals = df[c].dropna().astype(float)
        if len(vals) < 8:
            continue
        if method == "zscore":
            mean, sd = float(vals.mean()), float(vals.std(ddof=1))
            if sd == 0:
                continue
            mask = (vals - mean).abs() / sd > k if k > 1 else (vals - mean).abs() / sd > 3.0
            lower, upper = mean - k * sd, mean + k * sd
        elif method == "mad":
            med = float(vals.median())
            mad = float((vals - med).abs().median())
            if mad == 0:
                continue
            mask = ((vals - med).abs() / (1.4826 * mad)) > 3.5
            lower, upper = med - 3.5 * 1.4826 * mad, med + 3.5 * 1.4826 * mad
        else:
            q1, q3 = float(vals.quantile(0.25)), float(vals.quantile(0.75))
            iqr = q3 - q1
            if iqr == 0:
                continue
            lower, upper = q1 - k * iqr, q3 + k * iqr
            mask = (vals < lower) | (vals > upper)
        n_out = int(mask.sum())
        if n_out == 0:
            continue
        flagged_total += n_out
        col_idx = mask[mask].index
        if mode == "winsorize":
            before = _dist_summary(vals.tolist())
            df.loc[col_idx, c] = vals.clip(lower=lower, upper=upper)
            after = _dist_summary(df[c].dropna().tolist())
            log.append({
                "step": "outliers", "column": str(c), "action": "winsorize",
                "rule": "%s 判据（k=%s），截断到 [%.6g, %.6g]" % (method, k, lower, upper),
                "reason": "异常值会强烈影响均值与方差；按策略做缩尾而非删除以保留样本量",
                "affected_rows": n_out, "affected_values": n_out,
                "before": before, "after": after,
            })
        elif mode == "drop":
            rate = n_out / max(1, len(df))
            if rate > max_drop:
                df["__outlier_flag_%s" % c] = False
                df.loc[col_idx, "__outlier_flag_%s" % c] = True
                log.append({
                    "step": "outliers", "column": str(c), "action": "flag_only_fallback",
                    "rule": "%s 判据命中 %d 行（%.1f%%）超过允许删除上限 %.0f%%，降级为旗标" %
                            (method, n_out, rate * 100, max_drop * 100),
                    "reason": "批量删除会显著改变样本构成，降级为旗标更安全",
                    "affected_rows": n_out, "affected_values": n_out,
                })
                warnings.append("列 %r 异常比例 %.1f%% 超过删除上限，已降级为旗标。" % (c, rate * 100))
            else:
                df = df.drop(index=col_idx)
                log.append({
                    "step": "outliers", "column": str(c), "action": "drop_rows",
                    "rule": "%s 判据（k=%s）" % (method, k),
                    "reason": "策略要求删除异常值",
                    "affected_rows": n_out, "affected_values": n_out,
                    "rows_before": total_rows_before, "rows_after": int(len(df)),
                })
        else:  # flag
            flag_col = "%s__outlier_flag" % c
            df[flag_col] = False
            df.loc[col_idx, flag_col] = True
            log.append({
                "step": "outliers", "column": str(c), "action": "flag",
                "rule": "%s 判据（k=%s），接受区间 [%.6g, %.6g]" % (method, k, lower, upper),
                "reason": "默认只标记不删除：异常值可能是真实极端样本，删除会引入选择偏差",
                "affected_rows": n_out, "affected_values": n_out,
                "flag_column": flag_col,
            })
    if flagged_total and mode == "flag":
        warnings.append("共标记 %d 个异常候选（未删除，见各列 __outlier_flag）。" % flagged_total)
    return df, warnings


def apply_policy_from_case(spec: dict) -> tuple[dict, list]:
    """从 case.json 读取 cleaning_policy（若有），与默认策略合并并记录来源。"""
    policy = dict(DEFAULT_POLICY)
    notes = []
    raw = spec.get("raw") or {}
    found = None
    if isinstance(raw, dict):
        for k in ("cleaning_policy", "cleaningPolicy", "cleaning", "preprocessing", "policy"):
            for kk in raw:
                if str(kk).lower().replace("_", "") == k.lower().replace("_", ""):
                    found = raw[kk]
                    break
            if found is not None:
                break
    if isinstance(found, dict):
        applied = {}
        for k, v in found.items():
            key = str(k)
            if key in policy:
                try:
                    if isinstance(policy[key], float):
                        policy[key] = float(v)
                    elif isinstance(policy[key], bool):
                        policy[key] = bool(v)
                    else:
                        policy[key] = v
                    applied[key] = v
                except (TypeError, ValueError):
                    notes.append("cleaning_policy.%s 值 %r 无法应用，已忽略。" % (key, v))
            else:
                policy[key] = v
                applied[key] = v
        notes.append("已应用 case.json 的 cleaning_policy：%s" % applied)
    else:
        notes.append("case.json 未提供 cleaning_policy，使用默认保守策略。")
    return policy, notes


def clean(df, profile: dict, policy: dict, data_dictionary: dict | None = None) -> tuple[object, dict]:
    """执行完整清洗链，返回 (cleaned_df, report)。"""
    import pandas as pd

    log: list[dict] = []
    warnings: list[str] = []
    steps = []
    rows0, cols0 = int(df.shape[0]), int(df.shape[1])
    missing0 = int(df.isna().sum().sum())

    # step 0: 空白字符串 → 缺失
    # 导入阶段为了保留"N/A"/"—"/"约 41" 这类原始写法，故意关闭了 pandas 的自动 NA
    # 识别（keep_default_na=False），于是真正的空单元格会以 "" 进入清洗链。
    # 若不先归一，df.isna() 看不到它们：尾部整行空白不会被删，随后还会被中位数
    # 填补成一条全假记录，凭空生成一个 1 行的空分组，污染所有描述统计与组间检验。
    blank_mask = df.apply(
        lambda s: s.map(lambda v: isinstance(v, str) and v.strip() == ""))
    n_blank = int(blank_mask.to_numpy().sum())
    if n_blank:
        df = df.mask(blank_mask)
        log.append({"step": "blank_to_missing",
                    "rule": "空白单元格（含纯空格）视为缺失",
                    "reason": "导入阶段保留原始文本，空字符串不是有效观测；不归一会污染后续缺失与统计",
                    "affected_rows": int(blank_mask.any(axis=1).sum()),
                    "affected_values": n_blank,
                    "nulls_before": missing0, "nulls_after": int(df.isna().sum().sum())})
        steps.append({"name": "blank_to_missing", "rows": int(df.shape[0]),
                      "cols": int(df.shape[1]), "blank_cells": n_blank})

    # step 1: 剔除全空列 / 全空行（先做，避免后续统计被无效维度污染）
    empty_cols = [c for c in df.columns if df[c].isna().all()]
    if empty_cols:
        df = df.drop(columns=empty_cols)
        log.append({"step": "drop_empty_columns", "columns": empty_cols,
                    "rule": "整列为空 → 删除", "reason": "全空列不承载任何信息",
                    "affected_rows": 0, "affected_values": 0,
                    "cols_before": cols0, "cols_after": int(df.shape[1])})
        warnings.append("删除 %d 个全空列：%s" % (len(empty_cols), empty_cols))
    if df.shape[0] > 0 and df.shape[1] > 0:
        empty_rows = df.isna().all(axis=1)
        if empty_rows.any():
            n = int(empty_rows.sum())
            df = df[~empty_rows]
            log.append({"step": "drop_empty_rows", "rule": "整行为空 → 删除",
                        "reason": "空行通常来自导出尾部空记录",
                        "affected_rows": n, "affected_values": n * int(df.shape[1]),
                        "rows_before": rows0, "rows_after": int(df.shape[0])})
            warnings.append("删除 %d 个全空行。" % n)

    steps.append({"name": "drop_empty", "rows": int(df.shape[0]), "cols": int(df.shape[1])})

    # step 2: 类型强转 + 单位归一（一次扫描完成，先转数值，缺失处理才能用中位数）
    df, w = coerce_types(df, policy, log, data_dictionary)
    warnings.extend(w)
    steps.append({"name": "coerce_and_units", "rows": int(df.shape[0]), "cols": int(df.shape[1])})

    # step 3: 缺失值
    df, w = handle_missing(df, policy, log)
    warnings.extend(w)
    steps.append({"name": "missing", "rows": int(df.shape[0]), "cols": int(df.shape[1]),
                  "missing_cells": int(df.isna().sum().sum())})

    # step 4: 重复
    df, w = handle_duplicates(df, policy, log)
    warnings.extend(w)
    steps.append({"name": "duplicates", "rows": int(df.shape[0]), "cols": int(df.shape[1])})

    # step 5: 异常值
    df, w = handle_outliers(df, policy, log)
    warnings.extend(w)
    steps.append({"name": "outliers", "rows": int(df.shape[0]), "cols": int(df.shape[1])})

    # step 6: 常量列（记录，不删除——可能是有意义的对照信息）
    const_cols = []
    for c in df.columns:
        if df[c].nunique(dropna=True) <= 1 and df[c].notna().any():
            const_cols.append(str(c))
    if const_cols:
        log.append({"step": "constant_columns", "action": "flag",
                    "columns": const_cols, "rule": "唯一值≤1 的列登记为常量列",
                    "reason": "常量列无法用于组间比较，但保留以维持数据完整性",
                    "affected_rows": 0, "affected_values": 0})
        warnings.append("常量列：%s（不参与推断统计）" % const_cols)

    rows1, cols1 = int(df.shape[0]), int(df.shape[1])
    report = {
        "rows_before": rows0, "rows_after": rows1, "cols_before": cols0, "cols_after": cols1,
        "rows_removed": rows0 - rows1,
        "rows_removed_pct": round((rows0 - rows1) / rows0 * 100, 4) if rows0 else 0.0,
        "missing_cells_before": missing0,
        "missing_cells_after": int(df.isna().sum().sum()),
        "steps": steps,
        "cleaning_log": log,
        "warnings": warnings,
        "constant_columns": const_cols,
    }
    return df, report


def run(load_payload: dict, frames: dict, out_dir: str, work_dir: str = "") -> dict:
    work = common.resolve_work(out_dir, work_dir)
    primary = load_payload.get("primary_table", "")
    df = frames.get(primary)
    result = {"stage": "clean", "status": "ok", "primary_table": primary,
              "cleaning_log": [], "warnings": [], "uncertainty": [], "notes": []}
    if df is None or df.shape[0] == 0:
        result["status"] = "failed"
        result["uncertainty"].append("清洗失败/跳过：主表为空或不存在（rows=%s）。" %
                                     (None if df is None else df.shape[0]))
        common.safe_write_json(os.path.join(work, "03_clean.json"), result)
        return result
    policy, pnotes = apply_policy_from_case({"raw": load_payload.get("raw_case", {})})
    result["notes"].extend(pnotes)
    result["policy"] = policy
    raw_case = load_payload.get("raw_case") or {}
    data_dictionary = raw_case.get("data_dictionary") if isinstance(raw_case, dict) else None

    # 读取画像（若上游已生成）
    prof_path = os.path.join(work, "02_profile.json")
    profile = {}
    if os.path.isfile(prof_path):
        profile, _ = common.read_json(prof_path)
        profile = profile or {}
    try:
        cleaned, report = clean(df.copy(), profile, policy, data_dictionary)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"
        result["uncertainty"].append("清洗过程异常：%s（原始表未改动，保留在 01_load.json 记录的源文件中）" % exc)
        common.safe_write_json(os.path.join(work, "03_clean.json"), result)
        return result

    result.update(report)
    result["uncertainty"].extend(report["warnings"])
    if report["rows_removed"] > 0:
        result["change_log"] = ["清洗删除 %d 行（%.2f%%）：%s" % (
            report["rows_removed"], report["rows_removed_pct"],
            "；".join(sorted({e.get("step", "") for e in report["cleaning_log"] if e.get("affected_rows", 0)})))]
    # 保存清洗后数据与日志
    ok_csv, msg = common.safe_write_csv(os.path.join(work, "cleaned_data.csv"), cleaned)
    if not ok_csv:
        result["uncertainty"].append("清洗后数据 CSV 写入失败：%s" % msg)
    result["cleaned_path"] = os.path.join(work, "cleaned_data.csv")
    result["cleaned_sha256"] = common.sha256_file(result["cleaned_path"])
    ok, msg = common.safe_write_json(os.path.join(work, "03_clean.json"), result)
    if not ok:
        result["uncertainty"].append("03_clean.json 写入失败：%s" % msg)
    common.log("clean_done", stage="clean", status=result["status"],
               rows_before=report["rows_before"], rows_after=report["rows_after"],
               steps=len(report["cleaning_log"]))
    return {"report": result, "frames": {**frames, primary: cleaned}, "cleaned": cleaned, "work_dir": work}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="清洗数据：缺失值/异常值/重复/类型单位，逐步留痕")
    common.add_common_args(parser)
    args = parser.parse_args(argv)
    common.init_log(args.out, "clean_data")
    try:
        import load_data

        loaded = load_data.run(args.case, args.out, args.work, task_path=args.task)
        loaded["report"]["raw_case"] = loaded["spec"].get("raw", {})
        res = run(loaded["report"], loaded["frames"], args.out, args.work)
    except Exception as exc:  # noqa: BLE001
        common.log("clean_fatal", level="error", detail=str(exc))
        print(json.dumps(common.summarize_exit("clean", "failed", {"error": str(exc)}), ensure_ascii=False))
        return 2
    rep = res["report"]
    print(json.dumps(common.summarize_exit("clean", rep["status"], {
        "rows_before": rep.get("rows_before"), "rows_after": rep.get("rows_after"),
        # 原来这里叫 cleaning_steps 但数的是日志条数(11)，与"6 条操作"混淆；
        # 分开报，名字与含义一致。
        "n_operations": len(rep.get("steps") or []),
        "n_log_entries": len(rep.get("cleaning_log", [])),
        "cleaned_path": rep.get("cleaned_path"),
    }), ensure_ascii=False))
    return 0 if rep["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
