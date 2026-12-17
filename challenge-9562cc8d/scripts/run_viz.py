#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_viz.py — 科研数据可视化主入口。

流程：
  1. 读 case.json，定位数据
  2. 载入数据（编码嗅探）
  3. 推断变量类型与样本量
  4. 按意图+数据形态选图型（choose_chart.py）
  5. 绘图（make_charts.py，无 matplotlib 时降级为规格）
  6. 轴检查（check_axes.py）
  7. 汇总 result.json

用法：
    python scripts/run_viz.py --case /input/case.json --out /app/output

退出码：0=ok，1=partial，2=failed
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(p: Path, default=None):
    """读 JSON，兼容 UTF-8 BOM 与 GBK 等常见编码（平台提供的 case.json 可能带 BOM）。"""
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError):
            continue
        except json.JSONDecodeError:
            continue
    return default


def write_json(p: Path, payload) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


class State:
    def __init__(self, case_id: str):
        self.case_id = case_id
        self.status = "ok"
        self.stages: list[dict] = []
        self.uncertainty: list[str] = []
        self.notes: list[str] = []
        self.change_log: list[str] = []
        self.main_result: dict = {}
        self.sources: list[dict] = []
        self.rendering: dict = {"status": "not_attempted", "backend": "none", "notes": ""}
        self.output_contract: dict = {}

    def add_uncertainty(self, m: str) -> None:
        if m and m not in self.uncertainty:
            self.uncertainty.append(m)

    def add_note(self, m: str) -> None:
        if m and m not in self.notes:
            self.notes.append(m)

    def stage(self, name: str, status: str, detail: str = "", **extra) -> None:
        e = {"stage": name, "status": status, "detail": detail}
        e.update(extra)
        self.stages.append(e)
        if status in {"degraded", "skipped"} and self.status == "ok":
            self.status = "partial"

    def degrade(self, m: str) -> None:
        self.add_uncertainty(m)
        if self.status == "ok":
            self.status = "partial"

    def fail(self, m: str) -> None:
        self.status = "failed"
        self.add_uncertainty(m)


def load_table(path: Path):
    """编码嗅探 + 分隔符检测后载入。"""
    import pandas as pd
    encodings = ["utf-8", "utf-8-sig", "gbk", "gb18030", "latin-1"]
    last_err = None
    for enc in encodings:
        try:
            if path.suffix.lower() in {".xlsx", ".xls"}:
                return pd.read_excel(path), {"encoding": "n/a (excel)", "separator": None}
            try:
                df = pd.read_csv(path, encoding=enc, sep=None, engine="python")
            except Exception:
                df = pd.read_csv(path, encoding=enc)
            return df, {"encoding": enc, "separator": "auto"}
        except UnicodeDecodeError as exc:
            last_err = exc
            continue
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
    # 全部失败：errors='replace' 兜底
    try:
        import pandas as pd
        df = pd.read_csv(path, encoding="utf-8", sep=None, engine="python",
                         encoding_errors="replace")
        return df, {"encoding": "utf-8 (errors=replace)", "separator": "auto",
                    "corrupted": True}
    except Exception:  # noqa: BLE001
        raise RuntimeError(f"无法读取 {path}：{last_err}") from last_err


def find_data(case: dict, case_path: Path) -> tuple[Path | None, dict]:
    """从 case.json 定位数据文件。"""
    cands = []
    for key in ("data_file", "data_files", "inputs", "files"):
        v = case.get(key)
        if not v:
            continue
        if isinstance(v, str):
            cands.append(v)
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, str):
                    cands.append(it)
                elif isinstance(it, dict):
                    p = it.get("path") or it.get("file") or it.get("name")
                    if p:
                        cands.append(p)
    base = case_path.parent
    for c in cands:
        p = Path(c)
        for cand in (p, base / p, Path("/input") / p):
            if cand.exists():
                return cand.resolve(), {"source": "case.json"}
    # 扫描目录
    for d in (base, Path("/input")):
        if not d.exists():
            continue
        for pat in ("*.csv", "*.tsv", "*.xlsx", "*.xls"):
            hits = sorted(d.glob(pat))
            if hits:
                return hits[0].resolve(), {"source": "scan", "dir": str(d)}
    return None, {"source": "none"}


def infer_groups(df, group_col: str | None) -> int | None:
    if group_col and group_col in df.columns:
        try:
            return int(df[group_col].nunique(dropna=True))
        except Exception:  # noqa: BLE001
            return None
    return None


def build_figure_specs(df, spec: dict, intent: str) -> list[dict]:
    """根据数据规格与意图，生成 figure spec 列表。

    设计原则：
      - 第一个 figure 是主图（按决策引擎选定的图型）
      - 后续 figure 覆盖其余连续变量的分布 + 分类变量的构成
      - 每张图都有独立的 spec 与 provenance，可单独复算/重绘
    """
    import choose_chart

    figs: list[dict] = []
    cols = spec.get("columns") or {}
    cont = [c for c, i in cols.items() if i["type"] == "continuous"]
    cats = [c for c, i in cols.items() if i["type"] == "categorical"]
    dts = [c for c, i in cols.items() if i["type"] == "datetime"]
    group_col = spec.get("group_column")

    def _pick(lst, idx=0):
        return lst[idx] if len(lst) > idx else None

    # ---- 主图 ----
    main = choose_chart.choose(dict(spec, intent=intent))
    main_chart = main["chart"]

    fs_main = {"figure_id": "fig1", "chart": main_chart,
               "x": None, "y": None, "group": None}

    if main_chart in {"box", "violin", "strip"}:
        fs_main["y"] = _pick(cont)
        fs_main["group"] = group_col or _pick(cats)
        fs_main["x_label"] = fs_main["group"] or ""
        fs_main["y_label"] = fs_main["y"] or ""
        fs_main["aggregation"] = "distribution"
    elif main_chart in {"bar", "grouped_bar", "stacked_bar"}:
        if cats and cont:
            fs_main["x"] = cats[0]
            fs_main["y"] = cont[0]
            fs_main["aggregation"] = "mean"
        elif cats:
            fs_main["x"] = cats[0]
            fs_main["aggregation"] = "count"
        fs_main["y_range"] = [0, None]
        fs_main["category_order"] = "by_value"
        fs_main["x_label"] = fs_main.get("x") or ""
        fs_main["y_label"] = "count" if not fs_main.get("y") else f"mean({fs_main['y']})"
    elif main_chart == "scatter":
        fs_main["x"] = _pick(cont, 0)
        fs_main["y"] = _pick(cont, 1)
        fs_main["group"] = group_col or _pick(cats)
        fs_main["x_label"] = fs_main["x"] or ""
        fs_main["y_label"] = fs_main["y"] or ""
        fs_main["y_range"] = [None, None]  # 位置编码，允许非 0 起
    elif main_chart == "line":
        fs_main["x"] = _pick(dts) or _pick(cont, 0)
        fs_main["y"] = _pick(cont, 1) if _pick(dts) else _pick(cont, 2)
        if fs_main["x"] in cont and fs_main["y"] == fs_main["x"]:
            fs_main["y"] = _pick(cont, 1)
        fs_main["group"] = group_col or _pick(cats)
        fs_main["x_label"] = fs_main["x"] or ""
        fs_main["y_label"] = fs_main["y"] or ""
        fs_main["x_type"] = "datetime" if fs_main["x"] in dts else "numeric"
        fs_main["y_range"] = [None, None]
    elif main_chart in {"histogram", "density"}:
        fs_main["y"] = _pick(cont)
        fs_main["x_label"] = fs_main["y"] or ""
        fs_main["y_label"] = "density" if main_chart == "density" else "count"
        fs_main["aggregation"] = "count" if main_chart == "histogram" else "density (kde)"
    elif main_chart == "heatmap":
        fs_main["aggregation"] = "pearson r"
    elif main_chart == "pairplot":
        fs_main["aggregation"] = None
    fs_main["title"] = main.get("reason", "")[:60]

    figs.append(fs_main)
    used_y = {fs_main.get("y")}

    # ---- 副图 1：其余连续变量的分布 ----
    for c in cont:
        if c in used_y:
            continue
        if len(figs) >= 6:
            break
        figs.append({
            "figure_id": f"fig{len(figs) + 1}",
            "chart": "histogram",
            "x": None, "y": c, "group": None,
            "x_label": c, "y_label": "count",
            "aggregation": "count",
            "title": f"distribution of {c}",
            "auxiliary": True,
        })
        used_y.add(c)

    # ---- 副图 2：其余连续变量按分组的箱线图 ----
    if group_col:
        for c in cont:
            if len(figs) >= 8:
                break
            # 主图已经展示过这个变量的分组分布就跳过
            if c == fs_main.get("y") and main_chart in {"box", "violin", "strip"}:
                continue
            figs.append({
                "figure_id": f"fig{len(figs) + 1}",
                "chart": "box",
                "x": None, "y": c, "group": group_col,
                "x_label": group_col, "y_label": c,
                "aggregation": "distribution",
                "title": f"{c} by {group_col}",
                "auxiliary": True,
            })

    # ---- 副图 3：分类变量构成 ----
    for c in cats:
        if len(figs) >= 9:
            break
        if c == group_col and main_chart in {"box", "violin", "strip"}:
            # 分组变量本身在不同图型下已展示，但仍要看其构成分布
            pass
        figs.append({
            "figure_id": f"fig{len(figs) + 1}",
            "chart": "bar",
            "x": c, "y": None, "group": None,
            "x_label": c, "y_label": "count",
            "aggregation": "count",
            "y_range": [0, None],
            "category_order": "by_value",
            "title": f"composition of {c}",
            "auxiliary": True,
        })

    return figs


def main() -> int:
    ap = argparse.ArgumentParser(prog="run_viz.py", description="科研数据可视化主入口")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="")
    ap.add_argument("--intent", default="",
                    help="强制分析意图：distribution/comparison/relationship/composition/trend/matrix")
    ap.add_argument("--no-render", action="store_true", help="只出规格不绘图")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    case_path = Path(args.case).resolve()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else (out / "work")
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    case = read_json(case_path, default={}) or {}
    case_id = case.get("case_id") or "unknown"
    st = State(case_id)
    st.output_contract = case.get("output_contract") or {}
    st.add_note(f"case.json={case_path}")
    st.change_log.append(f"可视化流水线启动：{now_iso()}")

    # ---- 1. 定位并载入数据 ----
    data_path, loc = find_data(case, case_path)
    if data_path is None:
        st.fail("未找到任何数据文件（case.json 未指定，且 /input 下无表格文件）")
        st.stage("load", "failed", "no data file")
        payload = assemble(st, out)
        write_json(out / "result.json", payload)
        print(json.dumps({"case_id": case_id, "status": st.status}, ensure_ascii=False))
        return EXIT_FATAL

    st.add_note(f"数据文件：{data_path}（来源：{loc.get('source')}）")
    st.sources.append({"kind": "data", "ref": str(data_path), "locator": loc})

    try:
        df, meta = load_table(data_path)
        st.stage("load", "ok", f"{len(df)} 行 × {len(df.columns)} 列",
                 encoding=meta.get("encoding"))
        st.main_result["data"] = {
            "file": data_path.name, "n_rows": int(len(df)),
            "n_cols": int(len(df.columns)), "columns": [str(c) for c in df.columns],
            "encoding": meta.get("encoding"),
        }
        if meta.get("corrupted"):
            st.degrade("数据文件存在无法解码的字节，已用 errors='replace' 读入；原字符无法恢复。")
    except Exception as exc:  # noqa: BLE001
        st.fail(f"数据载入失败：{exc}")
        st.stage("load", "failed", str(exc))
        payload = assemble(st, out)
        write_json(out / "result.json", payload)
        print(json.dumps({"case_id": case_id, "status": st.status}, ensure_ascii=False))
        return EXIT_FATAL

    if len(df) == 0:
        st.fail("数据为空（0 行），无法绘图。")
        st.stage("load", "failed", "empty dataframe")
        payload = assemble(st, out)
        write_json(out / "result.json", payload)
        return EXIT_FATAL

    # ---- 2. 数据规格 ----
    try:
        import choose_chart
        spec = choose_chart.infer_spec_from_frame(df)
        intent = args.intent or case.get("intent") or choose_chart.infer_intent(spec)
        spec["intent"] = intent
        st.stage("profile", "ok", f"{spec['n_continuous']} 连续 / {spec['n_categorical']} 分类 / "
                                   f"{spec['n_datetime']} 时间 / n={spec['n']}")
        st.main_result["variable_profile"] = {
            "n": spec["n"],
            "n_continuous": spec["n_continuous"],
            "n_categorical": spec["n_categorical"],
            "n_datetime": spec["n_datetime"],
            "n_binary": spec["n_binary"],
            "group_column": spec.get("group_column"),
            "n_groups": spec.get("n_groups"),
            "inferred_intent": intent,
            "columns": spec["columns"],
        }
        if not spec["n_continuous"] and not spec["n_categorical"]:
            st.degrade("数据中未识别出连续或分类变量，只能做基础计数展示。")
    except Exception as exc:  # noqa: BLE001
        st.degrade(f"变量画像失败：{exc}")
        st.stage("profile", "degraded", str(exc))
        spec = {"n": len(df), "n_continuous": 0, "n_categorical": 0,
                "n_datetime": 0, "n_binary": 0, "columns": {}, "intent": "distribution"}

    # ---- 3. 图型决策 ----
    try:
        fig_specs = build_figure_specs(df, spec, spec["intent"])
        decisions = []
        for fs in fig_specs:
            # 每张图按自己的形态单独决策（副图的主变量可能不同）
            if fs.get("auxiliary"):
                aux_spec = dict(spec)
                # 副图是"单变量"或"变量×分组"，据此调整形态
                if fs["chart"] == "bar":
                    aux_spec.update({"n_continuous": 0, "n_categorical": 1,
                                     "intent": "composition"})
                elif fs["chart"] == "box":
                    aux_spec.update({"n_continuous": 1, "n_categorical": 1,
                                     "intent": "comparison"})
                elif fs["chart"] == "histogram":
                    aux_spec.update({"n_continuous": 1, "n_categorical": 0,
                                     "intent": "distribution"})
                d = choose_chart.choose(aux_spec)
            else:
                d = choose_chart.choose({**spec, "intent": spec["intent"]})
            decisions.append({
                "figure_id": fs["figure_id"],
                "chart": fs["chart"],
                "auxiliary": bool(fs.get("auxiliary")),
                "reason": d.get("reason"),
                "cautions": d.get("cautions"),
                "rule_id": d.get("rule_id"),
            })
            # 把决策理由回填到 figure spec（便于后续审计）
            fs.setdefault("decision_reason", d.get("reason"))
            fs.setdefault("decision_rule", d.get("rule_id"))
            fs.setdefault("decision_cautions", d.get("cautions"))

        st.stage("decide", "ok", f"{len(fig_specs)} 张图的图型已确定")
        st.main_result["chart_selection"] = decisions
        write_json(work / "chart_decisions.json", {"spec": spec, "decisions": decisions})
    except Exception as exc:  # noqa: BLE001
        st.degrade(f"图型决策失败：{exc}")
        st.stage("decide", "degraded", str(exc))
        fig_specs, decisions = [], []

    # ---- 4. 绘图 ----
    figures = []
    render_ok = 0
    try:
        import make_charts
        for fs in fig_specs:
            res = make_charts.make_chart(df, fs["chart"], fs, work / "figures",
                                        fig_id=fs["figure_id"])
            figures.append(res)
            if res["status"] == "ok":
                render_ok += 1
            for n in (res.get("notes") or []):
                st.add_note(f"[{fs['figure_id']}] {n}")
        if render_ok == 0 and fig_specs:
            st.degrade("所有图都无法渲染（可能缺少 matplotlib 或绘图异常）：已输出图表规格与底层数据，"
                       "可在有绘图库的环境重绘。")
            st.stage("render", "degraded", "no figure rendered")
            st.rendering = {"status": "unavailable", "backend": "none",
                            "notes": "未渲染任何图片；产物为图表规格 JSON + 数据表。"}
        elif render_ok < len(fig_specs):
            st.degrade(f"{len(fig_specs) - render_ok}/{len(fig_specs)} 张图未能渲染，其余已生成。")
            st.stage("render", "degraded", f"{render_ok}/{len(fig_specs)} rendered")
            st.rendering = {"status": "partial", "backend": "matplotlib",
                            "notes": f"{render_ok}/{len(fig_specs)} 张图已渲染"}
        else:
            st.stage("render", "ok", f"{render_ok} 张图已渲染")
            st.rendering = {"status": "ok", "backend": "matplotlib",
                            "notes": f"{render_ok} 张图已渲染"}
    except Exception as exc:  # noqa: BLE001
        st.degrade(f"绘图阶段失败：{exc}")
        st.stage("render", "degraded", str(exc))
        st.rendering = {"status": "failed", "backend": "none", "notes": str(exc)}

    # ---- 5. 轴检查 ----
    axis_checks = []
    try:
        import check_axes
        for res in figures:
            fs = res.get("spec") or {}
            chk = check_axes.Checker().run(fs)
            axis_checks.append({"figure_id": res["figure_id"], **chk})
            for b in chk.get("blocking_issues") or []:
                st.add_uncertainty(
                    f"[{res['figure_id']}] 图表完整性问题：{b['check']} — {b['detail']}")
        n_fail = sum(1 for a in axis_checks if a["status"] == "fail")
        if n_fail:
            st.degrade(f"{n_fail}/{len(axis_checks)} 张图存在阻断性完整性问题（详见 uncertainty）。")
        st.stage("axis_check", "ok" if not n_fail else "degraded",
                 f"{n_fail} 张图有阻断问题" if n_fail else "全部通过")
    except Exception as exc:  # noqa: BLE001
        st.degrade(f"轴检查失败：{exc}")
        st.stage("axis_check", "degraded", str(exc))

    # ---- 6. 导出到 output ----
    st.main_result["figures"] = {
        "n_figures": len(figures),
        "n_rendered": render_ok,
        "files": [f["file"] for f in figures if f.get("file")],
        "spec_files": [f["spec_file"] for f in figures if f.get("spec_file")],
        "details": [
            {k: f.get(k) for k in ("figure_id", "chart", "status", "file", "spec_file",
                                   "reason", "backend")}
            for f in figures
        ],
    }
    st.main_result["axis_checks"] = axis_checks
    st.main_result["figure_provenance"] = [
        {
            "figure_id": f["figure_id"],
            "chart": f["chart"],
            "source_rows": (f.get("spec") or {}).get("source_rows"),
            "aggregation": (f.get("spec") or {}).get("aggregation"),
            "x": (f.get("spec") or {}).get("x"),
            "y": (f.get("spec") or {}).get("y"),
            "group": (f.get("spec") or {}).get("group"),
            "data_file": f"{f['figure_id']}_data.csv" if (work / "figures" / f"{f['figure_id']}_data.csv").exists() else None,
        }
        for f in figures
    ]

    # 拷贝产物到 output
    import shutil
    try:
        (out / "figures").mkdir(exist_ok=True)
        src_fig = work / "figures"
        if src_fig.exists():
            for p in src_fig.rglob("*"):
                if p.is_file():
                    shutil.copy2(p, out / "figures" / p.name)
        if (work / "chart_decisions.json").exists():
            shutil.copy2(work / "chart_decisions.json", out / "chart_decisions.json")
    except Exception as exc:  # noqa: BLE001
        st.add_uncertainty(f"产物拷贝到 output 失败：{exc}")

    payload = assemble(st, out)
    write_json(out / "result.json", payload)
    st.change_log.append(f"可视化流水线完成：{now_iso()}，status={st.status}")

    summary = {
        "case_id": case_id,
        "status": st.status,
        "stages": [{"stage": s["stage"], "status": s["status"]} for s in st.stages],
        "n_figures": len(figures),
        "n_rendered": render_ok,
        "uncertainty_count": len(st.uncertainty),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if st.status == "failed":
        return EXIT_FATAL
    if st.status == "partial":
        return EXIT_PARTIAL
    return EXIT_OK


def assemble(st: State, out: Path) -> dict:
    payload = {
        "case_id": st.case_id,
        "status": st.status,
        "main_result": st.main_result,
        "sources": st.sources,
        "evidence": {"stages": st.stages},
        "rendering": st.rendering,
        "notes": st.notes,
        "change_log": st.change_log,
        "uncertainty": st.uncertainty,
        "output_contract": {},
        "generated_at": now_iso(),
    }
    contract = st.output_contract or {}
    required = (contract.get("required_fields") or contract.get("required") or [])
    mapping = {
        "figures": lambda: st.main_result.get("figures"),
        "figure_specs": lambda: st.main_result.get("figures", {}).get("details"),
        "chart_selection": lambda: st.main_result.get("chart_selection"),
        "provenance": lambda: st.main_result.get("figure_provenance"),
        "figure_provenance": lambda: st.main_result.get("figure_provenance"),
        "axis_checks": lambda: st.main_result.get("axis_checks"),
        "data": lambda: st.main_result.get("data"),
        "variable_profile": lambda: st.main_result.get("variable_profile"),
        "uncertainty": lambda: st.uncertainty,
        "rendering": lambda: st.rendering,
        "sources": lambda: st.sources,
        "report": lambda: {"file": "result.json", "note": "可视化 Skill 不单独生成报告"},
    }
    missing = []
    for f in required:
        if f in payload and payload[f]:
            continue
        fn = mapping.get(f)
        if fn:
            try:
                v = fn()
                if v:
                    # 契约字段落在 result 顶层：平台按顶层键核对，
                    # 埋在 main_result 里会被判为缺失。
                    payload[f] = v
                    continue
            except Exception:  # noqa: BLE001
                pass
        mr = payload.get("main_result") or {}
        if f in mr and mr[f] not in (None, "", [], {}):
            payload[f] = mr[f]
            continue
        missing.append(f)
        payload[f] = None
    payload["output_contract"] = dict(contract)
    payload["output_contract"]["required_fields"] = required
    payload["output_contract"]["missing_fields"] = missing
    payload["output_contract"]["coverage"] = round(
        (len(required) - len(missing)) / len(required), 4) if required else 1.0
    if missing:
        st.add_uncertainty(f"output_contract 有 {len(missing)} 个字段未产出：{', '.join(missing)}")
        payload["uncertainty"] = st.uncertainty
    return payload


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
