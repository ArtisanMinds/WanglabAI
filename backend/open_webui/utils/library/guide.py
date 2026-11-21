"""AI 导读: page images → recognized and translated blocks → paper record, summary and guide.

Prompts live in skills/ai_guide.md. Code does everything that needs no model: rendering, parallel
page calls, reuse of finished pages (also across identical PDFs, without revealing their owner),
merging into reader blocks and translations, DOI lookup, journal metrics and cost accounting.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
from collections import Counter
from pathlib import Path

from open_webui.utils.library.bibliography import _funding, normalize_type_and_month
from open_webui.utils.library.metadata import typed_keywords
from open_webui.utils.library.model_gateway import cache_key, json_response

GUIDE_VERSION = "ai-guide-v8"
PAPER_VERSION = "paper-record-v12"
PAPER_OUTPUT_POLICY = "segmented-30000-v1"
SINGLE_PAPER_OUTPUT_POLICY = "compact-30000-v1"
PAPER_SPLIT_RETRY_ERRORS = frozenset({"model_output_truncated", "invalid_model_result"})
PAPER_SECTIONS = {
    "paper_bibliography": ("item_type", "title", "title_translation", "authors", "affiliations", "funding",
                           "venue", "venue_short", "year", "month", "volume", "issue", "pages", "doi", "abstract", "language"),
    "paper_guide": ("keywords_en", "keywords_zh", "keywords_typed", "keywords", "categories", "category_evidence", "summary", "guide"),
    "paper_graph": ("graph",),
}
PAPER_SECTION_LENGTH = 100_000
PAPER_SECTION_INSTRUCTIONS = {
    "paper_bibliography": "Return only the bibliographic fields below. Include the title and report unknown fields as null.",
    "paper_guide": "Return the keywords, categories with category_evidence, summary and guide below. Ground attribution in the source.",
    "paper_graph": "Return only the graph object under the key graph.",
}
PAPER_SECTION_REQUIRED = {
    "paper": (("title", str), ("summary", str)),
    "paper_bibliography": (("title", str),),
    "paper_guide": (("summary", str),),
    "paper_graph": (("graph", dict),),
}
PAGE_CONCURRENCY = 4  # parallel mode; serial mode reads one page at a time with the previous page's end
MAX_PAPER_CHARS = 160_000
KINDS = {"paragraph", "heading", "caption", "table", "formula", "algorithm", "figure", "footnote", "reference", "header", "metadata"}
MATERIAL_KINDS = ("figure", "table", "algorithm", "formula")
NOTICE = re.compile(r"Authorized licensed use limited to|Downloaded on .{4,40} from IEEE Xplore|Restrictions apply\.?$", re.I)
METADATA_TYPES = {"authors", "affiliations", "correspondence", "contribution", "publication", "funding", "publisher", "header"}
PUBLICATION_NOTE = re.compile(r"^(?:Manuscript (?:received|revised|accepted)|(?:Date of (?:publication|current version))|Digital Object Identifier|©|Copyright\b)", re.I)
AUTHOR_NOTE = re.compile(r"\b(?:corresponding author|contributed equally|equal contribution|co[- ]first authors?|(?:is|are) with (?:the )?(?:department|school|university|institute|faculty|laboratory|college))\b", re.I)
GUIDE_TITLES = ("一句话结论", "研究问题", "方法要点", "实验与结果", "创新点", "局限与启发")
CHINESE_CATEGORY = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,8}")


def metadata_stage(bib: dict, sections: list, language: str) -> dict:
    """Check the six delivered guide sections after deduplication and the saved record."""
    titles = [section.get("title", "").strip() for section in sections if section.get("content", "").strip()]
    complete = (tuple(titles) == GUIDE_TITLES if language.lower().startswith("zh") else
                len(titles) == len(GUIDE_TITLES) and all(titles) and len(set(titles)) == len(titles))
    has_record = all(isinstance(bib.get(field), str) and bib[field].strip() for field in ("title", "summary"))
    return {"status": "ready" if complete and has_record else "partial", "sections": len(titles)}


def pipeline_status(stages: dict) -> str:
    """A completed request is separate from a fully prepared current source."""
    states = [stages.get(name, {}).get("status", "partial") for name in
              ("recognition", "metadata", "materials", "translations", "graph", "embedding")]
    if "references" in stages:  # Older saved guides predate bibliography coverage measurements.
        states.append(stages["references"]["status"])
    if "failed" in states:
        return "failed"
    if any(state not in {"ready", "pending"} for state in states):
        return "partial"
    return "pending" if "pending" in states else "ready"


def skill() -> dict[str, str]:
    """Sections of the skill file keyed by their ## heading."""
    text = (Path(__file__).with_name("skills") / "ai_guide.md").read_text(encoding="utf-8")
    sections = {}
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        name, _, body = part.partition("\n")
        sections[name.strip()] = body.strip()
    return sections


def prompt(name: str, *, target_language: str, glossary: dict | None = None, instructions: str = "",
           vocabulary: list[str] | None = None) -> str:
    terms = ""
    if glossary:
        pairs = "; ".join(f"{source} → {target}" for source, target in list(glossary.items())[:300])
        terms = f" Use these exact effective term translations where the source term appears; these specific entries take priority over broad style requirements: {pairs}."
    sections = skill()
    if name in {"paper", "paper_without_graph"}:
        body = "\n\n".join(sections[section] for section in PAPER_SECTIONS
                          if section != "paper_graph" or name == "paper")
    elif name in PAPER_SECTIONS:
        body = PAPER_SECTION_INSTRUCTIONS[name] + "\n" + sections[name]
    else:
        body = sections[name]
    if name in {"paper", "paper_without_graph"} or name in PAPER_SECTIONS:
        body = sections["paper_intro"] + "\n\n" + body
    body = body.replace("{summary_style}", sections["summary_style"])
    result = (sections["model"] + "\n\n" + body).replace(
        "{target_language}", target_language).replace("{glossary}", terms)
    if name == "page" and instructions.strip():
        result += ("\nReader translation requirements (style and format only; exact glossary terms, "
                   "source facts, math and citations take precedence; never include a duplicate source paragraph):\n"
                   + instructions.strip()[:8000])
    if name in {"paper", "paper_without_graph", "paper_guide"}:
        labels = category_vocabulary(vocabulary)
        if labels:
            result += "\n\n" + sections["category_match"] + "\nControlled vocabulary for categories: " + json.dumps(labels, ensure_ascii=False)
        else:
            result += "\n\n" + sections["category_new"]
    return result


def page_key(sha256: str, model_id: str, language: str, glossary: dict, page_index: int, instructions: str = "",
             *, reasoning_effort: str | None = None) -> str:
    identity = ("guide-page", GUIDE_VERSION, sha256, model_id, language, glossary or {}, page_index)
    if instructions.strip():
        identity += (instructions.strip(),)
    if reasoning_effort:
        identity += ({"reasoning_effort": reasoning_effort},)
    return cache_key(*identity)


def paper_key(sha256: str, model_id: str, language: str, pages: list[str],
              *, reasoning_effort: str | None = None, vocabulary: list[str] | None = None) -> str:
    identity = ("guide-paper", GUIDE_VERSION, PAPER_VERSION, sha256, model_id, language, pages)
    if reasoning_effort:
        identity += ({"reasoning_effort": reasoning_effort},)
    if labels := category_vocabulary(vocabulary):
        identity += ({"categories": labels},)
    return cache_key(*identity)


def require_paper_output(section: str, response: dict) -> dict:
    for field, field_type in PAPER_SECTION_REQUIRED[section]:
        value = response.get(field)
        if not isinstance(value, field_type) or not value or (isinstance(value, str) and not value.strip()):
            raise ValueError("invalid_model_result")
    return response


def cost_of(receipt: dict) -> float:
    usage = receipt.get("usage") or {}
    try:
        value = float(usage.get("total_cost") or 0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def tokens_of(receipt: dict) -> int:
    usage = receipt.get("usage") or {}
    return int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)


def _box(value, crop):
    """A model box (0-1000 on the crop image) on the whole page, or None."""
    if not isinstance(value, list) or len(value) != 4 or not all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
            and 0 <= x <= 1000 for x in value):
        return None
    scale = 1 if max(value) <= 1 else 1000
    left, top, right, bottom = (x / scale for x in value)
    if right <= left or bottom <= top:
        return None
    return [round(crop[axis % 2] + v * (crop[axis % 2 + 2] - crop[axis % 2]), 6)
            for axis, v in enumerate((left, top, right, bottom))]


def _metadata_type(region: dict, text: str, position) -> str | None:
    """Keep publication and author notes as evidence, outside the flowing paper body."""
    kind = region.get("kind")
    if NOTICE.search(text):
        return "publisher"
    explicit = region.get("metadata_type")
    if isinstance(explicit, str) and explicit in METADATA_TYPES and (kind in {"metadata", "header", "footnote"} or region.get("role") == "metadata"):
        return explicit
    if kind == "header":
        return "header"
    if kind == "metadata":
        return "publication"
    if kind in {"paragraph", "footnote"} and PUBLICATION_NOTE.search(text):
        return "publication"
    # A named correspondence/equal-contribution statement is unambiguous. The generic
    # affiliation pattern is restricted to footnotes/the page margin, to protect prose.
    if kind in {"paragraph", "footnote"} and AUTHOR_NOTE.search(text) and (
            kind == "footnote" or (position and position[1] >= .65)
            or re.search(r"corresponding author|contributed equally|equal contribution", text, re.I)):
        if re.search(r"correspond", text, re.I):
            return "correspondence"
        if re.search(r"contributed equally|equal contribution|co[- ]first", text, re.I):
            return "contribution"
        return "affiliations"
    return None


def page_regions(value: dict, crop, *, ordered: bool = True, require_translation: bool = False) -> list[dict]:
    """Validate one image crop and keep every source box in normalized page coordinates."""
    if value.get("unreadable"):
        raise ValueError("recognition_page_unreadable")
    regions = value.get("regions")
    if not isinstance(regions, list) or len(regions) > 400:
        raise ValueError("invalid_recognition_region")
    result = []
    for region in regions:
        if not isinstance(region, dict):
            continue
        kind = "algorithm" if region.get("kind") == "pseudocode" else region.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            continue
        text = region.get("text")
        text = text.strip() if isinstance(text, str) else ""
        if len(text) > 30000:
            raise ValueError("invalid_recognition_text")
        position = _box(region.get("bbox"), crop)
        if not text and not (kind == "figure" and (position or str(region.get("label") or "").strip())):
            continue
        translation = region.get("translation")
        translation = translation.strip() if isinstance(translation, str) else ""
        metadata_type = _metadata_type(region, text, position)
        if kind in {"formula", "reference"}:
            translation = text if kind == "formula" else ""
        if (require_translation and text and not translation and not metadata_type
                and kind not in {"reference", "figure", "header", "metadata"}):
            raise ValueError("guide_translation_missing")
        item = {"kind": kind, "text": text, "translation": translation,
                "bbox": position or [round(x, 6) for x in crop],
                "bbox_source": "model" if position else "page"}
        if metadata_type:
            item.update(role="metadata", metadata_type=metadata_type, translation="")
        elif kind == "paragraph" and isinstance(region.get("paragraph_start"), bool):
            item["paragraph_start"] = region["paragraph_start"]
        if isinstance(region.get("label"), str) and region["label"].strip():
            item["label"] = region["label"].strip()[:40]
        if kind == "reference" and isinstance(region.get("ref"), dict):
            item["ref"] = {key: str(region["ref"][key])[:500] for key in ("title", "authors", "venue", "year", "doi")
                           if region["ref"].get(key)}
        if kind in MATERIAL_KINDS:
            item["material"] = True
        if position:
            item["_position"] = position
        result.append(item)
    if not result:
        raise ValueError("recognition_no_text")
    return reading_order(result) if ordered else result


def reading_order(items: list[dict]) -> list[dict]:
    """Reuse the native whitespace-cut order, keeping author notes out of column bands.

    An ordinary paragraph near the bottom of a column is still body text. Only explicit
    scientific footnotes are moved after the body; metadata cannot split the two columns.
    Missing coordinates retain the model's order instead of inventing source positions.
    """
    from open_webui.utils.library.layout import reading_order as spatial_order

    body = [item for item in items if item.get("role") != "metadata" and item["kind"] != "footnote"]
    notes = [item for item in items if item.get("role") != "metadata" and item["kind"] == "footnote"]
    metadata = [item for item in items if item.get("role") == "metadata"]
    def order_group(group):
        if all(item.get("_position") for item in group):
            return spatial_order(group, key="_position", separate_footers=False)
        return group
    ordered = order_group(body) + order_group(notes) + order_group(metadata)
    return [{key: value for key, value in item.items() if key != "_position"} for item in ordered]


def text_regions(regions: list[dict]) -> list[dict]:
    """Regions that become reader blocks (figures are only materials)."""
    return [region for region in regions if region["text"] and region.get("role") != "metadata"
            and region["kind"] not in {"header", "metadata"}]


def _label_key(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", label.lower().replace("figure", "fig").replace("tab.", "table"))


def _anchor_regions(regions: list[dict], page_index: int) -> list[dict]:
    """IDs describe source evidence and are independent of its translated wording or owner."""
    page_id, anchored, heading_id = f"page-{page_index + 1}", [], None
    for region in regions:
        region = dict(region)
        previous_id = region.get("region_id")
        region_id = (previous_id if isinstance(previous_id, str) and re.fullmatch(rf"{page_id}-region-[a-f0-9]{{12}}", previous_id)
                     else f"{page_id}-region-{cache_key(region['kind'], region['text'], region['bbox'], region.get('label', ''))[:12]}")
        region.update(id=region_id, region_id=region_id, page_id=page_id, page_index=page_index)
        if region.get("role") != "metadata":
            if region["kind"] == "heading":
                heading_id = region_id
            elif heading_id:
                region["heading_id"] = heading_id
        anchored.append(region)
    return anchored


def _caption_for(region: dict, index: int, pages: dict[int, list[dict]]) -> tuple[int, dict] | None:
    label = _label_key(region.get("label", ""))
    candidates = []
    for page_index in (index, index - 1, index + 1):
        for caption in pages.get(page_index, []):
            if caption["kind"] != "caption":
                continue
            caption_label = caption.get("label", "")
            if not caption_label:
                printed = re.match(r"(?:Fig(?:ure)?\.?|Table|Algorithm)\s+[A-Za-z0-9]+", caption["text"], re.I)
                caption_label = printed.group(0) if printed else ""
            caption_kind = next((kind for prefix, kind in (("fig", "figure"), ("table", "table"), ("algorithm", "algorithm"))
                                 if _label_key(caption_label).startswith(prefix)), None)
            if caption_kind and caption_kind != region["kind"]:
                continue
            matched = bool(label and label == _label_key(caption_label))
            if label and not matched:
                continue
            box, other = region["bbox"], caption["bbox"]
            distance = max(0, other[1] - box[3], box[1] - other[3])
            x_overlap = min(box[2], other[2]) - max(box[0], other[0])
            # Unlabelled neighbours can only be paired on the same page and column.
            if not matched and (page_index != index or distance > .12 or x_overlap <= 0
                                or region.get("bbox_source") == "page" or caption.get("bbox_source") == "page"):
                continue
            candidates.append(((abs(page_index - index), distance, abs(other[0] - box[0])), page_index, caption))
    if not candidates:
        return None
    _, page_index, caption = min(candidates, key=lambda item: item[0])
    return page_index, caption


def materials(pages: dict[int, dict]) -> list[dict]:
    """Original crop anchors, bilingual captions and evidence IDs for reader materials."""
    anchored = {index: _anchor_regions(page["regions"], index) for index, page in pages.items()}
    items = []
    for index in sorted(pages):
        for region in anchored[index]:
            if region["kind"] not in MATERIAL_KINDS or not region.get("material"):
                continue
            match = _caption_for(region, index, anchored) if region["kind"] != "formula" else None
            caption = match[1] if match else None
            items.append({"index": len(items), "id": region["region_id"], "region_id": region["region_id"],
                          "page_id": region["page_id"], "page_index": index, "kind": region["kind"],
                          "label": region.get("label", ""), "bbox": region["bbox"], "text": region["text"],
                          "bbox_source": region.get("bbox_source", "model"),
                          "crop_available": region.get("crop_available", region.get("bbox_source") != "page"),
                          **({"geometry_version": region["geometry_version"], "geometry_status": region["geometry_status"]}
                             if region.get("geometry_version") else {}),
                          **({"crop_repair": region["crop_repair"]} if region.get("crop_repair") else {}),
                          "translation": region["translation"] if region["kind"] in {"table", "algorithm", "formula"} else "",
                          "caption": caption["text"] if caption else "",
                          "caption_translation": caption["translation"] if caption else "",
                          **({"caption_region_id": caption["region_id"], "caption_page_index": match[0],
                              "caption_bbox": caption["bbox"]} if caption else {}),
                          **({"heading_id": region["heading_id"]} if region.get("heading_id") else {})})
    return items


def references(pages: dict[int, dict], *, path=None, sha256: str = "") -> list[dict]:
    from open_webui.utils.library.bibliography import clean_doi, find_identifiers
    from open_webui.utils.library.references import bibliography_indices, printed_references

    items = []
    for index in sorted(pages):
        for region in pages[index]["regions"]:
            if region["kind"] != "reference":
                continue
            number = re.fullmatch(r"\s*[\[(]?(\d{1,4})[\]).]?\s*", region.get("label", ""))
            reference = dict(region.get("ref") or {})
            if "doi" in reference:
                reference["doi"] = clean_doi(reference["doi"]) or ""
            items.append({**reference, "label": region.get("label", ""), "number": int(number.group(1)) if number else None,
                          "text": region["text"], "page_index": index})
    native = printed_references(str(path), sha256) if path else ()
    items = [items[index] for index in bibliography_indices(items, native)]
    numbered = {item["number"] for item in items}
    additions = [item for item in native if item["page_index"] in pages and item["number"] not in numbered]
    for item in additions:
        doi = find_identifiers(item["text"])["doi"]
        entry = {**item, **({"doi": doi, "doi_source": "printed"} if doi else {})}
        before = next((index for index, existing in enumerate(items)
                       if existing["page_index"] > item["page_index"]
                       or (existing["page_index"] == item["page_index"] and existing["number"] is not None
                           and existing["number"] > item["number"])), len(items))
        items.insert(before, entry)
    return items


def reference_stage(items: list[dict], *, path=None, sha256: str = "", recognition_complete: bool) -> dict:
    from open_webui.utils.library.references import printed_bibliography_presence, printed_references

    native = printed_references(str(path), sha256) if path else ()
    numbers = Counter(item["number"] for item in items if type(item.get("number")) is int and 1 <= item["number"] <= 9999)
    expected = max(native[-1]["number"] if native else 0, max(numbers, default=0))
    missing = [number for number in range(1, expected + 1) if number not in numbers]
    duplicates = sorted(number for number, count in numbers.items() if count > 1)
    abstracts = sum(bool(item.get("abstract")) for item in items)
    if native:
        coverage_source = "printed"
    elif items:
        coverage_source = "recognized"
    elif path and printed_bibliography_presence(str(path), sha256) is False:
        coverage_source = "none"
    else:
        coverage_source = "unverified"
    return {
        "status": "ready" if recognition_complete and coverage_source != "unverified" and not (missing or duplicates) else "partial",
        "items": len(items), "abstracts": abstracts, "missing_abstracts": len(items) - abstracts,
        "expected_numbered": native[-1]["number"] if native else None,
        "missing_numbers": missing, "duplicate_numbers": duplicates, "coverage_source": coverage_source,
    }


async def _read(path, page, crops, *, model_id: str, system: str, complete, receipts: list,
                context: str = "") -> list[dict]:
    from open_webui.utils.library.layout import vision_crop, merge_crop_regions
    from open_webui.utils.library.model_gateway import OutputTruncated

    regions = []
    for bounds in crops:
        crop = await asyncio.to_thread(vision_crop, path, page["page_index"], bounds)
        details = await asyncio.to_thread(page_formula_details, path, page, bounds)
        for attempt in range(2):
            try:
                receipt = await complete(model_id, system, json.dumps({
                    "page": page["page_index"] + 1, **({"previous_page_end": context} if context else {}),
                    **({"formula_details": [{key: detail[key] for key in ("image_number", "primary_bbox", "native_glyphs")}
                                             for detail in details]} if details else {})},
                    ensure_ascii=False), images=[crop["image"], *[detail["image"] for detail in details]])
            except OutputTruncated as error:
                receipts.append({"usage": error.usage})
                raise
            receipts.append({key: value for key, value in receipt.items() if key != "text"})
            try:
                regions.extend(page_regions(json_response(receipt["text"]), bounds, ordered=False, require_translation=True))
                break
            except ValueError:
                if attempt:
                    raise
    # Halves overlap: merge duplicates by where they sit on the page, then order the whole page at once.
    merged = merge_crop_regions(regions, ordered=False)
    for region in merged:
        if region.get("_position"):
            region["_position"] = list(region["bbox"])
    return reading_order(merged)


def page_formula_details(path, page: dict, bounds: list[float]) -> list[dict]:
    """At most two small-glyph formulas, within 1M pixels/1MiB in the same call."""
    from open_webui.utils.library.layout import vision_crop, overlap_fraction

    boxes = [region["bbox"] for region in page.get("structure_regions", [])
             if region["kind"] == "formula" and region.get("confidence", 0) >= .6
             and region["bbox"][3] - region["bbox"][1] < .075
             and overlap_fraction(region["bbox"], bounds) > .95]
    if not boxes:
        return []
    import pymupdf
    details = []
    with pymupdf.open(path) as pdf:
        source = pdf[page["page_index"]]
        source.set_rotation(0)
        width, height = source.cropbox.width, source.cropbox.height
        primary_width, primary_height = width * (bounds[2] - bounds[0]), height * (bounds[3] - bounds[1])
        primary_scale = min(3., 2200 / max(primary_width, primary_height),
                            (4_000_000 / (primary_width * primary_height)) ** .5)
        candidates = []
        for box in boxes:
            rect = pymupdf.Rect(box[0] * width, box[1] * height, box[2] * width, box[3] * height)
            spans = [span for block in source.get_text("dict", clip=rect).get("blocks", [])
                     for line in block.get("lines", []) for span in line.get("spans", []) if span.get("text", "").strip()]
            smallest_glyph = min((span["size"] * primary_scale for span in spans), default=None)
            relative_area = rect.width * rect.height / (primary_width * primary_height)
            # Native superscripts/small symbols need detail only below 26px.
            # With image-only formulas, require both a short line and a small area.
            if (smallest_glyph is not None and smallest_glyph >= 26
                    or smallest_glyph is None and (rect.height * primary_scale >= 65 or relative_area > .025)):
                continue
            candidates.append((smallest_glyph if smallest_glyph is not None else rect.height * primary_scale / 3,
                               relative_area, box))
        for _, _, box in sorted(candidates)[:2]:
            padding = [max(bounds[0], box[0] - .006), max(bounds[1], box[1] - .005),
                       min(bounds[2], box[2] + .006), min(bounds[3], box[3] + .005)]
            detail = vision_crop(path, page["page_index"], padding, max_pixels=1400, max_scale=8,
                                 max_area=490_000, max_bytes=512 * 1024, allow_jpeg=False)
            rect = pymupdf.Rect(padding[0] * width, padding[1] * height, padding[2] * width, padding[3] * height)
            details.append({**{key: detail[key] for key in ("image", "width", "height", "pixels", "bytes", "encoding", "pixel_exact")},
                            "image_number": len(details) + 2,
                            "primary_bbox": [round((padding[i] - bounds[i % 2]) / (bounds[i % 2 + 2] - bounds[i % 2]), 6)
                                             for i in range(4)],
                            "native_glyphs": source.get_text("text", clip=rect, sort=True).strip()[:1500]})
    return details


def pdf_two_columns(path, page_index: int) -> bool:
    """Two columns from the PDF's own text layer (costs no tokens)."""
    import fitz

    with fitz.open(path) as document:
        page = document[page_index]
        width = page.rect.width or 1
        blocks = [{"page_index": page_index, "bbox": [x0 / width, 0, x1 / width, 0]}
                  for x0, _, x1, _, text, *_ in page.get_text("blocks") if text.strip()]
    return two_columns(blocks, page_index)


def two_columns(blocks: list[dict], page_index: int) -> bool:
    """Text-layer boxes show a left and a right column; costs no tokens."""
    boxes = [b.get("bbox") for b in blocks if b["page_index"] == page_index and b.get("bbox")]
    left = sum(1 for box in boxes if box[2] - box[0] < 0.55 and box[2] <= 0.53)
    right = sum(1 for box in boxes if box[2] - box[0] < 0.55 and box[0] >= 0.47)
    return left >= 2 and right >= 2


async def read_page(path, page: dict, *, model_id: str, system: str, complete, columns: bool = False,
                    context: str = "") -> dict:
    """One page: recognized regions with translations plus their cost.

    A page whose answer is cut off is read again in halves: columns for a two-column page,
    otherwise top and bottom, so dense formula pages still fit the output limit.
    """
    from open_webui.utils.library.layout import page_crops
    from open_webui.utils.library.model_gateway import OutputTruncated

    receipts = []
    try:
        regions = await _read(path, page, page_crops(page), model_id=model_id, system=system,
                              complete=complete, receipts=receipts, context=context)
    except OutputTruncated:
        columns = columns or await asyncio.to_thread(pdf_two_columns, path, page["page_index"])
        halves = ([[0, 0, 0.53, 1], [0.47, 0, 1, 1]] if columns else [[0, 0, 1, 0.53], [0, 0.47, 1, 1]])
        regions = await _read(path, page, halves, model_id=model_id, system=system,
                              complete=complete, receipts=receipts, context=context)
    regions = await asyncio.to_thread(calibrate_page_regions, path, page, regions)
    return {"regions": regions, "cost": sum(map(cost_of, receipts)),
            "tokens": sum(map(tokens_of, receipts)), "status": "ready"}


def calibrate_page_regions(path, page: dict, regions: list[dict]) -> list[dict]:
    """Local geometry verification also applied to reused, already billed AI page results."""
    from open_webui.utils.library.geometry import calibrate_regions

    # Paid paper evidence was anchored using the original recognition coordinates.
    # Establish those same IDs before correcting old caches that did not persist IDs.
    regions = _anchor_regions(regions, page["page_index"])
    regions = calibrate_regions(path, page["page_index"], regions, page_info=page)
    positioned = [{**region, **({"_position": region["bbox"]} if region.get("bbox_source") != "page" else {})}
                  for region in regions]
    return _anchor_regions(reading_order(positioned), page["page_index"])


def check_page_citations(regions: list[dict], styles: tuple[str, ...], previous_issues=()):
    """Check translated passages after native geometry has aligned their source lines."""
    from open_webui.utils.library.citation_style import correct_printed_citations, numeric_citations
    from open_webui.utils.library.paragraphs import join_lines

    previous = {issue["region_id"]: issue for issue in previous_issues}
    issues = []
    checked = []
    for region in regions:
        if region["kind"] not in {"paragraph", "heading", "caption", "footnote"} or not styles:
            checked.append(region)
            continue
        text, translation = region["text"], region["translation"]
        lines = region.get("source_lines") if region.get("bbox_source") == "text_layer" else None
        native = join_lines([line["text"] for line in lines]) if lines else ""
        if native:
            text, translation = correct_printed_citations(text, translation, native, styles)
        expected = numeric_citations(text, styles)
        if native and numeric_citations(native, styles) != expected:
            issues.append({"region_id": region["region_id"], "status": "source_unconfirmed"})
            translation = ""
        elif numeric_citations(translation, styles) != expected:
            issues.append({"region_id": region["region_id"], "status": "translation_mismatch"})
            translation = ""
        elif not translation and region["region_id"] in previous:
            issues.append(previous[region["region_id"]])
        checked.append({**region, "text": text, "translation": translation})
    return checked, {"citation_issues": issues}


def prepare_page_materials(path, page, regions):
    """Keep the material crop from the guide in its reusable page receipt."""
    from open_webui.utils.library.geometry import repair_material_crops

    items = materials({page["page_index"]: {"regions": regions}})
    if not repair_material_crops(path, [page], items):
        return regions
    crops = {item["region_id"]: {key: item[key] for key in ("bbox", "bbox_source", "crop_available",
             "geometry_version", "geometry_status", "crop_repair") if key in item}
             for item in items if item.get("crop_repair")}
    return [{**region, **crops.get(region["region_id"], {})} for region in regions]


def find_shared(key: str):
    """A finished page or paper result for the same PDF bytes, from any library, without its owner."""
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact

    with get_db() as db:
        row = db.query(LibraryArtifact.data).filter(LibraryArtifact.cache_key == key,
                                                    LibraryArtifact.kind.in_(("guide_page", "guide_paper", "guide_paper_section"))).first()
        return dict(row[0]) if row else None


def recognized(document: dict, pages: dict[int, dict], model_id: str) -> dict:
    """The shape jobs._save_recognition merges into the reader's blocks."""
    from open_webui.utils.library.parse import block_id
    from open_webui.utils.library.vision import vision_version

    version = vision_version(model_id) + "+" + GUIDE_VERSION
    meta_pages = {page["page_index"]: page for page in (document.get("meta") or {}).get("pages", [])}
    blocks, page_meta = [], []
    material_items = materials(pages)
    caption_materials = {}
    material_captions = {}
    for item in material_items:
        if item.get("caption_region_id"):
            caption_materials.setdefault(item["caption_region_id"], []).append(item["region_id"])
            material_captions[item["region_id"]] = item["caption_region_id"]
    for index in sorted(pages):
        all_regions = _anchor_regions(pages[index]["regions"], index)
        regions = text_regions(all_regions)
        for position, region in enumerate(regions):
            blocks.append({"id": block_id(document["id"], index, position, version), "document_id": document["id"],
                           "user_id": document["user_id"], "page_index": index, "block_index": position,
                           "text": region["text"], "kind": region["kind"], "bbox": region["bbox"],
                           "parse_version": version,
                           "meta": {"extraction": "vision", "recognition_model_id": model_id, "spans": [],
                                    "region_id": region["region_id"], "page_id": region["page_id"],
                                    "bbox_source": region.get("bbox_source", "model"),
                                    **{key: region[key] for key in ("geometry_version", "geometry_status", "source_rects",
                                                                  "source_lines", "source_text_extraction", "paragraph_start") if key in region},
                                    **({"label": region["label"]} if region.get("label") else {}),
                                    **({"heading_id": region["heading_id"]} if region.get("heading_id") else {}),
                                    **({"material_region_ids": caption_materials[region["region_id"]]}
                                       if region["region_id"] in caption_materials else {}),
                                    **({"caption_region_id": material_captions[region["region_id"]]}
                                       if region["region_id"] in material_captions else {}),
                                    "formulas": [{"text": region["text"], "bbox": region["bbox"]}]
                                    if region["kind"] == "formula" else []}})
        page_meta.append({**meta_pages.get(index, {"page_index": index}), "extraction": "vision",
                          "page_id": f"page-{index + 1}", "block_count": len(regions),
                          "regions": [{key: region[key] for key in ("id", "region_id", "page_id", "kind", "bbox", "bbox_source", "label", "role", "metadata_type")
                                       if key in region} for region in all_regions],
                          "metadata_regions": [region for region in all_regions if region.get("role") == "metadata"]})
    return {"parse_version": version, "blocks": blocks, "pages": page_meta,
            "recognized_page_indices": sorted(pages)}


def paper_text(pages: dict[int, dict], *, bounded: bool = False, bibliography: bool = False) -> str:
    # Separate output stages still receive the full source when it fits.
    if bounded and len(full := paper_text(pages, bibliography=bibliography)) <= PAPER_SECTION_LENGTH:
        return full
    parts = []
    page_limit = PAPER_SECTION_LENGTH // max(len(pages), 1) if bounded else None
    metadata_types = {"authors", "affiliations", "correspondence", "contribution", "publication", "funding"}
    for index in sorted(pages):
        regions = [region for region in _anchor_regions(pages[index]["regions"], index)
                   if region["text"] and region["kind"] != "reference"]
        if bibliography:
            regions.sort(key=lambda region: region.get("metadata_type") not in metadata_types)
        lines = []
        budget = page_limit
        for region in regions:
            role = (f"; role=metadata; metadata_type={region['metadata_type']}"
                    if region.get("role") == "metadata" else "")
            header = f"[region_id={region['region_id']}; kind={region['kind']}{role}]\n"
            text = region["text"]
            if budget is not None:
                if budget <= len(header) + 80:
                    break
                text = text[:budget - len(header) - 2]
                budget -= len(header) + len(text) + 2
            lines.append(header + text)
        parts.append(f"[Page {index + 1}]\n[page_index={index}]\n" + "\n\n".join(lines))
    return "\n\n".join(parts)[:MAX_PAPER_CHARS]


def _strings(value, *, limit=50, length=500) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return list(dict.fromkeys(item.strip()[:length] for item in value[:limit]
                             if isinstance(item, str) and item.strip())) if isinstance(value, list) else []


def category_candidates(value) -> list[str]:
    """Keep standalone Chinese labels; compound strings belong in the keyword fields."""
    return [term for term in _strings(value, length=100) if CHINESE_CATEGORY.fullmatch(term)][:3]


def category_vocabulary(value) -> list[str]:
    """The exact stable list used in the model input and whole-paper cache identity."""
    return sorted({term.strip() for term in value if isinstance(term, str)
                   and CHINESE_CATEGORY.fullmatch(term.strip())}) if isinstance(value, list) else []


def _evidence(value) -> list[dict]:
    result = []
    for entry in value[:20] if isinstance(value, list) else []:
        if (not isinstance(entry, dict) or not isinstance(entry.get("text"), str)
                or not isinstance(entry.get("page_index"), int) or isinstance(entry["page_index"], bool)
                or entry["page_index"] < 0 or not isinstance(entry.get("region_id"), str)):
            continue
        item = {"page_index": entry["page_index"], "region_id": entry["region_id"][:160], "text": entry["text"].strip()[:2000]}
        if entry.get("role") in {"co_first", "corresponding", "affiliation"}:
            item["role"] = entry["role"]
        if item["region_id"] and item["text"]:
            result.append(item)
    return result


def evidence_roles(author: dict) -> dict[str, bool]:
    """AI author roles need a printed statement tied to that author's name or symbol."""
    patterns = {
        "co_first": r"contribut(?:ed|ion) equally|equal contribution|co[- ]first|共同第一作者|同等贡献|同等貢獻",
        # Springer Nature prints an envelope beside each corresponding author and before their e-mails.
        "corresponding": r"correspond(?:ing author|ence)|to whom.{0,30}(?:address|direct)|通讯作者|通訊作者|\u2709",
    }
    name = re.sub(r"\W+", "", str(author.get("name") or "")).casefold()
    email = str(author.get("email") or "").strip().casefold()
    markers = _strings(author.get("markers"), limit=10, length=20)
    result = {}
    for role, pattern in patterns.items():
        supported = False
        if author.get(role) is True:
            for evidence in _evidence(author.get("evidence")):
                text = evidence["text"]
                if evidence.get("role") not in (None, role) or not re.search(pattern, text, re.I):
                    continue
                text_name = re.sub(r"\W+", "", text).casefold()
                if ((name and name in text_name) or (email and email in text.casefold())
                        or any(marker in text for marker in markers)):
                    supported = True
                    break
        result[role] = supported
    return result


def paper_record(value: dict, *, pages: dict[int, dict] | None = None) -> dict:
    """Model output → bib fields, guide sections and keywords in both languages."""
    regions = {(index, region["region_id"]): region
               for index, page in (pages or {}).items() for region in _anchor_regions(page["regions"], index)}
    def checked_evidence(entries):
        entries = _evidence(entries)
        if pages is None:
            return entries
        return [entry for entry in entries if entry["text"] in regions.get((entry["page_index"], entry["region_id"]), {}).get("text", "")]

    bib = normalize_type_and_month({
        key: value.get(key) for key in ("item_type", "title", "title_translation", "venue", "venue_short",
                                       "year", "month", "volume", "issue", "pages", "doi", "abstract",
                                       "language", "summary")
    })
    authors = []
    for author in value.get("authors") or []:
        if isinstance(author, dict) and isinstance(author.get("name"), str) and author["name"].strip():
            author = {**author, "evidence": checked_evidence(author.get("evidence"))}
            item = {"name": author["name"].strip()[:500], "affiliation": _strings(author.get("affiliation")),
                    **evidence_roles(author)}
            for field in ("id", "given", "family", "email", "orcid", "url"):
                if isinstance(author.get(field), str) and author[field].strip():
                    item[field] = author[field].strip()[:1000]
            for field in ("affiliation_ids", "markers"):
                if terms := _strings(author.get(field)):
                    item[field] = terms
            if evidence := _evidence(author.get("evidence")):
                item["evidence"] = evidence
            authors.append(item)
    bib["authors"] = authors
    affiliations = []
    for affiliation in value.get("affiliations") or []:
        if not isinstance(affiliation, dict) or not isinstance(affiliation.get("name"), str) or not affiliation["name"].strip():
            continue
        item = {"name": affiliation["name"].strip()[:2000]}
        if isinstance(affiliation.get("id"), str):
            item["id"] = affiliation["id"].strip()[:160]
        if markers := _strings(affiliation.get("markers")):
            item["markers"] = markers
        if evidence := checked_evidence(affiliation.get("evidence")):
            item["evidence"] = evidence
        affiliations.append(item)
    bib["affiliations"] = affiliations[:100]
    funding = []
    for item in value.get("funding") or []:
        if not isinstance(item, dict):
            continue
        evidence = checked_evidence(item.get("evidence"))
        # An absent or invented grant must not become a saved paper fact.
        if pages is not None and not evidence:
            continue
        funding.append({**item, "evidence": evidence})
    bib["funding"] = _funding(funding)
    pairs = [item for item in value.get("keywords") or [] if isinstance(item, dict)]
    bib["keywords"] = [str(item.get("source") or "").strip() for item in pairs if item.get("source")]
    bib["keywords_translation"] = [str(item.get("translation") or "").strip() for item in pairs if item.get("translation")]
    for field in ("keywords_en", "keywords_zh"):
        if field in value:
            bib[field] = _strings(value[field])
    bib["keywords_typed"] = typed_keywords(bib, value.get("keywords_typed"))
    guide, seen_titles, seen_content = [], set(), set()
    for section in value.get("guide") or []:
        if isinstance(section, dict) and isinstance(section.get("content"), str) and section["content"].strip():
            title, content = str(section.get("title") or "").strip()[:40], section["content"].strip()[:4000]
            identity = re.sub(r"\s+", "", content)
            if title in seen_titles or identity in seen_content:
                continue
            seen_titles.add(title)
            seen_content.add(identity)
            guide.append({"title": title, "content": content})
    result = {"bib": {key: item for key, item in bib.items() if item not in (None, "", [])}, "guide": guide[:8]}
    if isinstance(value.get("categories"), list):
        result["bib"]["categories"] = category_candidates(value["categories"])
        evidence = {}
        entries = value.get("category_evidence")
        for item in entries[:12] if isinstance(entries, list) else []:
            if not isinstance(item, dict) or item.get("label") not in result["bib"]["categories"]:
                continue
            for entry in checked_evidence([item]):
                region = regions.get((entry["page_index"], entry["region_id"]))
                if region and region.get("role") != "metadata" and region["kind"] not in {"reference", "heading", "footnote"}:
                    evidence[item["label"]] = entry
        if evidence:
            result["category_evidence"] = evidence
    if isinstance(value.get("graph"), dict):
        result["graph"] = value["graph"]  # The job validates entities/relations against stored evidence.
    return result


def summary_problems(text: str, target_language: str, bib: dict | None = None) -> list[str]:
    """Check useful prose and supported attribution without imposing a sentence template."""
    if not text.strip():
        return ["empty"]
    problems = []
    chinese = target_language.lower().startswith("zh")
    if chinese and not 100 <= len(text.strip()) <= 300:
        problems.append("length")
    if re.search(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", text) or "\n\n" in text:
        problems.append("paragraph")
    bib = bib or {}
    opening, *remaining = re.split(r"[。！？]", text) if chinese else [text]
    if bib.get("year") and not re.search(rf"(?<!\d){re.escape(str(bib['year']))}(?!\d)", opening):
        problems.append("publication_year")
    venues = [" ".join(str(bib[key]).casefold().split()) for key in ("venue", "venue_short") if bib.get(key)]
    if chinese and venues and not any(venue in " ".join(opening.casefold().split()) for venue in venues):
        problems.append("publication_venue")
    if any(re.search(r"(?:第一|首位|通讯|通信)作者", sentence) for sentence in remaining):
        problems.append("separate_author_roles")
    return problems


async def fixed_summary(record: dict, *, model_id: str, target_language: str, complete) -> tuple[dict, float]:
    """One bounded rewrite, supplying supported attribution as well as the research facts."""
    bib = record.get("bib") or {}
    if not summary_problems(bib.get("summary") or "", target_language, bib):
        return record, 0.0
    receipt = await complete(model_id, prompt("summary", target_language=target_language), json.dumps({
        **{field: bib.get(field) for field in ("title", "authors", "affiliations", "year", "venue", "venue_short", "abstract")},
        "summary": bib.get("summary", "")}, ensure_ascii=False))
    try:
        rewritten = json_response(receipt["text"]).get("summary")
    except ValueError:
        rewritten = None
    if isinstance(rewritten, str) and not summary_problems(rewritten.strip(), target_language, bib):
        record = {**record, "bib": {**bib, "summary": rewritten.strip()}}
    return record, cost_of(receipt)
