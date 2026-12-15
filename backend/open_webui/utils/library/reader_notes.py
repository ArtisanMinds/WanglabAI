"""Source-page author information and notes for the reader."""

from difflib import SequenceMatcher
from functools import lru_cache
import re
from statistics import median
from threading import Lock

from open_webui.utils.library.geometry import _key, _union, distinct_regions
from open_webui.utils.library.paragraphs import join_lines
from open_webui.utils.library.parse import _bbox
from open_webui.utils.library.storage import get_document_path


AUTHOR_METADATA = {"authors", "affiliations", "correspondence", "contribution", "funding", "publication"}
AFFILIATION = re.compile(r"\b(?:university|institute|department|laboratory|school|faculty|college)\b", re.I)
CORRESPONDENCE = re.compile(r"\b(?:correspondence(?: should be addressed to)?|corresponding author|e-?mail)\s*[:\u2014]", re.I)
CONTRIBUTION = re.compile(r"\b(?:contributed equally|equal contribution|co-first authors?)\b", re.I)
FOOTNOTE_MARKER = re.compile(r"^([*\u2020\u2021\u00a7]+|[\u00b9\u00b2\u00b3\u2070\u2074-\u2079]+|\[\d{1,3}\]|\d{1,3}[.)])\s*\S")
TEX_NOTE_MARKER = re.compile(r"^(?:\$\s*)?(?:\{\})?\^(?:\{(\d{1,3})\}|(\d{1,3})(?!\d))\s*\$?\s*")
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


def _note(identity, page_index, text, *, kind="footnote", bbox=None, metadata_type=None, marker=None, language=None):
    note = dict(id=identity, page_index=page_index, kind=kind, text=text)
    if bbox and list(bbox) != [0, 0, 1, 1]:
        note["bbox"] = bbox
    if metadata_type:
        note["metadata_type"] = metadata_type
    if marker:
        note["marker"] = marker
    if language:
        note["language"] = language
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
        block_notes = []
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
            block_notes.append(_note(identity, page_index, value, kind="metadata" if metadata_type else "footnote",
                               bbox=bounds, metadata_type=metadata_type,
                               marker=first if has_number else marker[1] if marker and index == 0 else None))
        # Within one numbered address list, keep the source text of intervening
        # addresses even when the saved affiliation region spells them differently.
        anchors = [i for i, n in enumerate(block_notes) if n.get("metadata_type") == "affiliations" or AFFILIATION.search(n["text"])]
        if len(anchors) >= 2 and all(n.get("marker") == str(i + 1) for i, n in enumerate(block_notes)):
            for n in block_notes[anchors[0] + 1:anchors[-1]]:
                if n["kind"] == "footnote":
                    n["affiliation_candidate"] = True
        notes.extend(block_notes)
    return tuple(notes)


def _covered(key, source):
    """A PDF fragment may span stored regions or differ by a few OCR glyphs."""
    if not key or not source:
        return False
    if key in source:
        return True
    if len(key) < 24:
        return False
    # An identical edge locates a short comparison even on bibliography pages.
    for offset in (0, len(key) - 12):
        start = source.find(key[offset:offset + 12])
        if start < 0:
            continue
        start = max(0, start - offset)
        window = source[max(0, start - 4):start + len(key) + 4]
        matches = SequenceMatcher(None, key, window, autojunk=False).get_matching_blocks()
        if sum(m.size for m in matches) >= .95 * len(key):
            return True
    return False


def partition_page(document, page_index, blocks, page_meta):
    try:
        native = _native_page_notes(get_document_path(document), document.sha256, document.parse_version, page_index)
    except (OSError, RuntimeError, ValueError):
        native = ()
    metadata = []
    for region in page_meta.get("metadata_regions") or []:
        kind = region.get("metadata_type")
        text = region.get("text")
        identity = region.get("region_id") or region.get("id")
        if kind in AUTHOR_METADATA and identity and isinstance(text, str) and text.strip():
            bbox = region.get("bbox") if region.get("bbox_source") in {"text_layer", "ocr"} else None
            metadata.append(_note(identity, page_index, text.strip(), kind="metadata", bbox=bbox, metadata_type=kind,
                                  language=region.get("language")))

    body, stored_notes, matched = [], [], set()
    blocks = [item["block"] for item in distinct_regions([
        {"block": block, "kind": block.kind, "text": block.text, "bbox": block.bbox, "meta": block.meta}
        for block in blocks])]
    metadata_text = "".join(_key(note["text"]) for note in metadata)
    references = "".join(_key(block.text) for block in blocks if block.kind == "reference") if native else ""
    native = [note for note in native if not any(_covered(_key(note["text"]), source)
                                                 for source in (metadata_text, references))]
    for block in blocks:
        text = block.text.strip()
        if block.kind in {"paragraph", "footnote", "header", "footer"} and _native_footer(text, block.bbox):
            continue
        if block.kind not in {"paragraph", "footnote"}:
            body.append(block)
            continue
        key = _key(text)
        if (block.kind == "footnote" or len(key) >= 24) and _covered(key, metadata_text):
            continue
        tex = TEX_NOTE_MARKER.match(text) if block.kind == "footnote" else None
        marker = FOOTNOTE_MARKER.match(text) if not tex else None
        label = (tex[1] or tex[2]) if tex else marker[1] if marker else (block.meta or {}).get("label")
        unmarked = _key(text[tex.end() if tex else marker.end(1) if marker else 0:])
        candidates = [note for note in native if note["id"] not in matched
                      and (not label or not note.get("marker") or _key(str(label)) == _key(note["marker"]))
                      and _key(note["text"]) in (key, unmarked)]
        note = candidates[0] if len(candidates) == 1 else None
        if note and note["kind"] == "metadata":
            continue
        if block.kind == "footnote" or note:
            bbox = note.get("bbox") if note else block.bbox if (block.meta or {}).get("bbox_source") != "page" else None
            stored_notes.append(_note(block.id, page_index, text, bbox=bbox, marker=(note or {}).get("marker") or label,
                                      language=(block.meta or {}).get("language")))
            if note:
                matched.add(note["id"])
        else:
            body.append(block)
    remaining = []
    has_affiliations = any(n.get("metadata_type") == "affiliations" for n in metadata)
    for item in native:
        if item["id"] in matched:
            continue
        note = item.copy()
        if note.pop("affiliation_candidate", False) and has_affiliations:
            note.update(kind="metadata", metadata_type="affiliations")
        remaining.append(note)
    return body, [*metadata, *stored_notes, *remaining]
