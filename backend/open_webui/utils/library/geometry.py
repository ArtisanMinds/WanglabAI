"""Verify AI region geometry against the existing MuPDF/DocLayout source engine.

AI recognition remains the source of all text, translations and semantic kinds. This module
only matches that text to the native rectangles rebuilt by our PDFMathTranslate adaptation,
or attaches a material to a local DocLayout region and its verified nearby caption. Model
coordinates are hints; an unmatched region keeps a page anchor rather than an invented crop.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import unicodedata

GEOMETRY_VERSION = "source-geometry-v2"
MATERIAL_KINDS = {"figure", "table", "formula", "algorithm"}


def _key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"```[^\n]*\n?|```", "", text)
    greek = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
             "theta": "θ", "vartheta": "θ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
             "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ", "psi": "ψ", "omega": "ω"}
    def command(match):
        name = match[1]
        if name in greek:
            return greek[name]
        if name in {"sin", "cos", "tan", "log", "exp", "min", "max", "lim"}:
            return name
        return ""
    # Formatting and math accents add no letters to the source PDF. Greek
    # commands refer to the same printed glyphs, not a different source sentence.
    text = re.sub(r"\\([a-zA-Z]+)", command, text)
    return "".join(character for character in text if character.isalnum())


def _union(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def _area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _equation_numbers(page, label, width, height, *, textpage=None):
    """Publisher PDFs may encode printed parentheses as thorn/eth glyphs."""
    from open_webui.utils.library.parse import _bbox

    number = re.sub(r"[()\s]", "", label).casefold()
    boxes = [_bbox(rect, width, height) for rect in page.search_for(label, textpage=textpage)]
    for word in page.get_text("words", textpage=textpage):
        printed = word[4].strip().casefold()
        match = re.fullmatch(r"[\(ð]([0-9]+[a-z]?)[\)þ]", printed)
        if match and match[1] == number:
            box = _bbox(word[:4], width, height)
            if box not in boxes:
                boxes.append(box)
    return boxes


def _source_candidates(page, regions, *, textpage=None):
    from open_webui.utils.library.paragraphs import join_lines, reconstruct_paragraphs
    from open_webui.utils.library.parse import MAX_BLOCK_CHARS, _bbox, page_tables
    from open_webui.utils.library.source_text import raw_source_blocks, source_line

    width, height = page.cropbox.width, page.cropbox.height
    tables, _ = page_tables(page, regions, width, height)
    raw = raw_source_blocks(page, textpage=textpage)
    prepared = reconstruct_paragraphs(raw, tables, width, height, MAX_BLOCK_CHARS, regions)
    candidates = []
    for block in prepared:
        parts = [source_line(line, width, height) for line in block["lines"]]
        candidates.append({"text": join_lines([part["text"] for part in parts]), "parts": parts,
                           "bbox": _bbox(block["bbox"], width, height), "kind": block.get("layout_kind") or "paragraph",
                           "layout_region": block.get("layout_region")})
    # A bold lead-in and the following normal-font prose may be separate native
    # blocks inside the very same detected paragraph. Match their actual lines
    # together, retaining the exact measured line/word rectangles.
    groups = {}
    for candidate in candidates:
        identity = candidate.get("layout_region")
        if identity is not None:
            groups.setdefault(identity, []).append(candidate)
    for members in groups.values():
        if len(members) > 1:
            parts = [part for member in members for part in member["parts"]]
            candidates.append({"text": join_lines([part["text"] for part in parts]), "parts": parts,
                               "bbox": _union([part["bbox"] for part in parts]), "kind": members[0]["kind"]})
    # Exact source matching can also span a publisher's adjacent DOI/open-access
    # or author fragments. This candidate is never accepted through fuzzy matching.
    page_parts = [part for block in prepared for part in [source_line(line, width, height) for line in block["lines"]]]
    candidates.append({"text": "", "parts": page_parts, "bbox": [0, 0, 1, 1], "kind": "paragraph", "exact_only": True})
    candidates.extend({"text": table["text"], "bbox": _bbox(table["bbox"], width, height), "kind": "table", "parts": [],
                       "table_parts": [source_line(line, width, height) for block in raw for line in block.get("lines", [])
                                       if _area(_bbox(line["bbox"], width, height)) > 0 and
                                       _intersection_fraction(_bbox(line["bbox"], width, height), _bbox(table["bbox"], width, height)) > .7]}
                      for table in tables)
    return candidates


def _intersection_fraction(box, other):
    from open_webui.utils.library.layout import overlap_fraction
    return overlap_fraction(box, other)


def _text_match(region, candidates):
    key = _key(region["text"])
    if len(key) < 3:
        return None
    matches = []
    for candidate in candidates:
        if ((region["kind"] == "table") != (candidate["kind"] == "table")
                and not (region["kind"] == "caption" and candidate["kind"] == "table")):
            continue
        parts = candidate.get("table_parts", []) if region["kind"] == "caption" and candidate["kind"] == "table" else candidate["parts"]
        source = "".join(_key(part["text"]) for part in parts) if parts else _key(candidate["text"])
        offset, score = source.find(key), 1.0
        if offset >= 0:
            selected, cursor = [], 0
            for part in parts:
                end = cursor + len(_key(part["text"]))
                if cursor < offset + len(key) and end > offset:
                    chosen, position = [], cursor
                    for word in part.get("words", []):
                        finish = position + len(_key(word["text"]))
                        if position < offset + len(key) and finish > offset:
                            chosen.append(word)
                        position = finish
                    selected.append({**part, **({"text": " ".join(word["text"] for word in chosen),
                                                 "bbox": _union([word["bbox"] for word in chosen]),
                                                 "words": chosen} if chosen else {})})
                cursor = end
            boxes = [part["bbox"] for part in selected]
            boxes = boxes or [candidate["bbox"]]
        else:
            if candidate.get("exact_only"):
                continue
            if min(len(source), len(key)) < 20 or min(len(source), len(key)) / max(len(source), len(key)) < .93:
                continue
            score = SequenceMatcher(None, source, key, autojunk=False).ratio()
            if score < .96:
                continue
            selected = parts
            boxes = [candidate["bbox"]]
        box = _union(boxes)
        hint = region.get("model_bbox") or region["bbox"]
        distance = abs(box[0] + box[2] - hint[0] - hint[2]) + abs(box[1] + box[3] - hint[1] - hint[3])
        matches.append((score, -distance, box, boxes, selected))
    if not matches:
        return None
    score, _, box, boxes, selected = max(matches, key=lambda value: value[:2])
    return {"bbox": box, "bbox_source": "text_layer", "source_rects": boxes,
            "source_lines": selected, "geometry_score": round(score, 4)}


def _structure_match(region, candidates, caption, peers):
    from open_webui.utils.library.layout import overlap_fraction

    kind = region["kind"]
    matches = [item for item in candidates if item["kind"] == kind and item.get("confidence", 1) >= .6]
    if not matches:
        return None
    if kind == "formula" and region.get("number_boxes"):
        numbered = [candidate for candidate in matches if any(
            min(candidate["bbox"][3], number[3]) > max(candidate["bbox"][1], number[1])
            and 0 <= number[0] - candidate["bbox"][2] < .18 for number in region["number_boxes"])]
        if len(numbered) == 1:
            return numbered[0]
    if caption and caption.get("bbox_source") in {"text_layer", "ocr", "structure"}:
        box, ranked = caption["bbox"], []
        for candidate in matches:
            other = candidate["bbox"]
            x_overlap = min(box[2], other[2]) - max(box[0], other[0])
            gap = max(0, box[1] - other[3], other[1] - box[3])
            # A figure caption is usually below its graphic; a table caption is often above.
            if x_overlap > min(box[2] - box[0], other[2] - other[0]) * .4 and gap < .1:
                ranked.append((gap, candidate))
        ranked.sort(key=lambda pair: pair[0])
        if ranked and (len(ranked) == 1 or ranked[1][0] - ranked[0][0] > .025):
            return ranked[0][1]
    # A sole material and sole source detector region have no competing association.
    # Multiple uncaptioned materials cannot be verified from model order alone.
    if len(matches) == len(peers) == 1:
        return matches[0]
    # Use an already source-verified overlap only; the original model hint is insufficient.
    if region.get("bbox_source") in {"text_layer", "ocr"}:
        contained = [candidate for candidate in matches if overlap_fraction(region["bbox"], candidate["bbox"]) > .8]
        if len(contained) == 1:
            return contained[0]
    return None


def calibrate_regions(path, page_index, regions, *, page_info=None):
    """Return source-aligned copies without changing AI text/translation, IDs or labels."""
    if regions and all(region.get("geometry_version") == GEOMETRY_VERSION for region in regions):
        return [dict(region) for region in regions]
    import httpx
    import pymupdf
    from open_webui.utils.library import structure
    from open_webui.utils.library.guide import _caption_for
    from open_webui.utils.library.layout import overlap_fraction
    from open_webui.utils.library.parse import _bbox
    from open_webui.utils.library.source_text import ocr_textpage

    aligned = [{**region, "model_bbox": region.get("model_bbox") or list(region["bbox"])} for region in regions]
    with pymupdf.open(path) as document:
        page = document[page_index]
        page.set_rotation(0)
        width, height = page.cropbox.width, page.cropbox.height
        structural = (page_info or {}).get("structure_regions")
        if structural is None:
            structural = []
            if structure.configured():
                try:
                    structural = structure.page_regions(page)
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    structural = []
        textpage = ocr_textpage(page)
        sources = _source_candidates(page, structural, textpage=textpage)
        for region in aligned:
            if region["kind"] == "figure":
                continue
            match = _text_match(region, sources)
            if match:
                region.update(match)
                region["source_text_extraction"] = "ocr" if textpage is not None else "text_layer"
                if textpage is not None:
                    region["bbox_source"] = "ocr"
        visual = list(structural)
        # Native embedded image bounds are another existing source anchor. A scan's full-page
        # background is deliberately excluded, just as in the native parser and PDF exporter.
        for image in page.get_image_info():
            box = _bbox(image["bbox"], width, height)
            if .0001 < _area(box) < .75 and not any(item["kind"] == "figure" and
                    overlap_fraction(box, item["bbox"]) > .85
                    for item in visual):
                visual.append({"kind": "figure", "bbox": box, "confidence": 1.0})
        for region in aligned:
            if region["kind"] not in MATERIAL_KINDS:
                continue
            caption_match = _caption_for(region, page_index, {page_index: aligned}) if region["kind"] != "formula" else None
            caption = caption_match[1] if caption_match else None
            if region["kind"] == "formula" and region.get("label"):
                region["number_boxes"] = _equation_numbers(page, region["label"], width, height, textpage=textpage)
            peers = [item for item in aligned if item["kind"] == region["kind"]]
            visual_match = _structure_match(region, visual, caption, peers)
            if visual_match and (region["kind"] in {"figure", "formula"} or region.get("bbox_source") not in {"text_layer", "ocr"}):
                region.update(bbox=list(visual_match["bbox"]), bbox_source="structure",
                              geometry_score=visual_match.get("confidence", 1))
            if region["kind"] == "formula" and region.get("label") and region.get("bbox_source") == "structure":
                box = region["bbox"]
                for number in region.get("number_boxes", []):
                    if min(box[3], number[3]) > max(box[1], number[1]) and 0 <= number[0] - box[2] < .18:
                        region["bbox"] = _union([box, number])
                        break
            region.pop("number_boxes", None)
    for region in aligned:
        region["geometry_version"] = GEOMETRY_VERSION
        verified = region.get("bbox_source") in {"text_layer", "ocr", "structure"}
        region["geometry_status"] = "verified" if verified else "page_only"
        if not verified:
            region.update(bbox=[0, 0, 1, 1], bbox_source="page", source_rects=[], source_lines=[])
        if region["kind"] in MATERIAL_KINDS:
            region["crop_available"] = verified
    return aligned
