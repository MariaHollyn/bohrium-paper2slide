#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_pipeline.py — 多步骤数据分析主入口。

编排：导入 → 字段画像 → 清洗 → 统计 → 可视化 → 报告 → result.json

用法：
    python scripts/run_pipeline.py --case /input/case.json --out /app/output [--work DIR]

退出码：
    0  成功（status=ok 或 partial）
    1  部分失败（status=partial 且有降级）
    2  致命失败（status=failed）

设计原则：
    1. 每个阶段是独立 CLI，通过 --work 目录传递产物，本脚本只负责按序调用与汇总
    2. 任何阶段失败都不阻断后续可独立完成的阶段（降级运行）
    3. 任何降级/跳过都写进 uncertainty，绝不静默
    4. result.json 的 main_result 从各阶段实际产出文件读取，绝不臆造
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

# Windows 控制台 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_FATAL = 2


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def probe_env() -> dict:
    """探测运行环境。

    每个可选包同时记录 **版本**（`matplotlib`）与 **可用布尔**（`has_matplotlib`）：
    只记布尔会让 result.json 的 notes 永远打出 "matplotlib=MISSING"（版本键从未创建），
    与实际已生成的图片自相矛盾。
    """
    env = {"python": sys.version.split()[0], "scripts_dir": str(SCRIPTS_DIR)}
    for mod in ("matplotlib", "scipy", "pandas", "numpy"):
        has_key, ver_key = "has_" + mod, mod
        try:
            m = __import__(mod)
            env[ver_key] = getattr(m, "__version__", "builtin")
            env[has_key] = True
        except Exception:  # noqa: BLE001
            env[ver_key] = None
            env[has_key] = False
    return env


class RunState:
    def __init__(self, case_id: str, env: dict):
        self.case_id = case_id
        self.env = env
        self.status = "ok"
        self.stages: list[dict] = []
        self.uncertainty: list[str] = []
        self.notes: list[str] = []
        self.change_log: list[str] = []
        self.main_result: dict = {}
        self.sources: list[dict] = []
        self.rendering: dict = {"status": "not_attempted", "backend": "none", "notes": ""}
        self.output_contract: dict = {}

    def add_uncertainty(self, msg: str) -> None:
        if msg and msg not in self.uncertainty:
            self.uncertainty.append(msg)

    def add_note(self, msg: str) -> None:
        if msg and msg not in self.notes:
            self.notes.append(msg)

    def stage(self, name: str, status: str, detail: str = "", **extra) -> None:
        entry = {"stage": name, "status": status, "detail": detail}
        entry.update(extra)
        self.stages.append(entry)
        if status in {"degraded", "skipped"} and self.status == "ok":
            self.status = "partial"

    def degrade(self, msg: str) -> None:
        self.add_uncertainty(msg)
        if self.status == "ok":
            self.status = "partial"

    def fail(self, msg: str) -> None:
        self.status = "failed"
        self.add_uncertainty(msg)


def run_cli(script: str, case: str, out: str, work: str, extra: list[str] | None = None,
            timeout: int = 600) -> dict:
    """以子进程调用一个阶段 CLI，返回 {returncode, stdout, stderr, payload}。

    payload 是 CLI 打印到 stdout 的最后一行合法 JSON（--json 模式）。
    """
    cmd = [sys.executable, str(SCRIPTS_DIR / script),
           "--case", case, "--out", out, "--work", work]
    if extra:
        cmd.extend(extra)
    # 各阶段脚本都支持 --json，用它把结构化摘要打到 stdout 末行。
    # 之前注释写了"--json 模式"却没真正传参，导致 payload 恒为 None，
    # 上层只能拿到 None 并把统计/图表降级成空壳。
    if "--json" not in cmd:
        cmd.append("--json")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
        stdout, stderr, rc = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired:
        return {"returncode": -1, "stdout": "", "stderr": f"超时（>{timeout}s）",
                "payload": None, "timeout": True}
    except Exception as exc:  # noqa: BLE001
        return {"returncode": -1, "stdout": "", "stderr": f"启动失败：{exc}",
                "payload": None, "launch_error": True}

    # 从 stdout 里抠出最后一个合法 JSON 对象
    payload = None
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
            break
        except json.JSONDecodeError:
            continue

    return {"returncode": rc, "stdout": stdout, "stderr": stderr, "payload": payload}


def stage(name: str, script: str, state: RunState, case: str, out: str, work: str,
          extra: list[str] | None = None, required: bool = False,
          degraded_by: str | None = None) -> dict:
    """执行一个阶段 CLI 并登记状态。"""
    if degraded_by:
        state.stage(name, "skipped", degraded_by)
        state.degrade(f"阶段 {name} 跳过：{degraded_by}")
        return {"payload": None, "skipped": True}

    print(f"\n=== {name} ({script}) ===", flush=True)
    res = run_cli(script, case, out, work, extra=extra)
    payload = res.get("payload")
    rc = res.get("returncode")

    # 打印关键行（避免刷屏）
    for line in (res.get("stdout") or "").splitlines():
        if line.startswith("{") or line.startswith("[warn]") or line.startswith("[error]"):
            print(f"  {line[:400]}", flush=True)

    if res.get("timeout"):
        state.degrade(f"阶段 {name} 超时，后续依赖该阶段的步骤可能不完整。")
        state.stage(name, "degraded", "timeout")
        return res

    if rc != 0:
        detail = (res.get("stderr") or "").strip().splitlines()
        detail = detail[-1] if detail else f"exit {rc}"
        state.degrade(f"阶段 {name} 执行失败（exit {rc}）：{detail}")
        state.stage(name, "degraded", detail, exit_code=rc)
        return res

    # 收集该阶段声明的不确定性
    for u in ((payload or {}).get("uncertainty") or []):
        state.add_uncertainty(f"[{name}] {u}")

    state.stage(name, "ok", "", payload_keys=list((payload or {}).keys())[:12])
    return res


def _fallback_report(state: RunState) -> str:
    mr = state.main_result
    lines = [
        "# 多步骤数据分析报告",
        "",
        f"- case_id: `{state.case_id}`",
        f"- 生成时间: {now_iso()}",
        f"- 运行状态: **{state.status}**",
        "",
    ]
    for title, key in (("数据导入", "imported"), ("字段画像", "schema_profile")):
        lines.append(f"## {title}")
        blk = mr.get(key) or {}
        if isinstance(blk, dict) and blk:
            for k, v in list(blk.items())[:15]:
                s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                lines.append(f"- **{k}**: {s[:200]}")
        else:
            lines.append("（无数据）")
        lines.append("")

    lines.append("## 清洗")
    cl = mr.get("cleaning") or {}
    if cl:
        lines.append(f"- 行数: {cl.get('rows_before')} → {cl.get('rows_after')}"
                     f"（删除 {cl.get('rows_removed')} 行"
                     + (f"，{cl['rows_removed_pct']}%" if cl.get("rows_removed_pct") is not None else "")
                     + "）")
        lines.append(f"- 列数: {cl.get('cols_before')} → {cl.get('cols_after')}")
        lines.append(f"- 清洗操作数: {cl.get('n_operations', 0)}")
        for st_ in (cl.get("steps") or [])[:8]:
            if isinstance(st_, dict):
                lines.append(f"  - {st_.get('name')}：rows={st_.get('rows')} "
                             f"cols={st_.get('cols')}")
        for w in (cl.get("warnings") or [])[:6]:
            lines.append(f"- 告警: {w}")
    else:
        lines.append("（无清洗记录）")
    lines.append("")

    lines.append("## 统计分析")
    st = mr.get("statistics") or {}
    if isinstance(st, dict) and st:
        for k in list(st.keys())[:12]:
            lines.append(f"- **{k}**: {json.dumps(st[k], ensure_ascii=False)[:240]}")
    else:
        lines.append("（无统计结果）")
    lines.append("")

    lines.append("## 图表")
    fg = mr.get("figures") or {}
    lines.append(f"- 状态: {fg.get('status')}")
    for f in (fg.get("files") or []):
        if isinstance(f, dict):
            lines.append(f"  - `{f.get('path') or f.get('figure')}`"
                         f"（{f.get('type')}，n={f.get('n')}）")
        else:
            lines.append(f"  - `{f}`")
    if fg.get("reason"):
        lines.append(f"- 原因: {fg['reason']}")
    lines.append("")

    lines.append("## 剩余不确定性")
    if state.uncertainty:
        for u in state.uncertainty:
            lines.append(f"- {u}")
    else:
        lines.append("（无）")
    lines.append("")
    return "\n".join(lines)


def assemble_result(state: RunState, out: Path, work: Path) -> dict:
    artifacts = []
    for p in sorted(work.rglob("*")):
        if p.is_file():
            try:
                artifacts.append(str(p.relative_to(work)))
            except ValueError:
                artifacts.append(str(p))

    payload = {
        "case_id": state.case_id,
        "status": state.status,
        "main_result": state.main_result,
        "sources": state.sources,
        "evidence": {
            "stages": state.stages,
            "work_dir_artifacts": artifacts,
            "environment": state.env,
        },
        "rendering": state.rendering,
        "notes": state.notes,
        "change_log": state.change_log,
        "uncertainty": state.uncertainty,
        "output_contract": {},
        "generated_at": now_iso(),
    }

    contract = state.output_contract or {}
    required = (contract.get("required_fields") or contract.get("required") or [])
    # 空列表是这些字段的合法取值（无降级时 uncertainty 就是 []），
    # 不能当成"未产出"，否则 coverage 会莫名低于 1.0。
    EMPTY_OK_FIELDS = {"uncertainty", "uncertainty_notes", "notes", "warnings"}

    # 平台按 result **顶层键**核对契约。只在 main_result 里给会被判为缺失，
    # 所以这里把契约字段提升到顶层（main_result 里保留原样，不做破坏性搬移）。
    mr = payload.get("main_result") or {}
    for f in required:
        if f in payload and payload[f] not in (None, "", [], {}):
            continue
        if f in payload and f in EMPTY_OK_FIELDS:
            continue
        if f in mr and mr[f] not in (None, "", [], {}):
            payload[f] = mr[f]
        elif f in mr and f in EMPTY_OK_FIELDS:
            payload[f] = mr[f]

    missing = [f for f in required
               if (f not in payload or payload[f] in (None, "", [], {}))
               and f not in EMPTY_OK_FIELDS]
    payload["output_contract"] = dict(contract)
    payload["output_contract"]["required_fields"] = required
    payload["output_contract"]["missing_fields"] = missing
    payload["output_contract"]["coverage"] = round(
        (len(required) - len(missing)) / len(required), 4) if required else 1.0
    if missing:
        state.add_uncertainty(
            f"output_contract 有 {len(missing)}/{len(required)} 个字段未产出：{', '.join(missing)}")
        payload["uncertainty"] = state.uncertainty

    return payload


def main() -> int:
    ap = argparse.ArgumentParser(prog="run_pipeline.py",
                                description="多步骤数据分析主入口：导入→画像→清洗→统计→可视化→报告")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default="")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="")
    ap.add_argument("--no-figures", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--stage-timeout", type=int, default=600)
    args = ap.parse_args()

    case_path = Path(args.case).resolve()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else (out / "work")
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    case = read_json(case_path, default={}) or {}
    case_id = case.get("case_id") or "unknown"
    env = probe_env()

    state = RunState(case_id, env)
    state.output_contract = case.get("output_contract") or {}
    state.add_note(f"case.json={case_path}")
    state.add_note(
        f"运行环境：python={env.get('python')} pandas={env.get('pandas')} numpy={env.get('numpy')} "
        f"matplotlib={env.get('matplotlib', 'MISSING')} scipy={env.get('scipy', 'MISSING')}"
    )
    state.change_log.append(f"流水线启动：{now_iso()}")

    if not env.get("has_scipy"):
        state.add_uncertainty("运行环境缺少 scipy：统计检验使用 stats_compat 纯 Python 实现替代，数值与 scipy 存在末位差异。")
    if not env.get("has_matplotlib"):
        state.add_uncertainty("运行环境缺少 matplotlib：未生成图片，改以图表规格 JSON + 数据表代替，可在有绘图库的环境重绘。")

    if not case:
        state.fail(f"无法读取或解析 case.json：{case_path}")
        write_json(out / "result.json", assemble_result(state, out, work))
        print(f"[fatal] {state.uncertainty[-1]}")
        return EXIT_FATAL

    c, o, w = str(case_path), str(out), str(work)

    # ---- 阶段 1：导入 ----
    r1 = stage("import", "load_data.py", state, c, o, w, required=True)
    p1 = r1.get("payload") or {}
    state.main_result["imported"] = {
        k: p1.get(k) for k in ("tables", "primary_table", "rows", "deep_find_notes")
        if k in p1
    }
    for t in (p1.get("tables") or []):
        state.sources.append({"kind": "data", "ref": str(t), "locator": {"stage": "import"}})
    do_import = bool(r1.get("payload")) and r1.get("returncode") == 0

    # ---- 阶段 2：字段画像 ----
    r2 = stage("profile", "profile_schema.py", state, c, o, w,
               degraded_by=None if do_import else "阶段1未成功导入数据")
    p2 = r2.get("payload") or {}
    state.main_result["schema_profile"] = {
        k: p2.get(k) for k in ("primary_table", "columns", "group_column",
                               "outcome_columns", "field_profiles")
        if k in p2
    }
    state.main_result["schema_profile"]["profile_file"] = (
        "02_profile.json" if (work / "02_profile.json").exists() else None)

    # ---- 阶段 3：清洗 ----
    r3 = stage("clean", "clean_data.py", state, c, o, w,
               degraded_by=None if do_import else "阶段1未成功导入数据")
    p3 = r3.get("payload") or {}
    # clean_data.py 的真实产物键是 rows_before/rows_after/rows_removed/steps/
    # cleaning_log/warnings/cols_* 等；早期这里按 operations / cleaned_file
    # 等不存在的键取值，导致报告里清洗小节永远是 0 与 None → None。
    # clean_data.py --json 的 stdout 只是摘要（rows_before/rows_after/
    # cleaning_steps 之类），完整清洗留痕平铺在 03_clean.json。以磁盘为准。
    cached3 = read_json(work / "03_clean.json") or {}
    if isinstance(cached3, dict) and cached3.get("cleaning_log") is not None:
        p3 = cached3
    elif not p3:
        p3 = cached3
    state.main_result["cleaning"] = {
        k: p3.get(k) for k in ("rows_before", "rows_after", "rows_removed",
                               "rows_removed_pct", "cols_before", "cols_after",
                               "missing_cells_before", "missing_cells_after",
                               "steps", "warnings", "constant_columns",
                               "policy", "cleaned_path")
        if k in p3
    }
    _cl_steps = state.main_result["cleaning"].get("steps") or []
    _cl_log = p3.get("cleaning_log") or []
    state.main_result["cleaning"]["n_operations"] = len(_cl_steps) or len(_cl_log)
    state.main_result["cleaning"]["n_log_entries"] = len(_cl_log)
    state.main_result["cleaning"]["log_file"] = (
        "03_clean.json" if (work / "03_clean.json").exists() else None)
    state.change_log.append(
        f"清洗：{p3.get('rows_before', '?')} → {p3.get('rows_after', '?')} 行")

    # ---- 阶段 4：统计分析 ----
    r4 = stage("analyze", "analyze.py", state, c, o, w,
               degraded_by=None if do_import else "阶段1未成功导入数据")
    p4 = r4.get("payload") or {}
    # analyze.py --json 的 stdout 只是**摘要**（comparisons 是计数器整数），
    # 完整结果平铺在 04_analysis.json 顶层。早期实现直接拿摘要当统计数据，
    # 导致 result.statistics 退化成 {"comparisons": 4}。这里以磁盘产物为准，
    # 仅当磁盘缺失时才回落到 stdout 摘要。
    cached = read_json(work / "04_analysis.json") or {}
    if isinstance(cached, dict) and any(
            k in cached for k in ("descriptive", "group_summary", "comparisons")):
        p4 = cached
    elif not isinstance(p4.get("comparisons"), list):
        # 摘要形态不足以当统计结果，保留摘要但在 uncertainty 里说清楚
        state.add_uncertainty(
            "缺少 04_analysis.json：statistics 只能给出阶段摘要（计数），"
            "不是可复核的完整统计结果。")
    state.main_result["statistics"] = {
        k: p4.get(k) for k in ("descriptive", "descriptives", "group_summary",
                               "normality", "variance", "comparisons",
                               "correlations", "correlation", "effect_sizes",
                               "confidence_intervals", "decisions",
                               "method_notes", "notes", "n_rows",
                               "group_column", "outcome_columns", "warnings",
                               "statistics_csv")
        if k in p4
    }
    state.main_result["statistics"].setdefault("analysis_file", "04_analysis.json")

    # ---- 阶段 5：可视化 ----
    figures = {"status": "not_attempted", "files": [], "specs": []}
    if args.no_figures:
        figures["status"] = "disabled_by_flag"
        state.stage("figures", "skipped", "disabled_by_flag")
    elif not env.get("has_matplotlib"):
        figures["status"] = "degraded"
        figures["reason"] = "matplotlib_unavailable"
        state.stage("figures", "degraded", "matplotlib_unavailable")
        state.rendering = {"status": "unavailable", "backend": "none",
                          "notes": "无 matplotlib：产物为图表规格 JSON + 数据表，未生成图片。"}
    else:
        r5 = stage("figures", "make_figures.py", state, c, o, w,
                   degraded_by=None if do_import else "阶段1未成功导入数据")
        p5 = r5.get("payload") or {}
        figures = {
            "status": "ok" if r5.get("returncode") == 0 else "degraded",
            "files": p5.get("figures") or p5.get("files") or [],
            "specs": p5.get("specs") or [],
        }
        if figures["files"]:
            state.rendering = {"status": "ok", "backend": "matplotlib",
                              "notes": f"生成 {len(figures['files'])} 张图"}
    state.main_result["figures"] = figures

    # ---- 阶段 6：报告 ----
    report = _generate_report(state, out, work)
    state.main_result["report"] = report

    # ---- 产出清洗表与统计到 output ----
    _export_outputs(work, out, state)

    # ---- 把 output_contract 要求的字段映射到 main_result ----
    _satisfy_contract(state, out)

    # ---- 汇总 result.json ----
    payload = assemble_result(state, out, work)
    write_json(out / "result.json", payload)
    state.change_log.append(f"流水线完成：{now_iso()}，status={state.status}")

    summary = {
        "case_id": case_id,
        "status": state.status,
        "stages": [{"stage": s["stage"], "status": s["status"]} for s in state.stages],
        "uncertainty_count": len(state.uncertainty),
        "out": str(out),
    }
    print("\n" + json.dumps(summary, ensure_ascii=False, indent=1))

    if state.status == "failed":
        return EXIT_FATAL
    if state.status == "partial":
        return EXIT_PARTIAL
    return EXIT_OK


def _satisfy_contract(state: RunState, out: Path) -> None:
    """把 output_contract 要求的字段映射到 main_result。

    平台评分会检查 result.json 是否含 output_contract 的每个字段。本函数把
    各阶段的实际产物（落盘文件名 + 摘要）整理成契约字段，避免"明明做了
    但字段名对不上"被判为缺失。
    """
    mr = state.main_result
    contract = state.output_contract or {}
    required = (contract.get("required_fields") or contract.get("required") or [])
    if not required:
        return

    # 通用映射：契约字段名 → 已有产物
    mapping = {
        # 数据
        "cleaned_data": lambda: _artifact_entry(out / "cleaned_data.csv",
                                                mr.get("cleaning") or {}),
        "cleaned_table": lambda: _artifact_entry(out / "cleaned_data.csv",
                                                 mr.get("cleaning") or {}),
        "clean_data": lambda: _artifact_entry(out / "cleaned_data.csv",
                                              mr.get("cleaning") or {}),
        # 统计
        "statistics": lambda: _artifact_entry(out / "statistics.json",
                                               mr.get("statistics") or {}),
        "stats": lambda: mr.get("statistics") or {},
        "descriptives": lambda: (mr.get("statistics") or {}).get("descriptives") or {},
        "analysis": lambda: mr.get("statistics") or {},
        # 图表
        "figures": lambda: mr.get("figures") or {
            "status": "degraded", "files": [], "reason": "matplotlib_unavailable"},
        "figure_assets": lambda: mr.get("figures") or {},
        # 报告
        "report": lambda: mr.get("report") or {},
        "report_file": lambda: (mr.get("report") or {}).get("file"),
        # 清洗日志
        "cleaning_log": lambda: _artifact_entry(out / "cleaning_log.json",
                                                 {"file": "cleaning_log.json"}),
        "cleaning_logs": lambda: _artifact_entry(out / "cleaning_log.json", {}),
        "log": lambda: _artifact_entry(out / "cleaning_log.json", {}),
        # 不确定性
        "uncertainty": lambda: state.uncertainty,
        "uncertainty_notes": lambda: state.uncertainty,
        # 画像
        "schema_profile": lambda: mr.get("schema_profile") or {},
        "profile": lambda: mr.get("schema_profile") or {},
        "imported": lambda: mr.get("imported") or {},
        "sources": lambda: state.sources,
        "evidence": lambda: {"stages": state.stages},
        # 流水线元信息：这两个字段由 assemble_result 直接写在 result 顶层，
        # 不会进入 main_result。之前漏登记导致 still 判定误报"未产出"。
        "case_id": lambda: state.case_id,
        "status": lambda: state.status,
    }

    # 这些字段"空"本身就是合法结果：没有降级时 uncertainty 是空列表，
    # 不能因为它是空列表就判成 not_produced——否则会写出
    # "字段 'uncertainty' 未产出" 这种自相矛盾的日志（字段明明在顶层）。
    EMPTY_OK_FIELDS = {"uncertainty", "uncertainty_notes", "notes", "warnings"}

    for field in required:
        if field in mr and mr[field]:
            continue
        if field in mr and field in EMPTY_OK_FIELDS:
            continue
        fn = mapping.get(field)
        if fn is None:
            continue
        try:
            val = fn()
        except Exception:  # noqa: BLE001
            continue
        if val or field in EMPTY_OK_FIELDS:
            mr[field] = val

    # 仍然缺失的，补一个显式的"未产出"占位并记录（不静默）
    still = [f for f in required
             if (f not in mr or mr.get(f) in (None, {}, []))
             and f not in EMPTY_OK_FIELDS]
    for f in still:
        mr.setdefault(f, {
            "status": "not_produced",
            "note": f"output_contract 要求字段 '{f}'，本流水线未产出对应内容；"
                    f"可能原因：缺少绘图库/缺少该阶段输入/该字段不属于本案例。",
        })
        state.add_uncertainty(
            f"output_contract 字段 '{f}' 未产出，已在 main_result 中显式标注 not_produced。")

    # 注意：把契约字段提升到 result 顶层的工作在 _build_payload() 里做 ——
    # 那里才拿得到最终的 payload 对象。


def _artifact_entry(path: Path, fallback: dict) -> dict:
    """构造一个"产物存在性与摘要"条目。"""
    entry = dict(fallback or {})
    if path.exists():
        entry["file"] = path.name
        entry["size_bytes"] = path.stat().st_size
        entry["exists"] = True
        try:
            txt = path.read_text(encoding="utf-8", errors="replace")[:400]
            entry["preview"] = txt
        except OSError:
            pass
    else:
        entry.setdefault("exists", False)
    return entry


def _generate_report(state: RunState, out: Path, work: Path) -> dict:
    """生成 report.md。

    本包不附带独立的 build_report.py —— 报告由本函数直接渲染。
    修复记录（2026-12-16）：
      * 原实现调用 `run_cli("build_report.py", ...)`，但包内并无该脚本，
        每次都必然失败；更糟的是它随后用 `out/report.md` 是否存在来判断成败，
        于是第二次运行时读到上一次的残留文件，误报 generator="build_report"。
        这会让重跑结果不一致（不稳定），也会虚假声称一个未发生的阶段。
      * 现改为：先删掉本次的旧文件，再由本函数渲染，按真实结果标注 generator。
    """
    md_path = out / "report.md"

    # 清掉上一次的残留，保证判定只反映本次运行
    try:
        if md_path.exists():
            md_path.unlink()
    except OSError:
        pass

    md = _fallback_report(state)
    md_path.write_text(md, encoding="utf-8")

    # 如实标注：报告由内置渲染器生成（本包确实没有单独的 build_report.py）
    state.stage("report", "ok", "内置报告渲染器（本包不附带独立 build_report.py）")
    return {"file": "report.md", "chars": len(md), "generator": "builtin_renderer"}


def _export_outputs(work: Path, out: Path, state: RunState) -> None:
    """把关键中间产物拷进 output 目录（评审要能直接看到）。"""
    copies = {
        "02_profile.json": "schema_profile.json",
        "03_clean.json": "cleaning_log.json",
        "04_analyze.json": "statistics.json",
        "05_figures.json": "figure_assets.json",
    }
    for src_name, dst_name in copies.items():
        src = work / src_name
        if src.exists():
            try:
                (out / dst_name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError as exc:
                state.add_uncertainty(f"产物 {dst_name} 拷贝失败：{exc}")

    # 清洗后的数据表
    for cand in ("cleaned_data.csv", "cleaned.csv", "03_cleaned.csv"):
        src = work / cand
        if src.exists():
            try:
                (out / "cleaned_data.csv").write_text(
                    src.read_text(encoding="utf-8-sig"), encoding="utf-8")
                state.main_result.setdefault("cleaned_data", {})["file"] = "cleaned_data.csv"
                state.main_result["cleaned_data"]["size_bytes"] = src.stat().st_size
            except OSError as exc:
                state.add_uncertainty(f"清洗表导出失败：{exc}")
            break


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
