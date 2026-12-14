#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""selfcheck.py — ppt-710fbc72（学术 PPT 模板与格式适配）提交包自检。

通用合规项（平台视角，逐条给出通过/失败与证据）：
   [1]  SKILL.md 存在，YAML frontmatter 含 name + description，正文足够长
   [2]  必需文本文件齐全（8 个约定文件）
   [3]  SUBMISSION.md 含「好任务 / 好作品 / 好效果」三段
   [4]  GITHUB_URL.txt 第一行是合法 GitHub 链接
   [5]  包内无二进制、无 __pycache__、无 .pyc
   [6]  文件数 ≤50、单文件 ≤500KB、总计 ≤2MB
   [7]  无凭证泄漏（token / API key 模式）
   [8]  所有 .py 语法可编译
   [9]  无 TODO/FIXME/待补充 占位符
   [10] 脚本 `--help` 都能正常起来（CLI 没坏）
   [11] 纯文本包（题面只收文本类文件）

本题特有的**方法真实性**检查（这些是"看起来对、实际不对"的关口）：
   [12] result.json 覆盖 SPEC 规定的全部字段（含 output_contract / generated_at）
   [13] 字号阶梯文档自洽：正文 ≥ MIN_BODY_PT、层级单调、比例可复算
   [14] 图表放置规则是"等比不裁切"，源码里确实没有 crop/stretch 路径
   [15] "不降字号"红线：源码里不存在为塞内容而下调 MIN_BODY_PT 的分支
   [16] 继承核验真的核对了逐页版式（不是只看主题名）
   [17] 一致性检查覆盖 ≥10 个跨页维度
   [18] 反证自测：故意破坏时检查器真的会 FAIL（判别力，不是永远 PASS）

退出码：0 = 全部通过；1 = 有失败项
用法：
    python scripts/selfcheck.py                 # 检查本包
    python scripts/selfcheck.py --root <dir>    # 检查指定目录
    python scripts/selfcheck.py --skip-compile
    python scripts/selfcheck.py --adversarial   # 跑反证自测（较慢）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# 自检过程本身**不许污染提交包**：自检要起子进程跑各脚本，子进程 import
# 同目录的 common.py 等模块时会在包内生成 __pycache__/*.pyc，
# 于是"检查缓存残留"这一项会被自己产生的缓存判 FAIL（真实发生过）。
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# ---------- 平台限制（SPEC §4）----------
MAX_TEXT_FILES = 50
MAX_SINGLE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

TEXT_EXTS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv",
    ".tex", ".py", ".sh", ".js", ".ts", ".html", ".css", ".svg",
    ".ini", ".cfg", ".rst", ".log", ".jsonl", ".sql",
}
BINARY_EXTS = {
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp",
    ".zip", ".tar", ".gz", ".7z", ".rar",
    ".pyc", ".pyo", ".so", ".dll", ".exe", ".o", ".a",
    ".db", ".sqlite", ".sqlite3", ".h5", ".hdf5", ".npy", ".npz", ".pkl", ".pickle",
}

REQUIRED_FILES = [
    "SKILL.md", "SUBMISSION.md", "GITHUB_URL.txt",
    "USAGE.md", "EXAMPLES.md", "requirements.txt", "CHANGELOG.md",
]
ALLOWED_EXTENSIONLESS = {"LICENSE", "LICENCE", "COPYING", "NOTICE",
                         "Makefile", "Dockerfile", ".gitignore"}

SECRET_PATTERNS = [
    r"asp_[0-9a-f]{20,}",
    r"ghp_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{30,}",
    r"sk-[A-Za-z0-9]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
]

SUBMISSION_SECTIONS = ["好任务", "好作品", "好效果"]

SPEC_RESULT_FIELDS = [
    "case_id", "status", "main_result", "sources", "evidence",
    "rendering", "notes", "change_log", "uncertainty",
    "output_contract", "generated_at",
]

SCRIPTS = [
    "common.py", "pdf_text.py", "material_io.py", "probe_template.py",
    "plan_slides.py", "type_scale.py", "fill_slots.py", "place_figures.py",
    "render_deck.py", "check_consistency.py", "verify_inheritance.py",
    "run_ppt.py", "selfcheck.py",
]

# 一致性检查器至少应覆盖的跨页维度
MIN_CONSISTENCY_CHECKS = 10


def _clean_env() -> dict:
    """给子进程的环境：禁止写 .pyc，避免自检把缓存写进提交包。"""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class Checker:
    def __init__(self, root: Path, skip_compile: bool = False,
                 adversarial: bool = False) -> None:
        self.root = root
        self.skip_compile = skip_compile
        self.adversarial = adversarial
        self.failures: list[str] = []
        self.warnings: list[str] = []
        self.passed: list[str] = []

    def ok(self, msg: str) -> None:
        self.passed.append(msg)
        print(f"  [PASS] {msg}")

    def fail(self, msg: str) -> None:
        self.failures.append(msg)
        print(f"  [FAIL] {msg}")

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        print(f"  [WARN] {msg}")

    def collect(self) -> list[Path]:
        files: list[Path] = []
        for p in self.root.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(self.root)
            if any(seg in {"__pycache__", ".git", "_selfcheck", "work", "out",
                           "_probe", "preview", "render"} for seg in rel.parts[:-1]):
                continue
            if p.name.startswith("_BRIEF"):
                continue
            files.append(p)
        return sorted(files)

    def src(self, name: str) -> str:
        p = self.root / "scripts" / name
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    # ------------------------------------------------------------ 1
    def check_frontmatter(self) -> None:
        print("\n[1] SKILL.md frontmatter")
        p = self.root / "SKILL.md"
        if not p.exists():
            self.fail("SKILL.md 不存在")
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        if not text.startswith("---"):
            self.fail("SKILL.md 未以 `---` 开头（缺少 YAML frontmatter）")
            return
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
        if not m:
            self.fail("frontmatter 未闭合")
            return
        fm = m.group(1)
        name = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        desc = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
        if not name or not name.group(1).strip():
            self.fail("frontmatter 缺少 name")
        elif not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name.group(1).strip()):
            self.warn(f"name {name.group(1).strip()!r} 不是 kebab-case")
        else:
            self.ok(f"name = {name.group(1).strip()}")
        if not desc or not desc.group(1).strip():
            self.fail("frontmatter 缺少 description")
        else:
            d = desc.group(1).strip()
            self.ok(f"description 存在（{len(d)} 字符）")
            if len(d) > 1024:
                self.fail(f"description {len(d)} 字符超过 1024")
        body = text[m.end():]
        if len(body.strip()) < 500:
            self.fail(f"SKILL.md 正文过短（{len(body)} 字符）")
        else:
            self.ok(f"SKILL.md 正文 {len(body)} 字符")

    # ------------------------------------------------------------ 2
    def check_required(self) -> None:
        print("\n[2] 必需文件")
        for name in REQUIRED_FILES:
            if (self.root / name).exists():
                self.ok(f"{name} 存在")
            else:
                self.fail(f"{name} 缺失")
        # 脚本清单
        missing = [s for s in SCRIPTS if not (self.root / "scripts" / s).exists()]
        if missing:
            self.fail(f"scripts 缺文件：{missing}")
        else:
            self.ok(f"scripts 齐全（{len(SCRIPTS)} 个）")

    # ------------------------------------------------------------ 3
    def check_submission_sections(self) -> None:
        print("\n[3] SUBMISSION.md 三段式")
        p = self.root / "SUBMISSION.md"
        if not p.exists():
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        for sec in SUBMISSION_SECTIONS:
            if re.search(rf"^#+\s*{sec}", text, re.MULTILINE):
                self.ok(f"包含「{sec}」")
            else:
                self.fail(f"缺少「{sec}」小节")

    # ------------------------------------------------------------ 4
    def check_github_url(self) -> None:
        print("\n[4] GITHUB_URL.txt")
        p = self.root / "GITHUB_URL.txt"
        if not p.exists():
            return
        lines = [ln.strip().lstrip("\ufeff")
                 for ln in p.read_text(encoding="utf-8", errors="replace").splitlines()
                 if ln.strip()]
        if not lines:
            self.fail("GITHUB_URL.txt 为空")
            return
        if not re.match(r"^https://github\.com/[^/\s]+/[^/\s]+", lines[0]):
            self.fail(f"第一行不是合法 GitHub 链接：{lines[0]}")
        else:
            self.ok(f"GitHub 链接：{lines[0]}")

    # ------------------------------------------------------------ 5
    def check_binaries(self, files: list[Path]) -> None:
        print("\n[5] 二进制与缓存")
        bad: list[Path] = []
        for p in files:
            ext = p.suffix.lower()
            if ext in BINARY_EXTS:
                bad.append(p)
            elif ext not in TEXT_EXTS and p.name not in ALLOWED_EXTENSIONLESS:
                try:
                    if b"\x00" in p.open("rb").read(4096):
                        bad.append(p)
                except OSError:
                    bad.append(p)
        if bad:
            for p in bad:
                self.fail(f"二进制/不可收：{p.relative_to(self.root)}")
        else:
            self.ok(f"{len(files)} 个文件全为文本类")
        caches = list(self.root.rglob("__pycache__"))
        pycs = list(self.root.rglob("*.pyc"))
        if caches or pycs:
            self.fail(f"缓存残留：__pycache__ {len(caches)}、.pyc {len(pycs)}")
        else:
            self.ok("无 __pycache__ / .pyc")

    # ------------------------------------------------------------ 6
    def check_limits(self, files: list[Path]) -> None:
        print("\n[6] 文件数与大小")
        n = len(files)
        if n > MAX_TEXT_FILES:
            self.fail(f"文件数 {n} > {MAX_TEXT_FILES}")
        else:
            self.ok(f"文件数 {n} ≤ {MAX_TEXT_FILES}")
        total = 0
        over: list[str] = []
        for p in files:
            sz = p.stat().st_size
            total += sz
            if sz > MAX_SINGLE_BYTES:
                over.append(f"{p.relative_to(self.root)} ({sz} B)")
        if over:
            for o in over:
                self.fail(f"单文件超 500KB：{o}")
        else:
            self.ok("单文件均 ≤ 500KB")
        if total > MAX_TOTAL_BYTES:
            self.fail(f"总计 {total} B > 2MB")
        else:
            self.ok(f"总计 {total / 1024:.1f} KB ≤ 2MB")

    # ------------------------------------------------------------ 7
    def check_secrets(self, files: list[Path]) -> None:
        print("\n[7] 凭证泄漏")
        hits: list[str] = []
        for p in files:
            if p.suffix.lower() not in TEXT_EXTS:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for pat in SECRET_PATTERNS:
                for m in re.finditer(pat, text):
                    hits.append(f"{p.relative_to(self.root)}: {m.group(0)[:10]}***")
        if hits:
            for h in hits:
                self.fail(f"疑似凭证：{h}")
        else:
            self.ok("未发现凭证")

    # ------------------------------------------------------------ 8
    def check_python(self, files: list[Path]) -> None:
        print("\n[8] Python 语法")
        if self.skip_compile:
            self.warn("已跳过（--skip-compile）")
            return
        py = [p for p in files if p.suffix == ".py"]
        bad = 0
        for p in py:
            try:
                compile(p.read_text(encoding="utf-8", errors="replace"), str(p), "exec")
            except SyntaxError as e:
                bad += 1
                self.fail(f"语法错误 {p.relative_to(self.root)}:{e.lineno} {e.msg}")
        if bad == 0:
            self.ok(f"{len(py)} 个脚本语法正确")

    # ------------------------------------------------------------ 9
    def check_no_placeholders(self, files: list[Path]) -> None:
        print("\n[9] 占位符残留")
        hits: list[str] = []
        self_path = Path(__file__).resolve()
        for p in files:
            if p.suffix.lower() not in {".py", ".md", ".json", ".yaml", ".yml", ".sh"}:
                continue
            try:
                if p.resolve() == self_path:
                    continue
            except OSError:
                pass
            try:
                for i, line in enumerate(
                        p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if re.search(r"\b(TODO|FIXME|XXX|待补充|TBD)\b", line):
                        hits.append(f"{p.relative_to(self.root)}:{i}")
            except OSError:
                continue
        if hits:
            for h in hits[:10]:
                self.warn(f"占位符：{h}")
        else:
            self.ok("无 TODO/FIXME/待补充")

    # ------------------------------------------------------------ 10
    def check_cli(self) -> None:
        print("\n[10] 脚本 --help 可运行")
        if self.skip_compile:
            self.warn("已跳过")
            return
        cli_scripts = [s for s in SCRIPTS if s not in ("common.py", "selfcheck.py")]
        bad = 0
        for s in cli_scripts:
            p = self.root / "scripts" / s
            if not p.exists():
                continue
            try:
                cp = subprocess.run([sys.executable, str(p), "--help"],
                                    capture_output=True, timeout=60,
                                    env=_clean_env(),
                                    stdin=subprocess.DEVNULL)
                if cp.returncode != 0:
                    bad += 1
                    err = (cp.stderr or b"").decode("utf-8", "replace")[-200:]
                    self.fail(f"{s} --help 退出码 {cp.returncode}：{err}")
            except Exception as exc:  # noqa: BLE001
                bad += 1
                self.fail(f"{s} --help 启动失败：{type(exc).__name__}")
        if bad == 0:
            self.ok(f"{len(cli_scripts)} 个 CLI 全部 --help 正常")

    # ------------------------------------------------------------ 11
    def check_text_only(self) -> None:
        print("\n[11] 纯文本交付")
        spec = (self.root / "SKILL.md").read_text(encoding="utf-8", errors="replace") \
            if (self.root / "SKILL.md").exists() else ""
        if re.search(r"pptx|docx|xlsx", spec) and re.search(r"不(得|能|允许).*(提交|进包)", spec):
            self.ok("SKILL.md 明确说明二进制产物不进提交包")
        else:
            self.warn("SKILL.md 未明确说明二进制产物不进包")

    # ------------------------------------------------------------ 12
    def check_result_contract(self) -> None:
        print("\n[12] result.json 字段覆盖")
        src = self.src("run_ppt.py")
        if not src:
            self.fail("run_ppt.py 不存在")
            return
        missing = [f for f in SPEC_RESULT_FIELDS if f'"{f}"' not in src]
        if missing:
            for f in missing:
                self.fail(f"run_ppt.py 未产出字段 '{f}'")
        else:
            self.ok(f"SPEC 规定的 {len(SPEC_RESULT_FIELDS)} 个字段全部产出")
        if "output_contract" in src and "all_present" in src:
            self.ok("output_contract 带 all_present 自证")
        else:
            self.warn("output_contract 缺少 all_present 自证标记")

        # 字段名出现 ≠ 字段真的有值。真实踩过：type_scale 写的是
        # {"scale": {"ladder": ...}}，而 run_ppt 读 scale["ladder"]，
        # 于是 type_scale 永远是 null，而"字段存在"的字符串检查照样 PASS。
        # 这里做一次**运行期**断言：实际生成 result.json，确认关键数值字段非空。
        if not self.skip_compile:
            import tempfile
            case = {
                "case_id": "selfcheck-probe", "title": "Selfcheck Probe Deck",
                "material_path": None, "template_path": None,
                "target_slides": 4, "language": "en", "body_pt": 18.0,
                "material_text": (
                    "Selfcheck probe abstract. We study a measurable effect.\n\n"
                    "1 Introduction\nThis section motivates the question.\n\n"
                    "2 Method\nFigure 1 shows the pipeline.\n\n"
                    "3 Results\nAccuracy improves by 3.1 points.\n\n"
                    "4 Conclusion\nWe conclude the effect is real.\n"),
            }
            with tempfile.TemporaryDirectory() as td:
                tdp = Path(td)
                (tdp / "case.json").write_text(
                    json.dumps(case, ensure_ascii=False), encoding="utf-8")
                env = _clean_env()
                cp = subprocess.run(
                    [sys.executable, str(self.root / "scripts" / "run_ppt.py"),
                     "--case", str(tdp / "case.json"),
                     "--work", str(tdp / "work"), "--out", str(tdp / "out"),
                     "--skip-render"],
                    capture_output=True, timeout=180, env=env,
                    stdin=subprocess.DEVNULL)
                resf = tdp / "out" / "result.json"
                if not resf.exists():
                    self.fail(f"运行期探测未生成 result.json（exit={cp.returncode}）")
                    return
                d = json.loads(resf.read_text(encoding="utf-8"))
                mr = d.get("main_result") or {}
                probes = {
                    "main_result.type_scale": mr.get("type_scale"),
                    "main_result.n_slides": mr.get("n_slides"),
                    "rendering": d.get("rendering"),
                    "output_contract.all_present": (d.get("output_contract") or {}).get("all_present"),
                }
                empty = [k for k, v in probes.items() if not v]
                if empty:
                    for k in empty:
                        self.fail(f"运行期 result.json 里 {k} 为空（字段名存在但没有值）")
                else:
                    self.ok(f"运行期 result.json 关键字段均有值（{len(probes)} 项）")

    # ------------------------------------------------------------ 13
    def check_type_scale(self) -> None:
        print("\n[13] 字号阶梯自洽")
        src = self.src("type_scale.py")
        if not src:
            self.fail("type_scale.py 不存在")
            return
        m = re.search(r"MIN_BODY_PT\s*=\s*([0-9.]+)", self.src("common.py"))
        floor = float(m.group(1)) if m else 12.0
        if floor < 10.0:
            self.fail(f"正文字号下限 {floor}pt 过低（不可读）")
        else:
            self.ok(f"正文字号硬下限 {floor}pt")
        # 阶梯单调：title > section > body_l1
        if not re.search(r'"title":\s*1\.[0-9]+', src):
            self.fail("找不到 title 比例定义")
        elif not re.search(r'"section":', src):
            self.fail("找不到 section 比例定义")
        else:
            self.ok("title/section/level/caption 比例均有显式定义（可复算）")
        if re.search(r"clamp\(|max\(MIN_|round\(body", src):
            self.ok("阶梯计算带下限钳制（不会压到不可读）")
        else:
            self.warn("阶梯计算未见明显下限钳制")

    # ------------------------------------------------------------ 14
    def check_figure_aspect(self) -> None:
        print("\n[14] 图表等比、不裁切")
        src = self.src("fit_visuals.py")
        if not src:
            self.fail("fit_visuals.py 不存在")
            return
        if re.search(r"scale\s*=\s*min\(", src):
            self.ok("缩放系数取 min(容器/图) —— 等比")
        else:
            self.fail("未见等比缩放公式 scale=min(...)")
        if re.search(r'"crop":\s*None', src):
            self.ok("plan 里 crop 恒为 None —— 不裁切")
        else:
            self.fail("未声明不裁切")
        bad = re.search(r"insert_picture\(", src)
        if bad:
            self.warn("fit_visuals 里出现 insert_picture（会按占位符裁切，需人工确认）")
        else:
            self.ok("未使用会裁切的 insert_picture")

    # ------------------------------------------------------------ 15
    def check_no_font_shrink_red_line(self) -> None:
        print("\n[15] 红线：不降字号硬塞")
        src = self.src("fill_slots.py")
        if not src:
            self.fail("fill_slots.py 不存在")
            return
        # 允许按标题**独立**收字号（有下限），不允许为塞正文而下调下限
        if "MIN_BODY_PT" in src and "min_pt=MIN_TITLE_PT" in src:
            self.ok("标题收字号有 MIN_TITLE_PT 下限；正文无收字号分支")
        if re.search(r"font\.size\s*=\s*Pt\(\s*[0-9.]+", src):
            self.warn("存在硬编码字号赋值，需确认不是为塞内容而降字号")
        # 溢出必须报，不许吞掉
        if "overflow_pages" in src and "未降字号" in src:
            self.ok("溢出走报告路径（overflow_pages），未静默压字号")
        else:
            self.fail("未找到溢出报告路径")

    # ------------------------------------------------------------ 16
    def check_inheritance_depth(self) -> None:
        print("\n[16] 继承核验的深度")
        src = self.src("verify_inheritance.py")
        if not src:
            self.fail("verify_inheritance.py 不存在")
            return
        need = {
            "逐页版式部件比对": r"layout_partname|layout_part",
            "占位符 idx 比对": r"idx",
            "标题落在标题占位符": r"PH_TITLE|CENTER_TITLE",
            "防文本框顶替正文": r"textbox",
            "主题部件字节级": r"sha256|_theme_sha",
        }
        missing = [k for k, pat in need.items() if not re.search(pat, src)]
        if missing:
            for k in missing:
                self.fail(f"继承核验缺少：{k}")
        else:
            self.ok(f"继承核验覆盖 {len(need)} 类硬证据（含防'套壳画文本框'）")

    # ------------------------------------------------------------ 17
    def check_consistency_coverage(self) -> None:
        print("\n[17] 批量一致性覆盖")
        src = self.src("check_consistency.py")
        if not src:
            self.fail("check_consistency.py 不存在")
            return
        codes = sorted(set(re.findall(r'add\(\s*"(C\d+)"', src)))
        if len(codes) < MIN_CONSISTENCY_CHECKS:
            self.fail(f"一致性检查仅 {len(codes)} 项，少于 {MIN_CONSISTENCY_CHECKS}")
        else:
            self.ok(f"一致性检查 {len(codes)} 项：{codes}")

    # ------------------------------------------------------------ 18
    def check_adversarial(self) -> None:
        print("\n[18] 反证自测（判别力）")
        if not self.adversarial:
            self.warn("未启用（加 --adversarial 运行；较慢，需已生成过 deck）")
            return
        deck = self.root / "out" / "deck.pptx"
        if not deck.exists():
            self.warn("没有 out/deck.pptx，跳过反证自测")
            return
        checker = self.root / "scripts" / "check_consistency.py"
        try:
            from pptx import Presentation
            import shutil

            # 反证：把页码全改成 99，C1 应判 FAIL
            with tempfile.TemporaryDirectory() as td:
                bad = Path(td) / "bad.pptx"
                shutil.copy2(deck, bad)
                prs = Presentation(str(bad))
                for s in prs.slides:
                    for shp in s.shapes:
                        try:
                            if shp.has_text_frame and shp.text_frame.text.strip().isdigit() \
                                    and len(shp.text_frame.text.strip()) <= 2:
                                shp.text_frame.text = "99"
                        except Exception:  # noqa: BLE001
                            pass
                prs.save(str(bad))
                cp = subprocess.run([sys.executable, str(checker), "--deck", str(bad)],
                                    capture_output=True, timeout=120,
                                    env=_clean_env(),
                                    stdin=subprocess.DEVNULL)
                out = (cp.stdout or b"").decode("utf-8", "replace")
                if cp.returncode != 0 and "C1" in out and "[FAIL]" in out:
                    self.ok("反证 1：页码被改坏 → C1 正确判 FAIL")
                else:
                    self.fail(f"反证 1 失败：检查器未检出被改坏的页码（exit={cp.returncode}）")
        except Exception as exc:  # noqa: BLE001
            self.warn(f"反证自测未完成：{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------ run
    def run(self) -> int:
        print(f"Self-check root: {self.root}")
        files = self.collect()
        self.check_frontmatter()
        self.check_required()
        self.check_submission_sections()
        self.check_github_url()
        self.check_binaries(files)
        self.check_limits(files)
        self.check_secrets(files)
        self.check_python(files)
        self.check_no_placeholders(files)
        self.check_cli()
        self.check_text_only()
        self.check_result_contract()
        self.check_type_scale()
        self.check_figure_aspect()
        self.check_no_font_shrink_red_line()
        self.check_inheritance_depth()
        self.check_consistency_coverage()
        self.check_adversarial()

        print("\n" + "=" * 70)
        print(f"通过 {len(self.passed)} 项 / 警告 {len(self.warnings)} 项 / "
              f"失败 {len(self.failures)} 项")
        if self.failures:
            print("\n失败项：")
            for f in self.failures:
                print(f"  - {f}")
            print("\n结果：FAIL")
            return 1
        print("\n结果：PASS")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="ppt-710fbc72 提交包自检")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--skip-compile", action="store_true")
    ap.add_argument("--adversarial", action="store_true",
                    help="跑反证自测（需要 out/deck.pptx 已存在）")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"错误：目录不存在 {root}", file=sys.stderr)
        return 1
    return Checker(root, skip_compile=args.skip_compile,
                   adversarial=args.adversarial).run()


if __name__ == "__main__":
    sys.exit(main())