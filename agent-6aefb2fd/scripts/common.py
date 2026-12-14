# -*- coding: utf-8 -*-
"""common.py — 共用基础设施：日志、哈希、JSON 安全化、文件写入容错。

设计原则
--------
1. 任何脚本都能独立 import 本模块（不依赖第三方包）。
2. 任何写文件动作都返回 (ok, info)；失败不抛未捕获异常，而是记录后继续，
   让上层把失败写进 `uncertainty`，做到"绝不静默"。
3. 日志同时写 stderr（人类可读）与 `<out>/work/run.log`（JSON Lines，机器可读）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import sys
import time
import traceback
from datetime import datetime, timezone

# 固定的结构化日志事件缓冲（供 pipeline 汇总到 result.json 的 evidence 段）
_EVENTS: list[dict] = []
_LOG_SINKS: list[str] = []


def now_iso() -> str:
    """返回带时区的 ISO8601 时间戳。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def init_log(out_dir: str | None, name: str = "run") -> str:
    """初始化日志文件，返回日志路径（失败时返回空串）。"""
    _EVENTS.clear()
    _LOG_SINKS.clear()
    if not out_dir:
        return ""
    log_dir = os.path.join(out_dir, "work")
    ok, _ = ensure_dir(log_dir)
    if not ok:
        return ""
    path = os.path.join(log_dir, f"{name}.log.jsonl")
    _LOG_SINKS.append(path)
    return path


def log(event: str, level: str = "info", **fields) -> dict:
    """记录一条结构化事件。返回事件字典，便于调用方汇总。"""
    rec = {"ts": now_iso(), "level": level, "event": event}
    for k, v in fields.items():
        rec[k] = json_safe(v)
    _EVENTS.append(rec)
    line = json.dumps(rec, ensure_ascii=False)
    for path in _LOG_SINKS:
        try:
            with io.open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    # stderr 只输出简短摘要，避免污染 stdout 的结构化结果
    try:
        brief = {k: rec[k] for k in ("event", "stage", "status", "detail") if k in rec}
        sys.stderr.write("[%s] %s\n" % (rec["level"], json.dumps(brief, ensure_ascii=False)))
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    return rec


def events() -> list[dict]:
    """返回本次进程内累积的全部事件（浅拷贝）。"""
    return [dict(e) for e in _EVENTS]


def warn(message: str, **fields) -> dict:
    return log("warning", level="warn", detail=message, **fields)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    """流式计算文件 sha256；读失败返回空串（调用方需记录）。"""
    h = hashlib.sha256()
    try:
        with io.open(path, "rb") as fh:
            while True:
                block = fh.read(chunk)
                if not block:
                    break
                h.update(block)
        return h.hexdigest()
    except OSError:
        return ""


def file_info(path: str) -> dict:
    """文件指纹：绝对路径、字节数、sha256、是否存在。"""
    info = {"path": os.path.abspath(path) if path else "", "exists": False, "bytes": None, "sha256": ""}
    try:
        if path and os.path.isfile(path):
            info["exists"] = True
            info["bytes"] = os.path.getsize(path)
            info["sha256"] = sha256_file(path)
    except OSError:
        info["exists"] = False
    return info


def json_safe(obj, _depth: int = 0):
    """把 numpy / pandas / datetime / NaN 等转换成可 json.dumps 的原生类型。

    递归深度上限 40，防止循环引用；未知对象降级为 str()。
    """
    if _depth > 40:
        return str(obj)
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        if obj != obj:  # NaN
            return None
        if obj in (float("inf"), float("-inf")):
            return None
        return float(obj)
    if isinstance(obj, (datetime,)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): json_safe(v, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [json_safe(v, _depth + 1) for v in obj]
    # numpy 标量 / 数组 / pandas 标量
    for attr in ("item", "tolist"):
        if hasattr(obj, attr):
            try:
                return json_safe(getattr(obj, attr)(), _depth + 1)
            except (TypeError, ValueError):
                pass
    try:
        import numpy as np  # noqa: PLC0415  (可选依赖，缺失时走 str 分支)

        if isinstance(obj, np.ndarray):
            return [json_safe(v, _depth + 1) for v in obj.tolist()]
        if isinstance(obj, np.generic):
            return json_safe(obj.item(), _depth + 1)
    except Exception:  # noqa: BLE001 — numpy 不是硬依赖
        pass
    return str(obj)


def ensure_dir(path: str) -> tuple[bool, str]:
    """创建目录，返回 (ok, message)。"""
    if not path:
        return False, "empty path"
    try:
        os.makedirs(path, exist_ok=True)
        return True, path
    except PermissionError as exc:
        return False, "permission denied: %s" % exc
    except OSError as exc:
        return False, "os error: %s" % exc


def safe_write_json(path: str, payload, indent: int = 2) -> tuple[bool, str]:
    """写 JSON（UTF-8，不转义中文）。失败返回 (False, 原因)，不抛异常。"""
    ok, msg = ensure_dir(os.path.dirname(os.path.abspath(path)))
    if not ok:
        return False, msg
    tmp = path + ".tmp"
    try:
        with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(json_safe(payload), fh, ensure_ascii=False, indent=indent, sort_keys=False)
            fh.write("\n")
        os.replace(tmp, path)
        return True, path
    except PermissionError as exc:
        return False, "permission denied: %s" % exc
    except (OSError, TypeError, ValueError) as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False, "write failed: %s" % exc


def safe_write_text(path: str, text: str) -> tuple[bool, str]:
    ok, msg = ensure_dir(os.path.dirname(os.path.abspath(path)))
    if not ok:
        return False, msg
    try:
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return True, path
    except PermissionError as exc:
        return False, "permission denied: %s" % exc
    except OSError as exc:
        return False, "write failed: %s" % exc


def safe_write_csv(path: str, frame) -> tuple[bool, str]:
    """写 CSV（utf-8-sig，Excel 可直接打开）。"""
    ok, msg = ensure_dir(os.path.dirname(os.path.abspath(path)))
    if not ok:
        return False, msg
    try:
        frame.to_csv(path, index=False, encoding="utf-8-sig")
        return True, path
    except PermissionError as exc:
        return False, "permission denied: %s" % exc
    except (OSError, ValueError) as exc:
        return False, "write failed: %s" % exc


def read_json(path: str):
    """读 JSON，失败返回 (None, 原因)。"""
    try:
        with io.open(path, encoding="utf-8-sig") as fh:
            return json.load(fh), ""
    except FileNotFoundError:
        return None, "file not found: %s" % path
    except UnicodeDecodeError as exc:
        return None, "encoding error: %s" % exc
    except json.JSONDecodeError as exc:
        return None, "invalid json: %s" % exc
    except OSError as exc:
        return None, "read failed: %s" % exc


def env_report() -> dict:
    """探测运行环境与可选依赖，供 preflight 与 result.json 记录。"""
    info = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "cwd": os.getcwd(),
        "packages": {},
    }
    for mod, key in (
        ("numpy", "numpy"),
        ("pandas", "pandas"),
        ("scipy", "scipy"),
        ("matplotlib", "matplotlib"),
        ("openpyxl", "openpyxl"),
        ("PIL", "Pillow"),
        ("sqlite3", "sqlite3"),
    ):
        try:
            m = __import__(mod)
            info["packages"][key] = getattr(m, "__version__", "builtin")
        except ImportError:
            info["packages"][key] = None
        except Exception as exc:  # noqa: BLE001 — 某些包 import 时可能抛非 ImportError
            info["packages"][key] = "import-error: %s" % exc
    info["has_scipy"] = info["packages"].get("scipy") not in (None, "")
    info["has_matplotlib"] = info["packages"].get("matplotlib") not in (None, "")
    info["has_openpyxl"] = info["packages"].get("openpyxl") not in (None, "")
    return info


def short_trace(max_lines: int = 6) -> str:
    lines = traceback.format_exc().strip().splitlines()
    return "\n".join(lines[-max_lines:])


def add_common_args(parser) -> None:
    """给脚本加统一的 --case / --out / --work / --log-level 参数。"""
    parser.add_argument("--case", default="/input/case.json", help="路径：case.json（默认 /input/case.json）")
    parser.add_argument("--task", default="", help="路径：task.md（默认在 case.json 同目录自动查找）")
    parser.add_argument("--out", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="", help="中间目录（默认 <out>/work）")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warn"], help="日志级别")
    parser.add_argument("--json", action="store_true", help="把最终摘要以 JSON 打印到 stdout")


def resolve_work(out_dir: str, work_dir: str = "") -> str:
    wd = work_dir or os.path.join(out_dir, "work")
    ok, _ = ensure_dir(wd)
    return wd if ok else out_dir


def summarize_exit(stage: str, status: str, extra: dict | None = None) -> dict:
    """统一各脚本 stdout 的摘要结构。"""
    payload = {"stage": stage, "status": status, "generated_at": now_iso()}
    if extra:
        payload.update(json_safe(extra))
    return payload


def elapsed(start: float) -> float:
    return round(time.time() - start, 3)
