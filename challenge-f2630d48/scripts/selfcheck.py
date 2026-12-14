#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""selfcheck.py — Skill 提交包自检工具

检查项：
  1. SKILL.md 存在且含合法 YAML frontmatter（name + description）
  2. 必需的文本文件齐全
  3. 包内无二进制文件、无 __pycache__、无 .pyc
  4. 文件数与大小符合平台限制（≤50 文本文件，单文件 ≤500KB，总计 ≤2MB）
  5. GITHUB_URL.txt 格式正确
  6. SUBMISSION.md 含三段式标题
 7. 所有 .py 文件语法可编译
 8. 无 token / 密钥泄漏
 9. 无 TODO/FIXME 占位符

额外检查（本题特有）：
10. output_contract 字段在本 Skill 的 result.json 里都有映射出口
11. 红线自检：源码里不出现"自行翻译"的实现（不调用翻译服务/词表）

退出码：0 = 全部通过；1 = 有失败项

用法：
    python scripts/selfcheck.py [--root <skill目录>] [--skip-compile]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Windows 控制台默认 GBK，强制 UTF-8 输出以避免中文/特殊字符崩溃
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# ---------- 平台限制 ----------
MAX_TEXT_FILES = 50
MAX_SINGLE_BYTES = 500 * 1024        # 500 KB
MAX_TOTAL_BYTES = 2 * 1024 * 1024    # 2 MB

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
    "SKILL.md",
    "SUBMISSION.md",
    "GITHUB_URL.txt",
    "USAGE.md",
    "EXAMPLES.md",
    "requirements.txt",
    "CHANGELOG.md",
]

ALLOWED_EXTENSIONLESS = {"LICENSE", "LICENCE", "COPYING", "NOTICE", "Makefile", "Dockerfile"}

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

# output_contract 里常见的字段名 → 本 Skill 是否真的有出口。
# 只要 mapping 表（run_textfix.assemble）里能查到，就算有出口。
CONTRACT_ALIAS_HINTS = [
    "figures", "figure_files", "images", "output_files",
    "label_audit", "label_report", "labels", "label_check",
    "layout", "layout_report",
    "language", "target_language",
    "text_accuracy", "uncertainty", "rendering", "sources",
]

# 这几个字段是 result.json 的**顶层**键（assemble 里直接写在 payload 上），
# 不需要出现在 mapping 表里。若只查 mapping 会把它们误报为"无出口"。
TOPLEVEL_CONTRACT_KEYS = {"uncertainty", "rendering", "sources", "case_id", "status",
                         "main_result", "evidence", "notes", "change_log",
                         "output_contract", "generated_at"}


class Checker:
    def __init__(self, root: Path, skip_compile: bool = False) -> None:
        self.root = root
        self.skip_compile = skip_compile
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
            parts = rel.parts
            if any(seg in {"__pycache__", ".git", "_selfcheck", "work", "out",
                           "_probe", "preview"} for seg in parts[:-1]):
                continue
            if p.name.startswith("_BRIEF"):
                continue
            files.append(p)
        return sorted(files)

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
            self.fail("SKILL.md frontmatter 未闭合（找不到第二个 `---`）")
            return
        fm = m.group(1)
        name = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        desc = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
        if not name or not name.group(1).strip():
            self.fail("frontmatter 缺少 name")
        elif not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name.group(1).strip()):
            self.warn(f"name '{name.group(1).strip()}' 不是标准 kebab-case")
        else:
            self.ok(f"frontmatter name = {name.group(1).strip()}")

        if not desc or not desc.group(1).strip():
            self.fail("frontmatter 缺少 description")
        else:
            d = desc.group(1).strip()
            if len(d) > 1024:
                self.warn(f"description 长度 {len(d)} 超过 1024 字符")
            else:
                self.ok(f"frontmatter description 存在（{len(d)} 字符）")

        body = text[m.end():]
        if len(body.strip()) < 500:
            self.fail("SKILL.md 正文过短（<500 字符），可能内容不足")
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

    # ------------------------------------------------------------ 3
    def check_submission_sections(self) -> None:
        print("\n[3] SUBMISSION.md 三段式")
        p = self.root / "SUBMISSION.md"
        if not p.exists():
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        for sec in SUBMISSION_SECTIONS:
            if re.search(rf"^#+\s*{sec}", text, re.MULTILINE):
                self.ok(f"包含「{sec}」小节")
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
        first = lines[0]
        if not re.match(r"^https://github\.com/[^/\s]+/[^/\s]+", first):
            self.fail(f"第一行不是合法的 GitHub 链接：{first}")
        else:
            self.ok(f"GitHub 链接格式正确：{first}")

    # ------------------------------------------------------------ 5
    def check_binaries(self, files: list[Path]) -> None:
        print("\n[5] 二进制与缓存文件")
        bad: list[Path] = []
        for p in files:
            ext = p.suffix.lower()
            if ext in BINARY_EXTS:
                bad.append(p)
            elif ext not in TEXT_EXTS and p.name not in ALLOWED_EXTENSIONLESS:
                try:
                    head = p.open("rb").read(4096)
                    if b"\x00" in head:
                        bad.append(p)
                except OSError:
                    bad.append(p)
        if bad:
            for p in bad:
                self.fail(f"二进制/不可收文件：{p.relative_to(self.root)}")
        else:
            self.ok("包内无二进制文件")

        caches = list(self.root.rglob("__pycache__"))
        pycs = list(self.root.rglob("*.pyc"))
        if caches or pycs:
            self.fail(f"存在缓存：__pycache__ {len(caches)} 个、.pyc {len(pycs)} 个")
        else:
            self.ok("无 __pycache__ / .pyc")

    # ------------------------------------------------------------ 6
    def check_limits(self, files: list[Path]) -> None:
        print("\n[6] 文件数与大小限制")
        n = len(files)
        if n > MAX_TEXT_FILES:
            self.fail(f"文本文件数 {n} 超过上限 {MAX_TEXT_FILES}")
        else:
            self.ok(f"文本文件数 {n} ≤ {MAX_TEXT_FILES}")

        total = 0
        oversize: list[str] = []
        for p in files:
            sz = p.stat().st_size
            total += sz
            if sz > MAX_SINGLE_BYTES:
                oversize.append(f"{p.relative_to(self.root)} ({sz} B)")
        if oversize:
            for item in oversize:
                self.fail(f"单文件超 500KB：{item}")
        else:
            self.ok("所有单文件 ≤ 500KB")

        if total > MAX_TOTAL_BYTES:
            self.fail(f"总计 {total} B 超过 2MB")
        else:
            self.ok(f"总计 {total} B ≤ 2MB（{total / 1024:.1f} KB）")

    # ------------------------------------------------------------ 7
    def check_secrets(self, files: list[Path]) -> None:
        print("\n[7] 凭证泄漏扫描")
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
                    snippet = m.group(0)[:12] + "***"
                    hits.append(f"{p.relative_to(self.root)}: {snippet}")
        if hits:
            for h in hits:
                self.fail(f"疑似凭证泄漏：{h}")
        else:
            self.ok("未发现凭证泄漏")

    # ------------------------------------------------------------ 8
    def check_python(self, files: list[Path]) -> None:
        print("\n[8] Python 语法编译")
        if self.skip_compile:
            self.warn("已跳过（--skip-compile）")
            return
        py_files = [p for p in files if p.suffix == ".py"]
        if not py_files:
            self.warn("包内无 .py 文件")
            return
        bad = 0
        for p in py_files:
            try:
                src = p.read_text(encoding="utf-8", errors="replace")
                compile(src, str(p), "exec")
            except SyntaxError as e:
                bad += 1
                self.fail(f"语法错误：{p.relative_to(self.root)} 第 {e.lineno} 行：{e.msg}")
        if bad == 0:
            self.ok(f"{len(py_files)} 个 .py 文件语法均正确")

    # ------------------------------------------------------------ 9
    def check_no_placeholders(self, files: list[Path]) -> None:
        print("\n[9] 占位符残留")
        ry: list[str] = []
        self_path = Path(__file__).resolve()
        for p in files:
            if p.suffix.lower() not in {".py", ".md", ".json", ".yaml", ".yml", ".sh"}:
                continue
            # 跳过本文件：检查用的正则和说明文字里必然出现这些词（自指误报）
            try:
                if p.resolve() == self_path:
                    continue
            except OSError:
                pass
            try:
                for i, line in enumerate(
                        p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if re.search(r"\b(TODO|FIXME|XXX)\b", line) and "未实现" not in line:
                        ry.append(f"{p.relative_to(self.root)}:{i}")
            except OSError:
                continue
        if ry:
            for r in ry[:10]:
                self.warn(f"占位符：{r}")
        else:
            self.ok("无 TODO/FIXME 残留")

    # ------------------------------------------------------------ 10
    def check_contract_outlets(self) -> None:
        """output_contract 的常见字段，在 assemble() 的 mapping 里是否有出口。

        不要求案例一定用到所有字段，只要求"案例要了就能给"。
        """
        print("\n[10] output_contract 字段出口")
        p = self.root / "scripts" / "run_textfix.py"
        if not p.exists():
            self.warn("scripts/run_textfix.py 不存在，跳过")
            return
        src = p.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"mapping\s*=\s*\{(.*?)\n\s*\}", src, re.DOTALL)
        if not m:
            self.fail("run_textfix.py 里找不到 output_contract 的 mapping 表")
            return
        body = m.group(1)
        # 顶层键由 assemble() 直接写进 payload，不算缺失
        missing = [f for f in CONTRACT_ALIAS_HINTS
                   if f'"{f}"' not in body and f not in TOPLEVEL_CONTRACT_KEYS]
        if missing:
            for f in missing:
                self.warn(f"output_contract 字段 '{f}' 无显式出口（可能需要 prescription 表覆盖）")
        else:
            n = len(CONTRACT_ALIAS_HINTS) - len(TOPLEVEL_CONTRACT_KEYS & set(CONTRACT_ALIAS_HINTS))
            self.ok(f"{n} 个 contract 字段有 mapping 出口，"
                    f"{len(TOPLEVEL_CONTRACT_KEYS & set(CONTRACT_ALIAS_HINTS))} 个是顶层键")

    # ------------------------------------------------------------ 11
    def check_no_auto_translate(self) -> None:
        """红线自检：源码里不得出现自动翻译实现。

        题面明确"不要求 Skill 自行决定科学术语翻译"。本 Skill 只能使用
        案例给的 translation_table。这里扫的是"有没有引入翻译服务/词典"的痕迹。

        注意要**排除本文件自身**：下面的检测词表本身就写着这些库名，
        如果不排除，自查脚本会把自查脚本自己判成违规（自指误报）。
        """
        print("\n[11] 红线：不得自行翻译")
        bad_tokens = [
            "googletrans", "translate.Translator", "deep_translator",
            "baidu_translate", "youdao", "translators.",
        ]
        hits: list[str] = []
        self_path = Path(__file__).resolve()
        for p in self.root.rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            if p.resolve() == self_path:
                continue          # 跳过本文件（词表即在此处定义）
            try:
                src = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            low = src.lower()
            for t in bad_tokens:
                if t.lower() in low:
                    hits.append(f"{p.relative_to(self.root)}: {t}")
        if hits:
            for h in hits:
                self.fail(f"疑似引入自动翻译：{h}")
        else:
            self.ok("未引入任何自动翻译实现（译文只来自案例对照表）")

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
        self.check_contract_outlets()
        self.check_no_auto_translate()

        print("\n" + "=" * 68)
        print(f"通过 {len(self.passed)} 项，警告 {len(self.warnings)} 项，失败 {len(self.failures)} 项")
        if self.failures:
            print("\n失败项：")
            for f in self.failures:
                print(f"  - {f}")
            print("\n结果：FAIL")
            return 1
        print("\n结果：PASS ✅")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Skill 提交包自检")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent),
                        help="Skill 根目录（默认：selfcheck.py 的上一级）")
    parser.add_argument("--skip-compile", action="store_true", help="跳过 Python 语法编译检查")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"错误：目录不存在 {root}", file=sys.stderr)
        return 1
    return Checker(root, skip_compile=args.skip_compile).run()


if __name__ == "__main__":
    sys.exit(main())
