"""Real PDF/OCR line and word geometry for the reader's selection layer.

The image-only path follows PDFMathTranslate's pdf2zh/high_level.py OCR flow:
MuPDF's local Tesseract engine returns a text page with measured word boxes.
Unlike upstream's optional first-use download, requests here only use language
data already installed by the operator. Original PDF bytes are never rewritten.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from threading import Lock


_OCR_LOCK = Lock()
_SPARSE_NATIVE_TEXT_LIMIT = 80
_DOMINANT_IMAGE_PAGE_FRACTION = 0.6


def without_nul(value):
    """Drop NULs that PostgreSQL rejects in text and JSON string values."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [without_nul(item) for item in value]
    if isinstance(value, dict):
        return {key: without_nul(item) for key, item in value.items()}
    return value


def has_sparse_native_text_over_image(page):
    """Return whether a dominant scan image is accompanied only by sparse text."""
    text = page.get_text().strip()
    if not text or len(text) > _SPARSE_NATIVE_TEXT_LIMIT:
        return False
    page_rect = page.rect
    page_area = page_rect.width * page_rect.height
    if page_area <= 0:
        return False
    return any(
        max(0, min(page_rect.width, image["bbox"][2]) - max(0, image["bbox"][0]))
        * max(0, min(page_rect.height, image["bbox"][3]) - max(0, image["bbox"][1]))
        / page_area >= _DOMINANT_IMAGE_PAGE_FRACTION
        for image in page.get_image_info()
    )


def ocr_textpage(page, *, language=None):
    """Recognize image-only or sparse-overlay pages with local language data."""
    if not page.get_image_info() or (page.get_text().strip() and not has_sparse_native_text_over_image(page)):
        return None
    import pymupdf

    language = language or os.environ.get("LIBRARY_OCR_LANGUAGE", "eng")
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", language):
        return None
    configured = os.environ.get("LIBRARY_OCR_TESSDATA") or os.environ.get("TESSDATA_PREFIX")
    if not configured:
        from open_webui.env import DATA_DIR
        configured = str(Path(DATA_DIR) / "library/models/tessdata")
    directory = Path(configured)
    if not all((directory / f"{code}.traineddata").is_file() for code in language.split("+")):
        return None
    try:
        # MuPDF's Leptonica backend allows one OCR call per process.
        with _OCR_LOCK:
            return page.get_textpage_ocr(language=language, dpi=300,
                                         full=not has_sparse_native_text_over_image(page),
                                         tessdata=str(directory))
    except (RuntimeError, ValueError, pymupdf.mupdf.FzErrorBase):
        # OCR is an optional recognition pass.  Tesseract failures can be
        # raised by MuPDF as FzErrorLibrary (rather than RuntimeError or
        # ValueError); leave the page eligible for the existing vision/OCR
        # job instead of turning an upload into a 500 response.
        return None


def raw_source_blocks(page, *, textpage=None):
    """Attach native/OCR words to the existing MuPDF lines without synthesizing text."""
    import pymupdf
    from open_webui.utils.library.parse import _bbox

    width, height = page.cropbox.width, page.cropbox.height
    words = {}
    for word in page.get_text("words", textpage=textpage):
        if word[4].strip():
            words.setdefault((word[5], word[6]), []).append(
                {"text": word[4], "bbox": _bbox(word[:4], width, height)})
    blocks = page.get_text("dict", sort=False, textpage=textpage,
                           flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
    for block in blocks:
        for index, line in enumerate(block.get("lines", [])):
            line["source_words"] = words.get((block.get("number"), index), [])
    return blocks


def source_line(line, width, height):
    from open_webui.utils.library.parse import _bbox

    return {"text": "".join(span.get("text", "") for span in line["spans"]),
            "bbox": _bbox(line["bbox"], width, height), "words": line.get("source_words", [])}
