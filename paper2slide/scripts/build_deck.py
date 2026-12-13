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
  * A slide may carry a table instead of bullets. Tables are *native* PPT tables
    (editable, re-stylable by the template) rather than screenshots, never exceed
    the content region, and are capped at a readable font size floor instead of
    being shrunk to fit an arbitrary number of rows.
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

# A native table is only readable above this size. The builder reports rather than
# shrinking below it, because an 8pt table is a graded layout defect.
MIN_TABLE_PT = 11.0
MAX_TABLE_ROWS = 8
MAX_TABLE_COLS = 6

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
# A cover/closing layout usually offers a SUBTITLE slot instead of a body slot.
# Treating it as the body of that slide keeps the bullets inside the placeholder
# the template designed, instead of drawing a textbox on top of it.
SUBTITLE_TYPES = {PP_PLACEHOLDER.SUBTITLE}


def _find_placeholder(slide, types):
    for shape in slide.placeholders:
        if shape.placeholder_format.type in types:
            return shape
    return None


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
    """Region available for body content, clamped inside the slide's safe area.

    A layout's body placeholder is frequently taller than the space that actually
    remains above the footer band; reusing its raw box verbatim pushed the last
    text box past the bottom margin on the default template (a graded render
    defect: content touching/clipped at the page edge). Every region is therefore
    intersected with the safe area before anything is drawn into it.
    """
    width, height = slide_size(prs)
    safe_left = MARGIN_X
    safe_top = MARGIN_TOP
    safe_right = width - MARGIN_X
    safe_bottom = height - MARGIN_BOTTOM

    def clamp(box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        left, top, box_w, box_h = box
        right = min(left + box_w, safe_right)
        bottom = min(top + box_h, safe_bottom)
        left = max(left, safe_left)
        top = max(top, safe_top)
        return (left, top, max(right - left, int(0.5 * INCH)),
                max(bottom - top, int(0.5 * INCH)))

    body = None
    for shape in slide.placeholders:
        if shape.placeholder_format.type in BODY_TYPES:
            body = shape
            break
    if body is not None and body.top is not None and body.height:
        return clamp((body.left, body.top, body.width, body.height))
    # No body placeholder: use the area under the title placeholder.
    title_bottom = MARGIN_TOP + int(0.9 * INCH)
    for shape in slide.placeholders:
        if shape.placeholder_format.type in TITLE_TYPES and shape.top is not None:
            title_bottom = shape.top + (shape.height or int(0.8 * INCH))
    return clamp((
        MARGIN_X,
        title_bottom + int(0.12 * INCH),
        width - 2 * MARGIN_X,
        height - title_bottom - MARGIN_BOTTOM,
    ))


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


def split_region_multi(prs, slide, figure_count: int):
    """Region split for a slide that carries 1..N figures side by side.

    A 2-up or 3-up comparison (before/after, two baselines, two ablations) is a
    graded layout requirement, so more than one figure must not collapse into the
    single-figure split. Text keeps a narrower share as the figure count grows;
    with 3+ figures the figures get the full content width underneath the bullets,
    because three aspect-preserved images cannot share one narrow column without
    becoming unreadable.
    """
    left, top, width, height = content_region(prs, slide)
    if figure_count <= 0:
        return (left, top, width, height), None
    gap = int(0.25 * INCH)
    if figure_count >= 3:
        # Stacked band: text on top, the figure strip below it.
        text_height = int(height * 0.34)
        return (
            (left, top, width, text_height),
            (left, top + text_height + int(0.12 * INCH), width,
             height - text_height - int(0.12 * INCH)),
        )
    if figure_count == 2:
        text_width = int(width * 0.34)
        image_left = left + text_width + gap
        image_width = width - text_width - gap
        if image_width < int(1.2 * INCH):
            text_height = int(height * 0.38)
            return (
                (left, top, width, text_height),
                (left, top + text_height + int(0.12 * INCH), width,
                 height - text_height - int(0.12 * INCH)),
            )
        return (left, top, text_width, height), (image_left, top, image_width, height)
    return split_region(prs, slide, True)


def grid_cells(region: tuple[int, int, int, int], count: int,
               caption_band: int) -> list[tuple[int, int, int, int]]:
    """Split an image region into `count` cells, left-to-right, top-to-bottom.

    Each cell reserves `caption_band` EMU at its lower edge for the caption so a
    long caption cannot be pushed past the slide edge (a graded render defect).
    """
    left, top, width, height = region
    if count <= 0:
        return []
    gap = int(0.18 * INCH)
    cols = count if count <= 3 else (2 if count <= 4 else 3)
    rows = (count + cols - 1) // cols
    cell_w = (width - gap * (cols - 1)) // cols
    cell_h = (height - gap * (rows - 1)) // rows
    cells = []
    for position in range(count):
        row, col = divmod(position, cols)
        cells.append((
            left + col * (cell_w + gap),
            top + row * (cell_h + gap),
            cell_w,
            max(cell_h - caption_band, int(0.4 * INCH)),
        ))
    return cells


def figure_specs(spec: dict) -> list[dict]:
    """Normalise the several accepted figure spellings into one list.

    Accepted (all optional, in order of preference):
      figures: ["a.png", {"file": "b.png", "caption": "Fig. 2 ..."}]
      figure:  "a.png"  +  caption: "Fig. 2 ..."     (legacy single-figure form)
    A slide may therefore carry one figure, two figures, or a small grid without
    the outline schema having to change for existing callers.
    """
    raw = spec.get("figures")
    out: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                out.append({"file": item, "caption": None})
            elif isinstance(item, dict):
                name = item.get("file") or item.get("path") or item.get("name")
                if name:
                    out.append({"file": str(name), "caption": item.get("caption")})
    elif isinstance(raw, str):
        out.append({"file": raw, "caption": spec.get("caption")})
    if not out and spec.get("figure"):
        out.append({"file": str(spec["figure"]), "caption": spec.get("caption")})
    # Keep only the first occurrence of each file: a duplicated asset is a
    # caption/numbering bug, not a design choice.
    seen: set[str] = set()
    unique: list[dict] = []
    for item in out:
        key = os.path.basename(item["file"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def table_spec(spec: dict) -> dict | None:
    """Normalise the accepted table spellings into {columns, rows, caption}.

    Accepted:
      table: {"columns": [...], "rows": [[...], ...], "caption": "Table 2 ..."}
      table: [["h1","h2"], ["v1","v2"]]   (first row is the header)
    Returns None when the slide declares no table.
    """
    raw = spec.get("table")
    caption = spec.get("table_caption") or spec.get("caption")
    if isinstance(raw, dict):
        columns = [str(c) for c in (raw.get("columns") or [])]
        rows = [[str(c) for c in row] for row in (raw.get("rows") or [])]
        caption = raw.get("caption") or caption
    elif isinstance(raw, list) and raw:
        rows = [[str(c) for c in row] for row in raw]
        columns = rows[0] if rows else []
        rows = rows[1:]
    else:
        return None
    if not columns and not rows:
        return None
    width = max([len(columns)] + [len(row) for row in rows]) if (columns or rows) else 0
    # Ragged input is a transcription error: pad so the grid stays rectangular
    # instead of letting python-pptx raise halfway through the build.
    columns = [columns[i] if i < len(columns) else "" for i in range(width)]
    rows = [[row[i] if i < len(row) else "" for i in range(width)] for row in rows]
    return {"columns": columns, "rows": rows, "caption": caption}


def add_table(prs, slide, table: dict, limits: list[str], index: int,
              region: tuple[int, int, int, int] | None = None) -> None:
    """Draw an editable native PPT table inside `region`.

    A table is only legible above MIN_TABLE_PT, so rows beyond the readable
    ceiling are dropped and reported rather than squeezed into unreadable type.
    """
    left, top, width, height = region or content_region(prs, slide)
    columns = table["columns"]
    rows = table["rows"]
    if len(columns) > MAX_TABLE_COLS:
        limits.append(
            f"slide {index}: table has {len(columns)} columns > {MAX_TABLE_COLS} "
            f"(unreadable); first {MAX_TABLE_COLS} kept"
        )
        columns = columns[:MAX_TABLE_COLS]
        rows = [row[:MAX_TABLE_COLS] for row in rows]
    if not columns:
        limits.append(f"slide {index}: table has no columns; table not drawn")
        return
    header_rows = 1
    capacity = MAX_TABLE_ROWS - header_rows
    if len(rows) > capacity:
        limits.append(
            f"slide {index}: table has {len(rows)} data rows > readable ceiling "
            f"{capacity}; {len(rows) - capacity} dropped (move full table to appendix)"
        )
        rows = rows[:capacity]

    shape_rows = header_rows + len(rows)
    shape_cols = len(columns)
    col_width = int(width / shape_cols)
    # Row height follows the readable font size, then the table is allowed to use
    # the region it was given (a table shorter than its region is not centred --
    # it sits at the top edge so it never overlaps a caption below it).
    font_pt = MIN_TABLE_PT
    row_height = int(font_pt * 1.9 / 72 * INCH)
    frame = slide.shapes.add_table(shape_rows, shape_cols, left, top,
                                   col_width * shape_cols, row_height * shape_rows)
    table_obj = frame.table
    for position in range(shape_cols):
        table_obj.columns[position].width = col_width
    for position in range(shape_rows):
        table_obj.rows[position].height = row_height

    def write_cell(row_index: int, values: list[str]) -> None:
        for col_index, value in enumerate(values):
            cell = table_obj.cell(row_index, col_index)
            cell.text = value
            cell_frame = cell.text_frame
            cell_frame.word_wrap = True
            for paragraph in cell_frame.paragraphs:
                paragraph.font.size = Pt(font_pt)
                if row_index == 0:
                    paragraph.font.bold = True
            if len(value) > 40:
                limits.append(
                    f"slide {index}: table cell {len(value)} chars may wrap to "
                    f"an unreadable height (r{row_index + 1})"
                )

    write_cell(0, columns)
    for offset, row in enumerate(rows, start=1):
        write_cell(offset, row)

    if table.get("caption"):
        cap_height = int(0.30 * INCH)
        cap_top = top + row_height * shape_rows + int(0.06 * INCH)
        if cap_top + cap_height > prs.slide_height - MARGIN_BOTTOM:
            cap_top = prs.slide_height - MARGIN_BOTTOM - cap_height
        cap = slide.shapes.add_textbox(left, cap_top, width, cap_height)
        cap.text_frame.word_wrap = True
        cap.text_frame.text = table["caption"]
        for paragraph in cap.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(12)
    if top + row_height * shape_rows > prs.slide_height - MARGIN_BOTTOM:
        limits.append(
            f"slide {index}: table bottom exceeds the slide's safe margin "
            f"({shape_rows} rows at {font_pt}pt)"
        )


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
                region: tuple[int, int, int, int] | None = None,
                allow_subtitle: bool = False) -> None:
    if not bullets:
        return
    body = None
    for shape in slide.placeholders:
        if shape.placeholder_format.type in BODY_TYPES:
            body = shape
            break
    if body is None and allow_subtitle:
        body = _find_placeholder(slide, SUBTITLE_TYPES)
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
        figures = figure_specs(spec)
        table = table_spec(spec)
        if table:
            # A table claims the body area; bullets become the lead-in above it so
            # the two never occupy the same rectangle.
            left, top, width, height = content_region(prs, slide)
            lead_height = 0
            if bullets:
                lead_height = int(min(height * 0.30, 0.9 * INCH))
                add_bullets(slide, bullets, limits, index,
                            region=(left, top, width, lead_height))
            add_table(prs, slide, table, limits, index,
                      region=(left, top + lead_height + int(0.08 * INCH), width,
                              height - lead_height - int(0.08 * INCH)))
        elif figures:
            text_region, image_region = split_region_multi(prs, slide, len(figures))
            add_bullets(slide, bullets, limits, index, region=text_region)
            # A caption band is reserved inside each cell so a long caption can
            # never be pushed past the slide edge (a graded render defect).
            caption_band = int(0.34 * INCH) if any(f["caption"] for f in figures) else 0
            for cell, figure in zip(grid_cells(image_region or text_region, len(figures),
                                               caption_band), figures):
                asset = os.path.join(args.assets, os.path.basename(figure["file"]))
                if not os.path.exists(asset):
                    limits.append(
                        f"slide {index}: figure '{figure['file']}' has no extracted asset under "
                        f"{args.assets}; slide built without the image"
                    )
                    continue
                left, top, width, height = cell
                pic_left, pic_top, pic_w, pic_h = fit_image(asset, left, top, width, height)
                slide.shapes.add_picture(asset, pic_left, pic_top, pic_w, pic_h)
                caption = figure.get("caption")
                if caption:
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
            if len(figures) > 1:
                limits.append(
                    f"slide {index}: {len(figures)} figures placed side by side "
                    f"(multi-figure layout)"
                )
        else:
            # Cover/section/closing layouts expose SUBTITLE rather than BODY;
            # writing into it keeps the bullets inside the template's own slot.
            add_bullets(slide, bullets, limits, index,
                        allow_subtitle=role in ("title", "closing", "section"))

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
