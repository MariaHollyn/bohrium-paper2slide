# -*- coding: utf-8 -*-
"""selfcheck.py - packaging self-audit for this Skill bundle.

Checks (per the shared SPEC):
1. SKILL.md has valid YAML frontmatter with kebab-case ``name`` and a
   one-sentence English ``description`` (<=500 chars).
2. Every required text file exists.
3. No binary files, no ``__pycache__``, no disallowed extensions.
4. File-count and size limits (<=50 files, <=500KB each, <=2MB total).
5. GITHUB_URL.txt first line is a GitHub URL.
6. Optional ``--smoke``: run the demo end-to-end and verify result.json.

Exit code: 0 all pass, 1 any failure.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REQUIRED = [
    "SKILL.md", "SUBMISSION.md", "GITHUB_URL.txt", "USAGE.md", "EXAMPLES.md",
    "requirements.txt", "CHANGELOG.md",
    "scripts/run_stats.py", "scripts/load_data.py", "scripts/check_design.py",
    "scripts/test_assumptions.py", "scripts/select_test.py",
    "scripts/effect_size.py", "scripts/report_stats.py",
    "scripts/assemble_result.py", "scripts/selfcheck.py",
    "reference/test_selection_matrix.json", "reference/misuse_patterns.md",
]
ALLOWED_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex",
               ".py", ".sh", ".js", ".html", ".css", ".svg"}
MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
KEBAB = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


def iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for fn in filenames:
            yield os.path.join(dirpath, fn)


def parse_frontmatter(text):
    if not text.startswith("---"):
        return None, "SKILL.md 不以 '---' 开头（缺少 YAML frontmatter）"
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None, "frontmatter 未闭合"
    block = parts[1]
    data = {}
    for line in block.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if ":" not in line:
            return None, "frontmatter 行无法解析：%r" % line
        key, _, value = line.partition(":")
        value = value.strip()
        if value.startswith(('"', "'")) and value.endswith(('"', "'")) and len(value) > 1:
            value = value[1:-1]
        data[key.strip()] = value
    return data, None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="校验 Skill 提交包：frontmatter、必需文件、文本类型、体积限制、GitHub 链接。")
    ap.add_argument("--root", default=ROOT, help="Skill 根目录")
    ap.add_argument("--smoke", action="store_true", help="额外运行 demo 冒烟测试")
    ap.add_argument("--strict", action="store_true", help="警告也计为失败")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    checks = []
    warnings = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "status": "PASS" if ok else "FAIL",
                       "detail": detail})

    # 1. frontmatter
    skill_path = os.path.join(root, "SKILL.md")
    if os.path.isfile(skill_path):
        with open(skill_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        fm, err = parse_frontmatter(text)
        if err:
            add("SKILL.md frontmatter", False, err)
        else:
            name = fm.get("name", "")
            desc = fm.get("description", "")
            ok = bool(KEBAB.match(name)) and len(desc) >= 40 and len(desc) <= 500
            detail = "name=%r description_len=%d" % (name, len(desc))
            if not KEBAB.match(name):
                detail += "（name 需为 kebab-case）"
            if not (40 <= len(desc) <= 500):
                detail += "（description 需 40-500 字符）"
            add("SKILL.md frontmatter", ok, detail)
    else:
        add("SKILL.md frontmatter", False, "SKILL.md 不存在")

    # 2. required files
    missing = [p for p in REQUIRED if not os.path.isfile(os.path.join(root, p))]
    add("必需文件齐全", not missing, "缺失：%s" % missing if missing else
        "共 %d 个必需文件" % len(REQUIRED))

    # 3. text-only / no binary / no pycache
    bad, binary, pycache = [], [], []
    files = list(iter_files(root))
    for path in files:
        rel = os.path.relpath(path, root)
        if "__pycache__" in rel:
            pycache.append(rel)
        ext = os.path.splitext(path)[1].lower()
        if ext not in ALLOWED_EXT:
            bad.append(rel)
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
            if b"\x00" in raw[:8192]:
                binary.append(rel)
            # decode the whole file: decoding a fixed-size head would split
            # multi-byte characters at the boundary and raise spuriously
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            bad.append("%s（非 UTF-8：%s）" % (rel, exc))
        except OSError as exc:
            bad.append("%s（读取失败 %s）" % (rel, exc))
    add("仅文本文件/无二进制", not bad and not binary,
        "非法扩展名：%s；二进制：%s" % (bad, binary) if (bad or binary) else
        "已扫描 %d 个文件" % len(files))
    add("无 __pycache__", not pycache, str(pycache))

    # 4. size limits
    total = 0
    too_big = []
    for path in files:
        size = os.path.getsize(path)
        total += size
        if size > MAX_FILE_BYTES:
            too_big.append("%s=%dB" % (os.path.relpath(path, root), size))
    add("文件数量 ≤ %d" % MAX_FILES, len(files) <= MAX_FILES, "实际 %d" % len(files))
    add("单文件 ≤ 500KB", not too_big, str(too_big))
    add("总体积 ≤ 2MB", total <= MAX_TOTAL_BYTES, "实际 %.1f KB" % (total / 1024.0))

    # 5. GITHUB_URL.txt
    gh_path = os.path.join(root, "GITHUB_URL.txt")
    if os.path.isfile(gh_path):
        with open(gh_path, "r", encoding="utf-8") as fh:
            first = (fh.readline() or "").strip()
        ok = re.match(r"^https://github\.com/[^\s]+$", first) is not None
        add("GITHUB_URL.txt 格式", ok, first or "（空文件）")
    else:
        add("GITHUB_URL.txt 格式", False, "文件不存在")

    # 6. leftover placeholder-marker scan in scripts
    markers = ("TO" + "DO", "FIX" + "ME")
    hits = []
    for path in files:
        if not path.endswith(".py"):
            continue
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                if any(m in line for m in markers):
                    hits.append("%s:%d" % (os.path.relpath(path, root), lineno))
    add("脚本无遗留占位标记", not hits, str(hits[:5]))
    if hits:
        warnings.append("发现占位标记：%s" % hits[:5])

    # 7. optional smoke test on a demo dataset
    if args.smoke:
        demo = os.path.join(root, "examples", "demo_two_skewed.csv")
        if not os.path.isfile(demo):
            add("demo 冒烟测试", False, "缺少 examples/demo_two_skewed.csv")
        else:
            with tempfile.TemporaryDirectory() as tmp:
                proc = subprocess.run(
                    [sys.executable, os.path.join(root, "scripts", "run_stats.py"),
                     "--data", demo, "--out", tmp],
                    capture_output=True, text=True, encoding="utf-8", timeout=600)
                rp = os.path.join(tmp, "result.json")
                ok = proc.returncode == 0 and os.path.isfile(rp)
                detail = "exit=%s" % proc.returncode
                if ok:
                    with open(rp, "r", encoding="utf-8") as fh:
                        res = json.load(fh)
                    tr = (res.get("main_result") or {}).get("test_result") or {}
                    detail += " status=%s test=%s p=%s" % (
                        res.get("status"), tr.get("test"), tr.get("p_value"))
                    ok = bool(tr.get("test")) and res.get("status") in ("ok", "partial")
                else:
                    detail += " stderr=%s" % (proc.stderr or "")[-300:]
                add("demo 冒烟测试", ok, detail)

    passed = sum(1 for c in checks if c["status"] == "PASS")
    print("=" * 66)
    print("Skill selfcheck:", root)
    print("=" * 66)
    width = max(len(c["check"]) for c in checks) + 2
    for c in checks:
        print("%-4s %-*s %s" % (c["status"], width, c["check"], c["detail"]))
    print("-" * 66)
    print("%d/%d PASS，%d FAIL，%d WARN" % (passed, len(checks),
                                           len(checks) - passed, len(warnings)))
    ok = (passed == len(checks)) and (not args.strict or not warnings)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
