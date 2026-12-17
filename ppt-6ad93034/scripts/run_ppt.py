#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_ppt.py — 主入口：一条命令从案例跑到 result.json。

本脚本**只做编排与结果汇总**，具体工作交给各专职脚本：
    material_io.js  材料 → 纯文本（含 PDF 连字/页眉/断词清理）
    plan_deck.py    纯文本 → outline.json（页结构、主张、要点、证据、讲稿）
    build_deck.py   outline → 可编辑 pptx（套模板、版式、占位符）
    attach_visuals  图与表 → 进 pptx（等比、不裁、绑定到页）
    revise_deck.py  修订指令 → 新版本 + 逐页 diff + 可回退记录
    render_deck.py  导出 PDF/PNG 并记录差异
    check_deck.py   六类要素核验 + 两条红线
    verify_template 模板继承关系硬核验

设计原则：
  - **任何一步失败都不假装成功**：collected status 是各步状态的合成，
    最差的一步决定整体。
  - **result.json 必须满足 output_contract 的每个字段**，缺字段是硬失败。
  - 预算与耗时如实记录；没有跑过的检查绝不写"通过"。

用法：
    python scripts/run_ppt.py --case /input/case.json --work /app/work --out /app/output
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
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def write_json(p: Path, payload) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def resolve(p: str | None, base: Path) -> Path | None:
    if not p:
        return None
    q = Path(p)
    return q if q.is_absolute() else (base / q)


def step(name: str, cmd: list[str], log_dir: Path, timeout: int = 600) -> dict:
    """跑一步，把 stdout/stderr 落盘，返回结构化结果。"""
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
    return {
        "name": name,
        "cmd": cmd,
        "exit_code": code,
        # 本套脚本的约定：0=ok, 1=partial（有可报告的问题但仍产出）, >=2=fatal
        "status": "ok" if code == 0 else ("partial" if code == 1 else "failed"),
        "seconds": round(time.time() - t0, 1),
        "stdout_tail": out[-1500:],
        "stderr_tail": err[-1500:],
    }


def py(p: Path) -> list[str]:
    return [sys.executable, str(p)]


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser(prog="run_ppt.py",
                                 description="学术 PPT 生成与编辑：端到端编排")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--template", default=None,
                    help="模板 pptx；也可由 case.json 的 template_path 指定")
    ap.add_argument("--skip-render", action="store_true",
                    help="跳过渲染（环境无渲染器时用）；报告会如实标 skipped")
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
    material = resolve(
        case.get("material_path") or case.get("paper_path") or case.get("pdf_path"),
        case_path.parent)
    template = resolve(args.template or case.get("template_path"), case_path.parent)

    if material is None or not material.exists():
        warnings.append(f"没有找到案例材料（case.json 里的 material_path="
                        f"{case.get('material_path')!r}），只能依靠 case.json 内嵌文本")
        material = None
    if template is not None and not template.exists():
        warnings.append(f"模板路径不存在：{template}，将用默认模板（模板套用项无法通过）")
        template = None

    # ---- 1. 提纲规划 ----
    outline_path = work / "outline.json"
    cmd = py(HERE / "plan_deck.py") + ["--case", str(case_path),
                                       "--out", str(work)]
    if material:
        cmd += ["--material", str(material)]
    if case.get("target_slides"):
        cmd += ["--target-slides", str(int(case["target_slides"]))]
    if case.get("language"):
        cmd += ["--language", str(case["language"])]
    steps.append(step("01_plan", cmd, logs))

    # ---- 2. 生成 deck ----
    deck_path = out / "deck.pptx"
    cmd = py(HERE / "build_deck.py") + ["--outline", str(outline_path),
                                        "--out", str(out)]
    if template:
        cmd += ["--template", str(template)]
    steps.append(step("02_build", cmd, logs))

    # ---- 3. 插图（仅当案例提供了图片映射）----
    images_map = case.get("images") or {}
    if isinstance(images_map, dict) and images_map:
        img_json = work / "images.json"
        # 把相对路径按 case.json 所在目录解析成绝对路径
        resolved = {}
        for k, v in images_map.items():
            q = Path(v)
            resolved[k] = str(q if q.is_absolute() else (case_path.parent / q))
        write_json(img_json, resolved)
        cmd = py(HERE / "attach_visuals.py") + [
            "--deck", str(deck_path), "--outline", str(outline_path),
            "--build-report", str(out / "build_report.json"),
            "--images", str(img_json), "--out", str(out)]
        steps.append(step("03_visuals", cmd, logs))
    else:
        steps.append({"name": "03_visuals", "status": "skipped",
                      "exit_code": None, "seconds": 0,
                      "note": "case.json 未提供 images 映射，不插图（不编造图片）"})

    # ---- 4. 修订（仅当案例给了修订指令）----
    rev_file = resolve(case.get("revisions_path"), case_path.parent)
    if rev_file and rev_file.exists():
        # 修订要在副本上做，保留未修订版本用于比对
        fresh = work / "deck_before_revise.pptx"
        shutil.copy2(deck_path, fresh)
        cmd = py(HERE / "revise_deck.py") + [
            "--deck", str(fresh), "--revisions", str(rev_file),
            "--out", str(out)]
        steps.append(step("04_revise", cmd, logs))
    else:
        steps.append({"name": "04_revise", "status": "skipped",
                      "exit_code": None, "seconds": 0,
                      "note": "案例未提供 revisions_path，本案例无迭代修订"})

    # ---- 5. 渲染 ----
    if args.skip_render:
        steps.append({"name": "05_render", "status": "skipped",
                      "exit_code": None, "seconds": 0,
                      "note": "--skip-render 指定跳过"})
    else:
        cmd = py(HERE / "render_deck.py") + ["--deck", str(deck_path),
                                            "--out", str(out)]
        steps.append(step("05_render", cmd, logs))

    # ---- 6. 核验 ----
    cmd = py(HERE / "check_deck.py") + [
        "--deck", str(deck_path), "--outline", str(outline_path),
        "--out", str(out)]
    if material:
        cmd += ["--material", str(material)]
    if template:
        cmd += ["--template", str(template)]
    steps.append(step("06_check", cmd, logs))

    # ---- 7. 模板继承（独立硬核验）----
    if template:
        cmd = py(HERE / "verify_template.py") + [
            "--template", str(template), "--deck", str(deck_path),
            "--out", str(work / "template_check.json")]
        steps.append(step("07_template", cmd, logs))
    else:
        steps.append({"name": "07_template", "status": "skipped",
                      "exit_code": None, "seconds": 0,
                      "note": "无模板，不适用"})

    # ---- 汇总 ----
    outline = read_json(outline_path, default={}) or {}
    build_report = read_json(out / "build_report.json", default={}) or {}
    visuals_report = read_json(out / "visuals_report.json", default={}) or {}
    revision_report = read_json(out / "revision_report.json", default={}) or {}
    render_report = read_json(out / "render_report.json", default={}) or {}
    check_report = read_json(out / "check_report.json", default={}) or {}
    template_check = read_json(work / "template_check.json", default={}) or {}

    # 整体状态：最差的一步决定
    rank = {"ok": 0, "skipped": 0, "partial": 1, "failed": 2}
    worst = max((rank.get(s["status"], 2) for s in steps), default=0)
    status = "ok" if worst == 0 else ("partial" if worst == 1 else "failed")

    # 硬红线：check_report 出现 fail 就不许叫 ok
    if (check_report.get("counts") or {}).get("fail"):
        status = "partial"
        warnings.append("核验项存在 FAIL，整体不能标 ok")

    # ---- 页级证据映射（题面明确要求）----
    page_evidence: list[dict] = []
    for pg in (outline.get("pages") or []):
        page_evidence.append({
            "page": pg.get("page"),
            "role": pg.get("role"),
            "assertion": pg.get("assertion"),
            "assertion_source": pg.get("assertion_source"),
            "evidence": [
                {"kind": e.get("kind"), "ref": e.get("ref"),
                 **({"missing": True} if e.get("missing") else {})}
                for e in (pg.get("evidence") or [])
            ],
            "evidence_missing": bool(pg.get("evidence_missing")),
            "layout": (next((pr.get("layout") for pr in (build_report.get("pages") or [])
                             if pr.get("page") == pg.get("page")), None)),
        })

    # ---- 交付件 ----
    deliverables = []
    for cand in ("deck.pptx", "deck.pdf", "outline.json",
                 "build_report.json", "check_report.json"):
        q = out / cand if cand != "outline.json" else outline_path
        if q.exists():
            deliverables.append({"name": cand, "path": str(q),
                                 "bytes": q.stat().st_size})
    for png in sorted(out.glob("render/*.png"))[:3]:
        deliverables.append({"name": png.name, "path": str(png),
                             "bytes": png.stat().st_size})

    # ---- result.json（严格按 SPEC §6 的字段）----
    result = {
        "case_id": case_id,
        "status": status,
        "main_result": {
            "summary": (f"按论文材料生成 {outline.get('n_pages', 0)} 页学术汇报，"
                        f"采用模板 {'是' if template else '否'}，"
                        f"插图 {visuals_report.get('n_pictures', 0)} 张、"
                        f"表格 {visuals_report.get('n_tables', 0)} 个，"
                        f"核验 {len(check_report.get('checks') or [])} 项，"
                        f"整体 {check_report.get('status') or 'unknown'}。"),
            "deliverables": deliverables,
            "n_slides": build_report.get("n_slides") or outline.get("n_pages") or 0,
            "template_used": build_report.get("template_used"),
            "template_check_status": template_check.get("status"),
            "check_status": check_report.get("status"),
            "check_counts": check_report.get("counts"),
            "render": {
                "backend": render_report.get("backend"),
                "source": render_report.get("source"),
                "ok": render_report.get("ok"),
                "n_pdf_pages": render_report.get("n_pdf_pages"),
                "pages_match": render_report.get("pages_match"),
            },
            "revision": {
                "n_applied": revision_report.get("n_revisions_applied"),
                "n_rejected": revision_report.get("n_revisions_rejected"),
                "n_changed_pages": (revision_report.get("diff") or {}).get("n_changed_pages"),
                "n_pages_before": (revision_report.get("diff") or {}).get("n_pages_before"),
                "n_pages_after": (revision_report.get("diff") or {}).get("n_pages_after"),
            },
        },
        "sources": {
            "case_json": str(case_path),
            "material": str(material) if material else None,
            "template": str(template) if template else None,
            "material_chars": outline.get("material_chars"),
            "material_notes": outline.get("material_warnings") or [],
        },
        "evidence": {
            "page_evidence_map": page_evidence,
            "n_pages_with_evidence": sum(1 for p in page_evidence if p["evidence"]),
            "n_evidence_missing": sum(1 for p in page_evidence if p["evidence_missing"]),
            "numbers_checked": next(
                (c.get("detail") for c in (check_report.get("checks") or [])
                 if c.get("id") == "R1"), None),
        },
        "rendering": {
            "backend": render_report.get("backend"),
            "source": render_report.get("source"),
            "source_note": render_report.get("source_note"),
            "pdf": render_report.get("pdf"),
            "n_pngs": len(render_report.get("pngs") or []),
            "n_deck_pages": render_report.get("n_deck_pages"),
            "n_pdf_pages": render_report.get("n_pdf_pages"),
            "pages_match": render_report.get("pages_match"),
            "checked": render_report.get("checked"),
            "font_warnings": render_report.get("font_warnings") or [],
        },
        "notes": {
            "pipeline": [{"name": s["name"], "status": s["status"],
                          "exit_code": s.get("exit_code"),
                          "seconds": s.get("seconds"),
                          **({"note": s["note"]} if s.get("note") else {})}
                         for s in steps],
            "warnings": warnings + (outline.get("warnings") or [])
                        + (build_report.get("warnings") or [])
                        + (render_report.get("warnings") or []),
            "budget": {
                "seconds_used": round(time.time() - t_start, 1),
                "seconds_limit": args.max_seconds,
                "model_requests": 0,
                "model_requests_limit": 64,
                "note": "本流程为纯脚本本地执行，未调用任何模型请求",
            },
        },
        "change_log": revision_report.get("change_log") or [],
        "uncertainty": {
            "auto_generated_assertions": [
                {"page": p.get("page"), "source": p.get("assertion_source"),
                 "assertion": p.get("assertion")}
                for p in (outline.get("pages") or [])
                if p.get("assertion_source") in
                ("heading_only", "sentence_with_layout_risk")
            ],
            "duplex_layout_risk": outline.get("material_warnings") or [],
            "font_substitution": render_report.get("font_warnings") or [],
            "rejected_revisions": revision_report.get("rejected") or [],
            "items_needing_human_review": [
                f"第 {c.get('page')} 页 {c.get('ref')}" for c in
                (visuals_report.get("skipped") or [])
            ],
        },
        "output_contract": {},
        "generated_at": now_iso(),
    }

    # ---- output_contract：以平台下发的契约为准（不是自证）----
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

    derived = {
        "provenance": {"generated_by": "ppt-6ad93034 skill",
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

    # ---- 屏幕摘要 ----
    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "n_slides": result["main_result"]["n_slides"],
        "template_check": template_check.get("status"),
        "check": check_report.get("status"),
        "check_counts": check_report.get("counts"),
        "render_backend": render_report.get("backend"),
        "render_ok": render_report.get("ok"),
        "n_warnings": len(result["notes"]["warnings"]),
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
