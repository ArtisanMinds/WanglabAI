"""PDF text reconstruction adapted from PDFMathTranslate pdf2zh/ocr.py.

The upstream paragraph gap/indent and soft-hyphen rules are applied to native
PDF spans, keeping their source rectangles and fonts for citations and export.
Source: subproject/library/PDFMathTranslate, adb34842a3fd, AGPL-3.0.
"""

from __future__ import annotations

import re
from statistics import median

from open_webui.utils.library.text_spacing import _script


def join_lines(lines: list[str]) -> str:
    text = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if text.endswith("\u00ad"):
            text = text[:-1] + line
        elif re.search(r"[a-z]{2,}-$", text) and re.match(r"[a-z]", line):
            # Same soft-hyphen continuation rule as PDFMathTranslate OCR.
            text = text[:-1] + line
        elif text and (_script(text[-1]) == "cjk" or _script(line[0]) == "cjk"):
            text += line
        else:
            text += (" " if text else "") + line
    return text


def _font_size(line):
    return median([span.get("size", 0) for span in line["spans"] if span.get("text", "").strip()] or [1])


def _text(line):
    return "".join(span.get("text", "") for span in line["spans"]).strip()


def _style(line):
    spans = [s for s in line["spans"] if s.get("text", "").strip()]
    span = max(spans, key=lambda s: len(s["text"]), default={})
    return span.get("font", "").split("+")[-1], int(span.get("flags", 0)) & 18


def _continues(previous, line, first):
    a, b = previous["bbox"], line["bbox"]
    size = max(_font_size(previous), _font_size(line))
    height = median([a[3] - a[1], b[3] - b[1]])
    if any(abs(v - expected) > 0.05 for v, expected in zip(line.get("dir", (1, 0)), (1, 0))):
        return False
    if abs(_font_size(previous) - _font_size(line)) > size * 0.12 or _style(previous) != _style(line):
        return False
    if b[1] < a[3] - height * 0.25 or b[1] - a[3] > height * 0.8:
        return False
    if b[0] >= a[2] or b[2] <= a[0]:
        return False
    if b[0] > min(first["bbox"][0], a[0]) + size * 0.8:
        return False
    if abs(b[0] - a[0]) > size * 2.5:
        return False
    if re.match(r"^(?:[•●▪◦]|\d+[.)、]\s|[-*]\s)", _text(line)):
        return False
    # Short headings and finished paragraphs must not absorb the next block.
    if previous.get("source_block") != line.get("source_block"):
        if re.search(r"[。！？.!?:：][\"'”’）)]?$", _text(previous)):
            return False
        if a[2] - a[0] < (b[2] - b[0]) * 0.55:
            return False
    return True


def reconstruct_paragraphs(raw_blocks, tables, width, height, max_chars):
    import pymupdf
    from open_webui.utils.library.layout import reading_order

    lines = []
    for source_block, raw in enumerate(raw_blocks):
        if raw.get("type") != 0:
            continue
        for line in raw.get("lines", []):
            if not _text(line):
                continue
            rect = pymupdf.Rect(line["bbox"])
            if any((rect & pymupdf.Rect(table["bbox"])).get_area() >= rect.get_area() * 0.7 for table in tables):
                continue
            lines.append({**line, "source_block": source_block,
                          "order_bbox": [rect.x0 / width, rect.y0 / height, rect.x1 / width, rect.y1 / height]})
    ordered = reading_order(lines, key="order_bbox")
    paragraphs, batch, length = [], [], 0

    def flush():
        rect = pymupdf.Rect(batch[0]["bbox"])
        for member in batch[1:]:
            rect |= pymupdf.Rect(member["bbox"])
        paragraphs.append({"type": 0, "lines": list(batch), "bbox": list(rect)})

    for line in ordered:
        count = len(_text(line))
        if batch and (length + count > max_chars or not _continues(batch[-1], line, batch[0])):
            flush()
            batch, length = [], 0
        batch.append(line)
        length += count
    if batch:
        flush()
    return paragraphs
