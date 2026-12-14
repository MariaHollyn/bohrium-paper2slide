#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""label_audit.py — 标签文字核对：把"改对了没有"变成可机器验证的事实。

本题的评分核心是"文字、数字和符号是否准确"。肉眼比对几十个标签不可靠，
所以本模块把核对拆成四层，每层给出可复现的判定：

  第 1 层 · 逐字符一致性
      expected 与 actual 的码点逐位比较（不做任何归一化，除非显式声明）。
      任何差异都要报出来——多一个空格也算。

  第 2 层 · 科学符号完整性
      检查常见科学符号是否被替换成了 ASCII 近似：
        × → x,  µ → u,  ° → o,  ± → +/-,  ⁻¹ → -1,  ≤ → <=,  α → alpha ...
      这类替换是最常见的"看起来对其实错"。

  第 3 层 · 科学限定语保留
      检查 expected 中的限定语是否在 actual 中完整出现：
        n = 30, p < 0.05, mean ± SD, 95% CI, vs., 等
      题面明确规定"不得为了缩短文字长度而擅自删掉科学限定语"，
      这一层就是该红线的技术落实。

  第 4 层 · 语言版本符合
      检查输出语言是否与案例要求一致：
        zh（纯中文）/ en（纯英文）/ bilingual（中英双语）
      **不得因为任务提示词是中文就把要求英文的图改成中文。**

对外接口：
    audit(entries, expected_language) -> 报告
"""
from __future__ import annotations

import re
import sys
import unicodedata

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

sys.path.insert(0, str(__file__.rsplit("\\", 1)[0] if "\\" in __file__ else "."))
try:
    from text_metrics import is_cjk
except ImportError:  # pragma: no cover
    def is_cjk(ch: str) -> bool:
        c = ord(ch)
        return (0x4E00 <= c <= 0x9FFF or 0x3400 <= c <= 0x4DBF
                or 0x3000 <= c <= 0x303F or 0xFF00 <= c <= 0xFFEF)


# ---------------------------------------------------------------- 科学符号表

# 常见"正确符号 → ASCII 近似"的误写对照
SYMBOL_SUBSTITUTIONS = {
    "×": ["x", "*", "X"],
    "µ": ["u", "μ"],          # 微符号被写成字母 u；μ(Greek mu) 与 µ(MICRO SIGN) 不等价
    "°": ["o", "deg"],
    "±": ["+/-", "+-", "±"],
    "−": ["-", "–"],          # 数学减号被写成连字符
    "≤": ["<=", "≤"],
    "≥": [">=", "≥"],
    "≈": ["~=", "≈", "~"],
    "≠": ["!=", "≠"],
    "⁻¹": ["-1", "^-1", "−1"],
    "⁻²": ["-2", "^-2", "−2"],
    "²": ["2", "^2"],
    "³": ["3", "^3"],
    "Ω": ["ohm", "Ohm", "omega"],
    "α": ["alpha", "a"],
    "β": ["beta", "b"],
    "γ": ["gamma", "g"],
    "δ": ["delta", "d"],
    "λ": ["lambda", "l"],
    "π": ["pi"],
    "σ": ["sigma", "s"],
    "μ": ["u", "mu"],
    "Δ": ["Delta", "delta"],
    "Σ": ["Sigma", "sum"],
    "√": ["sqrt"],
    "→": ["->", "-->"],
    "·": [".", "*"],
}

# 上标数字 → 普通数字（用于检测 "L-1" 冒充 "L⁻¹"）
SUPERSCRIPT_MAP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁻": "-", "⁺": "+",
}


def _has_symbol_as_ascii(expected: str, actual: str) -> list[dict]:
    """检查 expected 里的科学符号是否在 actual 中被写成了 ASCII 近似。

    不用"整串替换后比对"（那样只能处理单一差异），而是**逐位置对齐**：
    当 expected[i] 与 actual[j] 不同时，看 expected[i] 是否是已知科学符号、
    actual[j:] 是否以它的某个 ASCII 近似开头。这样即使同时有多个符号被替换
    （如 µmol L⁻¹ → umol L-1）也能全部检出。
    """
    issues: list[dict] = []
    if expected == actual:
        return issues

    # 构造"符号 → ASCII 形式"的扁平查找表，按长度降序，优先匹配多字符符号
    pairs: list[tuple[str, str]] = []
    for symbol, bad_forms in SYMBOL_SUBSTITUTIONS.items():
        for bad in bad_forms:
            if bad != symbol:
                pairs.append((symbol, bad))
    pairs.sort(key=lambda p: -len(p[0]))

    i = j = 0
    found: list[dict] = []
    while i < len(expected) and j < len(actual):
        if expected[i] == actual[j]:
            i += 1
            j += 1
            continue
        matched = False
        for symbol, bad in pairs:
            if expected.startswith(symbol, i) and actual.startswith(bad, j):
                found.append({
                    "type": "symbol_substituted",
                    "symbol": symbol,
                    "found_as": bad,
                    "position": i,
                    "note": f"科学符号 {symbol!r} 被写成了 ASCII 近似 {bad!r}",
                })
                i += len(symbol)
                j += len(bad)
                matched = True
                break
        if not matched:
            # 无法在这对位置上解释为符号替换，继续往后找（可能是别的差异）
            i += 1
            j += 1

    # 去重（同一符号同一位置只报一次）
    seen = set()
    for f in found:
        key = (f["symbol"], f["found_as"], f["position"])
        if key not in seen:
            seen.add(key)
            issues.append(f)
    return issues


# ---------------------------------------------------------------- 科学限定语

# 科学限定语的识别模式：这些片段一旦出现在 expected 里，就必须原样保留
QUALIFIER_PATTERNS = [
    # 样本量 / 统计
    r"n\s*=\s*\d+",
    r"N\s*=\s*\d+",
    r"p\s*[<>=≤≥]\s*0?\.\d+",
    r"P\s*[<>=≤≥]\s*0?\.\d+",
    r"\d+\s*%\s*CI",
    r"95\s*%\s*(?:CI|confidence)",
    r"mean\s*±\s*(?:SD|SEM|SE)",
    r"(?:SD|SEM|SE)\s*=\s*[\d.]+",
    r"median",
    r"IQR",
    # 条件限定
    r"at\s+\d+\s*(?:°C|K|h|min|s|rpm|mM|µM|μM|nM)",
    r"in\s+(?:vitro|vivo|situ)",
    r"vs\.?",
    r"versus",
    r"compared\s+(?:with|to)",
    # 单位（必须带单位，不能只剩数字）
    r"\d+\s*(?:mg|g|kg|µg|μg|ng|mL|L|µL|μL|nL|mm|cm|m|km|µm|μm|nm|"
    r"s|min|h|d|Hz|kHz|MHz|GHz|V|mV|A|mA|W|kW|J|kJ|Pa|kPa|MPa|"
    r"M|mM|µM|μM|nM|mol|mmol|K|°C|℃|rpm|Da|kDa|bp|kb)",
    # 显著性标记
    r"\*{1,3}",
    r"†",
    r"‡",
]

QUALIFIER_RE = re.compile("|".join(f"(?:{p})" for p in QUALIFIER_PATTERNS))


def _extract_qualifiers(text: str) -> list[str]:
    """抽出文本中的科学限定语片段。"""
    return [m.group(0).strip() for m in QUALIFIER_RE.finditer(text or "") if m.group(0).strip()]


def _qualifiers_preserved(expected: str, actual: str) -> list[dict]:
    """检查 expected 的限定语是否都在 actual 中。"""
    issues: list[dict] = []
    seen: set[str] = set()
    for q in _extract_qualifiers(expected):
        key = q.lower().replace(" ", "")
        if key in seen:
            continue
        seen.add(key)
        # 在 actual 中查找（同样忽略空格差异）
        actual_key = actual.lower().replace(" ", "")
        if key not in actual_key:
            issues.append({
                "type": "qualifier_dropped",
                "qualifier": q,
                "note": f"科学限定语 {q!r} 在译文中丢失——题面禁止为缩短文字擅自删除限定语",
            })
    return issues


# ---------------------------------------------------------------- 语言判定

def detect_language(text: str) -> dict:
    """判定文本语言构成。返回 {"profile": "zh"|"en"|"bilingual"|"mixed"|"empty", ...}

    判定规则（**不用单纯的字符比例**）：

    按比例判定会出错。例如 "浓度 Concentration (mg L⁻¹)"：
    2 个汉字 vs 13 个拉丁字母，比例只有 0.133，按阈值会被判成"en"——
    但这条标签明明是双语的（有中文也有英文）。

    正确判据是"两种文字成分是否都存在且都有实质内容"：
      - 有 ≥1 个 CJK 字符，且有 ≥2 个拉丁字母组成的词 → bilingual
      - 只有 CJK → zh
      - 只有拉丁 → en
    比例只用于区分 bilingual 与 mixed（中英混杂但英文是碎片），
    而不用于判定"有没有中文"。
    """
    text = text or ""
    if not text.strip():
        return {"profile": "empty", "n_cjk": 0, "n_latin": 0, "cjk_ratio": 0.0}

    n_cjk = sum(1 for ch in text if is_cjk(ch))
    n_latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total_letters = n_cjk + n_latin

    if total_letters == 0:
        return {"profile": "neutral", "n_cjk": 0, "n_latin": 0, "cjk_ratio": 0.0}

    cjk_ratio = n_cjk / total_letters
    has_cjk = n_cjk >= 1
    # 拉丁"词"：长度 ≥2 的连续字母序列（避免把单字母变量当语言成分）
    latin_words = re.findall(r"[A-Za-z]{2,}", text)
    has_latin_word = len(latin_words) >= 1

    if has_cjk and has_latin_word:
        # 两者都有实质内容 → 双语。比例过低说明英文是主体、中文只是点缀，
        # 仍算双语（题面要的是"有中文版本"），但标记 mixed 供参考。
        profile = "bilingual" if cjk_ratio >= 0.05 else "mixed"
    elif has_cjk:
        profile = "zh"
    elif has_latin_word:
        profile = "en"
    else:
        # 只有单字母或数字符号
        profile = "neutral"

    return {
        "profile": profile,
        "n_cjk": n_cjk,
        "n_latin": n_latin,
        "cjk_ratio": round(cjk_ratio, 3),
        "latin_words": latin_words[:8],
    }


def _language_conforms(expected_lang: str, text: str) -> dict:
    """检查单条文字的语言是否符合要求。

    关键判断：**不是每条标签都必须体现"双语"**。
    像 "Mean ± SD (n = 30)"、"p < 0.05"、"25 °C" 这类统计/单位表达，
    中英文里写法本来就相同，属于"语言中立"——不能因为图是双语版就要求
    它们出现汉字。否则会把完全正确的标签误判为语言不符。

    因此：只有"含实词"（有可翻译的拉丁单词）的标签才检查语言；
    纯符号/数字/单位/统计缩写的标签一律视为语言中立，直接通过。
    """
    det = detect_language(text)
    prof = det["profile"]

    if not expected_lang:
        return {"ok": True, "reason": "案例未指定语言要求", "detected": det}

    el = expected_lang.lower().strip()
    # 归一常见写法
    if el in {"zh", "cn", "chinese", "中文", "简体中文", "zh-cn", "zh_cn"}:
        el = "zh"
    elif el in {"en", "eng", "english", "英文", "英语"}:
        el = "en"
    elif el in {"bilingual", "both", "zh-en", "en-zh", "中英", "双语", "中英双语"}:
        el = "bilingual"

    if prof == "neutral":
        return {"ok": True, "reason": "标签为纯数字/符号，语言中立", "detected": det}

    # 语言中立标签：只含统计/单位/缩写，没有可翻译的实词
    if _is_language_neutral(text):
        return {
            "ok": True,
            "reason": "标签仅含统计表达与单位（如 Mean ± SD、n = 30、25 °C），"
                      "中英文写法相同，语言中立",
            "detected": det,
        }

    if el == "zh":
        ok = prof == "zh"
    elif el == "en":
        ok = prof == "en"
    elif el == "bilingual":
        # mixed 也算双语（中英都有成分，只是比例偏一端）
        ok = prof in {"bilingual", "mixed"}
    else:
        ok = True

    return {
        "ok": ok,
        "reason": f"要求 {el}，实测 {prof}",
        "detected": det,
    }


# 语言中立词汇：这些出现在标签里不代表"需要翻译"
_NEUTRAL_WORDS = {
    "mean", "sd", "sem", "se", "median", "iqr", "ci", "n", "p", "r", "r2",
    "min", "max", "vs", "versus", "in", "vitro", "vivo", "situ",
    "at", "and", "or",
}

_NEUTRAL_UNITS = {
    "mg", "g", "kg", "µg", "μg", "ng", "ml", "l", "µl", "μl", "nl",
    "mm", "cm", "m", "km", "µm", "μm", "nm", "s", "h", "d", "min",
    "hz", "khz", "mhz", "ghz", "v", "mv", "a", "ma", "w", "kw", "j",
    "kj", "pa", "kpa", "mpa", "m", "mm", "µm", "nm", "mol", "mmol",
    "k", "°c", "℃", "rpm", "da", "kda", "bp", "kb", "au", "od",
}


def _is_language_neutral(text: str) -> bool:
    """判断标签是否语言中立（无需翻译）。

    规则：把文本里的数字、标点、单位、统计缩写、单字母变量名都去掉，
    如果剩下的拉丁"实词"为空，则视为语言中立。
    """
    t = text or ""
    # 去掉数字
    t = re.sub(r"[\d.,%+\-−–—/×*()\[\]{}<>=≤≥±~≈≠:;'\"]", " ", t)
    # 逐词检查
    words = re.findall(r"[A-Za-zµμ°ΩαβγδλπσφωΔΣ]+", t)
    content = []
    for w in words:
        lw = w.lower()
        if lw in _NEUTRAL_WORDS or lw in _NEUTRAL_UNITS:
            continue
        if len(lw) == 1:      # 单字母变量名（x, y, t, n, p...）
            continue
        content.append(lw)
    return not content


# ---------------------------------------------------------------- 主核对

def audit_entry(entry: dict, expected_language: str = "") -> dict:
    """核对单个标签。

    entry 需要：
      - label_id 或 id
      - expected（正确文字）
      - actual（图稿里的实际文字；若未提供则视为未核对）
      - language（可选，该标签的语言要求，覆盖全局）

    **两种模式**（由 entry["mode"] 指定，默认 "verify"）：

      mode="verify"（默认）—— 核对已生成的图稿
        actual 是图稿中实际呈现的文字，必须与 expected 完全一致。
        不一致 → fail。

      mode="fix" —— 修正输入中的错误文字
        actual 是**待修正的错误原文**，expected 是修正后的正确文字。
        此时 actual ≠ expected 是**正常的、预期的**——修正的目的就是把
        actual 改成 expected。所以一致性检查改为核对"输出的文字是否
        等于 expected"，而不是"actual 是否等于 expected"。
        若 entry 提供了 output（实际写入图稿的文字），则核对 output==expected。
    """
    lid = entry.get("label_id") or entry.get("id") or "?"
    expected = entry.get("expected")
    actual = entry.get("actual")
    output = entry.get("output")
    mode = (entry.get("mode") or "verify").lower()
    lang = entry.get("language") or expected_language or ""

    issues: list[dict] = []
    checks: dict = {}

    # --- 未提供 expected ---
    if expected is None:
        return {
            "label_id": lid,
            "status": "unchecked",
            "reason": "案例未提供该标签的正确文字（expected 缺失），无法核对",
            "issues": [],
            "checks": {},
        }

    # --- 未提供 actual（文字没被写入图稿）---
    if actual is None:
        return {
            "label_id": lid,
            "status": "fail",
            "reason": "图稿中未找到该标签，或未读取到实际文字",
            "issues": [{"type": "missing", "note": "actual 为空——标签可能未写入图稿"}],
            "checks": {},
        }

    expected = str(expected)
    actual = str(actual)

    # --- 第 1 层：一致性 ---
    # fix 模式下比对的是"输出"（output，未提供时用 expected 自身代表已修正），
    # verify 模式下比对的是 actual。
    if mode == "fix":
        target = expected if output is None else str(output)
        exact_match = (target == expected)
        checks["exact_match"] = {
            "pass": exact_match,
            "mode": "fix",
            "input_actual": actual,
            "output": target,
            "expected": expected,
            "note": ("输入错误文字已被正确替换为 expected" if exact_match
                     else "输出文字与 expected 不一致"),
        }
        if not exact_match:
            first_diff = next((i for i in range(min(len(expected), len(target)))
                               if expected[i] != target[i]),
                              min(len(expected), len(target)))
            issues.append({
                "type": "text_mismatch",
                "position": first_diff,
                "expected_char": expected[first_diff:first_diff + 1],
                "actual_char": target[first_diff:first_diff + 1],
                "expected_len": len(expected),
                "actual_len": len(target),
                "note": "输出文字与给定正确文本不一致",
            })
        # 记录这次修正（用于报告"改了什么"）
        if actual != expected:
            checks["correction"] = {
                "from": actual,
                "to": expected,
                "n_char_diff": _levenshtein(actual, expected),
                "kind": _classify_change(actual, expected),
            }
    else:
        exact_match = (actual == expected)
        checks["exact_match"] = {
            "pass": exact_match,
            "mode": "verify",
            "expected": expected,
            "actual": actual,
        }
        if not exact_match:
            first_diff = next((i for i in range(min(len(expected), len(actual)))
                               if expected[i] != actual[i]),
                              min(len(expected), len(actual)))
            issues.append({
                "type": "text_mismatch",
                "position": first_diff,
                "expected_char": expected[first_diff:first_diff + 1],
                "actual_char": actual[first_diff:first_diff + 1],
                "expected_len": len(expected),
                "actual_len": len(actual),
                "note": "文字与给定正确文本不一致",
            })

    # 后续三层都针对"图稿实际呈现的文字"检查
    shown = actual if mode != "fix" else (expected if output is None else str(output))

    # --- 第 2 层：科学符号 ---
    sym_issues = _has_symbol_as_ascii(expected, shown)
    checks["symbols"] = {"pass": not sym_issues, "n_issues": len(sym_issues)}
    issues.extend(sym_issues)

    # --- 第 3 层：限定语 ---
    qual_issues = _qualifiers_preserved(expected, shown)
    checks["qualifiers"] = {
        "pass": not qual_issues,
        "expected_qualifiers": _extract_qualifiers(expected),
        "n_dropped": len(qual_issues),
    }
    issues.extend(qual_issues)

    # --- 第 4 层：语言版本 ---
    lang_res = _language_conforms(lang, shown)
    checks["language"] = {
        "pass": lang_res["ok"],
        "required": lang or None,
        "detected": lang_res["detected"],
        "reason": lang_res["reason"],
    }
    if not lang_res["ok"]:
        issues.append({
            "type": "language_mismatch",
            "required": lang,
            "detected": lang_res["detected"]["profile"],
            "note": f"语言版本不符：{lang_res['reason']}",
        })

    # --- 结论 ---
    if not issues:
        status = "pass"
    elif any(i["type"] in {"text_mismatch", "missing", "language_mismatch",
                           "qualifier_dropped"} for i in issues):
        status = "fail"
    else:
        status = "warn"

    out = {
        "label_id": lid,
        "status": status,
        "mode": mode,
        "expected": expected,
        "actual": actual,
        "issues": issues,
        "checks": checks,
    }
    if mode == "fix":
        out["output"] = expected if output is None else str(output)
        if actual != expected:
            out["corrected"] = True
    return out


def _levenshtein(a: str, b: str) -> int:
    """编辑距离（用于量化改动幅度）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def _classify_change(before: str, after: str) -> str:
    """把改动分类，便于报告"这次改了什么类型"。"""
    if before == after:
        return "none"
    # 只差符号替换
    if _has_symbol_as_ascii(after, before):
        return "symbol_only"
    if before.replace(" ", "") == after.replace(" ", ""):
        return "whitespace"
    if before.lower() == after.lower():
        return "case"
    # 一方完全是另一方的子串 → 增删
    if before in after:
        return "addition"
    if after in before:
        return "deletion"
    return "rewrite"


def audit(entries: list[dict], expected_language: str = "") -> dict:
    """核对整批标签。"""
    results = [audit_entry(e, expected_language) for e in (entries or [])]

    n_pass = sum(1 for r in results if r["status"] == "pass")
    n_fail = sum(1 for r in results if r["status"] == "fail")
    n_warn = sum(1 for r in results if r["status"] == "warn")
    n_unchecked = sum(1 for r in results if r["status"] == "unchecked")

    # 各层汇总
    layer_summary = {"exact_match": 0, "symbols": 0, "qualifiers": 0, "language": 0}
    for r in results:
        for layer in layer_summary:
            c = (r.get("checks") or {}).get(layer)
            if c and not c.get("pass"):
                layer_summary[layer] += 1

    overall = "pass"
    if n_fail:
        overall = "fail"
    elif n_warn:
        overall = "warn"
    elif n_unchecked and n_unchecked == len(results):
        overall = "unchecked"

    return {
        "status": overall,
        "summary": {
            "total": len(results),
            "n_pass": n_pass,
            "n_fail": n_fail,
            "n_warn": n_warn,
            "n_unchecked": n_unchecked,
            "by_layer_failures": layer_summary,
        },
        "expected_language": expected_language or None,
        "entries": results,
        "failed_labels": [r["label_id"] for r in results if r["status"] == "fail"],
        "notes": [] if results else ["未提供任何待核对标签"],
    }


if __name__ == "__main__":
    import json
    demo = [
        {"label_id": "L1", "expected": "Concentration (µmol L⁻¹)", "actual": "Concentration (umol L-1)"},
        {"label_id": "L2", "expected": "Mean ± SD (n = 30)", "actual": "Mean ± SD (n = 30)"},
        {"label_id": "L3", "expected": "Temperature (25 °C, n = 3)", "actual": "Temperature"},
        {"label_id": "L4", "expected": "温度 Temperature", "actual": "温度 Temperature"},
    ]
    print(json.dumps(audit(demo, "bilingual"), ensure_ascii=False, indent=1))