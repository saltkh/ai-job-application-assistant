from __future__ import annotations

import re
import textwrap
from typing import List, Tuple


def _to_latin1_safe(text: str) -> str:
    replacements = {
        "\u2014": "--",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2026": "...",
        "\u20ac": "EUR ",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _pdf_escape(text: str) -> str:
    safe = _to_latin1_safe(text)
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _strip_inline_markdown(line: str) -> str:
    line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
    line = re.sub(r"__(.+?)__", r"\1", line)
    line = re.sub(r"`(.+?)`", r"\1", line)
    return line


def markdown_to_pdf_bytes(title: str, markdown_text: str) -> bytes:
    """Render clean, multi-page A4 PDF bytes from markdown using pure Python (PDF 1.4)."""
    # Build styled lines: (font_ref, font_size, leading, text)
    styled_lines: List[Tuple[str, int, int, str]] = []
    if title:
        for wrapped in textwrap.wrap(_strip_inline_markdown(title), width=62):
            styled_lines.append(("F2", 15, 20, wrapped))
        styled_lines.append(("F1", 10, 10, ""))

    for raw_line in markdown_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            styled_lines.append(("F1", 10, 8, ""))
            continue

        if stripped.startswith("# "):
            heading = _strip_inline_markdown(stripped[2:].strip())
            styled_lines.append(("F1", 10, 6, ""))
            for w in textwrap.wrap(heading, width=62):
                styled_lines.append(("F2", 14, 19, w))
        elif stripped.startswith("## "):
            heading = _strip_inline_markdown(stripped[3:].strip())
            styled_lines.append(("F1", 10, 6, ""))
            for w in textwrap.wrap(heading, width=70):
                styled_lines.append(("F2", 12, 16, w))
        elif stripped.startswith("### "):
            heading = _strip_inline_markdown(stripped[4:].strip())
            for w in textwrap.wrap(heading, width=76):
                styled_lines.append(("F2", 11, 15, w))
        elif stripped.startswith(("- ", "* ")):
            bullet_body = _strip_inline_markdown(stripped[2:].strip())
            wrapped = textwrap.wrap(bullet_body, width=82)
            for idx, w in enumerate(wrapped):
                prefix = "* " if idx == 0 else "  "
                styled_lines.append(("F1", 10, 14, prefix + w))
        else:
            body = _strip_inline_markdown(stripped)
            for w in textwrap.wrap(body, width=86):
                styled_lines.append(("F1", 10, 14, w))

    # Paginate onto A4 (595 x 842 pt) with 54 pt margins
    page_width = 595
    page_height = 842
    margin_x = 54
    top_y = page_height - 56
    bottom_y = 56

    pages: List[List[Tuple[str, int, int, str]]] = []
    current_page: List[Tuple[str, int, int, str]] = []
    cursor_y = top_y

    for item in styled_lines:
        _, _, leading, _ = item
        if cursor_y - leading < bottom_y and current_page:
            pages.append(current_page)
            current_page = []
            cursor_y = top_y
        current_page.append((item[0], item[1], cursor_y, item[3]))
        cursor_y -= leading

    if current_page or not pages:
        pages.append(current_page)

    # Assemble PDF objects
    # 1: Catalog, 2: Pages, 3: Helvetica (F1), 4: Helvetica-Bold (F2)
    objects: List[bytes] = []
    page_ids: List[int] = []
    next_obj_id = 5

    content_objs: List[Tuple[int, bytes]] = []
    page_objs: List[Tuple[int, int]] = []

    for page_items in pages:
        content_id = next_obj_id
        page_id = next_obj_id + 1
        next_obj_id += 2
        page_ids.append(page_id)

        stream_cmds = ["BT"]
        for font_ref, size, y_pos, text in page_items:
            if not text:
                continue
            stream_cmds.append(f"/{font_ref} {size} Tf")
            stream_cmds.append(f"1 0 0 1 {margin_x} {y_pos} Tm")
            stream_cmds.append(f"({_pdf_escape(text)}) Tj")
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1")
        content_objs.append((content_id, stream_bytes))
        page_objs.append((page_id, content_id))

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >>\nendobj\n".encode(
            "ascii"
        )
    )
    objects.append(
        b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n"
    )
    objects.append(
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>\nendobj\n"
    )

    for (content_id, stream_bytes), (page_id, _) in zip(content_objs, page_objs):
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )
        objects.append(
            (
                f"{page_id} 0 obj\n"
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {content_id} 0 R >>\nendobj\n"
            ).encode("ascii")
        )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(output))
        output.extend(obj)

    xref_pos = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    output.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)
