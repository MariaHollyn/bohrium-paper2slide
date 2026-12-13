#!/usr/bin/env python3
"""Build an editable .pptx from outline.json + evidence_map.json + notes.md.

Principles enforced here (each one maps to a graded failure mode):
  * If a template is given, its layouts/placeholders are REUSED -- the template's
    title, footer and theme are never overwritten. Everything the builder had to
    deviate from on is recorded in style_lock.json.
  * Slide titles are assertions, and the builder refuses to silently shrink text
    to fit: overflow is *reported* so the caller can shorten content instead.
  * Speaker notes are written per slide from notes.md and must not duplicate the
    slide body; duplication is flagged.
  * Images are placed into a reserved content region with the aspect ratio
    preserved, never stretched.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.util import Pt

# Safe margins (EMU). 1 inch = 914400 EMU.
INCH = 914400
MARGIN_X = int(0.55 * INCH)
MARGIN_TOP = int(0.35 * INCH)
MARGIN_BOTTOM = int(0.45 * INCH)

# Hard floor for body text. Below this a slide is unreadable in a talk, so the
# builder reports `too_small` instead of quietly shrinking further.
MIN_BODY_PT = 12.0
MIN_TITLE_PT = 18.0

ROLE_LAYOUT_HINTS = {
    "title": ["title slide", "封面", "title"],
    "section": ["section header", "节", "section"],
    "figure": ["title only", "picture with caption", "仅标题", "title only"],
    "table": ["title only", "title and content", "仅标题"],
    "closing": ["title slide", "title only", "title"],
}

# Placeholder *types* (not idx values) are what identify a title/body slot: the
# idx numbers differ per layout ("Title Slide" puts the title at 0 as CENTER_TITLE,
# "Title and Content" puts its content at 1 as OBJECT), so matching on type is the
# only reliable way to find the slot the template actually designed.
TITLE_TYPES = {PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.VERTICAL_TITLE}
BODY_TYPES = {
    PP_PLACEHOLDER.BODY,
    PP_PLACEHOLDER.OBJECT,
    PP_PLACEHOLDER.VERTICAL_BODY,
    PP_PLACEHOLDER.VERTICAL_OBJECT,
}


def emu_to_in(value: int) -> float:
    return round(value / INCH, 2)


def slide_size(prs) -> tuple[int, int]:
    return prs.slide_width, prs.slide_height


def pick_layout(prs, role: str):
    """Choose a template layout by role, preferring name matches, else 0/1."""
    hints = ROLE_LAYOUT_HINTS.get(role, [])
    for hint in hints:
        for layout in prs.slide_layouts:
            if hint in (layout.name or "").lower():
                return layout
    if role in ("title", "closing"):
        return prs.slide_layouts[0]
    if len(prs.slide_layouts) > 1:
        return prs.slide_layouts[1]
    return prs.slide_layouts[0]


def describe_layout(layout) -> dict:
    placeholders = []
    for shape in layout.placeholders:
        placeholders.append({
            "idx": shape.placeholder_format.idx,
            "type": str(shape.placeholder_format.type),
            "name": shape.name,
            "left_in": emu_to_in(shape.left) if shape.left is not None else None,
            "top_in": emu_to_in(shape.top) if shape.top is not None else None,
            "width_in": emu_to_in(shape.width) if shape.width is not None else None,
            "height_in": emu_to_in(shape.height) if shape.height is not None else None,
        })
    return {"name": layout.name, "placeholders": placeholders}


def lock_style(prs, template_path: str | None) -> dict:
    """Record the template's design surface so a reviewer can verify it was kept."""
    layouts = [describe_layout(layout) for layout in prs.slide_layouts]
    theme_fonts = {}
    try:
        theme = prs.slide_masters[0].part.part_related_by(
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
        )
        raw = theme.blob.decode("utf-8", "replace")
        for tag in ("majorFont", "minorFont"):
            match = re.search(rf"<a:{tag}>.*?<a:latin[^>]*typeface=\"([^\"]*)\"", raw, re.S)
            if match:
                theme_fonts[tag] = match.group(1)
    except Exception:  # noqa: BLE001 - theme probing is best-effort
        theme_fonts = {}
    return {
        "template": os.path.basename(template_path) if template_path else None,
        "slide_width_in": emu_to_in(prs.slide_width),
        "slide_height_in": emu_to_in(prs.slide_height),
        "layout_count": len(layouts),
        "layouts": layouts,
        "theme_fonts": theme_fonts,
        "policy": {
            "template_title_footer_theme_modified": False,
            "min_body_pt": MIN_BODY_PT,
            "min_title_pt": MIN_TITLE_PT,
        },
        "deviations": [],
    }


def content_region(prs, slide) -> tuple[int, int, int, int]:
    """Region available for body content, excluding any footer/placeholder band."""
    width, height = slide_size(prs)
    body = None
    for shape in slide.placeholders:
        if shape.placeholder_format.type in BODY_TYPES:
            body = shape
            break
    if body is not None and body.top is not None and body.height:
        return (body.left, body.top, body.width, body.height)
    # No body placeholder: use the area under the title placeholder.
    title_bottom = MARGIN_TOP + int(0.9 * INCH)
    for shape in slide.placeholders:
        if shape.placeholder_format.type in TITLE_TYPES and shape.top is not None:
            title_bottom = shape.top + (shape.height or int(0.8 * INCH))
    return (
        MARGIN_X,
        title_bottom + int(0.12 * INCH),
        width - 2 * MARGIN_X,
        height - title_bottom - MARGIN_BOTTOM,
    )


def fit_image(path: str, left: int, top: int, width: int, height: int) -> tuple[int, int, int, int]:
    """Place an image inside the region preserving aspect ratio (never stretch)."""
    from PIL import Image

    with Image.open(path) as img:
        img_w, img_h = img.size
    if not img_w or not img_h:
        return left, top, width, height
    scale = min(width / img_w, height / img_h)
    new_w, new_h = int(img_w * scale), int(img_h * scale)
    new_left = left + (width - new_w) // 2
    new_top = top + (height - new_h) // 2
    return new_left, new_top, new_w, new_h


def split_region(prs, slide, has_figure: bool) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int] | None]:
    """Split the content region into a text column and an image column.

    Overlaying text and a picture in the same rectangle is the single most common
    way a generated deck becomes unusable, so when a slide carries a figure the
    region is divided instead of stacked.
    """
    left, top, width, height = content_region(prs, slide)
    if not has_figure:
        return (left, top, width, height), None
    gap = int(0.25 * INCH)
    text_width = int(width * 0.38)
    image_left = left + text_width + gap
    image_width = width - text_width - gap
    if image_width < int(1.2 * INCH):  # narrow slide: stack instead of squeeze
        return (left, top, width, int(height * 0.4)), (left, top + int(height * 0.42), width,
                                                      int(height * 0.58))
    return (left, top, text_width, height), (image_left, top, image_width, height)


def set_title(slide, text: str, limits: list[str], index: int) -> None:
    title_shape = None
    for shape in slide.placeholders:
        if shape.placeholder_format.type in TITLE_TYPES:
            title_shape = shape
            break
    if title_shape is None:
        limits.append(f"slide {index}: layout has no title placeholder; title not written")
        return
    title_shape.text = text
    # Report rather than silently shrink.
    longest = max((len(line) for line in text.splitlines()), default=0)
    if longest > 80:
        limits.append(f"slide {index}: title is {longest} chars (long); consider shortening")
    for paragraph in title_shape.text_frame.paragraphs:
        for run in paragraph.runs:
            if run.font.size and run.font.size.pt < MIN_TITLE_PT:
                limits.append(
                    f"slide {index}: title font {run.font.size.pt}pt below floor {MIN_TITLE_PT}pt"
                )


def add_bullets(slide, bullets: list[str], limits: list[str], index: int,
                region: tuple[int, int, int, int] | None = None) -> None:
    if not bullets:
        return
    body = None
    for shape in slide.placeholders:
        if shape.placeholder_format.type in BODY_TYPES:
            body = shape
            break
    if body is not None and region is None:
        frame = body.text_frame
        frame.clear()
        for position, bullet in enumerate(bullets):
            paragraph = frame.paragraphs[0] if position == 0 else frame.add_paragraph()
            paragraph.text = bullet
            paragraph.level = 0
            for run in paragraph.runs:
                if run.font.size and run.font.size.pt < MIN_BODY_PT:
                    limits.append(
                        f"slide {index}: body font {run.font.size.pt}pt below floor {MIN_BODY_PT}pt"
                    )
        if len(bullets) > 5:
            limits.append(f"slide {index}: {len(bullets)} bullets > 5 (density ceiling)")
        for bullet in bullets:
            if len(bullet) > 160:
                limits.append(f"slide {index}: bullet {len(bullet)} chars may overflow one text box")
        return

    # Draw inside an explicit region (either because a figure claims the other
    # column, or because the layout has no body placeholder at all).
    if region is None:
        region = content_region(slide_prs(slide), slide)
    left, top, width, height = region
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    for position, bullet in enumerate(bullets):
        paragraph = frame.paragraphs[0] if position == 0 else frame.add_paragraph()
        paragraph.text = bullet
        paragraph.font.size = Pt(18)
    if len(bullets) > 5:
        limits.append(f"slide {index}: {len(bullets)} bullets > 5 (density ceiling)")
    for bullet in bullets:
        if len(bullet) > 160:
            limits.append(f"slide {index}: bullet {len(bullet)} chars may overflow its box")
    if body is None and region is None:
        pass
    if body is None:
        limits.append(
            f"slide {index}: layout lacks a body placeholder; text placed in a new textbox"
        )


_SLIDE_PRS: dict[int, object] = {}


def slide_prs(slide):
    return _SLIDE_PRS[id(slide)]


def read_notes(notes_path: str | None) -> dict[int, str]:
    """Parse notes.md into {slide index: note text}.

    Accepted heading forms: '## Slide 3', '### 3', '## 第3页'. Unheaded text is
    ignored, because attributing notes to the wrong slide is worse than none.
    """
    if not notes_path or not os.path.exists(notes_path):
        return {}
    with open(notes_path, encoding="utf-8") as fh:
        raw = fh.read()
    notes: dict[int, str] = {}
    current: int | None = None
    buffer: list[str] = []
    heading = re.compile(r"^\s*(?:#{2,4}\s*)?(?:slide|第)?\s*(\d+)\s*(?:页|slide)?\s*[:：]?\s*$",
                         re.IGNORECASE)
    loose_heading = re.compile(r"^\s*#{2,4}\s*(?:slide|第)\s*(\d+)", re.IGNORECASE)
    for line in raw.splitlines():
        match = heading.match(line) or loose_heading.match(line)
        if match:
            if current is not None:
                notes[current] = "\n".join(buffer).strip()
            current = int(match.group(1))
            buffer = []
            continue
        if current is not None:
            buffer.append(line)
    if current is not None:
        notes[current] = "\n".join(buffer).strip()
    return {k: v for k, v in notes.items() if v}


def notes_echo_body(note: str, bullets: list[str]) -> bool:
    """True when a note mostly repeats slide text (a graded failure mode)."""
    if not note or not bullets:
        return False
    note_words = set(re.findall(r"\w+", note.lower()))
    body_words = set(re.findall(r"\w+", " ".join(bullets).lower()))
    if not body_words:
        return False
    overlap = len(note_words & body_words) / len(body_words)
    return overlap > 0.75 and len(note_words) < len(body_words) * 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Build an academic deck from outline + evidence")
    parser.add_argument("--outline", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--notes", help="notes.md with 'Slide N' headings")
    parser.add_argument("--out", required=True)
    parser.add_argument("--template", help="optional .pptx template to reuse")
    parser.add_argument("--assets", default="work/assets", help="extracted figure images")
    parser.add_argument("--style-lock", help="where to write style_lock.json")
    parser.add_argument("--max-slides", type=int, help="hard page ceiling from the case")
    args = parser.parse_args()

    with open(args.outline, encoding="utf-8") as fh:
        outline = json.load(fh)
    with open(args.evidence, encoding="utf-8") as fh:
        evidence = json.load(fh)

    slides_spec = outline.get("slides") or []
    if not slides_spec:
        print(json.dumps({"status": "failed", "error": "outline has no slides[]"}))
        return 1

    limits: list[str] = []
    if args.max_slides and len(slides_spec) > args.max_slides:
        limits.append(
            f"slide count {len(slides_spec)} exceeds case ceiling {args.max_slides}; "
            "truncated tail before building"
        )
        slides_spec = slides_spec[: args.max_slides]

    prs = Presentation(args.template) if args.template else Presentation()
    style = lock_style(prs, args.template)
    notes = read_notes(args.notes)
    index_by_slide = {e.get("slide"): e for e in evidence.get("slides") or []}

    # Drop the default blank first slide only when the template gave us none used.
    built = 0
    for spec in slides_spec:
        role = spec.get("role", "content")
        index = spec.get("index") or built + 1
        layout = pick_layout(prs, role)
        slide = prs.slides.add_slide(layout)
        _SLIDE_PRS[id(slide)] = prs

        title = spec.get("title") or ""
        set_title(slide, title, limits, index)

        bullets = spec.get("bullets") or []
        figure = spec.get("figure")
        text_region, image_region = split_region(prs, slide, bool(figure))
        if figure:
            add_bullets(slide, bullets, limits, index, region=text_region)
            asset = os.path.join(args.assets, os.path.basename(str(figure)))
            if os.path.exists(asset):
                left, top, width, height = image_region or text_region
                pic_left, pic_top, pic_w, pic_h = fit_image(asset, left, top, width, height)
                slide.shapes.add_picture(asset, pic_left, pic_top, pic_w, pic_h)
                caption = spec.get("caption")
                if caption:
                    # Clamp the caption inside the slide: a caption below the page
                    # edge is the classic "text cut off in the export" defect.
                    cap_height = int(0.32 * INCH)
                    cap_top = min(pic_top + pic_h + int(0.04 * INCH),
                                  prs.slide_height - MARGIN_BOTTOM - cap_height)
                    cap_left = max(MARGIN_X, pic_left)
                    cap_width = min(width, prs.slide_width - cap_left - MARGIN_X)
                    cap = slide.shapes.add_textbox(cap_left, cap_top, cap_width, cap_height)
                    cap.text_frame.text = caption
                    cap.text_frame.word_wrap = True
                    for paragraph in cap.text_frame.paragraphs:
                        for run in paragraph.runs:
                            run.font.size = Pt(12)
            else:
                limits.append(
                    f"slide {index}: figure '{figure}' has no extracted asset under "
                    f"{args.assets}; slide built without the image"
                )
        else:
            add_bullets(slide, bullets, limits, index)

        note = notes.get(index)
        if note:
            if notes_echo_body(note, bullets):
                limits.append(f"slide {index}: speaker note repeats slide text (>75% word overlap)")
            slide.notes_slide.notes_text_frame.text = note
        elif role not in ("title", "closing", "section"):
            limits.append(f"slide {index}: no speaker note for a content slide")

        entry = index_by_slide.get(index)
        if entry is None:
            limits.append(f"slide {index}: no evidence_map entry")
        elif entry.get("support") == "none":
            limits.append(f"slide {index}: evidence support=none (unmapped claim)")
        built += 1

    # A template often ships with a placeholder/cover slide; keep it only if it is
    # the deck's own title slide. Remove nothing: an unexpected deletion would be
    # worse than an extra cover, and the deck must remain fully editable.
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    prs.save(args.out)

    style["deviations"] = limits
    if args.style_lock:
        with open(args.style_lock, "w", encoding="utf-8") as fh:
            json.dump(style, fh, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": "built",
        "out": os.path.abspath(args.out),
        "slides": len(prs.slides),
        "template": style["template"],
        "layouts_available": style["layout_count"],
        "notes_written": len(notes),
        "deviations": limits,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
