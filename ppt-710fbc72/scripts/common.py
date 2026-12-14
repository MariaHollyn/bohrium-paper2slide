#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""common.py — 本 Skill 各脚本共用的小工具。

只放**没有业务含义**的东西：常量、JSON 读写、时间戳、占位符类型名。
业务判断分别留在 probe_template / fill_slots / type_scale / fit_visuals /
check_consistency / verify_inheritance 里，避免"工具函数里藏规则"。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# ---- 单位 ----
INCH = 914400            # EMU per inch
EMU_PER_PT = 12700       # EMU per point
CM = 360000

# ---- 可读性硬下限（题面要求：放不下要报 overflow，不许压字号）----
MIN_BODY_PT = 12.0
MIN_TITLE_PT = 18.0
MIN_CAPTION_PT = 10.0

# ---- PP_PLACEHOLDER 真实数值 ----
# 注意：13 是 SLIDE_NUMBER，不是 TITLE；把 13 当标题是本批任务踩过的真实 bug。
PH_TITLE = 1
PH_BODY = 2
PH_CENTER_TITLE = 3
PH_SUBTITLE = 4
PH_OBJECT = 7
PH_PICTURE = 18         # PICTURE：图像专用占位符（性价比最高的图容器）
PH_SLIDE_NUMBER = 13
PH_FOOTER = 15
PH_DATE = 16

PH_TYPE_NAMES = {
    0: "MIXED",
    1: "TITLE",
    2: "BODY",
    3: "CENTER_TITLE",
    4: "SUBTITLE",
    5: "VERTICAL_TITLE",
    6: "VERTICAL_BODY",
    7: "OBJECT",
    8: "CHART",
    9: "BITMAP",
    10: "MEDIA_CLIP",
    11: "ORG_CHART",
    12: "TABLE",
    13: "SLIDE_NUMBER",
    14: "HEADER",
    15: "FOOTER",
    16: "DATE",
    17: "VERTICAL_OBJECT",
    18: "PICTURE",
}

# 不承载正文、属于母版装饰的占位符
DECORATIVE_PH = {PH_SLIDE_NUMBER, PH_FOOTER, PH_DATE, 14}

# 文字槽位 → 可接受的占位符类型集合（按类型取，不按 idx 取）
SLOT_TYPES = {
    "title": {PH_TITLE, PH_CENTER_TITLE},
    "subtitle": {PH_SUBTITLE},
    "body": {PH_BODY, PH_OBJECT},
    "body_or_subtitle": {PH_BODY, PH_OBJECT, PH_SUBTITLE},
}

# 版式角色 → 名称关键词（大小写不敏感包含匹配）
ROLE_LAYOUT_HINTS = {
    "title": ["title slide", "封面", "title"],
    "section": ["section header", "节标题", "section"],
    "content": ["title and content", "正文", "content"],
    "figure": ["title and content", "title only", "仅标题", "content"],
    "table": ["title and content", "title only", "仅标题"],
    "conclusion": ["title and content", "title only", "正文"],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    """按候选编码读 JSON；失败返回 default，不抛异常给调用方添麻烦。"""
    p = Path(path)
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return json.loads(p.read_text(encoding=enc))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def write_json(path: Path, payload) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def emit(payload) -> None:
    """CLI 统一输出：UTF-8 JSON，一行一条结构化结果。"""
    print(json.dumps(payload, ensure_ascii=False, indent=1))


def sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def ensure_utf8_stdio() -> None:
    """Windows 控制台默认 GBK；强制 UTF-8 避免中文/emoji 崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def placeholder_type_id(shp) -> int | None:
    try:
        return int(shp.placeholder_format.type)
    except (TypeError, ValueError, AttributeError):
        return None


def placeholder_idx(shp) -> int | None:
    try:
        return int(shp.placeholder_format.idx)
    except (TypeError, ValueError, AttributeError):
        return None


def ph_rect_emu(shp) -> dict:
    """占位符矩形（EMU）。python-pptx 对未显式设置几何的占位符会继承版式。"""
    return {
        "left": int(shp.left) if shp.left is not None else None,
        "top": int(shp.top) if shp.top is not None else None,
        "width": int(shp.width) if shp.width is not None else None,
        "height": int(shp.height) if shp.height is not None else None,
    }


def emu_to_pt(v: int | None) -> float | None:
    if v is None:
        return None
    return round(v / EMU_PER_PT, 2)


def find_first_by_type(shapes, type_ids: set):
    for shp in shapes:
        t = placeholder_type_id(shp)
        if t is not None and t in type_ids:
            return shp
    return None


def layout_names_of(prs) -> list[str]:
    """所有母版下的版式名（不是只看第一个母版）。"""
    names: list[str] = []
    for master in prs.slide_masters:
        for ly in master.slide_layouts:
            names.append(ly.name or "")
    return names


def all_layouts(prs) -> list:
    out = []
    for master in prs.slide_masters:
        out.extend(list(master.slide_layouts))
    return out


def layout_partname(layout) -> str:
    try:
        return str(layout.part.partname)
    except Exception:  # noqa: BLE001
        return ""


def slide_layout_name(slide) -> str:
    try:
        return slide.slide_layout.name or ""
    except Exception:  # noqa: BLE001
        return ""
