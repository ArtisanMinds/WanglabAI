"""CPU PDF extraction, with immutable page/block coordinates and no model download.

Formula-font detection is adapted from PDFMathTranslate/pdf2zh/converter.py
(adb34842a3fd). We retain spans instead of importing its model-loading renderer.
Text-layer pages use the CPU path; image-only pages are explicitly reported for
the separately requested vision recognition task.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

PARSE_VERSION = "pymupdf-1.26.7-structure-v3"
MAX_PAGES = 2000
MAX_TEXT_CHARS = 8_000_000
MAX_BLOCK_CHARS = 12000
_MATH_FONT = re.compile(r"^(CM[^R]|MS.M|XY|MT|BL|RM|EU|LA|RS|LINE|LCIRCLE|TeX-|rsfs|txsy|wasy|stmary|.*Sym|.*Math)")


class PDFParseError(ValueError):
    pass


def _bbox(rect, width: float, height: float) -> list[float]:
    return [round(max(0, min(1, float(v) / (width if i % 2 == 0 else height))), 6)
            for i, v in enumerate(rect)]


def block_id(document_id: str, page_index: int, block_index: int, version=PARSE_VERSION) -> str:
    key = f"{document_id}:{version}:{page_index}:{block_index}"
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def parse_pdf(path: str | Path, *, document_id: str, user_id: str,
              expected_sha256: str | None = None) -> dict:
    import pymupdf  # Native engine loads only when a parse job starts.
    from open_webui.utils.library.layout import reading_order
    from open_webui.utils.library.paragraphs import join_lines, reconstruct_paragraphs

    path = Path(path)
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if expected_sha256 and digest != expected_sha256:
        raise PDFParseError("document_revision_changed")
    try:
        document = pymupdf.open(path)
    except (pymupdf.FileDataError, RuntimeError) as exc:
        raise PDFParseError("invalid_pdf") from exc
    with document:
        if document.needs_pass:
            raise PDFParseError("password_required")
        if not document.is_pdf or not 0 < document.page_count <= MAX_PAGES:
            raise PDFParseError("unsupported_page_count")
        pages, blocks, total = [], [], 0
        for page_index, page in enumerate(document):
            page_block_index = 0
            # get_text coordinates are in the unrotated page coordinate system.
            width, height = page.cropbox.width, page.cropbox.height
            page_info = {"page_index": page_index, "width": width, "height": height,
                         "rotation": page.rotation, "label": page.get_label() or str(page_index + 1)}
            pages.append(page_info)
            start = len(blocks)
            tables = []
            drawings = page.get_drawings()
            if drawings:
                try:
                    found = page.find_tables(strategy="lines_strict")
                    for table in found.tables:
                        values = table.extract()
                        if table.row_count < 2 or table.col_count < 2 or not any(any(row) for row in values):
                            continue
                        cells = [{"row": r, "column": c, "text": join_lines(str(values[r][c] or "").splitlines()),
                                  "bbox": _bbox(cell, width, height)}
                                 for r, row in enumerate(table.rows) for c, cell in enumerate(row.cells)
                                 if cell is not None]
                        rows = [[join_lines(str(value or "").splitlines()).replace("|", "\\|") for value in row]
                                for row in values]
                        rows.insert(1, ["---"] * table.col_count)
                        text = "\n".join("| " + " | ".join(row) + " |" for row in rows)
                        tables.append({"bbox": list(table.bbox), "text": text,
                                       "cells": cells, "rows": len(values), "columns": table.col_count})
                except (ValueError, RuntimeError, AttributeError):
                    # Text extraction remains usable; record that no table grid
                    # was detected instead of inventing table structure.
                    page_info["table_detection"] = "unavailable"
            raw_blocks = page.get_text("dict", sort=True, flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
            prepared = reconstruct_paragraphs(raw_blocks, tables, width, height, MAX_BLOCK_CHARS)
            for raw in prepared:
                if raw.get("type") != 0:
                    continue
                lines, spans, formulas = [], [], []
                for line in raw.get("lines", []):
                    texts = []
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        texts.append(text)
                        value = {"text": text, "bbox": _bbox(span["bbox"], width, height),
                                 "font": span.get("font", ""), "size": span.get("size", 0)}
                        if text.strip() and _MATH_FONT.match(value["font"].split("+")[-1]):
                            formulas.append({"text": text, "bbox": value["bbox"]})
                        spans.append(value)
                    lines.append("".join(texts))
                is_code = any(re.search(r"Mono|Code|Courier", span["font"], re.I) for span in spans)
                text = ("\n".join(lines) if is_code or formulas else join_lines(lines)).strip()
                if not text:
                    continue
                total += len(text)
                if total > MAX_TEXT_CHARS:
                    raise PDFParseError("document_text_too_large")
                index = page_block_index
                page_block_index += 1
                formula_chars = sum(len(item["text"].strip()) for item in formulas)
                kind = "formula" if formula_chars >= max(1, len(text.strip()) * 0.65) else "paragraph"
                blocks.append({"id": block_id(document_id, page_index, index),
                               "document_id": document_id, "user_id": user_id,
                               "page_index": page_index, "block_index": index,
                               "text": text, "kind": kind, "bbox": _bbox(raw["bbox"], width, height),
                               "parse_version": PARSE_VERSION,
                               "meta": {"spans": spans, "formulas": formulas, "extraction": "text_layer"}})
            for table in tables:
                total += len(table["text"])
                blocks.append({"id": "", "document_id": document_id, "user_id": user_id,
                               "page_index": page_index, "block_index": 0, "text": table["text"],
                               "kind": "table", "bbox": _bbox(table["bbox"], width, height),
                               "parse_version": PARSE_VERSION, "meta": {"extraction": "text_layer",
                                   "cells": table["cells"], "rows": table["rows"], "columns": table["columns"]}})
            if total > MAX_TEXT_CHARS:
                raise PDFParseError("document_text_too_large")
            ordered = reading_order(blocks[start:])
            for index, block in enumerate(ordered):
                block.update(id=block_id(document_id, page_index, index), block_index=index)
            blocks[start:] = ordered
            images = page.get_image_info()
            page_info["extraction"] = "text_layer" if ordered else "needs_ocr" if images or drawings else "blank"
            page_info["regions"] = [{"kind": block["kind"], "bbox": block["bbox"]} for block in ordered]
            for image in images:
                box = _bbox(image["bbox"], width, height)
                if (box[2] - box[0]) * (box[3] - box[1]) < 0.75:
                    page_info["regions"].append({"kind": "figure", "bbox": box})
            page_info["block_count"] = len(ordered)
            page_info["complex_layout"] = bool(tables or len({round(b["bbox"][0], 1) for b in ordered}) > 2)
        return {"parse_version": PARSE_VERSION, "revision_sha256": digest,
                "page_count": document.page_count, "pages": pages, "blocks": blocks,
                "metadata": {**dict(document.metadata or {}),
                             "needs_recognition_pages": [p["page_index"] for p in pages if p["extraction"] == "needs_ocr"],
                             "extraction": "text_layer", "complete": all(p["extraction"] != "needs_ocr" for p in pages)},
                "outline": [{"level": level, "title": title, "page_index": page - 1}
                            for level, title, page in document.get_toc() if page > 0],
                "status": "ready" if blocks else "no_text"}


async def parse_pdf_isolated(path, *, document_id, user_id, expected_sha256=None):
    """Release native PDF memory when the on-demand process exits."""
    import asyncio
    import json
    import sys

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", __name__, str(path), document_id, user_id, expected_sha256 or "",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 300)
        if process.returncode:
            raise PDFParseError("pdf_parse_failed")
        return json.loads(output)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


if __name__ == "__main__":
    from contextlib import redirect_stdout
    import json
    import sys

    # PyMuPDF table discovery can print a package recommendation on first use.
    # Keep the process result channel JSON-only, retaining diagnostics on stderr.
    with redirect_stdout(sys.stderr):
        result = parse_pdf(sys.argv[1], document_id=sys.argv[2], user_id=sys.argv[3],
                           expected_sha256=sys.argv[4] or None)
    print(json.dumps(result, ensure_ascii=False))
