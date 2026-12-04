"""PDF text reconstruction adapted from PDFMathTranslate pdf2zh/ocr.py.

The upstream paragraph gap/indent and soft-hyphen rules are applied to native
PDF spans, keeping their source rectangles and fonts for citations and export.
Source: subproject/library/PDFMathTranslate, adb34842a3fd, AGPL-3.0.
Unicode line-end joining follows Readest's src/utils/pdfText.ts (AGPL-3.0).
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
        elif re.search(r"[^\W\d_]{2}[-\u2010]$", text) and line[0].isalpha():
            # Keep PDF ligatures; an uppercase continuation retains its hyphen.
            text = (text[:-1] if line[0].islower() else text) + line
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
    if abs(_font_size(previous) - _font_size(line)) > size * 0.12:
        return False
    # PDFMathTranslate groups words on a shared baseline before applying paragraph gaps.
    # MuPDF can instead emit the bold lead-in and regular body as different lines/blocks.
    same_baseline = abs((a[1] + a[3] - b[1] - b[3]) / 2) <= height * 0.35
    if same_baseline and -size * 0.2 <= b[0] - a[2] <= size * 1.5:
        return previous.get("layout_kind") not in {"caption", "formula", "footnote"} and line.get("layout_kind") not in {"caption", "formula", "footnote"}
    if previous.get("layout_region") != line.get("layout_region"):
        return False
    # A font change inside one body block is emphasis, not a new paragraph.
    if _style(previous) != _style(line) and previous.get("source_block") != line.get("source_block"):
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
    if previous.get("source_block") != line.get("source_block") and line.get("layout_region") is None:
        if re.search(r"[。！？.!?:：][\"'”’）)]?$", _text(previous)):
            return False
        if a[2] - a[0] < (b[2] - b[0]) * 0.55:
            return False
    return True


def reconstruct_paragraphs(raw_blocks, tables, width, height, max_chars, layout_regions=None):
    import pymupdf
    from open_webui.utils.library.layout import reading_order, overlap_fraction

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
            box = [rect.x0 / width, rect.y0 / height, rect.x1 / width, rect.y1 / height]
            candidates = [(i, region) for i, region in enumerate(layout_regions or [])
                          if region["kind"] != "figure" and overlap_fraction(box, region["bbox"]) >= 0.55]
            # Prefer the smallest confident region when visual classes overlap.
            match = min(candidates, key=lambda pair: (pair[1]["bbox"][2] - pair[1]["bbox"][0]) *
                        (pair[1]["bbox"][3] - pair[1]["bbox"][1]), default=(None, {}))
            lines.append({**line, "source_block": source_block, "order_bbox": box,
                          "layout_region": match[0], "layout_kind": match[1].get("kind")})
    if layout_regions:
        groups = {}
        for index, line in enumerate(lines):
            identity = ("region", line["layout_region"]) if line["layout_region"] is not None else ("line", index)
            if identity not in groups:
                groups[identity] = {"bbox": (layout_regions[line["layout_region"]]["bbox"]
                    if line["layout_region"] is not None else line["order_bbox"]), "lines": []}
            groups[identity]["lines"].append(line)
        ordered = [line for group in reading_order(list(groups.values()))
                   for line in reading_order(group["lines"], key="order_bbox", separate_footers=False)]
    else:
        # Footer placement applies to complete paragraphs in parse_pdf. Moving
        # individual bottom lines first would interleave a two-column body.
        ordered = reading_order(lines, key="order_bbox", separate_footers=False)
    paragraphs, batch, length = [], [], 0

    def flush():
        rect = pymupdf.Rect(batch[0]["bbox"])
        for member in batch[1:]:
            rect |= pymupdf.Rect(member["bbox"])
        layout_kind = batch[0].get("layout_kind")
        if layout_kind == "heading" and any(member.get("layout_kind") != "heading" for member in batch[1:]):
            layout_kind = "paragraph"
        paragraphs.append({"type": 0, "lines": list(batch), "bbox": list(rect),
                           "layout_kind": layout_kind,
                           "layout_region": batch[0].get("layout_region")})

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
