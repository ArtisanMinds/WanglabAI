"""Native PDF extraction with optional local CUDA structure recognition.

Formula-font detection is adapted from PDFMathTranslate/pdf2zh/converter.py
(adb34842a3fd). We retain spans instead of importing its model-loading renderer.
Text and coordinates always come from the native PDF engine. A configured local
DocLayout service supplies visual segmentation; image-only text still requires
the separately requested vision recognition task. No request downloads weights.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

PARSE_VERSION = "pymupdf-2.2-doclayout-v5"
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


def page_tables(page, regions, width, height):
    """Shared native/DocLayout table geometry for parsing and AI source alignment."""
    from open_webui.utils.library.paragraphs import join_lines
    from open_webui.utils.library import structure

    tables, unavailable = [], False
    if page.get_drawings():
        try:
            for table in page.find_tables(strategy="lines_strict").tables:
                values = table.extract()
                if table.row_count < 2 or table.col_count < 2 or not any(any(row) for row in values):
                    continue
                occupied = [sum(bool(str(value or "").strip()) for value in row) for row in values]
                # Crossed graph axes can resemble a ruled grid with one label.
                # A real table needs populated cells in most nonempty rows.
                nonempty = [count for count in occupied if count]
                if len(nonempty) < 2 or sum(count >= 2 for count in nonempty) < max(2, len(nonempty) * .6):
                    continue
                cells = [{"row": r, "column": c, "text": join_lines(str(values[r][c] or "").splitlines()),
                          "bbox": _bbox(cell, width, height)}
                         for r, row in enumerate(table.rows) for c, cell in enumerate(row.cells)
                         if cell is not None]
                rows = [[join_lines(str(value or "").splitlines()).replace("|", "\\|") for value in row]
                        for row in values]
                rows.insert(1, ["---"] * table.col_count)
                tables.append({"bbox": list(table.bbox), "text": "\n".join("| " + " | ".join(row) + " |" for row in rows),
                               "cells": cells, "rows": len(values), "columns": table.col_count})
        except (ValueError, RuntimeError, AttributeError):
            unavailable = True
    tables.extend(structure.guided_tables(page, regions, tables, width, height))
    from open_webui.utils.library.layout import overlap_fraction
    distinct = []
    for table in sorted(tables, key=lambda item: -(item["bbox"][2] - item["bbox"][0]) * (item["bbox"][3] - item["bbox"][1])):
        box = _bbox(table["bbox"], width, height)
        if not any(min(overlap_fraction(box, _bbox(other["bbox"], width, height)),
                       overlap_fraction(_bbox(other["bbox"], width, height), box)) > .65 for other in distinct):
            distinct.append(table)
    return distinct, unavailable


def parse_pdf(path: str | Path, *, document_id: str, user_id: str,
              expected_sha256: str | None = None, ocr_language: str | None = None) -> dict:
    import pymupdf  # Native engine loads only when a parse job starts.
    from open_webui.utils.library.layout import reading_order
    from open_webui.utils.library.paragraphs import join_lines, reconstruct_paragraphs
    from open_webui.utils.library.source_text import (
        has_sparse_native_text_over_image, ocr_textpage, raw_source_blocks, source_line,
    )
    from open_webui.utils.library import structure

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
        structure_requested = structure.configured()
        structure_enabled, structure_failure = structure_requested, None
        for page_index, page in enumerate(document):
            page_block_index = 0
            # get_text coordinates are in the unrotated page coordinate system.
            width, height = page.cropbox.width, page.cropbox.height
            try:
                label = page.get_label()
            except IndexError:
                # PyMuPDF 1.26 may have no label rule for pages before the first entry.
                label = ""
            page_info = {"page_index": page_index, "width": width, "height": height,
                         "rotation": page.rotation, "label": label or str(page_index + 1)}
            pages.append(page_info)
            # All native glyphs, table cells and CUDA crops use the same
            # unrotated CropBox coordinates even for landscape scan wrappers.
            page.set_rotation(0)
            start = len(blocks)
            regions = []
            if structure_enabled:
                import httpx
                try:
                    regions = structure.page_regions(page)
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    # A transient GPU outage must not discard a readable native
                    # PDF or retry one long network timeout for every page.
                    structure_enabled, structure_failure = False, "structure_unavailable"
            if structure_enabled:
                page_info["structure"] = {"version": structure.VERSION, "device": "cuda:0"}
                page_info["structure_regions"] = regions
            elif structure_failure:
                page_info["structure"] = {"status": "unavailable", "code": structure_failure,
                                          "device": "cpu"}
            drawings = page.get_drawings()
            tables, table_unavailable = page_tables(page, regions, width, height)
            if table_unavailable:
                page_info["table_detection"] = "unavailable"
            sparse_native_scan = has_sparse_native_text_over_image(page)
            textpage = ocr_textpage(page, language=ocr_language)
            text_extraction = "ocr" if textpage is not None else "text_layer"
            raw_blocks = raw_source_blocks(page, textpage=textpage)
            prepared = reconstruct_paragraphs(raw_blocks, tables, width, height, MAX_BLOCK_CHARS, regions)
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
                if raw.get("layout_kind") in {"heading", "caption", "footnote", "formula"}:
                    kind = raw["layout_kind"]
                blocks.append({"id": block_id(document_id, page_index, index),
                               "document_id": document_id, "user_id": user_id,
                               "page_index": page_index, "block_index": index,
                               "text": text, "kind": kind, "bbox": _bbox(raw["bbox"], width, height),
                               "parse_version": PARSE_VERSION,
                               "meta": {"spans": spans, "formulas": formulas, "extraction": text_extraction,
                                        "source_text_extraction": text_extraction,
                                        "source_lines": [source_line(line, width, height) for line in raw.get("lines", [])],
                                        **({"structure_model": structure.VERSION,
                                            "structure_region": raw["layout_region"]}
                                           if raw.get("layout_region") is not None else {})}})
            for table in tables:
                total += len(table["text"])
                blocks.append({"id": "", "document_id": document_id, "user_id": user_id,
                               "page_index": page_index, "block_index": 0, "text": table["text"],
                               "kind": "table", "bbox": _bbox(table["bbox"], width, height),
                               "parse_version": PARSE_VERSION, "meta": {"extraction": "text_layer",
                                   "cells": table["cells"], "rows": table["rows"], "columns": table["columns"],
                                   **({"structure_model": table["structure_model"], "confidence": table["confidence"]}
                                      if "structure_model" in table else {})}})
            if total > MAX_TEXT_CHARS:
                raise PDFParseError("document_text_too_large")
            ordered = reading_order(blocks[start:])
            for index, block in enumerate(ordered):
                block.update(id=block_id(document_id, page_index, index), block_index=index)
            blocks[start:] = ordered
            images = page.get_image_info()
            page_info["extraction"] = (
                # A successful partial OCR only covers embedded image regions;
                # it does not prove that all content in a sparse-overlay scan
                # was recognized. Keep it eligible for the billed page reader.
                "needs_ocr" if sparse_native_scan
                else text_extraction if ordered
                else "needs_ocr" if images or drawings else "blank"
            )
            page_info["regions"] = [{"kind": block["kind"], "bbox": block["bbox"]} for block in ordered]
            page_info["regions"].extend(region for region in regions if region["kind"] == "figure"
                                        or not ordered)
            for image in images:
                box = _bbox(image["bbox"], width, height)
                if (box[2] - box[0]) * (box[3] - box[1]) < 0.75:
                    page_info["regions"].append({"kind": "figure", "bbox": box})
            page_info["block_count"] = len(ordered)
            page_info["complex_layout"] = bool(tables or any(region["kind"] == "table" for region in regions)
                                               or len({round(b["bbox"][0], 1) for b in ordered}) > 2)
        actual_version = PARSE_VERSION
        if structure_requested:
            import json
            gpu_pages = [page["page_index"] for page in pages
                         if (page.get("structure") or {}).get("device") == "cuda:0"]
            variant = "mixed" if gpu_pages and structure_failure else "cuda" if gpu_pages else "native"
            # Region segmentation can change block order without changing the
            # source file. Fingerprint actual source text/geometry so different
            # GPU/fallback results cannot share block IDs or manual artifacts.
            fingerprint = hashlib.sha256(json.dumps({"gpu_pages": gpu_pages,
                "blocks": [{key: block[key] for key in ("page_index", "kind", "text", "bbox", "meta")}
                           for block in blocks]}, sort_keys=True, ensure_ascii=False,
                separators=(",", ":")).encode()).hexdigest()[:16]
            actual_version = f"{PARSE_VERSION}:{variant}:{fingerprint}"
            for block in blocks:
                block["parse_version"] = actual_version
                block["id"] = block_id(document_id, block["page_index"], block["block_index"], actual_version)
        return {"parse_version": actual_version, "revision_sha256": digest,
                "page_count": document.page_count, "pages": pages, "blocks": blocks,
                "metadata": {**dict(document.metadata or {}),
                             "structure_status": "partial" if structure_failure and any(p.get("structure_regions") for p in pages)
                                 else "unavailable" if structure_failure else "ready" if structure_enabled else "not_configured",
                             **({"structure_failure": structure_failure} if structure_failure else {}),
                             "needs_recognition_pages": [p["page_index"] for p in pages if p["extraction"] == "needs_ocr"],
                             "extraction": "text_layer", "complete": all(p["extraction"] != "needs_ocr" for p in pages)},
                "outline": [{"level": level, "title": title, "page_index": page - 1}
                            for level, title, page in document.get_toc() if page > 0],
                "status": "ready" if blocks else "no_text"}


async def parse_pdf_isolated(path, *, document_id, user_id, expected_sha256=None, ocr_language=None):
    """Release native PDF memory when the on-demand process exits."""
    import asyncio
    import json
    import sys

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", __name__, str(path), document_id, user_id, expected_sha256 or "", ocr_language or "",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 300)
        if process.returncode:
            raise PDFParseError("pdf_parse_failed")
        result = json.loads(output)
        if "error" in result:
            raise PDFParseError(result["error"])
        return result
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
        try:
            result = parse_pdf(sys.argv[1], document_id=sys.argv[2], user_id=sys.argv[3],
                               expected_sha256=sys.argv[4] or None,
                               ocr_language=(sys.argv[5] or None) if len(sys.argv) > 5 else None)
        except PDFParseError as error:
            result = {"error": str(error)}
    print(json.dumps(result, ensure_ascii=False))
