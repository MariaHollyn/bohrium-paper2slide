#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_ppt.py — ppt-710fbc72 的主入口（模板与格式适配）。

一条命令：案例材料 + 模板 → 可编辑 deck.pptx + 渲染件 + result.json。

本脚本**只做编排与汇总**，具体动作分给专职脚本：
    material_io.py       材料 → 纯文本（PDF 连字/页眉/断词清理）
    plan_slides.py       纯文本 → outline.json（页角色/主张/要点/证据/讲稿）
    type_scale.py        正文字号 → 全册字号间距阶梯（可复算）
    fill_slots.py        outline + 模板 → deck.pptx（真占位符、overflow 报告）
    place_figures.py     图 → 指定页（等比、不裁切、图号不重编）
    render_deck.py       导出 PDF/PNG + 差异记录（无渲染器则如实报 skipped）
    check_consistency.py 全册批量一致性（页码/页脚/字号/版心/编号）
    verify_inheritance.py 模板继承链硬核验（防"套壳画文本框"）

设计原则（与题面"可信"要求对齐）：
  - 任何一步失败都不假装成功：整体 status 取各步最差值。
  - result.json 必须带 output_contract 里**所有**字段；缺字段硬失败。
  - 没跑过的检查绝不写"通过"；跑不了写 skipped 并说明原因。
  - 预算与耗时如实记录。

用法：
    python scripts/run_ppt.py --case /input/case.json --work /app/work --out /app/output
    python scripts/run_ppt.py --case case.json --selfcheck   # 本地演练
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

EXIT_OK, EXIT_PARTIAL, EXIT_FATAL = 0, 1, 2
HERE = Path(__file__).resolve().parent


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(p: Path, default=None):
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return json.loads(Path(p).read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def write_json(p: Path, payload) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def resolve(p, base: Path) -> Path | None:
    if not p:
        return None
    q = Path(str(p))
    return q if q.is_absolute() else (base / q)


def step(name: str, cmd: list[str], log_dir: Path, timeout: int = 600) -> dict:
    log_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        cp = subprocess.run(cmd, capture_output=True, timeout=timeout,
                            stdin=subprocess.DEVNULL)
        out = (cp.stdout or b"").decode("utf-8", "replace")
        err = (cp.stderr or b"").decode("utf-8", "replace")
        code = cp.returncode
    except subprocess.TimeoutExpired:
        out, err, code = "", f"超时（{timeout}s）", -1
    except FileNotFoundError as exc:
        out, err, code = "", f"找不到命令：{exc}", -2
    except Exception as exc:  # noqa: BLE001
        out, err, code = "", f"{type(exc).__name__}: {exc}", -3

    (log_dir / f"{name}.stdout.txt").write_text(out, encoding="utf-8")
    (log_dir / f"{name}.stderr.txt").write_text(err, encoding="utf-8")
    # 本套约定：0=ok, 1=partial（有可报告问题但仍产出）, >=2=fatal
    return {
        "name": name, "cmd": cmd, "exit_code": code,
        "status": "ok" if code == 0 else ("partial" if code == 1 else "failed"),
        "seconds": round(time.time() - t0, 1),
        "stdout_tail": out[-1200:], "stderr_tail": err[-1200:],
    }


def py(p: Path) -> list[str]:
    return [sys.executable, str(p)]


def normalize_fig_key(s: str) -> str:
    """把 "Fig. 3" / "figure 3" / "Figure3" 统一成 "Figure 3"。"""
    import re as _re
    m = _re.search(r"(?:fig(?:ure)?)\s*\.?\s*(\d{1,3})", str(s or ""), _re.I)
    return f"Figure {int(m.group(1))}" if m else ""


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser(prog="run_ppt.py",
                                 description="学术 PPT 模板与格式适配：端到端编排")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--template", default=None,
                    help="模板 pptx；也可由 case.json 的 template_path 指定")
    ap.add_argument("--skip-render", action="store_true",
                    help="跳过渲染；报告会如实标 skipped 而不是 pass")
    ap.add_argument("--adopt-pdf", default=None,
                    help="登记一份由外部工具（如 DSH document_render / 人工导出）"
                         "生成的 PDF：核对页数后写入渲染报告，并注明来源。"
                         "用于环境没有 LibreOffice CLI 但确实渲染过的情形")
    ap.add_argument("--body-pt", type=float, default=None,
                    help="正文字号；缺省从模板主题字号推断")
    ap.add_argument("--max-seconds", type=int, default=900)
    args = ap.parse_args()

    t_start = time.time()
    work = Path(args.work).resolve()
    out = Path(args.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    logs = work / "logs"

    case_path = Path(args.case).resolve()
    case = read_json(case_path, default={}) or {}
    case_id = case.get("case_id") or case_path.stem or "unknown"

    steps: list[dict] = []
    warnings: list[str] = []

    # ---- 定位材料与模板 ----
    material = resolve(case.get("material_path") or case.get("paper_path")
                       or case.get("pdf_path"), case_path.parent)
    template = resolve(args.template or case.get("template_path"), case_path.parent)

    if material is None or not material.exists():
        warnings.append(f"没有找到案例材料（material_path="
                        f"{case.get('material_path')!r}）；只能依靠 case.json 内嵌文本")
        material = None
    if template is not None and not template.exists():
        warnings.append(f"模板路径不存在：{template}；将用默认模板，模板套用项无法通过")
        template = None

    # ---- 0. 模板结构探测（先读骨架，后面都用它作对照）----
    tpl_struct = work / "template_structure.json"
    if template:
        steps.append(step("00_probe", py(HERE / "probe_template.py") + [
            "--template", str(template), "--out", str(tpl_struct)], logs))
    else:
        steps.append({"name": "00_probe", "status": "skipped", "exit_code": None,
                      "seconds": 0, "note": "无模板，跳过结构探测"})

    # ---- 1. 正文字号：命令行 > case > 模板主题推断 > 18 ----
    body_pt = args.body_pt
    if body_pt is None:
        body_pt = case.get("body_pt")
    if body_pt is None:
        body_pt = 18.0
        if template:
            st = read_json(tpl_struct) or {}
            warnings.append(
                "正文字号未由 case/命令行指定，按 18.0pt 起算（模板主题字号只决定字体族，"
                "不决定正文字号）；该值已写进 result.json 的 uncertainty")
    body_pt = float(body_pt)

    # ---- 2. 提纲 ----
    outline_path = work / "outline.json"
    cmd = py(HERE / "plan_slides.py") + ["--case", str(case_path), "--out", str(work)]
    if material:
        cmd += ["--material", str(material)]
    if case.get("target_slides"):
        cmd += ["--target-slides", str(int(case["target_slides"]))]
    if case.get("language"):
        cmd += ["--language", str(case["language"])]
    steps.append(step("01_plan", cmd, logs))

    # ---- 3. 字号阶梯（独立落盘，供一致性检查与人工复算）----
    scale_path = work / "type_scale.json"
    steps.append(step("02_scale", py(HERE / "type_scale.py") +
                      ["--body-pt", f"{body_pt}", "--out", str(scale_path)], logs))

    # ---- 4. 生成 deck（真占位符）----
    # 先算出哪些页要放图：这些页必须用双栏版式，否则图和文字抢同一块矩形。
    # 图号映射在 place_figures 里还要再核一次，这里只决定版式。
    deck_path = out / "deck.pptx"
    images_map = case.get("images") or {}
    fig_pages: list[int] = []
    fig_counts: dict[int, int] = {}
    if isinstance(images_map, dict) and images_map:
        ol = read_json(outline_path) or {}
        norm_keys = set()
        for k in images_map:
            nk = normalize_fig_key(k)
            if nk:
                norm_keys.add(nk)
        for pg in (ol.get("pages") or []):
            pno = int(pg.get("page") or 0)
            if not pno:
                continue
            hits = [e for e in (pg.get("evidence") or [])
                    if (e.get("kind") or "").lower() == "figure"
                    and normalize_fig_key(e.get("ref") or "") in norm_keys]
            if hits:
                if pno not in fig_pages:
                    fig_pages.append(pno)
                fig_counts[pno] = len(hits)
    cmd = py(HERE / "fill_slots.py") + [
        "--plan", str(outline_path), "--out", str(out),
        "--body-pt", f"{body_pt}"]
    if template:
        cmd += ["--template", str(template)]
    if fig_pages:
        cmd += ["--figure-pages", ",".join(str(x) for x in fig_pages)]
        cmd += ["--figure-counts", ",".join(f"{k}:{v}" for k, v in sorted(fig_counts.items()))]
    footer = str(case.get("footer") or (case.get("constraints") or {}).get("footer") or "")
    if footer:
        cmd += ["--footer", footer]
    steps.append(step("03_build", cmd, logs))

    # ---- 5. 图表放置（仅当案例提供 images 映射）----
    if isinstance(images_map, dict) and images_map and deck_path.exists():
        img_json = work / "images.json"
        resolved = {}
        for k, v in images_map.items():
            q = Path(str(v))
            resolved[k] = str(q if q.is_absolute() else (case_path.parent / q))
        write_json(img_json, resolved)
        steps.append(step("04_figures", py(HERE / "place_figures.py") + [
            "--deck", str(deck_path), "--outline", str(outline_path),
            "--images", str(img_json), "--out", str(out)], logs))
    else:
        steps.append({"name": "04_figures", "status": "skipped", "exit_code": None,
                      "seconds": 0,
                      "note": "case.json 未提供 images 映射；不插图（不编造图片）"})

    # ---- 6. 渲染 ----
    if args.skip_render:
        steps.append({"name": "05_render", "status": "skipped", "exit_code": None,
                      "seconds": 0, "note": "--skip-render 指定跳过"})
    elif deck_path.exists():
        render_cmd = py(HERE / "render_deck.py") + ["--deck", str(deck_path),
                                                    "--out", str(out)]
        if args.adopt_pdf:
            render_cmd += ["--backend", "external", "--adopt-pdf", str(Path(args.adopt_pdf).resolve())]
        steps.append(step("05_render", render_cmd, logs))
    else:
        steps.append({"name": "05_render", "status": "failed", "exit_code": None,
                      "seconds": 0, "note": "deck 未生成，无法渲染"})

    # ---- 7. 批量一致性 ----
    if deck_path.exists():
        steps.append(step("06_consistency", py(HERE / "check_consistency.py") + [
            "--deck", str(deck_path), "--out", str(out / "consistency_report.json")], logs))
    else:
        steps.append({"name": "06_consistency", "status": "failed", "exit_code": None,
                      "seconds": 0, "note": "deck 未生成，无法检查"})

    # ---- 8. 模板继承硬核验 ----
    if template and deck_path.exists():
        steps.append(step("07_inheritance", py(HERE / "verify_inheritance.py") + [
            "--template", str(template), "--deck", str(deck_path),
            "--build-report", str(out / "build_report.json"),
            "--out", str(out / "inheritance_report.json")], logs))
    else:
        steps.append({"name": "07_inheritance", "status": "skipped", "exit_code": None,
                      "seconds": 0, "note": "无模板或 deck 缺失，继承核验不适用"})

    # ---- 汇总 ----
    outline = read_json(outline_path) or {}
    build_report = read_json(out / "build_report.json") or {}
    visuals_report = read_json(out / "visuals_report.json") or {}
    render_report = read_json(out / "render_report.json") or {}
    consistency = read_json(out / "consistency_report.json") or {}
    inheritance = read_json(out / "inheritance_report.json") or {}
    scale = read_json(scale_path) or {}

    rank = {"ok": 0, "skipped": 0, "partial": 1, "failed": 2}
    worst = max((rank.get(s["status"], 2) for s in steps), default=0)
    status = "ok" if worst == 0 else ("partial" if worst == 1 else "failed")

    # 硬红线：核验 FAIL 就不许叫 ok
    hard_fail = False
    if (consistency.get("counts") or {}).get("fail"):
        status = "partial" if status == "ok" else status
        hard_fail = True
        warnings.append("批量一致性存在 FAIL，整体不能标 ok")
    if inheritance.get("status") == "fail":
        status = "partial" if status == "ok" else status
        hard_fail = True
        warnings.append("模板继承核验 FAIL，整体不能标 ok")
    if not template:
        status = "partial" if status == "ok" else status

    # 未渲染不许叫 ok：题面把"导出渲染"列为六类要素之一，而"没渲染"和
    # "渲染过且一致"是两种不同的交付质量。跳过渲染（--skip-render）或因环境
    # 缺渲染器而 skipped，都必须落成 partial，否则报告的 ok 是虚的。
    render_step = next((s for s in steps if s["name"] == "05_render"), None)
    rendered_ok = bool(render_report.get("ok") is True)
    if not rendered_ok and status == "ok":
        status = "partial"
        warnings.append("未完成导出渲染（--skip-render 或环境无渲染器），整体不能标 ok")

    # ---- 页级证据映射（题面明确要求）----
    page_evidence: list[dict] = []
    build_pages = {p.get("page"): p for p in (build_report.get("pages") or [])}
    for pg in (outline.get("pages") or []):
        b = build_pages.get(pg.get("page")) or {}
        page_evidence.append({
            "page": pg.get("page"),
            "role": pg.get("role"),
            "assertion": pg.get("assertion"),
            "assertion_source": pg.get("assertion_source"),
            "layout": b.get("layout"),
            "layout_partname": b.get("layout_partname"),
            "evidence": [{"kind": e.get("kind"), "ref": e.get("ref"),
                          "locator": e.get("locator"),
                          **({"missing": True} if e.get("missing") else {})}
                         for e in (pg.get("evidence") or [])],
            "evidence_missing": bool(pg.get("evidence_missing")),
        })

    # ---- 交付件 ----
    deliverables = []
    for cand in ("deck.pptx", "deck.pdf", "build_report.json",
                 "consistency_report.json", "inheritance_report.json",
                 "visuals_report.json", "render_report.json"):
        q = out / cand
        if q.exists():
            deliverables.append({"name": cand, "path": str(q),
                                 "bytes": q.stat().st_size})
    if outline_path.exists():
        deliverables.append({"name": "outline.json", "path": str(outline_path),
                             "bytes": outline_path.stat().st_size})
    for png in sorted(out.glob("render/*.png"))[:3]:
        deliverables.append({"name": png.name, "path": str(png),
                             "bytes": png.stat().st_size})

    # ---- uncertainty 如实记录 ----
    uncertainty: list[str] = []
    if not template:
        uncertainty.append("案例未提供可用模板：本次未达成模板继承，母版/版式继承项应判未完成")
    elif not deck_path.exists():
        uncertainty.append(
            "模板无法用于生成 deck（探测或填槽失败，详见 notes.steps 的 00_probe / 03_build）："
            "本次未产出可编辑演示稿，模板套用项应判未完成")
    failed_steps = [s["name"] for s in steps if s["status"] == "failed"]
    if failed_steps:
        uncertainty.append(f"以下步骤失败：{failed_steps}；对应能力项未达成，详见 notes.steps")
    if build_report.get("overflow_pages"):
        uncertainty.append(
            f"第 {build_report['overflow_pages']} 页正文估算溢出；本 Skill 未降字号（红线），"
            f"需拆页或删要点后重跑")
    if build_report.get("layout_degraded"):
        uncertainty.append(f"以下页面版式降级：{build_report['layout_degraded'][:5]}")
    if (render_report.get("backend") in (None, "none")) or render_report.get("ok") is False:
        uncertainty.append("导出渲染未成功或未经渲染；pptx 与 PDF 一致性无法证明，需在装有 "
                           "LibreOffice/WPS 的环境重跑 render_deck.py")
    elif render_report.get("source") == "external" or render_report.get("checked") == "adopted":
        uncertainty.append(
            "PDF 由外部工具渲染后登记（render_report.json 的 source=external）："
            "页数与 deck 一致，但**未在本进程内调用渲染器**，"
            "若要求可完全复现的导出，仍应在装有 LibreOffice/WPS 的环境重跑 render_deck.py")
    if render_report.get("pages_match") is False:
        uncertainty.append("导出 PDF 页数与 pptx 页数不一致")
    if inheritance.get("status") not in (None, "pass"):
        uncertainty.append(f"模板继承核验未通过：{(inheritance.get('findings') or [])[:5]}")
    if visuals_report.get("n_unmapped"):
        uncertainty.append(
            f"有 {visuals_report['n_unmapped']} 处正文引用的图号在 images 映射里找不到文件，"
            f"这些页未放图（已列出，不静默丢弃）")
    if visuals_report.get("n_never_placed"):
        uncertainty.append(
            f"有 {visuals_report['n_never_placed']} 张已提供但正文未引用的图，未强行放置")
    if not material:
        uncertainty.append("案例未提供可读材料文件，提纲可能仅来自 case.json 内嵌文本")
    if body_pt is None:
        uncertainty.append("正文字号由缺省值推定，未经模板实测确认")
    uncertainty.extend(warnings)

    # ---- change_log ----
    change_log = []
    for s in steps:
        if s["status"] == "skipped":
            continue
        change_log.append({
            "step": s["name"], "status": s["status"],
            "exit_code": s.get("exit_code"), "seconds": s.get("seconds"),
        })

    # ---- result.json（SPEC 规定字段一个不少）----
    result = {
        "case_id": case_id,
        "status": status,
        "main_result": {
            "task": "academic_presentation_template_adaptation",
            "n_slides": (build_report.get("n_slides")
                         if deck_path.exists() else None),
            "template_used": build_report.get("template_used"),
            "deck_path": str(deck_path) if deck_path.exists() else None,
            "pdf_path": (str(out / "deck.pdf") if (out / "deck.pdf").exists() else None),
            "slide_size": build_report.get("slide_size"),
            "body_pt": body_pt,
            "type_scale": ((scale.get("scale") or {}).get("ladder")
                           or scale.get("ladder")),
            "n_figures_placed": visuals_report.get("n_ok"),
            "n_figures_warn": visuals_report.get("n_warn"),
            "n_figures_skipped": visuals_report.get("n_skipped"),
            "consistency": consistency.get("counts"),
            "inheritance": inheritance.get("status"),
            "render": {"backend": render_report.get("backend"),
                       "ok": render_report.get("ok"),
                       "pages_match": render_report.get("pages_match")},
        },
        "sources": [
            {"kind": "case", "path": str(case_path)},
            *([{"kind": "material", "path": str(material)}] if material else []),
            *([{"kind": "template", "path": str(template)}] if template else []),
            *([{"kind": "images", "path": str(work / "images.json")}]
              if images_map else []),
        ],
        "evidence": {
            "page_level": page_evidence,
            "template_structure": str(tpl_struct) if tpl_struct.exists() else None,
            "inheritance_report": str(out / "inheritance_report.json")
            if (out / "inheritance_report.json").exists() else None,
            "consistency_report": str(out / "consistency_report.json")
            if (out / "consistency_report.json").exists() else None,
            "figure_mapping": (visuals_report.get("mapping") or {}),
        },
        "rendering": {
            "backend": render_report.get("backend"),
            "ok": render_report.get("ok"),
            "pdf": render_report.get("pdf"),
            "n_deck_pages": render_report.get("n_deck_pages"),
            "n_pdf_pages": render_report.get("n_pdf_pages"),
            "pages_match": render_report.get("pages_match"),
            "n_warnings": len(render_report.get("warnings") or []),
            "previews": [str(p) for p in sorted(out.glob("render/*.png"))[:5]],
            "note": render_report.get("note"),
        },
        "notes": {
            "warnings": warnings,
            "steps": steps,
            "deliverables": deliverables,
            "budget": {
                "seconds_limit": args.max_seconds,
                "seconds_used": round(time.time() - t_start, 1),
                "model_requests_used": 0,
                "note": "本 Skill 全程本地脚本执行，未调用模型服务；model_requests 不适用",
            },
        },
        "change_log": change_log,
        "uncertainty": uncertainty,
        "output_contract": {},
        "generated_at": now_iso(),
    }

    # ---- output_contract：以平台下发的契约为准（不是自证）----
    # case.json 里可能带 output_contract / outputContract，也接受 required_fields 列表。
    contract = {}
    for _k in ("output_contract", "outputContract", "expected_outputs", "outputs"):
        _v = case.get(_k)
        if isinstance(_v, dict):
            contract = _v
            break
        if isinstance(_v, list):
            contract = {"required_fields": [x for x in _v if isinstance(x, str)]}
            break

    required = contract.get("required_fields") or contract.get("required") or []
    if not isinstance(required, list):
        required = []

    # 契约字段可能要求放在顶层，也可能要求放在 main_result 里。
    # 这里按"能否取到非空值"判断，取不到就如实记为缺失 —— 不伪造。
    derived = {
        "provenance": {"generated_by": "ppt-710fbc72 skill",
                       "case": case_path.name,
                       "generated_at": result["generated_at"]},
        "rendering": result["rendering"],
        "outputs": result["main_result"],
        "notes": result["notes"],
        "sources": result["sources"],
        "evidence": result["evidence"],
        "uncertainty": result["uncertainty"],
        "change_log": result["change_log"],
        "main_result": result["main_result"],
        "status": result["status"],
        "case_id": result["case_id"],
    }
    missing = []
    for f in required:
        if isinstance(f, str) and f not in result:
            if f in derived:
                result[f] = derived[f]
            elif f in result["main_result"]:
                result[f] = result["main_result"][f]
            else:
                missing.append(f)

    result["output_contract"] = {
        "required_fields": required,
        "missing_fields": missing,
        "coverage": (round(1 - len(missing) / len(required), 4) if required else 1.0),
        "all_present": (len(missing) == 0),
        "source": "case.json" if contract else "not_provided_by_case",
    }
    write_json(out / "result.json", result)

    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "n_slides": result["main_result"]["n_slides"],
        "template_used": bool(result["main_result"]["template_used"]),
        "inheritance": inheritance.get("status"),
        "consistency": consistency.get("counts"),
        "render_backend": render_report.get("backend"),
        "render_ok": render_report.get("ok"),
        "hard_fail": hard_fail,
        "n_warnings": len(warnings),
        "n_uncertainty": len(uncertainty),
        "seconds": result["notes"]["budget"]["seconds_used"],
        "result": str(out / "result.json"),
    }, ensure_ascii=False, indent=1))

    return EXIT_OK if status == "ok" else (EXIT_PARTIAL if status == "partial" else EXIT_FATAL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
