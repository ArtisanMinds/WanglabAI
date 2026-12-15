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

GEOMETRY_VERSION = "source-geometry-v6"
FIGURE_CROP_VERSION = "figure-crops-v7"
PREVIOUS_FIGURE_CROP_VERSIONS = ("figure-crops-v3", "figure-crops-v4", "figure-crops-v5", "figure-crops-v6")
ALGORITHM_CROP_VERSION = "algorithm-crops-v3"
FORMULA_CROP_VERSION = "formula-crops-v2"
MATERIAL_KINDS = {"figure", "table", "formula", "algorithm"}
_FIGURE_CAPTION = re.compile(r"^(?:(?:Extended Data|Supplementary)\s+)?Fig(?:ure)?\.?\s*[A-Za-z]?\d+\s*[.:|]", re.I)
_EQUATION_LABEL = re.compile(r"\(\d+[a-z]?\)(?:\s*,\s*\(\d+[a-z]?\))*", re.I)
_ALGORITHM_SETUP = re.compile(r"^(?:inputs?|outputs?|initial(?:i[sz]ation)?|require|ensure)\s*:", re.I)


def _key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"```[^\n]*\n?|```", "", text)
    greek = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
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


def _numbered_formula_match(page, label, regions, *, textpage=None):
    """Join printed equation numbers to their detected formulas in reading columns."""
    if not _EQUATION_LABEL.fullmatch(label):
        return None
    from open_webui.utils.library.material_sources import page_rect

    captions = []
    for item in regions:
        if item.get("confidence", 1) < .5 or item["kind"] != "caption":
            continue
        if item.get("label") == "formula_caption":
            captions.append(item["bbox"])
        elif not item.get("label"):
            # Older layout records kept the general caption kind. Inspect the
            # native text for a detached equation number before trusting its geometry.
            rect = (page_rect(page, item["bbox"]) + (-1, -2, 1, 2)) & page.rect
            text = page.get_text(clip=rect).strip().casefold()
            if re.fullmatch(r"[\(ð]\d+[a-z]?[\)þ]", text):
                captions.append(item["bbox"])
    if not captions:
        return None
    width, height = page.cropbox.width, page.cropbox.height
    labels = re.findall(r"\([^()]+\)", label)
    numbers = []
    for tag in labels:
        evidence = [(index, native) for native in _equation_numbers(page, tag, width, height, textpage=textpage)
                    for index, caption in enumerate(captions) if _intersection_fraction(native, caption) >= .5]
        if len({index for index, _ in evidence}) != 1:
            return None
        index, _ = evidence[0]
        numbers.append((index, _union([native for _, native in evidence])))

    target_captions = {index for index, _ in numbers}

    def lines_up(box, number):
        height = number[3] - number[1]
        middle = (number[1] + number[3]) / 2
        return (box[0] < number[0] and box[2] <= number[2] + number[2] - number[0]
                and box[1] - .8 * height <= middle <= box[3] + .8 * height)

    matches = []
    for item in regions:
        if item["kind"] != "formula" or item.get("confidence", 1) < .35:
            continue
        box = item["bbox"]
        if not all(lines_up(box, number) for _, number in numbers):
            continue
        if any(index not in target_captions and (
                (lines_up(box, caption) and caption[0] >= min(captions[i][0] for i in target_captions) - .03)
                or box[2] <= caption[0] + .03 < min(number[0] for _, number in numbers) - .08)
                for index, caption in enumerate(captions)):
            continue
        matches.append(item)
    matches.sort(key=lambda item: item.get("confidence", 1), reverse=True)
    if not matches or any(min(_intersection_fraction(matches[0]["bbox"], other["bbox"]),
                              _intersection_fraction(other["bbox"], matches[0]["bbox"])) < .65
                          for other in matches[1:]):
        return None
    return {**matches[0], "bbox": _union([matches[0]["bbox"], *(number for _, number in numbers)])}


def _caption_columns(candidates):
    """A printed figure caption can run across two native text blocks on the same baseline."""
    columns = [item for item in candidates if len(item["parts"]) >= 2
               and item["bbox"][2] - item["bbox"][0] < .53]
    for left in columns:
        if left["bbox"][2] > .52 or not _FIGURE_CAPTION.match(left["text"]):
            continue
        for right in columns:
            if (right["bbox"][0] < max(.48, left["bbox"][2] + .012)
                    or abs(left["bbox"][1] - right["bbox"][1]) > .012
                    or _FIGURE_CAPTION.match(right["text"])):
                continue
            boxes = [left["bbox"], right["bbox"]]
            yield {"text": left["text"] + " " + right["text"], "parts": left["parts"] + right["parts"],
                   "bbox": _union(boxes), "kind": "caption", "caption_columns": boxes}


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
    split_captions = list(_caption_columns(candidates))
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
            if members[0]["kind"] == "caption" and max(part["bbox"][1] for part in parts) < min(
                    part["bbox"][3] for part in parts):
                parts.sort(key=lambda part: part["bbox"][0])
            candidates.append({"text": join_lines([part["text"] for part in parts]), "parts": parts,
                               "bbox": _union([part["bbox"] for part in parts]), "kind": members[0]["kind"]})
    # Exact source matching can also span a publisher's adjacent DOI/open-access
    # or author fragments. This candidate is never accepted through fuzzy matching.
    page_parts = [part for block in prepared for part in [source_line(line, width, height) for line in block["lines"]]]
    candidates.append({"text": "", "parts": page_parts, "bbox": [0, 0, 1, 1], "kind": "paragraph", "exact_only": True})
    candidates.extend(split_captions)
    candidates.extend({"text": table["text"], "bbox": _bbox(table["bbox"], width, height), "kind": "table", "parts": [],
                       "table_parts": [source_line(line, width, height) for block in raw for line in block.get("lines", [])
                                       if _area(_bbox(line["bbox"], width, height)) > 0 and
                                       _intersection_fraction(_bbox(line["bbox"], width, height), _bbox(table["bbox"], width, height)) > .7]}
                      for table in tables)
    return candidates


def _intersection_fraction(box, other):
    from open_webui.utils.library.layout import overlap_fraction
    return overlap_fraction(box, other)


def distinct_regions(items):
    """Keep original anchors when overlapping crops resolve to the same printed content."""
    equations, paragraphs, omitted = {}, {}, set()
    for i, item in enumerate(items):
        meta = item.get("meta") or item
        if meta.get("manually_edited") or meta.get("role") == "metadata":
            continue
        source, box = meta.get("bbox_source"), item.get("bbox")
        page, kind = item.get("page_index"), item.get("kind")
        text = item.get("text") or ""
        if kind == "formula" and source in {"text_layer", "ocr", "structure"} and meta.get("label"):
            if not box or len(box) != 4 or not 0 < _area(box) < 1 or not text:
                continue
            latex = re.sub(r"\s+", "", text.replace(r"\widehat{", r"\hat{"))
            first = equations.setdefault((page, tuple(box), meta["label"], latex), i)
            if first != i:
                omitted.add(i)
                # A repeated lead-in trapped between two copies of the same equation.
                if first > 0 and i == first + 2:
                    before, middle = items[first - 1], items[first + 1]
                    info = middle.get("meta") or middle
                    lead = before.get("text", "").casefold().split()
                    repeat = middle.get("text", "").casefold().rstrip(".").split()
                    if (middle.get("page_index") == before.get("page_index") == page
                            and middle.get("kind") == before.get("kind") == "paragraph"
                            and info.get("bbox_source") == "page" and not info.get("manually_edited")
                            and info.get("paragraph_start") is False and not info.get("source_lines")
                            and len(repeat) >= 3 and repeat[-2:] == lead[-2:]
                            and set(repeat[:-2]).intersection(lead[:-2])):
                        omitted.add(first + 1)
        elif kind == "paragraph" and source in {"text_layer", "ocr", "page"} and box:
            # Ignore TeX delimiters around variables, retaining operators, case and numbers.
            key = re.sub(r"\s+|[$]|\\(?=[{}])", "", text).rstrip("-\u00ad")
            if len(key) >= 24:
                paragraphs.setdefault(page, []).append((i, key, box, source, text.endswith(("-", "\u00ad"))))
    for candidates in paragraphs.values():
        for i, key, box, source, cut in candidates:
            for j, whole, bounds, origin, _ in candidates:
                if origin == "page" or len(whole) <= len(key):
                    continue
                if (cut and whole.startswith(key)) or whole.endswith(key):
                    if (source == "page" and cut and abs(i - j) == 1 and whole.startswith(key)
                            or source != "page" and _intersection_fraction(box, bounds) >= .99):
                        omitted.add(i)
                        break
    return [item for i, item in enumerate(items) if i not in omitted]


def _text_match(region, candidates):
    key = _key(region["text"])
    if len(key) < 3:
        return None
    matches = []
    hint = region.get("model_bbox") or region["bbox"]
    for candidate in candidates:
        if (columns := candidate.get("caption_columns")) and (region["kind"] != "caption"
                or any(_intersection_fraction(box, hint) < .45 for box in columns)):
            continue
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


def _joined_figure(page, figure, caption, structural):
    """Recover the right column of a figure when its caption continues across the gutter."""
    from open_webui.utils.library.material_sources import page_rect

    def caption_text(item):
        rect = (page_rect(page, item["bbox"]) + (-2, -1, 2, 1)) & page.rect
        return page.get_text(clip=rect).strip()

    left_captions = [item for item in structural if item.get("label") == "figure_caption"
                     and _intersection_fraction(item["bbox"], caption["bbox"]) > .7]
    if len(left_captions) != 1:
        return figure
    left_caption = left_captions[0]
    left, top, right, bottom = left_caption["bbox"]
    if not .32 < right < .57 or not 0 <= top - figure["bbox"][3] < .035:
        return figure
    start = caption_text(left_caption)
    if not re.match(r"^Fig(?:ure)?\.?\s*\d", start, re.I) or start.endswith((".", "!", "?", "。", "！", "？")):
        return figure

    peers = [item for item in structural if item.get("label") == "figure_caption"
             and 0 < item["bbox"][0] - right <= .065
             and abs(item["bbox"][1] - top) < .015 and abs(item["bbox"][3] - bottom) < .045
             and .8 * (right - left) < item["bbox"][2] - item["bbox"][0] < 1.2 * (right - left)]
    if len(peers) != 1:
        return figure
    continuation = caption_text(peers[0])
    if not continuation or not continuation[0].islower():
        return figure

    next_left, next_top, next_right, _ = peers[0]["bbox"]
    halves = [item for item in structural if item["kind"] == "figure" and item.get("confidence", 1) >= .6
              and abs(item["bbox"][0] - next_left) < .035 and abs(item["bbox"][2] - next_right) < .035
              and abs(item["bbox"][1] - figure["bbox"][1]) < .025 and 0 <= next_top - item["bbox"][3] < .035]
    return {**figure, "bbox": _union([figure["bbox"], halves[0]["bbox"]])} if len(halves) == 1 else figure


def _figure_caption_distance(figure, caption):
    """Relate the graphic and caption by their facing edges, including side captions."""
    left, top, right, bottom = caption
    x0, y0, x1, y1 = figure
    x_overlap = min(right, x1) - max(left, x0)
    y_overlap = min(bottom, y1) - max(top, y0)
    if x_overlap >= .6 * min(right - left, x1 - x0):
        if -.005 <= top - y1 < .1:
            return max(0, top - y1), "below"
        if -.005 <= y0 - bottom < .1:
            return max(0, y0 - bottom), "above"
    gap = max(left - x1, x0 - right)
    if -.005 <= gap < .065 and y_overlap >= .65 * min(bottom - top, y1 - y0):
        return max(0, gap), "side"
    return None


def _figure_match(page, region, caption, structural, images, peers, sources=()):
    if not caption or caption.get("bbox_source") not in {"text_layer", "ocr", "structure"}:
        if not region.get("label") and len(peers) == 1:
            supported = [candidate for candidate in structural if candidate["kind"] == "figure"
                         and candidate.get("confidence", 1) >= .6 and any(
                             min(_intersection_fraction(candidate["bbox"], item["bbox"]),
                                 _intersection_fraction(item["bbox"], candidate["bbox"])) >= .85 for item in images)]
            if len(supported) == 1:
                return supported[0]
            if region.get("region_id") == peers[0].get("region_id") and (hint := peers[0].get("model_bbox")):
                overlapping = [candidate for candidate in supported if _intersection_fraction(candidate["bbox"], hint) > 0]
                if len(overlapping) == 1:
                    return overlapping[0]
            # When layout detection misses a graphic, a close match to one
            # native image verifies the region and supplies its PDF coordinates.
            if region.get("region_id") == peers[0].get("region_id") and (hint := peers[0].get("model_bbox")):
                overlapping = [item for item in images if _intersection_fraction(item["bbox"], hint) > 0]
                if len(overlapping) == 1:
                    image = overlapping[0]
                    if (_intersection_fraction(image["bbox"], hint) >= .95
                            and _intersection_fraction(hint, image["bbox"]) >= .8):
                        return image
        distinct_images = [item for item in images if not any(
            candidate["kind"] == "figure" and _intersection_fraction(item["bbox"], candidate["bbox"]) > .85
            for candidate in structural)]
        return _structure_match(region, [*structural, *distinct_images], None, peers)
    box = caption["bbox"]
    from open_webui.utils.library.guide import _label_key

    label = _label_key(region.get("label", ""))
    claimed = [peer["bbox"] for peer in peers if peer.get("bbox_source") == "structure"
               and label and (other_label := _label_key(peer.get("label", ""))) and label != other_label]
    native_captions = [item for item in sources if not item.get("caption_columns") and _FIGURE_CAPTION.match(item["text"])]
    caption_candidates = [item for item in structural if item.get("label") == "figure_caption"
                          and item.get("confidence", 1) >= .6] + native_captions
    other_captions = [item["bbox"] for item in caption_candidates
                      if _intersection_fraction(item["bbox"], box) < .6
                      and _intersection_fraction(box, item["bbox"]) < .6]

    def rank(candidates, min_confidence=.6):
        ranked = []
        for item in candidates:
            if item["kind"] != "figure" or item.get("confidence", 1) < min_confidence:
                continue
            if any(min(_intersection_fraction(item["bbox"], owned), _intersection_fraction(owned, item["bbox"])) > .8
                   for owned in claimed):
                continue
            distance = _figure_caption_distance(item["bbox"], box)
            if distance is None:
                continue
            gap, direction = distance
            def width_fit(caption_box):
                left, _, right, _ = item["bbox"]
                return max(0, min(right, caption_box[2]) - max(left, caption_box[0])) / max(
                    right - left, caption_box[2] - caption_box[0])

            # An intervening caption can be near two stacked figures. A figure
            # adjacent to its own printed caption must not compete for its neighbour.
            for neighbour in other_captions:
                other = _figure_caption_distance(item["bbox"], neighbour)
                if other is None:
                    continue
                if other[0] + .005 < gap and (direction != "below" or other[1] == "below"):
                    break
                if (direction == "above" and other[1] == "below" and other[0] <= gap + .005
                        and width_fit(neighbour) > width_fit(box) + .15):
                    break
            else:
                ranked.append((gap, item))
        ranked.sort(key=lambda pair: pair[0])
        return ranked

    # A composite figure can have an embedded bitmap larger than its clipped
    # placement. The layout crop keeps the visible image, vectors and labels.
    ranked = rank(structural)
    if ranked and (len(ranked) == 1 or ranked[1][0] - ranked[0][0] > .025):
        return _joined_figure(page, ranked[0][1], caption, structural)

    prose = [item["bbox"] for item in sources if item["kind"] == "paragraph"
             and len(item["text"]) > 90 and len(item["parts"]) > 2]
    native = _native_artwork(page, images, [box, *other_captions], prose)
    ranked = rank(native)
    if ranked and (len(ranked) == 1 or ranked[1][0] - ranked[0][0] > .025):
        artwork = ranked[0][1]
        # A verified bitmap may omit axes or labels drawn separately. Allow a
        # slightly weaker layout box only when independent native artwork supports it.
        extensions = [item for _, item in rank(structural, min_confidence=.5)
                      if _intersection_fraction(artwork["bbox"], item["bbox"]) >= .95
                      and _intersection_fraction(item["bbox"], artwork["bbox"]) >= .7
                      and not any(_intersection_fraction(block, item["bbox"]) > .4 for block in prose)]
        if len(extensions) == 1:
            return {**extensions[0], "bbox": _union([artwork["bbox"], extensions[0]["bbox"]])}
        return artwork
    return None


def _native_figure_regions(page):
    from open_webui.utils.library.parse import _bbox

    regions = []
    for image in page.get_image_info():
        box = _bbox(image["bbox"], page.cropbox.width, page.cropbox.height)
        if .0001 < _area(box) < .75:
            regions.append({"kind": "figure", "bbox": box})
    return regions


def _native_artwork(page, images, captions, prose):
    """Group adjacent artwork panels in the caption's column using native PDF objects."""
    from open_webui.utils.library.parse import _bbox

    width, height = page.cropbox.width, page.cropbox.height
    drawings = [path for path in page.get_drawings()
                if path["rect"].width < .85 * width and path["rect"].height < .85 * height]
    vectors = (_bbox(box, width, height) for box in page.cluster_drawings(
        drawings=drawings, x_tolerance=4, y_tolerance=4)) if drawings else ()
    boxes = [item["bbox"] for item in images] + [box for box in vectors if .0001 < _area(box) < .65]
    groups = []
    for box in sorted(boxes, key=lambda box: (box[1], box[0])):
        neighbours = []
        for other in groups:
            x_overlap = min(box[2], other[2]) - max(box[0], other[0])
            y_overlap = min(box[3], other[3]) - max(box[1], other[1])
            if x_overlap >= -.055 and y_overlap >= -.035 and (x_overlap > 0 or y_overlap > 0):
                combined = _union([box, other])
                if any(_intersection_fraction(item, combined) > .25 for item in captions):
                    continue
                neighbours.append(other)
        for other in neighbours:
            groups.remove(other)
        groups.append(_union([box, *neighbours]))
    return [{"kind": "figure", "bbox": box} for box in groups if _area(box) >= .003
            and not any(_intersection_fraction(block, box) > .4 for block in prose)]


def saved_material_crops(db, row):
    from open_webui.models.library import LibraryArtifact
    from open_webui.utils.library.model_gateway import cache_key

    saved = (row.data or {}).get("items", []) if row else []
    if not row:
        return [], None
    # A partial guide can replace or reorder items on the same artifact row.
    keys = [f"material_crops:{cache_key(row.id, version, saved)}"
            for version in (*PREVIOUS_FIGURE_CROP_VERSIONS, FIGURE_CROP_VERSION)]
    records = {record.cache_key: record.data.get("items", {})
               for record in db.query(LibraryArtifact.cache_key, LibraryArtifact.data)
               .filter_by(user_id=row.user_id, paper_id=row.paper_id)
               .filter(LibraryArtifact.cache_key.in_(keys))}
    repairs = {position: item for key in keys for position, item in records.get(key, {}).items()}
    return [{**item, **repairs.get(str(position), {})} for position, item in enumerate(saved)], keys[-1]


def _ruled_algorithms(page):
    """Find numbered algorithms enclosed by matching native header and body rules."""
    import pymupdf

    from open_webui.utils.library.parse import _bbox

    width, height = page.cropbox.width, page.cropbox.height
    rules = sorted({
        tuple(path["rect"]) for path in page.get_drawings()
        if path["rect"].width >= .2 * width and path["rect"].height <= 1
    }, key=lambda rule: rule[1])
    if not rules:
        return {}

    boxes = {}
    text = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    source_lines = [(line["bbox"], "".join(span["text"] for span in line["spans"]).strip())
                    for block in text["blocks"] for line in block.get("lines", ())]
    for (left, top, right, bottom), heading in source_lines:
        number = re.match(r"Algorithm\s+(\d+)\b(?:[.:]\s*|\s+|$)", heading, re.I)
        if not number:
            continue
        line_height = bottom - top
        above = [rule for rule in rules if rule[0] <= left and rule[2] >= right
                 and 0 <= top - rule[3] <= line_height]
        if len(above) != 1:
            continue
        border = above[0]
        below = [rule for rule in rules if abs(rule[0] - border[0]) <= 1 and abs(rule[2] - border[2]) <= 1
                 and rule[1] >= bottom]
        if len(below) < 2 or below[1][1] - below[0][3] < 2 * line_height:
            continue
        header, footer = below[:2]
        # The step-number gutter confirms that the lower rule closes the algorithm body.
        gutter = pymupdf.Rect(border[0] - 3, header[3], border[0] + 1.8 * line_height, footer[1] + 1)
        steps = sorted((word for word in page.get_text("words", clip=gutter)
                        if re.fullmatch(r"\d+[.):]?", word[4])), key=lambda word: word[1])
        if len(steps) < 2 or footer[1] - steps[-1][3] > 1.5 * line_height:
            continue
        numbers = [int(word[4].rstrip(".):")) for word in steps]
        if numbers != list(range(1, len(steps) + 1)):
            continue
        if steps[0][1] - header[3] > 1.5 * line_height and not _verified_algorithm_setup(
                source_lines, header, steps[0], line_height):
            continue
        left_edge = min(border[0], min(word[0] for word in steps))
        box = _bbox((left_edge, border[1], footer[2], footer[3]), width, height)
        boxes.setdefault(number[1], []).append({"bbox": box})
    return {number: matches[0] for number, matches in boxes.items() if len(matches) == 1}


def _verified_algorithm_setup(lines, header, step, line_height):
    """Verify labelled setup rows and their indented continuations before the first step."""
    candidates = sorted(((box, text) for box, text in lines if text
                         and header[0] <= box[0] < box[2] <= header[2] + 1
                         and box[1] >= header[3] and box[3] <= step[1]), key=lambda item: item[0][1])
    label_left = None
    bottom = header[3]
    for (left, top, _, end), text in candidates:
        if top - bottom > line_height:
            return False
        if _ALGORITHM_SETUP.match(text):
            label_left = left
        elif label_left is None or left < label_left + .5 * line_height:
            return False
        bottom = max(bottom, end)
    return label_left is not None and step[1] - bottom <= line_height


def _algorithm_number(item):
    match = re.fullmatch(r"Algorithm\s+(\d+)\.?", item.get("label") or "", re.I)
    return match[1] if match else None


def _saved_figure_caption(figure, sources, page_info):
    from open_webui.utils.library.guide import _label_key

    caption = _text_match({"kind": "caption", "text": figure["caption"], "bbox": figure["caption_bbox"]}, sources)
    label = _label_key(figure.get("label", ""))
    same_label = [region for region in page_info.get("regions", []) if region["kind"] == "caption"
                  and region.get("bbox_source") in {"text_layer", "ocr"}
                  and label and _label_key(region.get("label", "")) == label]
    if caption is None:
        native = [item for item in sources if not item.get("caption_columns")
                  and (heading := _FIGURE_CAPTION.match(item["text"])) and _label_key(heading[0]) == label
                  and any(region.get("region_id") == figure.get("caption_region_id")
                          and min(_intersection_fraction(item["bbox"], region["bbox"]),
                                  _intersection_fraction(region["bbox"], item["bbox"])) >= .8
                          for region in same_label)]
        if len(native) == 1:
            caption = {"bbox": native[0]["bbox"], "bbox_source": "text_layer"}
    if caption is None or len(same_label) != 2:
        return caption

    # Older readings sometimes labelled each column of one physical caption.
    # Both columns must have separately verified saved regions and native text.
    paired = [item for item in sources if (columns := item.get("caption_columns"))
              and _intersection_fraction(caption["bbox"], columns[0]) >= .8
              and all(any(_intersection_fraction(region["bbox"], column) >= .8 for region in same_label)
                      for column in columns)]
    return {**caption, "combined_bbox": paired[0]["bbox"]} if len(paired) == 1 else caption


def repair_material_crops(path, pages, items) -> bool:
    """Recheck saved crops against the original PDF once per crop version."""
    from collections import defaultdict
    from open_webui.utils.library.guide import _NEXT_PAGE_CAPTION, materials as page_materials

    import pymupdf

    continued = [item for item in items if _NEXT_PAGE_CAPTION.fullmatch(item.get("caption", "").strip())]
    repaired_captions = False
    if continued:
        needed = {index for item in continued for index in (item["page_index"], item["page_index"] + 1)}
        rebuilt = {item["region_id"]: item for item in page_materials(
            {page["page_index"]: page for page in pages if page.get("page_index") in needed and "regions" in page})}
        for item in continued:
            candidate = rebuilt.get(item["region_id"])
            if candidate and candidate.get("caption_page_index") == item["page_index"] + 1:
                item.update({key: candidate[key] for key in ("label", "caption", "caption_translation",
                    "caption_region_id", "caption_page_index", "caption_bbox")})
                repaired_captions = True
    missing = defaultdict(list)
    for item in items:
        if not (type(item.get("page_index")) is int and item["page_index"] >= 0):
            continue
        if (item.get("kind") == "figure" and item.get("crop_repair") != FIGURE_CROP_VERSION
                and (item.get("crop_repair") not in PREVIOUS_FIGURE_CROP_VERSIONS or item.get("bbox_source") == "page")
                and ((item.get("caption") and item.get("caption_page_index") == item["page_index"] and item.get("caption_bbox"))
                     or (not item.get("label") and item.get("bbox_source") == "page"))):
            missing[item["page_index"]].append(item)
        elif (item.get("kind") == "algorithm" and item.get("bbox_source") == "page"
              and item.get("crop_repair") != ALGORITHM_CROP_VERSION and _algorithm_number(item)):
            missing[item["page_index"]].append(item)
        elif (item.get("kind") == "formula" and item.get("bbox_source") == "page"
              and item.get("crop_repair") != FORMULA_CROP_VERSION and _EQUATION_LABEL.fullmatch(item.get("label") or "")):
            missing[item["page_index"]].append(item)
    if not missing:
        return repaired_captions

    page_info = {page["page_index"]: page for page in pages if "page_index" in page}
    with pymupdf.open(path) as document:
        for index, materials in missing.items():
            figures = [item for item in materials if item["kind"] == "figure"]
            algorithms = [item for item in materials if item["kind"] == "algorithm"]
            formulas = [item for item in materials if item["kind"] == "formula"]
            for figure in figures:
                figure["crop_repair"] = FIGURE_CROP_VERSION
            for algorithm in algorithms:
                algorithm["crop_repair"] = ALGORITHM_CROP_VERSION
            for formula in formulas:
                formula["crop_repair"] = FORMULA_CROP_VERSION
            if index >= len(document):
                continue
            page = document[index]
            page.set_rotation(0)
            structural = page_info.get(index, {}).get("structure_regions", [])
            for formula in formulas:
                if match := _numbered_formula_match(page, formula["label"], structural):
                    formula.update(bbox=match["bbox"], bbox_source="structure", crop_available=True,
                                   geometry_status="verified", geometry_version=GEOMETRY_VERSION)
            if algorithms:
                matches = _ruled_algorithms(page)
                for algorithm in algorithms:
                    if match := matches.get(_algorithm_number(algorithm)):
                        algorithm.update(bbox=match["bbox"], bbox_source="structure", crop_available=True,
                                         geometry_status="verified", geometry_version=GEOMETRY_VERSION)
            if not figures:
                continue
            sources = _source_candidates(page, structural)
            images = _native_figure_regions(page)
            peers = [item for item in page_info.get(index, {}).get("regions", []) if item["kind"] == "figure"]
            for figure in figures:
                caption = _saved_figure_caption(figure, sources, page_info.get(index, {})) if figure.get("caption_bbox") else None
                match = (_figure_match(page, figure, caption, structural, images, peers, sources)
                         if caption or not figure.get("label") and len(peers) == 1 else None)
                # The first column can already establish that two artwork boxes
                # belong together. Widening the caption first can bypass that check.
                if not match and caption and (combined := caption.get("combined_bbox")):
                    match = _figure_match(page, figure, {**caption, "bbox": combined}, structural, images, peers, sources)
                if match:
                    figure.update(bbox=list(match["bbox"]), bbox_source="structure", crop_available=True,
                                  geometry_status="verified", geometry_version=GEOMETRY_VERSION)
    return True


def calibrate_regions(path, page_index, regions, *, page_info=None):
    """Return source-aligned copies without changing AI text/translation, IDs or labels."""
    if regions and all(region.get("geometry_version") == GEOMETRY_VERSION for region in regions):
        return [dict(region) for region in regions]
    import httpx
    import pymupdf
    from open_webui.utils.library import structure
    from open_webui.utils.library.guide import _caption_for
    from open_webui.utils.library.source_text import ocr_textpage

    aligned = [{**region, "model_bbox": region.get("model_bbox") or list(region["bbox"])} for region in regions]
    # V5 already verified the other geometry. Retry only page-level captions and figures from that version.
    pending = [region for region in aligned if region.get("geometry_version") != GEOMETRY_VERSION
               and (region.get("geometry_version") != "source-geometry-v5"
                    or region["kind"] in {"caption", "figure"} and region.get("bbox_source") == "page")]
    if not pending:
        return [{**region, "geometry_version": GEOMETRY_VERSION} for region in regions]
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
        for region in pending:
            if region["kind"] == "figure":
                continue
            match = _text_match(region, sources)
            if match:
                region.update(match)
                region["source_text_extraction"] = "ocr" if textpage is not None else "text_layer"
                if textpage is not None:
                    region["bbox_source"] = "ocr"
        images = _native_figure_regions(page)
        algorithms = _ruled_algorithms(page) if any(
            region["kind"] == "algorithm" and _algorithm_number(region) for region in pending) else {}
        for region in pending:
            if region["kind"] not in MATERIAL_KINDS:
                continue
            caption_match = _caption_for(region, page_index, {page_index: aligned}) if region["kind"] != "formula" else None
            caption = caption_match[1] if caption_match else None
            numbered_formula = None
            if region["kind"] == "formula" and region.get("label"):
                numbered_formula = _numbered_formula_match(page, region["label"], structural, textpage=textpage)
                if numbered_formula is None:
                    region["number_boxes"] = _equation_numbers(page, region["label"], width, height, textpage=textpage)
            peers = [item for item in aligned if item["kind"] == region["kind"]]
            visual_match = (_figure_match(page, region, caption, structural, images, peers, sources) if region["kind"] == "figure"
                            else numbered_formula or _structure_match(region, structural, caption, peers))
            ruled = algorithms.get(_algorithm_number(region)) if region["kind"] == "algorithm" else None
            if ruled:
                region.update(bbox=ruled["bbox"], bbox_source="structure")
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
