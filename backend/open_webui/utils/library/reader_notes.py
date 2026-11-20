"""Source-page author information and notes for the reader."""

from functools import lru_cache
import re
from statistics import median
from threading import Lock

from open_webui.utils.library.geometry import _key, _union
from open_webui.utils.library.paragraphs import join_lines
from open_webui.utils.library.parse import _bbox
from open_webui.utils.library.storage import get_document_path


AUTHOR_METADATA = {"authors", "affiliations", "correspondence", "contribution", "funding", "publication"}
AFFILIATION = re.compile(r"\b(?:university|institute|department|laboratory|school|faculty|college)\b", re.I)
CORRESPONDENCE = re.compile(r"\b(?:correspondence(?: should be addressed to)?|corresponding author|e-?mail)\s*[:\u2014]", re.I)
CONTRIBUTION = re.compile(r"\b(?:contributed equally|equal contribution|co-first authors?)\b", re.I)
FOOTNOTE_MARKER = re.compile(r"^([*\u2020\u2021\u00a7]+|[\u00b9\u00b2\u00b3\u2070\u2074-\u2079]+|\[\d{1,3}\]|\d{1,3}[.)])\s*\S")
TEX_NOTE_MARKER = re.compile(r"^\$\s*(?:\{\})?\^\{(\d{1,3})\}\s*\$")
PRINTED_FOOTER = re.compile(r"(?:\d{1,6}\s*\|.*\bvol\.?\s*\d|\bvol\.?\s*\d.*\|\s*\d{1,6}$|^(?:page\s+)?\d{1,6}(?:\s+of\s+\d{1,6})?$)", re.I)
_NATIVE_LOCK = Lock()


def _native_footer(text, box):
    return bool(box and box[1] >= .945 and PRINTED_FOOTER.search(" ".join(text.split())))


def _metadata_kind(text):
    if CONTRIBUTION.search(text):
        return "contribution"
    if CORRESPONDENCE.search(text) or text.startswith("\u2709"):
        return "correspondence"
    if AFFILIATION.search(text):
        return "affiliations"
    return None


def _note(identity, page_index, text, *, kind="footnote", bbox=None, metadata_type=None, marker=None):
    note = dict(id=identity, page_index=page_index, kind=kind, text=text)
    if bbox and list(bbox) != [0, 0, 1, 1]:
        note["bbox"] = bbox
    if metadata_type:
        note["metadata_type"] = metadata_type
    if marker:
        note["marker"] = marker
    return note


@lru_cache(maxsize=1024)
def _native_page_notes(path, sha256, parse_version, page_index):
    import pymupdf

    with _NATIVE_LOCK, pymupdf.open(path) as pdf:
        if pdf.needs_pass or not 0 <= page_index < pdf.page_count:
            return ()
        page = pdf[page_index]
        width, height = page.cropbox.width, page.cropbox.height
        block_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    notes = []
    body_sizes = [span["size"] for block in block_dict["blocks"] for line in block.get("lines", [])
                  if .16 <= line["bbox"][1] / height < .70
                  for span in line["spans"] if len(span["text"].strip()) > 12]
    body_size = median(body_sizes) if body_sizes else 0
    for block in block_dict["blocks"]:
        lines = block.get("lines") or []
        if not lines or not .72 <= block["bbox"][1] / height <= .96:
            continue
        spans = [span for line in lines for span in line["spans"] if span["text"].strip()]
        if not spans:
            continue
        box = _bbox(block["bbox"], width, height)
        text = join_lines(["".join(span["text"] for span in line["spans"]) for line in lines]).strip()
        if not text or _native_footer(text, box):
            continue
        ordinary_sizes = [span["size"] for span in spans if len(span["text"].strip()) > 10]
        note_size = median(ordinary_sizes) if ordinary_sizes else 0
        if not note_size:
            continue
        first = spans[0]["text"].strip()
        small_number = first.isdecimal() and spans[0]["size"] < .8 * note_size
        marker = FOOTNOTE_MARKER.match(text)
        small_type = body_size > 0 and note_size < .9 * body_size
        if not (small_number or marker or small_type and _metadata_kind(text) in {"correspondence", "contribution"}):
            continue
        chunks = [[]]
        for span in spans:
            value = span["text"].strip()
            numbered = value.isdecimal() and span["size"] < .8 * note_size
            if chunks[-1] and (numbered or value in {"\u2709", "\u2020", "\u2021"}):
                chunks.append([])
            chunks[-1].append(span)
        for index, chunk in enumerate(chunks):
            first = chunk[0]["text"].strip()
            has_number = first.isdecimal() and chunk[0]["size"] < .8 * note_size
            content = chunk[1:] if has_number else chunk
            value = "".join(span["text"] for span in content).strip()
            metadata_type = _metadata_kind(value) if has_number or small_type else None
            if len(_key(value)) < 6 or (not metadata_type and not small_type):
                continue
            bounds = _union([_bbox(span["bbox"], width, height) for span in chunk])
            identity = f"page-{page_index + 1}-note-{block['number']}-{index}"
            notes.append(_note(identity, page_index, value, kind="metadata" if metadata_type else "footnote",
                               bbox=bounds, metadata_type=metadata_type,
                               marker=first if has_number else marker[1] if marker and index == 0 else None))
    return tuple(notes)


def partition_page(document, page_index, blocks, page_meta):
    try:
        native = _native_page_notes(get_document_path(document), document.sha256, document.parse_version, page_index)
    except (OSError, RuntimeError, ValueError):
        native = ()
    metadata = []
    native_types = {item.get("metadata_type") for item in native}
    for region in page_meta.get("metadata_regions") or []:
        kind = region.get("metadata_type")
        text = region.get("text")
        identity = region.get("region_id") or region.get("id")
        if kind in AUTHOR_METADATA and kind not in native_types and identity and isinstance(text, str) and text.strip():
            bbox = region.get("bbox") if region.get("bbox_source") in {"text_layer", "ocr"} else None
            metadata.append(_note(identity, page_index, text.strip(), kind="metadata", bbox=bbox, metadata_type=kind))

    body, stored_notes, matched = [], [], set()
    native_by_text = {_key(note["text"]): note for note in native}
    metadata_keys = {_key(note["text"]) for note in metadata}
    for block in blocks:
        text = block.text.strip()
        if block.kind in {"paragraph", "footnote", "header", "footer"} and _native_footer(text, block.bbox):
            continue
        key = _key(text)
        note = native_by_text.get(key)
        marker = (TEX_NOTE_MARKER.match(text) if block.kind == "footnote" else None) or FOOTNOTE_MARKER.match(text)
        if note is None and marker:
            body_start = marker.end() if marker.re is TEX_NOTE_MARKER else marker.end(1)
            candidates = [item for item in native if item["id"] not in matched
                          and _key(item["text"]) == _key(text[body_start:])
                          and (not item.get("marker") or _key(item["marker"]) == _key(marker[1]))]
            if len(candidates) == 1:
                note = candidates[0]
        if note is None and block.kind == "footnote" and key in metadata_keys:
            continue
        if note and note["kind"] == "metadata":
            continue
        if block.kind == "footnote" or note and block.kind == "paragraph":
            bbox = note.get("bbox") if note else block.bbox if (block.meta or {}).get("bbox_source") != "page" else None
            label = (note or {}).get("marker") or (marker[1] if marker else (block.meta or {}).get("label"))
            stored_notes.append(_note(block.id, page_index, text, bbox=bbox, marker=label))
            if note:
                matched.add(note["id"])
        else:
            body.append(block)
    return body, [*metadata, *stored_notes, *(note for note in native if note["id"] not in matched)]
