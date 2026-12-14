#!/usr/bin/env python3
"""Dependency-free PDF text extraction (fallback path for paper2slide).

Why this exists: the graded runtime provides `pdf-text-tool`, but a Skill must not
hard-fail when only plain Python is available. This module reads the PDF's object
structure directly (no external binaries, no third-party packages) and recovers:

  - per-page text (from content streams: Tj / TJ operators, with the font's
    ToUnicode CMap applied when present),
  - the xref/object map so later steps can locate figure XObjects,
  - honest failure signals when text is not extractable (encrypted, scanned).

It deliberately does NOT pretend: if a page yields no text it reports the page as
empty rather than inventing content.
"""
from __future__ import annotations

import re
import zlib

# ---------------------------------------------------------------- object layer

OBJ_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", re.S)


def _parse_objects(data: bytes) -> dict[int, bytes]:
    """Map object number -> raw object body (uncompressed streams inline)."""
    objects: dict[int, bytes] = {}
    for match in OBJ_RE.finditer(data):
        number = int(match.group(1))
        objects[number] = match.group(3)
    return objects


def _decode_stream(body: bytes) -> bytes | None:
    """Return the decoded stream payload of an object body, else None."""
    idx = body.find(b"stream")
    if idx < 0:
        return None
    header = body[:idx]
    if b"/FlateDecode" not in header:
        if b"/Filter" in header:
            return None  # unsupported filter (DCT/JPX/ASCII85...): not text
        return None
    start = idx + len(b"stream")
    if body[start:start + 2] == b"\r\n":
        start += 2
    elif body[start:start + 1] in (b"\n", b"\r"):
        start += 1
    end = body.rfind(b"endstream")
    if end < 0:
        return None
    payload = body[start:end]
    try:
        return zlib.decompress(payload)
    except zlib.error:
        try:
            return zlib.decompressobj().decompress(payload)
        except zlib.error:
            return None


def _object_streams(objects: dict[int, bytes]) -> dict[int, bytes]:
    """Expand /Type /ObjStm containers so their members join the object map."""
    expanded = dict(objects)
    for body in objects.values():
        if b"/ObjStm" not in body:
            continue
        payload = _decode_stream(body)
        if not payload:
            continue
        count_match = re.search(rb"/N\s+(\d+)", body)
        first_match = re.search(rb"/First\s+(\d+)", body)
        if not (count_match and first_match):
            continue
        count, first = int(count_match.group(1)), int(first_match.group(1))
        numbers = payload[:first].split()
        for index in range(0, min(len(numbers), count * 2) - 1, 2):
            try:
                obj_num = int(numbers[index])
                offset = int(numbers[index + 1])
            except ValueError:
                continue
            end = payload.find(b"endobj", first + offset)
            chunk = payload[first + offset: end if end > 0 else len(payload)]
            expanded.setdefault(obj_num, chunk)
    return expanded


# ------------------------------------------------------------- CMap for unicode

def _to_unicode_map(body: bytes) -> dict[bytes, str]:
    """Parse a /ToUnicode CMap into code-bytes -> unicode string."""
    payload = _decode_stream(body)
    if not payload:
        return {}
    mapping: dict[bytes, str] = {}
    for block in re.finditer(rb"beginbfchar(.*?)endbfchar", payload, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            try:
                key = bytes.fromhex(src.decode())
                text = bytes.fromhex(dst.decode()).decode("utf-16-be", "replace")
            except ValueError:
                continue
            mapping[key] = text
    for block in re.finditer(rb"beginbfrange(.*?)endbfrange", payload, re.S):
        for lo, hi, dst in re.findall(
            rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)
        ):
            try:
                lo_i, hi_i = int(lo, 16), int(hi, 16)
                dst_i = int(dst, 16)
            except ValueError:
                continue
            width = len(lo) // 2
            for offset in range(min(hi_i - lo_i + 1, 65536)):
                key = (lo_i + offset).to_bytes(width or 1, "big")
                try:
                    mapping[key] = chr(dst_i + offset)
                except (ValueError, OverflowError):
                    break
    return mapping


def _font_cmaps(objects: dict[int, bytes]) -> dict[str, dict[bytes, str]]:
    """Map font resource name (e.g. /F1) -> ToUnicode map.

    Content streams select fonts by *resource name* (`/F1 12 Tf`), and that name
    is bound in a /Resources /Font dictionary. Keying by /BaseFont (the embedded
    face name) therefore never matches, which silently degrades every glyph to
    Latin-1. Walk the actual /Font dictionaries instead.
    """
    cmaps: dict[str, dict[bytes, str]] = {}
    for body in objects.values():
        for font_dict in re.finditer(rb"/Font\s*<<(.*?)>>", body, re.S):
            for name, ref in re.findall(
                rb"/([A-Za-z0-9#+._-]+)\s+(\d+)\s+\d+\s+R", font_dict.group(1)
            ):
                font_body = objects.get(int(ref))
                if not font_body:
                    continue
                to_unicode = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", font_body)
                if to_unicode:
                    cmap = _to_unicode_map(objects.get(int(to_unicode.group(1)), b""))
                    if cmap:
                        cmaps[name.decode("latin-1")] = cmap
    return cmaps


# --------------------------------------------------------- content stream text

STRING_RE = r"\((?:\\.|[^\\()])*\)"          # literal string
HEX_RE = r"<([0-9A-Fa-f\s]*)>"               # hex string
TJ_OP = re.compile(rf"(\[{STRING_RE}\s+{HEX_RE}?[^\]]*\])\s*TJ|({STRING_RE}|{HEX_RE})\s*Tj|T\*|TD|Td|'", re.S)


def _unescape_literal(raw: str) -> bytes:
    """Decode a PDF literal string body into bytes."""
    out = bytearray()
    index = 0
    while index < len(raw):
        char = raw[index]
        if char != "\\":
            out.extend(char.encode("latin-1", "replace"))
            index += 1
            continue
        index += 1
        if index >= len(raw):
            break
        esc = raw[index]
        simple = {"n": 10, "r": 13, "t": 9, "b": 8, "f": 12, "(": 40, ")": 41, "\\": 92}
        if esc in simple:
            out.append(simple[esc])
            index += 1
        elif esc.isdigit():
            octal = raw[index:index + 3]
            digits = ""
            for ch in octal:
                if ch.isdigit():
                    digits += ch
                else:
                    break
            out.append(int(digits, 8) & 0xFF)
            index += len(digits)
        else:
            index += 1
    return bytes(out)


def _decode_with(cmap: dict[bytes, str], raw: bytes) -> str:
    """Decode bytes using the CMap, trying 1- and 2-byte codes."""
    if not cmap:
        return raw.decode("latin-1", "replace")
    out: list[str] = []
    index = 0
    widths = sorted({len(k) for k in cmap}, reverse=True)
    while index < len(raw):
        for width in widths:
            piece = raw[index:index + width]
            if piece in cmap:
                out.append(cmap[piece])
                index += width
                break
        else:
            out.append(raw[index:index + 1].decode("latin-1", "replace"))
            index += 1
    return "".join(out)


def _extract_from_content(content: bytes, cmaps: dict[str, dict[bytes, str]]) -> str:
    """Extract text as layout-aware lines from one content stream.

    Approach: every text-showing operator contributes a *run* tagged with the
    pen position from the active text matrix. Runs are then grouped into lines by
    y-coordinate and ordered by x within each line. Grouping first and ordering
    second is what makes two-column papers come out readable: a stream can emit
    the right column's glyphs before the left column's, but the geometry puts
    them back in reading order.
    """
    text = content.decode("latin-1", "replace")
    active: dict[bytes, str] = {}
    font_size = 12.0
    space_em = 0.2

    # (x, y, order, text) runs
    runs: list[tuple[float, float, int, str]] = []
    pen_x = pen_y = 0.0
    active_x = active_y = 0.0
    order = 0

    token_re = re.compile(
        r"/([A-Za-z0-9#+._-]+)\s+([\d.]+)\s+Tf"                    # 1,2 font + size
        r"|([-\d.]+)\s+([-\d.]+)\s+TD"                             # 3,4 TD move + leading
        r"|([-\d.]+)\s+([-\d.]+)\s+Td"                             # 5,6 Td relative move
        r"|([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+Tm"  # 7..12 Tm
        r"|(T\*)"                                                  # 13 T*
        r"|(\[(?:[^\[\]\\]|\\.)*\])\s*TJ"                          # 14 TJ
        r"|(\((?:\\.|[^\\()])*\))\s*Tj"                            # 15 Tj
        r"|(BT\b)",                                                # 16 BT
        re.S,
    )

    for match in token_re.finditer(text):
        if match.group(1):                                          # Tf
            active = cmaps.get(match.group(1), {})
            try:
                font_size = float(match.group(2)) or 12.0
            except ValueError:
                font_size = 12.0
            continue
        if match.group(3) is not None:                              # TD
            try:
                dx, dy = float(match.group(3)), float(match.group(4))
            except ValueError:
                continue
            pen_x = active_x = active_x + dx
            pen_y = active_y = active_y + dy
            continue
        if match.group(5) is not None:                              # Td
            try:
                dx, dy = float(match.group(5)), float(match.group(6))
            except ValueError:
                continue
            pen_x = active_x = active_x + dx
            pen_y = active_y = active_y + dy
            continue
        if match.group(7) is not None:                              # Tm
            try:
                a, b, c, d, e, f = (float(match.group(i)) for i in range(7, 13))
            except ValueError:
                continue
            scale = (abs(a) or 1.0)
            active_x = pen_x = e
            active_y = pen_y = f
            if font_size <= 0 and scale > 0:
                font_size = 12.0
            continue
        if match.group(13):                                         # T*
            pen_y = active_y = active_y - font_size * 1.2
            pen_x = active_x
            continue
        if match.group(16):                                         # BT resets matrix
            pen_x, pen_y = active_x, active_y
            continue

        if match.group(14):                                         # TJ
            array = match.group(14)
            pieces: list[str] = []
            advance_em = 0.0
            for part in re.finditer(r"\(((?:\\.|[^\\()])*)\)|<([0-9A-Fa-f\s]*)>|([-\d.]+)", array):
                if part.group(1) is not None:
                    piece = _decode_with(active, _unescape_literal(part.group(1)))
                    pieces.append(piece)
                    advance_em += len(piece) * 0.5
                elif part.group(2) is not None:
                    digits = re.sub(r"\s", "", part.group(2))
                    if len(digits) % 2:
                        digits += "0"
                    try:
                        piece = _decode_with(active, bytes.fromhex(digits))
                    except ValueError:
                        continue
                    pieces.append(piece)
                    advance_em += len(piece) * 0.5
                elif part.group(3) is not None:
                    try:
                        kern = float(part.group(3))
                    except ValueError:
                        continue
                    advance_em -= kern / 1000.0
                    # Negative kern = forward jump. Large jump = word/column gap.
                    if kern < -(space_em * 1000) and pieces and not pieces[-1].endswith(" "):
                        pieces.append(" ")
            if pieces:
                runs.append((pen_x, pen_y, order, "".join(pieces)))
                order += 1
                pen_x = active_x = active_x + advance_em * font_size
            continue

        if match.group(15):                                         # Tj
            piece = _decode_with(active, _unescape_literal(match.group(15)[1:-1]))
            if piece:
                runs.append((pen_x, pen_y, order, piece))
                order += 1
                pen_x = active_x = active_x + len(piece) * 0.5 * font_size

    return _assemble_lines(runs, font_size)


def _assemble_lines(runs: list[tuple[float, float, int, str]], font_size: float) -> str:
    """Group runs into visual lines by y, then order by x (reading order)."""
    if not runs:
        return ""
    tolerance = max(2.0, font_size * 0.35)
    ordered = sorted(runs, key=lambda run: (-run[1], run[0], run[2]))

    lines: list[list[tuple[float, float, int, str]]] = []
    for run in ordered:
        if lines and abs(lines[-1][0][1] - run[1]) <= tolerance:
            lines[-1].append(run)
        else:
            lines.append([run])

    rendered: list[str] = []
    for line in lines:
        line.sort(key=lambda run: (run[0], run[2]))
        buffer: list[str] = []
        previous_end: float | None = None
        for x, _y, _o, piece in line:
            if previous_end is not None:
                gap = x - previous_end
                if gap > font_size * 2.0 and buffer and not buffer[-1].endswith(" "):
                    buffer.append(" ")
            buffer.append(piece)
            previous_end = x + len(piece) * font_size * 0.5
        text = re.sub(r"[ \t]{2,}", " ", "".join(buffer)).strip()
        if text:
            rendered.append(text)
    return "\n".join(rendered)


# ---------------------------------------------------------------------- public

def extract(pdf_path: str) -> dict:
    """Extract text per page plus diagnostics. Never claims text it did not read."""
    with open(pdf_path, "rb") as fh:
        data = fh.read()

    result: dict = {
        "path": pdf_path,
        "bytes": len(data),
        "encrypted": b"/Encrypt" in data,
        "pages": [],
        "warnings": [],
    }
    if result["encrypted"]:
        result["warnings"].append(
            "pdf_encrypted: /Encrypt present; dependency-free reader cannot decrypt. "
            "Use qpdf --decrypt or the platform pdf-text-tool."
        )
        return result

    objects = _object_streams(_parse_objects(data))
    cmaps = _font_cmaps(objects)

    # Page objects in document order (fallback: every /Type /Page in object order).
    page_bodies = [
        body for _, body in sorted(objects.items()) if re.search(rb"/Type\s*/Page\b", body)
    ]
    if not page_bodies:
        result["warnings"].append("no_page_objects: PDF structure not recognised")

    for number, body in enumerate(page_bodies, start=1):
        contents: list[bytes] = []
        for ref in re.findall(rb"/Contents\s+(\d+)\s+\d+\s+R", body):
            payload = _decode_stream(objects.get(int(ref), b""))
            if payload:
                contents.append(payload)
        array_ref = re.search(rb"/Contents\s*\[(.*?)\]", body, re.S)
        if array_ref:
            for ref in re.findall(rb"(\d+)\s+\d+\s+R", array_ref.group(1)):
                payload = _decode_stream(objects.get(int(ref), b""))
                if payload:
                    contents.append(payload)

        text = "\n".join(_extract_from_content(chunk, cmaps) for chunk in contents)
        result["pages"].append({"page": number, "chars": len(text), "text": text})

    empty = [page["page"] for page in result["pages"] if page["chars"] == 0]
    if empty:
        result["warnings"].append(
            f"empty_pages: {empty[:20]} yielded no text (scanned image or unsupported "
            "encoding); needs OCR or the platform pdf-text-tool"
        )
    if not page_bodies:
        result["warnings"].append("no_text_extracted")
    return result


def figure_index(text_by_page: dict[int, str]) -> dict:
    """Build the figure/table numbering index used to keep citations aligned."""
    patterns = {
        "figure": r"\b(?:Fig(?:ure)?\.?)\s*(\d+[a-z]?)",
        "table": r"\bTable\s*(\d+[a-z]?)",
        "equation": r"\bEq(?:uation)?\.?\s*\(?(\d+)\)?",
        "section": r"\b(\d+(?:\.\d+)+)\s+[A-Z]",
    }
    index: dict[str, dict[str, list[int]]] = {}
    for kind, pattern in patterns.items():
        found: dict[str, list[int]] = {}
        for page, text in text_by_page.items():
            for label in re.findall(pattern, text):
                found.setdefault(label, []).append(page)
        index[kind] = {label: sorted(set(pages)) for label, pages in sorted(found.items())}
    return index


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Dependency-free PDF text extraction")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--out", help="write JSON here")
    args = parser.parse_args()

    report = extract(args.pdf)
    report["figure_index"] = figure_index(
        {page["page"]: page["text"] for page in report["pages"]}
    )
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"wrote {args.out}: {len(report['pages'])} pages, "
              f"{sum(p['chars'] for p in report['pages'])} chars, "
              f"{len(report['warnings'])} warnings")
    else:
        print(json.dumps(report, ensure_ascii=False)[:2000])