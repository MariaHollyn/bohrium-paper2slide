#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""run_series.py — 系列图素材复用与风格统一 主入口。

流程：
  1. 读 case.json（图稿定义、对象、素材、样式要求）
  2. 建立样式令牌（case 要求优先，缺省用内置令牌）
  3. 逐张渲染 SVG（共用同一套令牌）
  4. 生成素材对应关系表（对象 → 素材 → 角色）
  5. 一致性检查（颜色/字体/字号/线宽/画布/对象数）
  6. 汇总 result.json + style_config.json

关键：新增/替换一张图时，用 --reuse-style style_config.json 继续沿用已确认的令牌，
不重新发明样式。

用法：
    python scripts/run_series.py --case /input/case.json --out /app/output
    python scripts/run_series.py --case new_case.json --reuse-style style_config.json --out /app/output
"""
from __future__ import annotations

import argparse
import json
import shutil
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
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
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
        self.rendering = {"status": "not_attempted", "backend": "svg", "notes": ""}
        self.contract: dict = {}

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


def normalize_figures(case: dict) -> list[dict]:
    """从 case.json 抽出图稿定义列表，容错多种写法。"""
    figs = (case.get("figures") or case.get("figure_specs")
            or case.get("figs") or case.get("artworks") or [])
    if isinstance(figs, dict):
        # {fig1: {...}, fig2: {...}} 形式
        out = []
        for k, v in figs.items():
            if isinstance(v, dict):
                item = dict(v)
                item.setdefault("id", k)
                out.append(item)
        return out
    if isinstance(figs, list):
        out = []
        for i, f in enumerate(figs):
            if isinstance(f, str):
                out.append({"id": f})
            elif isinstance(f, dict):
                item = dict(f)
                item.setdefault("id", item.get("figure_id") or f"fig{i + 1}")
                out.append(item)
        return out
    # 单个图稿
    if case.get("objects") or case.get("nodes"):
        return [{
            "id": case.get("figure_id") or "fig1",
            "title": case.get("title"),
            "objects": case.get("objects") or case.get("nodes"),
            "edges": case.get("edges") or case.get("links"),
            "rows": case.get("rows"),
            "cols": case.get("cols"),
        }]
    return []


def build_asset_map(case: dict, figures: list[dict], tokens: dict) -> dict:
    """建立素材对应关系：对象 → 素材 → 语义角色 → 形状。

    这是本题要求的可复用产物之一。新增图稿时按这张表继续用同一素材与样式。
    """
    # 素材目录：case 里可能给 assets / materials / library
    assets_raw = case.get("assets") or case.get("materials") or case.get("asset_library") or {}
    assets: dict = {}
    if isinstance(assets_raw, dict):
        for name, info in assets_raw.items():
            if isinstance(info, dict):
                assets[name] = {
                    "path": info.get("path") or info.get("file") or info.get("src"),
                    "description": info.get("description") or info.get("desc") or "",
                    "kind": info.get("kind") or info.get("type") or "generic",
                }
            else:
                assets[name] = {"path": str(info), "description": "", "kind": "generic"}
    elif isinstance(assets_raw, list):
        for a in assets_raw:
            if isinstance(a, dict):
                name = a.get("name") or a.get("id") or a.get("path") or ""
                if name:
                    assets[name] = {
                        "path": a.get("path") or a.get("file") or a.get("src"),
                        "description": a.get("description") or "",
                        "kind": a.get("kind") or a.get("type") or "generic",
                    }
            elif isinstance(a, str):
                assets[a] = {"path": a, "description": "", "kind": "generic"}

    # 逐图逐对象建立映射
    mapping: list[dict] = []
    unmapped_objects: list[str] = []
    unused_assets = set(assets.keys())

    for fig in figures:
        fid = fig.get("id") or "fig1"
        for i, obj in enumerate(fig.get("objects") or []):
            oid = obj.get("id") or f"{fid}-obj{i + 1}"
            label = obj.get("label") or obj.get("name") or ""
            otype = obj.get("type") or "process"
            role = obj.get("role") or "primary"
            asset_name = (obj.get("asset") or obj.get("asset_ref")
                          or obj.get("material") or obj.get("icon") or "")
            asset = assets.get(asset_name) if asset_name else None
            if asset_name and not asset:
                unmapped_objects.append(f"{fid}.{oid} → 素材 '{asset_name}' 未在素材库中找到")
            elif asset_name:
                unused_assets.discard(asset_name)

            mapping.append({
                "figure_id": fid,
                "object_id": oid,
                "label": label,
                "object_type": otype,
                "role": role,
                "asset": asset_name or None,
                "asset_path": (asset or {}).get("path"),
                "asset_kind": (asset or {}).get("kind"),
                "shape_token": ((tokens.get("marker") or {}).get("shapes") or {}).get(otype, "rect"),
                "color_token": ((tokens.get("palette") or {}).get(role, "")
                                or (tokens.get("palette") or {}).get("primary", "")),
            })

    return {
        "mapping": mapping,
        "assets_declared": list(assets.keys()),
        "assets_unused": sorted(unused_assets),
        "objects_with_missing_asset": unmapped_objects,
        "n_objects": len(mapping),
        "n_assets": len(assets),
    }


def main() -> int:
    ap = argparse.ArgumentParser(prog="run_series.py",
                                 description="系列图素材复用与风格统一")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="")
    ap.add_argument("--reuse-style", default="",
                    help="复用已确认的 style_config.json（新增/替换图稿时用）")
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
    st.contract = case.get("output_contract") or {}
    st.add_note(f"case.json={case_path}")
    st.change_log.append(f"系列图处理启动：{now_iso()}")
    if case.get("task"):
        st.add_note(f"任务说明：{str(case.get('task'))[:300]}")

    # ---- 1. 样式令牌 ----
    tokens = {}
    style_sources: dict = {}
    try:
        import style_engine
        if args.reuse_style and Path(args.reuse_style).exists():
            loaded = style_engine.load_config(Path(args.reuse_style))
            tokens = loaded["tokens"]
            style_sources = loaded["sources"]
            st.add_note(f"复用已确认样式配置：{args.reuse_style}")
            st.stage("style", "ok", f"复用 {args.reuse_style}")
            st.main_result["style_origin"] = "reused"
        else:
            built = style_engine.build_style(case)
            tokens = built["tokens"]
            style_sources = built["sources"]
            for w in built["warnings"]:
                st.add_uncertainty(f"样式要求：{w}")
            if not built["provided_by_case"]:
                st.add_uncertainty(
                    "case.json 未提供显式样式要求，使用内置默认样式令牌；"
                    "系列图内部仍保持一致，但未遵循外部指定的视觉规范。")
            st.stage("style", "ok",
                     f"{len(style_sources)} 个令牌来自 case，其余用默认")
            st.main_result["style_origin"] = "case" if built["provided_by_case"] else "default"

        val = style_engine.validate_tokens(tokens)
        for iss in val["issues"]:
            st.add_uncertainty(f"样式令牌问题：{iss}")
        for w in val["warnings"]:
            st.add_uncertainty(f"样式令牌提示：{w}")
        if not val["ok"]:
            st.stage("style", "degraded", f"{len(val['issues'])} 个令牌问题")

        style_path = out / "style_config.json"
        style_engine.save_config(tokens, style_sources, style_path, case_id=case_id)
        st.add_note(f"样式配置写出：{style_path.name}")
        st.main_result["style_config"] = {
            "file": "style_config.json",
            "n_palette_roles": len(tokens.get("palette") or {}),
            "font_family": (tokens.get("type") or {}).get("font_family"),
            "size_levels": list(((tokens.get("type") or {}).get("sizes") or {}).keys()),
            "width_levels": list(((tokens.get("stroke") or {}).get("widths") or {}).keys()),
        }
    except Exception as exc:  # noqa: BLE001
        st.fail(f"样式令牌建立失败：{exc}")
        st.stage("style", "failed", str(exc))
        payload = assemble(st, out)
        write_json(out / "result.json", payload)
        print(json.dumps({"case_id": case_id, "status": st.status}, ensure_ascii=False))
        return EXIT_FATAL

    # ---- 2. 图稿清单 ----
    figures = normalize_figures(case)
    if not figures:
        st.fail("case.json 中未找到任何图稿定义（figures / figure_specs / objects 都没有）")
        st.stage("parse", "failed", "no figures")
        payload = assemble(st, out)
        write_json(out / "result.json", payload)
        print(json.dumps({"case_id": case_id, "status": st.status}, ensure_ascii=False))
        return EXIT_FATAL

    st.stage("parse", "ok", f"{len(figures)} 张图稿")
    st.main_result["figures_declared"] = [
        {"figure_id": f.get("id"), "n_objects": len(f.get("objects") or []),
         "n_edges": len(f.get("edges") or []), "title": f.get("title")}
        for f in figures
    ]

    # ---- 3. 素材对应关系 ----
    asset_map = build_asset_map(case, figures, tokens)
    for m in asset_map["objects_with_missing_asset"]:
        st.add_uncertainty(f"素材引用问题：{m}")
    if asset_map["assets_unused"]:
        st.add_uncertainty(
            f"以下素材声明了但未被任何对象使用：{', '.join(asset_map['assets_unused'])}。"
            f"请确认是否有对象应使用它们。")
    st.stage("asset_map", "ok",
             f"{asset_map['n_objects']} 个对象 / {asset_map['n_assets']} 个素材")
    st.main_result["asset_map"] = asset_map
    write_json(out / "asset_map.json",
               {"case_id": case_id, "generated_at": now_iso(), **asset_map})

    # ---- 4. 渲染 ----
    rendered: list[dict] = []
    render_fail = 0
    try:
        import svg_render
        fig_dir = out / "figures"
        fig_dir.mkdir(exist_ok=True)
        for fig in figures:
            fid = fig.get("id") or f"fig{len(rendered) + 1}"
            svg_path = fig_dir / f"{fid}.svg"
            try:
                rec = svg_render.render_figure(
                    fig, tokens, svg_path, fig_id=fid,
                    title=fig.get("title") or case.get("title"))
                for w in rec.get("warnings") or []:
                    st.add_uncertainty(f"[{fid}] {w}")
                # PNG 预览（可选）
                preview = svg_render.svg_to_png_placeholder(
                    svg_path, fig_dir / f"{fid}.png")
                rec["png_preview"] = preview
                if not preview.get("ok"):
                    err = (preview.get("error") or "").rstrip("。.；; ")
                    st.add_uncertainty(
                        f"[{fid}] 未生成 PNG 预览：{err}。"
                        f"SVG 本身是可编辑交付原件，不受影响。")
                rendered.append(rec)
            except Exception as exc:  # noqa: BLE001
                render_fail += 1
                st.add_uncertainty(f"[{fid}] 渲染失败：{exc}")
                rendered.append({"figure_id": fid, "svg_path": None,
                                 "error": str(exc), "n_objects": 0})
        if render_fail:
            st.degrade(f"{render_fail}/{len(figures)} 张图渲染失败。")
            st.stage("render", "degraded", f"{len(rendered) - render_fail}/{len(figures)} 成功")
        else:
            st.stage("render", "ok", f"{len(rendered)} 张图已渲染为 SVG")
        st.rendering = {
            "status": "ok" if not render_fail else "partial",
            "backend": "svg",
            "notes": f"{len(rendered) - render_fail} 张 SVG 已生成；"
                     f"PNG 预览{'已生成' if any(r.get('png_preview', {}).get('ok') for r in rendered) else '未生成（缺转换器）'}",
        }
    except Exception as exc:  # noqa: BLE001
        st.fail(f"渲染阶段失败：{exc}")
        st.stage("render", "failed", str(exc))

    st.main_result["figures"] = {
        "n_figures": len(rendered),
        "files": [r.get("svg_path") for r in rendered if r.get("svg_path")],
        "details": [
            {k: r.get(k) for k in ("figure_id", "svg_path", "n_objects", "n_edges",
                                   "n_text_elements", "canvas", "bytes", "error")}
            for r in rendered
        ],
    }

    # ---- 5. 一致性检查 ----
    consistency = {}
    try:
        import check_consistency
        style_path = out / "style_config.json"
        fig_files = sorted((out / "figures").glob("*.svg"))
        facts = {}
        for p in fig_files:
            facts[p.name] = check_consistency.parse_svg_style(p)
        expected = {f"{f.get('id')}.svg": len(f.get("objects") or []) for f in figures}
        consistency = check_consistency.ConsistencyChecker(tokens).run(facts, expected)
        consistency["figure_facts"] = {
            k: {kk: v.get(kk) for kk in ("canvas", "n_objects", "n_text",
                                          "colors", "font_families", "font_sizes",
                                          "stroke_widths", "errors")}
            for k, v in facts.items()
        }
        write_json(out / "consistency_report.json", consistency)
        for b in consistency.get("blocking_issues") or []:
            st.add_uncertainty(
                f"一致性检查未通过：{b['check']} — {b['detail']}")
        st.stage("consistency",
                 "ok" if consistency["status"] == "pass" else "degraded",
                 f"{consistency['summary']['n_pass']} 通过 / "
                 f"{consistency['summary']['n_fail']} 失败 / "
                 f"{consistency['summary']['n_warn']} 警告")
        if consistency["status"] == "fail":
            st.degrade("系列图存在实质性样式不一致（详见 consistency_report.json）。")
        st.main_result["consistency"] = {
            "status": consistency["status"],
            "summary": consistency["summary"],
            "blocking_checks": [b["check"] for b in consistency.get("blocking_issues") or []],
            "file": "consistency_report.json",
        }
    except Exception as exc:  # noqa: BLE001
        st.degrade(f"一致性检查失败：{exc}")
        st.stage("consistency", "degraded", str(exc))
        st.main_result["consistency"] = {"status": "error", "error": str(exc)}

    # ---- 6. 收尾 ----
    st.change_log.append(f"系列图处理完成：{now_iso()}，status={st.status}")
    payload = assemble(st, out)
    write_json(out / "result.json", payload)

    summary = {
        "case_id": case_id,
        "status": st.status,
        "stages": [{"stage": s["stage"], "status": s["status"]} for s in st.stages],
        "n_figures": len(rendered),
        "n_svg_written": len(st.main_result["figures"]["files"]),
        "consistency": (st.main_result.get("consistency") or {}).get("status"),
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
    required = (st.contract.get("required_fields") or st.contract.get("required") or [])
    mapping = {
        "figures": lambda: st.main_result.get("figures"),
        "figure_files": lambda: st.main_result.get("figures", {}).get("files"),
        "style_config": lambda: st.main_result.get("style_config"),
        "asset_map": lambda: st.main_result.get("asset_map"),
        "asset_mapping": lambda: st.main_result.get("asset_map", {}).get("mapping"),
        "materials": lambda: st.main_result.get("asset_map", {}).get("mapping"),
        "consistency": lambda: st.main_result.get("consistency"),
        "consistency_report": lambda: st.main_result.get("consistency"),
        # 常见"一致性布尔值"字段名：用 consistency.status 派生
        "consistent": lambda: {
            "all_consistent": (st.main_result.get("consistency") or {}).get("status") == "pass",
            "status": (st.main_result.get("consistency") or {}).get("status"),
            "details": "consistency_report.json",
        },
        "style_consistent": lambda: {
            "all_consistent": (st.main_result.get("consistency") or {}).get("status") == "pass",
            "status": (st.main_result.get("consistency") or {}).get("status"),
        },
        "style_origin": lambda: st.main_result.get("style_origin"),
        "uncertainty": lambda: st.uncertainty,
        "rendering": lambda: st.rendering,
        "sources": lambda: st.sources,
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
                    # 契约字段必须落在 **result 顶层**：平台按顶层键核对契约，
                    # 埋进 main_result 会让校验器认为字段缺失。
                    payload[f] = v
                    continue
            except Exception:  # noqa: BLE001
                pass
        # 退一步：如果 main_result 里已有同名值，提升到顶层
        mr = payload.get("main_result") or {}
        if f in mr and mr[f] not in (None, "", [], {}):
            payload[f] = mr[f]
            continue
        missing.append(f)
        payload[f] = None
    payload["output_contract"] = dict(st.contract)
    payload["output_contract"]["required_fields"] = required
    payload["output_contract"]["missing_fields"] = missing
    payload["output_contract"]["coverage"] = round(
        (len(required) - len(missing)) / len(required), 4) if required else 1.0
    if missing:
        st.add_uncertainty(
            f"output_contract 有 {len(missing)} 个字段未产出：{', '.join(missing)}")
        payload["uncertainty"] = st.uncertainty
    return payload


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(EXIT_FATAL)
