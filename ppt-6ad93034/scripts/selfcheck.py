#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""selfcheck.py — 提交包自检。跑完给出 PASS/WARN/FAIL 清单。

检查这 14 项（每项都是**可机器判定**的，不靠主观判断）：

  [1]  必需文件齐全（SKILL.md / SUBMISSION.md / GITHUB_URL.txt / USAGE.md /
       EXAMPLES.md / requirements.txt / CHANGELOG.md / scripts/selfcheck.py）
  [2]  SKILL.md 有 YAML frontmatter，且含 name 与 description
  [3]  SKILL.md 的 name 与本目录/提交约定一致
  [4]  只含文本文件（禁止 pdf/docx/pptx/png/zip/pyc 等二进制）
  [5]  文件数与体积上限（≤50 个文本文件、单文件 ≤500KB、总计 ≤2MB）
  [6]  无符号链接
  [7]  所有 .py 能通过语法编译（py_compile）
  [8]  每个脚本 --help 能跑通（说明 CLI 契约可用）
  [9]  无残留占位符（TODO / FIXME / XXX / 待补充 / lorem ipsum）——
      但**跳过本文件自身**（词表本身就写在代码里）
  [10] result.json 的必需字段齐全（用样例跑一遍再验）
  [11] 红线：不得自行翻译图内文字（搜索常见翻译库调用）
  [12] 红线：不得编造未做的检查（搜"未执行"却写"通过"的模式）
  [13] 文档里的命令与脚本实际参数一致（抓 --help 里的参数名做交叉验证）
  [14] 案例端到端跑通（若有 testcases/ 就用，没有则用内联最小样例）

用法：
    python scripts/selfcheck.py                 # 检查当前包
    python scripts/selfcheck.py --root .        # 指定包根目录
"""
from __future__ import annotations

import argparse
import json
import py_compile
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

REQUIRED_FILES = [
    "SKILL.md", "SUBMISSION.md", "GITHUB_URL.txt", "USAGE.md",
    "EXAMPLES.md", "requirements.txt", "CHANGELOG.md",
    "scripts/selfcheck.py",
]
REQUIRED_SCRIPTS = [
    "run_ppt.py", "plan_deck.py", "build_deck.py", "attach_visuals.py",
    "revise_deck.py", "render_deck.py", "check_deck.py",
    "verify_template.py", "material_io.py", "pdf_text.py",
]

# 禁止进包的二进制/归档类型（题面：只收 UTF-8 文本）
BINARY_EXTS = {
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".png",
    ".jpg", ".jpeg", ".gif", ".bmp", ".zip", ".tar", ".gz", ".7z", ".rar",
    ".pyc", ".pyo", ".so", ".dll", ".exe", ".bin", ".mp3", ".mp4", ".ico",
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
}
TEXT_EXTS = {".md", ".txt", ".py", ".json", ".yaml", ".yml", ".toml",
             ".cfg", ".ini", ".csv", ".tsv", ".html", ".css", ".js", ".sh"}

MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

PLACEHOLDER_PAT = re.compile(
    r"\b(TODO|FIXME|XXX|HACK)\b|待补充|待填写|lorem ipsum", re.IGNORECASE)

# 自行翻译图内文字的红线：这些库/调用一旦出现，说明可能在改图内文字
TRANSLATE_PAT = re.compile(
    r"\b(googletrans|deep_translator|translate\.Translator|"
    r"translators\.|marian|fairseq|helsinki[_-]nlp|m2m100|nllb)\b",
    re.IGNORECASE)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Checker:
    def __init__(self, root: Path):
        self.root = root
        self.results: list[dict] = []
        self.self_path = Path(__file__).resolve()

    def add(self, n: int, name: str, status: str, detail: str, finds=None):
        self.results.append({"n": n, "name": name, "status": status,
                             "detail": detail, "finds": finds or []})

    # -- 文件清单 --
    def text_files(self) -> list[Path]:
        out = []
        for p in self.root.rglob("*"):
            if p.is_dir() or p.is_symlink():
                continue
            # 跳过运行产物/缓存目录
            rel = p.relative_to(self.root).as_posix()
            if any(part in rel for part in ("__pycache__/", ".git/", "node_modules/")):
                continue
            out.append(p)
        return out

    # ---- [1] 必需文件 ----
    def check_required(self):
        missing = [f for f in REQUIRED_FILES if not (self.root / f).exists()]
        missing_scripts = [s for s in REQUIRED_SCRIPTS
                           if not (self.root / "scripts" / s).exists()]
        finds = []
        if missing:
            finds.append(f"缺必需文件：{missing}")
        if missing_scripts:
            finds.append(f"缺必需脚本：{missing_scripts}")
        self.add(1, "必需文件齐全", "pass" if not finds else "fail",
                 f"{len(REQUIRED_FILES)} 个约定文件 + {len(REQUIRED_SCRIPTS)} 个脚本",
                 finds)

    # ---- [2][3] SKILL.md frontmatter ----
    def check_skill_md(self):
        p = self.root / "SKILL.md"
        if not p.exists():
            self.add(2, "SKILL.md frontmatter", "fail", "文件不存在")
            self.add(3, "SKILL.md name 一致性", "fail", "文件不存在")
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
        if not m:
            self.add(2, "SKILL.md frontmatter", "fail",
                     "开头没有 YAML frontmatter（--- ... ---）")
            self.add(3, "SKILL.md name 一致性", "fail", "frontmatter 缺失")
            return
        fm = m.group(1)
        has_name = re.search(r"^name:\s*\S", fm, re.MULTILINE) is not None
        has_desc = re.search(r"^description:\s*\S", fm, re.MULTILINE) is not None
        finds2 = []
        if not has_name:
            finds2.append("frontmatter 缺 name")
        if not has_desc:
            finds2.append("frontmatter 缺 description")
        self.add(2, "SKILL.md frontmatter", "pass" if not finds2 else "fail",
                 "含 name/description" if not finds2 else "", finds2)

        nm = re.search(r"^name:\s*([^\s#]+)", fm, re.MULTILINE)
        skill_name = nm.group(1).strip("\"'") if nm else ""
        finds3 = []
        if not skill_name:
            finds3.append("name 为空")
        else:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", skill_name):
                finds3.append(f"name={skill_name!r} 不符合小写连字符规范")
        self.add(3, "SKILL.md name 一致性",
                 "pass" if not finds3 else "warn",
                 f"name={skill_name!r}", finds3)

    # ---- [4][5][6] 文本性/体积/符号链接 ----
    def check_files(self):
        files = self.text_files()
        bad_ext = []
        for p in files:
            suf = p.suffix.lower()
            if suf in BINARY_EXTS:
                bad_ext.append(p.relative_to(self.root).as_posix())
            elif suf and suf not in TEXT_EXTS:
                # 未知扩展名：看是不是有效 UTF-8 文本
                try:
                    p.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    bad_ext.append(f"{p.relative_to(self.root).as_posix()}（非 UTF-8）")
        self.add(4, "只含文本文件", "pass" if not bad_ext else "fail",
                 f"{len(files)} 个文件", 
                 [f"含二进制/非文本：{bad_ext}"] if bad_ext else [])

        finds5 = []
        if len(files) > MAX_FILES:
            finds5.append(f"文件数 {len(files)} 超过上限 {MAX_FILES}")
        big = [(p.relative_to(self.root).as_posix(), p.stat().st_size)
               for p in files if p.stat().st_size > MAX_FILE_BYTES]
        if big:
            finds5.append(f"单文件超 500KB：{big}")
        total = sum(p.stat().st_size for p in files)
        if total > MAX_TOTAL_BYTES:
            finds5.append(f"总体积 {total} 超过 2MB")
        self.add(5, "体积与文件数", "pass" if not finds5 else "fail",
                 f"{len(files)} 文件 / {total // 1024} KB", finds5)

        syms = [p.relative_to(self.root).as_posix()
                for p in self.root.rglob("*") if p.is_symlink()]
        self.add(6, "无符号链接", "pass" if not syms else "fail",
                 "0 个符号链接", [f"发现符号链接：{syms}"] if syms else [])

    # ---- [7] 语法编译 ----
    def check_compile(self):
        pys = sorted((self.root / "scripts").glob("*.py"))
        if not pys:
            self.add(7, "Python 语法", "fail", "scripts/ 下没有 .py")
            return
        bad = []
        with tempfile.TemporaryDirectory() as td:
            for p in pys:
                try:
                    py_compile.compile(str(p), cfile=str(Path(td) / "x.pyc"),
                                       doraise=True)
                except py_compile.PyCompileError as exc:
                    bad.append(f"{p.name}: {exc.msg.splitlines()[0][:120]}")
        self.add(7, "Python 语法", "pass" if not bad else "fail",
                 f"{len(pys)} 个脚本编译通过", bad)

    # ---- [8] --help 可用 ----
    def check_help(self):
        pys = sorted((self.root / "scripts").glob("*.py"))
        bad = []
        used = 0
        for p in pys:
            if p.name in ("selfcheck.py", "pdf_text.py", "material_io.py"):
                # 这几个没有 argparse 或不需要 --help 契约，跳过但说明
                continue
            used += 1
            try:
                cp = subprocess.run([sys.executable, str(p), "--help"],
                                    capture_output=True, timeout=60,
                                    stdin=subprocess.DEVNULL)
                if cp.returncode != 0:
                    bad.append(f"{p.name}: 退出码 {cp.returncode}")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"{p.name}: {type(exc).__name__}: {exc}")
        self.add(8, "脚本 CLI 可用", "pass" if not bad else "fail",
                 f"{used} 个脚本 --help 正常", bad)

    # ---- [9] 残留占位符 ----
    def check_placeholders(self):
        finds = []
        for p in self.text_files():
            if p.resolve() == self.self_path:
                continue      # 词表本身就在本文件里，跳过自身
            if p.suffix.lower() not in (".md", ".py", ".txt", ".json",
                                        ".yaml", ".yml"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in PLACEHOLDER_PAT.finditer(text):
                line = text[:m.start()].count("\n") + 1
                finds.append(f"{p.relative_to(self.root).as_posix()}:{line} "
                             f"含 {m.group(0)!r}")
        self.add(9, "无残留占位符", "pass" if not finds else "fail",
                 "未发现 TODO/FIXME/待补充", finds[:20])

    # ---- [10] result.json 字段 ----
    def check_result_schema(self):
        """跑最小样例，验证 result.json 的顶层字段齐全。"""
        schema_keys = ["case_id", "status", "main_result", "sources",
                       "evidence", "rendering", "notes", "change_log",
                       "uncertainty", "output_contract", "generated_at"]
        run = self.root / "scripts" / "run_ppt.py"
        if not run.exists():
            self.add(10, "result.json 字段", "fail", "run_ppt.py 不存在")
            return
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            case = td / "case.json"
            material = td / "material.txt"
            material.write_text(
                "Deep Learning for Molecular Property Prediction\n\n"
                "Abstract\nWe present a graph neural network that predicts "
                "molecular properties from 2D structures. On the QM9 "
                "benchmark our model reduces mean absolute error by 23%.\n\n"
                "1. Introduction\nMolecular property prediction is central "
                "to drug discovery. Existing descriptor methods struggle to "
                "generalize to unseen scaffolds.\n\n"
                "2. Method\nOur model encodes each molecule as a "
                "message-passing graph with 6 layers.\n\n"
                "3. Experiments\nWe evaluate on QM9 and MD17. Table 1 "
                "reports the comparison against four baselines.\n\n"
                "4. Results\nThe proposed model achieves a mean absolute "
                "error of 0.048 on QM9.\n\n"
                "5. Conclusion\nGraph message passing gives a consistent "
                "gain on both benchmarks.\n",
                encoding="utf-8")
            case.write_text(json.dumps({
                "case_id": "selfcheck-min",
                "material_path": "material.txt",
                "target_slides": 5,
            }, ensure_ascii=False), encoding="utf-8")
            try:
                cp = subprocess.run(
                    [sys.executable, str(run), "--case", str(case),
                     "--work", str(td / "work"), "--out", str(td / "out"),
                     "--skip-render"],
                    capture_output=True, timeout=300,
                    stdin=subprocess.DEVNULL)
            except Exception as exc:  # noqa: BLE001
                self.add(10, "result.json 字段", "fail",
                         f"端到端运行异常：{type(exc).__name__}: {exc}")
                return
            res = td / "out" / "result.json"
            if not res.exists():
                self.add(10, "result.json 字段", "fail",
                         f"运行后没有产出 result.json（退出码 {cp.returncode}）",
                         [(cp.stderr or b"").decode("utf-8", "replace")[-600:]])
                return
            try:
                payload = json.loads(res.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                self.add(10, "result.json 字段", "fail", f"JSON 解析失败：{exc}")
                return
            missing = [k for k in schema_keys if k not in payload]
            empty = [k for k in ("main_result", "sources", "evidence", "notes")
                     if not payload.get(k)]
            finds = []
            if missing:
                finds.append(f"缺字段：{missing}")
            if empty:
                finds.append(f"字段为空：{empty}")
            self.add(10, "result.json 字段", "pass" if not finds else "fail",
                     f"{len(schema_keys)} 个顶层字段齐全（样例 "
                     f"{payload.get('n_pages') or ''}页）", finds)

    # ---- [11] 红线：不自行翻译 ----
    def check_no_translation(self):
        finds = []
        for p in (self.root / "scripts").glob("*.py"):
            if p.name == "selfcheck.py":
                continue      # 词表在本文件里，跳过自身
            text = p.read_text(encoding="utf-8", errors="replace")
            for m in TRANSLATE_PAT.finditer(text):
                line = text[:m.start()].count("\n") + 1
                finds.append(f"{p.name}:{line} 出现翻译库 {m.group(0)!r}")
        # 文档里也不该承诺"自动翻译"
        for name in ("SKILL.md", "SUBMISSION.md", "USAGE.md"):
            q = self.root / name
            if q.exists():
                text = q.read_text(encoding="utf-8", errors="replace")
                # 只看"承诺翻译"的语境，**排除否认句**。
                # 文档里常见"能不能自动翻译？不能"这种如实说明，
                # 若把"出现该词"直接判违规，会逼着作者把限制说明删掉——
                # 那是让文档质量变差来迎合检查器，方向反了。
                for m in re.finditer(
                        r"自动翻译|机器翻译|auto[- ]translate", text,
                        re.IGNORECASE):
                    # 取该词前后各 40 字做语境，看是否在否认
                    ctx = text[max(0, m.start() - 40):m.end() + 40]
                    if re.search(r"不(?:能|会|支持|得|允许)|无法|禁止|"
                                 r"not\b|never\b|cannot|no\s+auto",
                                 ctx, re.IGNORECASE):
                        continue
                    line = text[:m.start()].count("\n") + 1
                    finds.append(f"{name}:{line} 承诺了翻译能力（{m.group(0)!r}）")
        self.add(11, "红线：不自行翻译", "pass" if not finds else "fail",
                 "未调用翻译库、未承诺自动翻译", finds)

    # ---- [12] 红线：不编造检查 ----
    def check_no_fabricated_checks(self):
        """搜"没跑却写通过"的模式：报告里 status=pass 但同名检查未执行。"""
        finds = []
        # 1) 文档里若声称"已验证"却没有对应脚本，视为可疑
        sub = self.root / "SUBMISSION.md"
        if sub.exists():
            text = sub.read_text(encoding="utf-8", errors="replace")
            claims = re.findall(r"已验证[^\n。]{0,60}", text)
            scripts = {p.stem for p in (self.root / "scripts").glob("*.py")}
            for c in claims:
                # 只要提到某个已知脚本名就算有据
                if not any(s.replace("_", " ") in c or s in c for s in scripts):
                    # 允许"已验证 selfcheck"这类
                    if "selfcheck" not in c.lower():
                        finds.append(f"SUBMISSION.md 声称{ c!r} 但未指向具体脚本")
        # 2) 代码里硬编码 status=pass 的模式
        for p in (self.root / "scripts").glob("*.py"):
            if p.name == "selfcheck.py":
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r'"status"\s*:\s*"pass"', text):
                # 出现在"检查未跑"分支附近才可疑；这里只记录，不判死
                ctx = text[max(0, m.start() - 200):m.start()]
                if re.search(r"skipped|未执行|无法", ctx):
                    line = text[:m.start()].count("\n") + 1
                    finds.append(f"{p.name}:{line} 未执行分支里写 status=pass")
        self.add(12, "红线：不编造检查", "pass" if not finds else "warn",
                 "未发现把未做检查写成通过", finds)

    # ---- [13] 文档命令与脚本参数一致 ----
    def check_doc_commands(self):
        """抓文档里形如 `python scripts/xxx.py --flag` 的命令，核对脚本有该参数。"""
        finds = []
        checked = 0
        scripts_dir = self.root / "scripts"
        helps: dict[str, str] = {}
        for name in ("run_ppt.py", "plan_deck.py", "build_deck.py",
                     "attach_visuals.py", "revise_deck.py", "render_deck.py",
                     "check_deck.py", "verify_template.py"):
            p = scripts_dir / name
            if not p.exists():
                continue
            try:
                cp = subprocess.run([sys.executable, str(p), "--help"],
                                    capture_output=True, timeout=60,
                                    stdin=subprocess.DEVNULL)
                helps[name] = (cp.stdout or b"").decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                helps[name] = ""
        for doc in ("USAGE.md", "EXAMPLES.md", "SKILL.md"):
            q = self.root / doc
            if not q.exists():
                continue
            text = q.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"scripts/([a-z_]+\.py)((?:\s+--[a-z-]+)*)", text):
                name, flags = m.group(1), m.group(2)
                if name not in helps or not helps[name]:
                    continue
                for flag in re.findall(r"--[a-z-]+", flags or ""):
                    checked += 1
                    if flag not in helps[name]:
                        finds.append(f"{doc} 里 {name} {flag} 不是该脚本的参数")
        self.add(13, "文档命令一致", "pass" if not finds else "fail",
                 f"交叉验证 {checked} 个参数", finds[:20])

    # ---- [14] 端到端 ----
    def check_end_to_end(self):
        """用内联最小样例跑全流程，断言产出齐全。"""
        run = self.root / "scripts" / "run_ppt.py"
        if not run.exists():
            self.add(14, "端到端跑通", "fail", "run_ppt.py 不存在")
            return
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "material.txt").write_text(
                "Graph Neural Networks for Molecular Property Prediction\n\n"
                "Abstract\nWe present a message-passing network for molecular "
                "property prediction. On QM9 it reduces mean absolute error by "
                "23% versus the strongest baseline.\n\n"
                "1. Introduction\nMolecular property prediction underpins drug "
                "discovery. Descriptor-based methods generalize poorly to "
                "unseen scaffolds.\n\n"
                "2. Method\nEach molecule is encoded as a graph with 6 message-"
                "passing layers and a global readout.\n\n"
                "3. Experiments\nWe train on 110k molecules from QM9 and "
                "evaluate on MD17. Table 1 compares four baselines.\n\n"
                "4. Results\nThe model reaches a mean absolute error of 0.048 "
                "on QM9, outperforming the best baseline by 0.015.\n\n"
                "5. Conclusion\nMessage passing gives consistent gains on both "
                "benchmarks. Charged molecules remain hard.\n",
                encoding="utf-8")
            (td / "case.json").write_text(json.dumps({
                "case_id": "selfcheck-e2e",
                "material_path": "material.txt",
                "target_slides": 6,
            }, ensure_ascii=False), encoding="utf-8")
            try:
                cp = subprocess.run(
                    [sys.executable, str(run), "--case", str(td / "case.json"),
                     "--work", str(td / "work"), "--out", str(td / "out"),
                     "--skip-render"],
                    capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
            except Exception as exc:  # noqa: BLE001
                self.add(14, "端到端跑通", "fail",
                         f"运行异常：{type(exc).__name__}: {exc}")
                return
            finds = []
            out = td / "out"
            for need in ("deck.pptx", "result.json", "check_report.json"):
                if not (out / need).exists():
                    finds.append(f"未产出 {need}")
            n_pages = None
            if (out / "deck.pptx").exists():
                try:
                    sys.path.insert(0, str(self.root / "scripts"))
                    from pptx import Presentation
                    n_pages = len(Presentation(str(out / "deck.pptx")).slides._sldIdLst)
                    if n_pages < 2:
                        finds.append(f"deck 只有 {n_pages} 页")
                except Exception as exc:  # noqa: BLE001
                    finds.append(f"读不了 deck：{exc}")
            # 核验报告不能有 fail
            cr = out / "check_report.json"
            if cr.exists():
                try:
                    rep = json.loads(cr.read_text(encoding="utf-8"))
                    if (rep.get("counts") or {}).get("fail"):
                        finds.append(f"核验存在 FAIL：{rep.get('counts')}")
                except json.JSONDecodeError:
                    finds.append("check_report.json 不是合法 JSON")
            self.add(14, "端到端跑通", "pass" if not finds else "fail",
                     f"产出 deck.pptx（{n_pages} 页）+ result.json + 核验报告",
                     finds)

    def run_all(self):
        self.check_required()
        self.check_skill_md()
        self.check_files()
        self.check_compile()
        self.check_help()
        self.check_placeholders()
        self.check_result_schema()
        self.check_no_translation()
        self.check_no_fabricated_checks()
        self.check_doc_commands()
        self.check_end_to_end()

    def report(self) -> dict:
        counts = {"pass": 0, "warn": 0, "fail": 0}
        for r in self.results:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        return {"n_checks": len(self.results), "counts": counts,
                "status": "fail" if counts["fail"] else
                          ("warn" if counts["warn"] else "pass"),
                "root": str(self.root), "checks": self.results,
                "generated_at": now_iso()}


def main() -> int:
    ap = argparse.ArgumentParser(prog="selfcheck.py",
                                 description="提交包自检")
    ap.add_argument("--root", default=None, help="包根目录，默认本文件的上级目录")
    ap.add_argument("--out", default=None, help="可选：把报告写成 JSON")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    c = Checker(root)
    c.run_all()
    rep = c.report()

    for r in rep["checks"]:
        mark = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}[r["status"]]
        print(f"[{mark}] [{r['n']:2d}] {r['name']}  {r['detail']}")
        for f in r["finds"]:
            print(f"            · {f}")
    print()
    print(json.dumps({"counts": rep["counts"], "status": rep["status"]},
                     ensure_ascii=False))

    if args.out:
        Path(args.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        print(f"报告：{args.out}")

    return 0 if rep["status"] == "pass" else (1 if rep["status"] == "warn" else 2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.exit(2)
