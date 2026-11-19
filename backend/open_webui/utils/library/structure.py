"""GPU layout client and source-coordinate table reconstruction.

Only locally rendered page pixels are sent to the isolated CUDA service. Text,
citations and table cells always come from the original native PDF spans.
"""

from __future__ import annotations

import base64
import math
import os

VERSION = "doclayout-yolo-ee7c3d7-v1"
KINDS = {"title": "heading", "plain text": "paragraph", "plain_text": "paragraph",
         "abandon": "footnote", "figure": "figure", "figure_caption": "caption",
         "figure caption": "caption", "table": "table", "table_caption": "caption",
         "table caption": "caption", "isolate_formula": "formula", "isolate formula": "formula",
         "formula_caption": "caption", "formula caption": "caption"}


def configured():
    return bool(os.environ.get("LIBRARY_STRUCTURE_URL"))


def page_regions(page):
    import httpx
    import pymupdf
    rotation = page.rotation
    try:
        page.set_rotation(0)
        scale = min(2.0, 2200 / max(page.rect.width, page.rect.height))
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB,
                                 alpha=False, annots=False)
    finally:
        page.set_rotation(rotation)
    token = os.environ.get("LIBRARY_STRUCTURE_TOKEN") or os.environ.get("LIBRARY_SEMANTIC_TOKEN", "")
    with httpx.Client(timeout=httpx.Timeout(180, connect=5), trust_env=False) as client:
        response = client.post(os.environ["LIBRARY_STRUCTURE_URL"].rstrip("/") + "/layout",
            headers={"Authorization": f"Bearer {token}"},
            json={"images": [base64.b64encode(pixmap.tobytes("png")).decode()]})
        response.raise_for_status()
        value = response.json()
    if value.get("version") != VERSION or value.get("provider") != "CUDAExecutionProvider":
        raise ValueError("structure_model_mismatch")
    pages = value.get("pages")
    if not isinstance(pages, list) or len(pages) != 1 or not isinstance(pages[0], list):
        raise ValueError("invalid_structure_result")
    regions = []
    for region in pages[0]:
        bbox = region.get("bbox")
        confidence = region.get("confidence")
        if (not isinstance(bbox, list) or len(bbox) != 4 or
                any(not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in bbox)
                or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]
                or not isinstance(confidence, (int, float)) or not 0.3 <= confidence <= 1):
            raise ValueError("invalid_structure_region")
        kind = KINDS.get(region.get("kind"))
        if kind:
            # The model's class-aware suppression may return the same glyph
            # region as both title and plain text. Retain the stronger class.
            from open_webui.utils.library.layout import overlap_fraction
            if any(min(overlap_fraction(bbox, old["bbox"]), overlap_fraction(old["bbox"], bbox)) > .9
                   for old in regions):
                continue
            regions.append({"kind": kind, "bbox": bbox, "confidence": confidence,
                            "label": region["kind"]})
    return regions


def guided_tables(page, regions, existing, width, height):
    """Use visual table boundaries to recover borderless native table grids.

    PyMuPDF's text strategy is restricted to a model-detected table. Empty
    separator rows are removed; an ambiguous region retains normal source text.
    Existing ruled tables keep their more precise native cell coordinates.
    """
    import pymupdf
    from open_webui.utils.library.layout import overlap_fraction
    from open_webui.utils.library.paragraphs import join_lines
    from open_webui.utils.library.parse import _bbox

    found = []
    for region in regions:
        if region["kind"] != "table" or region["confidence"] < 0.45:
            continue
        box = region["bbox"]
        if any(max(overlap_fraction(box, _bbox(table["bbox"], width, height)),
                   overlap_fraction(_bbox(table["bbox"], width, height), box)) > 0.6
               for table in existing):
            continue
        rect = pymupdf.Rect(box[0] * width, box[1] * height, box[2] * width, box[3] * height)
        # Model boxes may stop at the glyph edges; small padding keeps the full
        # native span inside the clipped region without swallowing the caption.
        rect = pymupdf.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2) & page.rect
        try:
            candidates = page.find_tables(clip=rect, strategy="text", min_words_vertical=2,
                                         min_words_horizontal=1).tables
            for table in candidates:
                values = table.extract()
                nonempty = [r for r, row in enumerate(values) if any(str(v or "").strip() for v in row)]
                if len(nonempty) < 2 or table.col_count < 2:
                    continue
                # One sparse sentence can create columns from word alignments.
                # Require at least two occupied cells in a majority of rows.
                if sum(sum(bool(str(v or "").strip()) for v in values[r]) >= 2 for r in nonempty) < max(2, len(nonempty) * .6):
                    continue
                cells, rows = [], []
                for new_r, source_r in enumerate(nonempty):
                    rows.append([join_lines(str(v or "").splitlines()).replace("|", "\\|") for v in values[source_r]])
                    for column, cell in enumerate(table.rows[source_r].cells):
                        if cell is not None:
                            cells.append({"row": new_r, "column": column,
                                "text": join_lines(str(values[source_r][column] or "").splitlines()),
                                "bbox": _bbox(cell, width, height)})
                rows.insert(1, ["---"] * table.col_count)
                found.append({"bbox": list(table.bbox), "text": "\n".join(
                    "| " + " | ".join(row) + " |" for row in rows), "cells": cells,
                    "rows": len(nonempty), "columns": table.col_count,
                    "structure_model": VERSION, "confidence": region["confidence"]})
        except (ValueError, RuntimeError, AttributeError):
            continue
    return found
