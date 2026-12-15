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
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize

from open_webui.utils.library.bibliography import _funding, author_affiliations, normalize_article_type, normalize_type_and_month
from open_webui.utils.library.metadata import typed_keywords
from open_webui.utils.library.model_gateway import cache_key, json_response
from open_webui.utils.library.source_text import without_nul
from open_webui.utils.library.translation_source import same_language

GUIDE_VERSION = "ai-guide-v8"
CROP_SPLIT_DEPTH = 3
PAPER_VERSION = "paper-record-v13"
PAPER_OUTPUT_POLICY = "segmented-30000-v1"
SINGLE_PAPER_OUTPUT_POLICY = "compact-30000-v1"
PAPER_SPLIT_RETRY_ERRORS = frozenset({"model_output_truncated", "invalid_model_result"})
PAPER_SECTIONS = {
    "paper_bibliography": ("item_type", "article_type", "title", "title_translation", "authors", "affiliations", "funding",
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
PAGE_CONCURRENCY = 6  # parallel mode; serial mode reads one page at a time with the previous page's end
KINDS = {"paragraph", "heading", "caption", "table", "formula", "algorithm", "figure", "footnote", "reference", "header", "metadata"}
MATERIAL_KINDS = ("figure", "table", "algorithm", "formula")
NOTICE = re.compile(r"Authorized licensed use limited to|Downloaded on .{4,40} from IEEE Xplore|Restrictions apply\.?$", re.I)
METADATA_TYPES = {"authors", "affiliations", "correspondence", "contribution", "publication", "funding", "publisher", "header"}
PUBLICATION_NOTE = re.compile(r"^(?:Manuscript (?:received|revised|accepted)|(?:Date of (?:publication|current version))|Digital Object Identifier|©|Copyright\b)", re.I)
AUTHOR_AFFILIATION = re.compile(r"\b(?:is|are) with (?:the )?(?:department|school|university|institute|faculty|laboratory|college)\b", re.I)
GUIDE_TITLES = ("一句话结论", "研究问题", "方法要点", "实验与结果", "创新点", "局限与启发")
CHINESE_CATEGORY = re.compile(r"(?=[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]{2,12}$)(?=.*[\u3400-\u4dbf\u4e00-\u9fff])(?:[A-Za-z0-9]{1,6})?[\u3400-\u4dbf\u4e00-\u9fff]{2,8}")


GUIDE_PAGE_CITATION = re.compile(r"[(（](?:第\s*(\d+)(?:\s*[-–—至]\s*(\d+))?\s*页|pp?\.\s*(\d+)(?:\s*[-–—]\s*(\d+))?)[)）]", re.I)
GUIDE_PAGE_GROUP = re.compile(r"[(（]([^()（）\r\n]+)[)）]")
GUIDE_PAGE_SEPARATOR = re.compile(r"[,，、;；]")
CHINESE_PAGE_IN_GROUP = re.compile(r"(?:第\s*)?([0-9]+)(?:\s*[-–—至]\s*([0-9]+))?(?:\s*页)?")
ENGLISH_PAGE_IN_GROUP = re.compile(r"(?:pp?\.\s*)?([0-9]+)(?:\s*[-–—]\s*([0-9]+))?", re.I)
PIPELINE_STAGES = ("recognition", "metadata", "materials", "references", "translations", "graph", "embedding")


def normalize_page_citations(content: str) -> str:
    """Split explicit page lists into the citations the reader can open."""
    def split_group(match):
        parts = [part.strip() for part in GUIDE_PAGE_SEPARATOR.split(match[1])]
        if len(parts) < 2:
            return match[0]
        chinese = parts[0].startswith("第") and parts[-1].endswith("页")
        english = re.match(r"pp?\.", parts[0], re.I)
        if not chinese and not english:
            return match[0]
        pattern = CHINESE_PAGE_IN_GROUP if chinese else ENGLISH_PAGE_IN_GROUP
        citations = []
        for part in parts:
            page = pattern.fullmatch(part)
            if not page or not int(page[1]) or (page[2] and int(page[2]) < int(page[1])):
                return match[0]
            interval = f"{page[1]}–{page[2]}" if page[2] else page[1]
            citations.append(f"(第 {interval} 页)" if chinese else f"({'pp.' if page[2] else 'p.'} {interval})")
        return " ".join(citations)

    return GUIDE_PAGE_GROUP.sub(split_group, content)


def metadata_stage(bib: dict, sections: list, language: str, *, pages=None) -> dict:
    """Check saved sections and their one-based reader links against the recognized PDF pages."""
    nonempty = [section for section in sections if section.get("content", "").strip()]
    titles = [section.get("title", "").strip() for section in nonempty]
    complete = (tuple(titles) == GUIDE_TITLES if language.lower().startswith("zh") else
                len(titles) == len(GUIDE_TITLES) and all(titles) and len(set(titles)) == len(titles))
    missing_fields = [field for field in ("title", "summary") if not isinstance(bib.get(field), str) or not bib[field].strip()]
    available = None if pages is None else {index + 1 for index in pages}
    invalid_pages = []
    for section, title in zip(nonempty, titles):
        citations = list(GUIDE_PAGE_CITATION.finditer(section["content"]))
        if not citations:
            invalid_pages.append({"section": title, "reason": "missing_page_citation"})
        for citation in citations:
            start = int(citation[1] or citation[3])
            end = int(citation[2] or citation[4] or start)
            if (start < 1 or end < start or (available is not None and
                    (end - start + 1 > len(available) or any(page not in available for page in range(start, end + 1))))):
                invalid_pages.append({"section": title, "citation": citation[0], "reason": "invalid_page_range"})
    return {"status": "ready" if complete and not missing_fields and not invalid_pages and available is not None else "partial",
            "sections": len(titles), "missing_fields": missing_fields,
            "missing_sections": [title for title in GUIDE_TITLES if title not in titles] if language.lower().startswith("zh") else [],
            "invalid_section_pages": invalid_pages}


def normalize_guide_sections(sections: list[dict], language: str) -> list[dict]:
    sections = [{**section, "content": normalize_page_citations(section["content"])} for section in sections]
    order = {title: index for index, title in enumerate(GUIDE_TITLES)}
    if language.lower().startswith("zh") and {section["title"] for section in sections} <= order.keys():
        sections.sort(key=lambda section: order[section["title"]])
    return sections


def merge_guide_repair(sections: list[dict], repaired, issues: list[dict], language: str) -> list[dict]:
    invalid = {issue["section"] for issue in issues}
    preserved = {section["title"]: section for section in sections
                 if section["title"] and section["title"] not in invalid}
    proposals = {section["title"]: section for section in paper_guide_sections(repaired)}
    if language.lower().startswith("zh"):
        merged = {**proposals, **preserved}
        sections = [merged[title] for title in GUIDE_TITLES if title in merged]
    else:
        if not preserved.keys() <= proposals.keys():
            return []
        sections = [preserved.get(title, section) for title, section in proposals.items()]
    return normalize_guide_sections(sections, language)


def pipeline_status(stages: dict) -> str:
    """A completed request is separate from a fully prepared current source."""
    states = [stages.get(name, {}).get("status", "partial") for name in PIPELINE_STAGES]
    if "failed" in states:
        return "failed"
    if any(state not in {"ready", "pending"} for state in states):
        return "partial"
    versions = {stages[name].get("source_version") for name in PIPELINE_STAGES}
    if len(versions) != 1 or not all(versions):
        return "partial"
    return "pending" if "pending" in states else "ready"


@lru_cache(maxsize=3)
def skill(filename: str = "ai_guide.md") -> dict[str, str]:
    """Sections of the skill file keyed by their ## heading."""
    text = (Path(__file__).with_name("skills") / filename).read_text(encoding="utf-8")
    sections = {}
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        name, _, body = part.partition("\n")
        sections[name.strip()] = body.strip()
    return sections


def prompt(name: str, *, target_language: str, glossary: dict | None = None, instructions: str = "",
           vocabulary: list[str] | None = None) -> str:
    terms = ""
    if glossary:
        pairs = "; ".join(f"{source} → {target}" for source, target in glossary.items())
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
    if name in {"paper", "paper_without_graph", "paper_guide", "paper_guide_repair"}:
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
    if kind in {"paragraph", "footnote"}:
        normalized = _normalize_author_note(text)
        note_position = kind == "footnote" or (position and position[1] >= .65)
        if _AUTHOR_ROLE_PHRASES["corresponding"].search(normalized) and (
                note_position or re.match(r"^(?:[0-9]{1,2}|[*✉])?\s*Correspond", normalized, re.I)):
            return "correspondence"
        if _AUTHOR_ROLE_PHRASES["co_first"].search(normalized) and (
                note_position or re.search(r"contributed\s+equally|equal contributions?", normalized, re.I)):
            return "contribution"
        if note_position and AUTHOR_AFFILIATION.search(text):
            return "affiliations"
    return None


def page_regions(value: dict, crop, *, ordered: bool = True, require_translation: bool = False,
                 target_language: str = "zh-CN") -> list[dict]:
    """Validate one image crop and keep every source box in normalized page coordinates."""
    if value.get("unreadable"):
        raise ValueError("recognition_page_unreadable")
    regions = value.get("regions")
    if not isinstance(regions, list):
        raise ValueError("invalid_recognition_region")
    result = []
    for region in regions:
        if not isinstance(region, dict):
            continue
        region = without_nul(region)
        kind = "algorithm" if region.get("kind") == "pseudocode" else region.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            continue
        text = region.get("text")
        text = text.strip() if isinstance(text, str) else ""
        position = _box(region.get("bbox"), crop)
        if not text and not (kind == "figure" and (position or str(region.get("label") or "").strip())):
            continue
        translation = region.get("translation")
        translation = translation.strip() if isinstance(translation, str) else ""
        metadata_type = _metadata_type(region, text, position)
        if kind in {"formula", "reference"}:
            translation = text if kind == "formula" else ""
        language = str(region.get("language") or "").strip()[:20]
        original_language = same_language(language, target_language)
        if original_language:
            translation = ""
        if "\ufffd" in translation and "\ufffd" not in text:
            raise ValueError("invalid_translation")
        if (require_translation and text and not translation and not metadata_type and not original_language
                and kind not in {"reference", "figure", "header", "metadata"}):
            raise ValueError("guide_translation_missing")
        item = {"kind": kind, "text": text, "translation": translation,
                "bbox": position or [round(x, 6) for x in crop],
                "bbox_source": "model" if position else "page"}
        if language:
            item["language"] = language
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


_MATERIAL_LABEL = re.compile(r"^(?:(?:Extended Data|Supplementary)\s+)?(?:Fig(?:ure)?\.?|Tab\.|Table|Algorithm)\s*(?:[A-Z]?\d+[a-z]?|[IVXLCDM]+)\b", re.I)
_NEXT_PAGE_CAPTION = re.compile(r"\(?caption on (?:the )?next page\)?\.?", re.I)
_SUPPLEMENT_DIRECTORY = re.compile(r"^supplement(?:al|ary)\s+(?:information|materials?)\s+(?:includes?|contents?)\s*:?$", re.I)
_SUPPLEMENT_LIST_ENTRY = re.compile(
    r"^(?P<kind>Fig(?:ure)?\.?|Tab\.|Table|Algorithm)\s*S(?P<first>\d{1,4})"
    r"(?:\s*[-\u2013\u2014]\s*S?(?P<last>\d{1,4}))?\b", re.I)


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
    local = pages.get(index, [])
    if (not label and any(item["kind"] == "caption" and _NEXT_PAGE_CAPTION.fullmatch(item["text"].strip())
                          for item in local)
            and sum(item["kind"] == region["kind"] and item.get("material") for item in local) == 1):
        following = [item for item in pages.get(index + 1, []) if item["kind"] == "caption"
                     and (printed := _MATERIAL_LABEL.match(item.get("label") or item["text"]))
                     and _label_key(printed[0]).startswith({"figure": "fig", "table": "table", "algorithm": "algorithm"}.get(region["kind"], "!"))]
        if len(following) == 1:
            return index + 1, following[0]
    candidates = []
    for page_index in (index, index - 1, index + 1):
        for caption in pages.get(page_index, []):
            if caption["kind"] != "caption":
                continue
            if _NEXT_PAGE_CAPTION.fullmatch(caption["text"].strip()):
                continue
            caption_label = caption.get("label", "")
            if not caption_label:
                printed = _MATERIAL_LABEL.match(caption["text"])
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
                          "label": region.get("label") or (caption.get("label", "") if caption else ""), "bbox": region["bbox"], "text": region["text"],
                          "bbox_source": region.get("bbox_source", "model"),
                          "crop_available": region.get("crop_available", region.get("bbox_source") != "page"),
                          **({"geometry_version": region["geometry_version"], "geometry_status": region["geometry_status"]}
                             if region.get("geometry_version") else {}),
                          **({"crop_repair": region["crop_repair"]} if region.get("crop_repair") else {}),
                          "translation": region["translation"] if region["kind"] in {"table", "algorithm", "formula"} else "",
                          "caption": caption["text"] if caption else "",
                          "caption_translation": caption["translation"] if caption else "",
                          **({"language": region["language"]} if region.get("language") else {}),
                          **({"caption_language": caption["language"]} if caption and caption.get("language") else {}),
                          **({"caption_region_id": caption["region_id"], "caption_page_index": match[0],
                              "caption_bbox": caption["bbox"]} if caption else {}),
                          **({"heading_id": region["heading_id"]} if region.get("heading_id") else {})})
    return items


def material_locations(items, page_indices):
    unlocated, unverified = [], []
    for item in items:
        if (item.get("geometry_status") == "page_only" or item.get("crop_available") is False
                or item.get("page_index") not in page_indices):
            unlocated.append(item)
        elif item.get("geometry_status") != "verified":
            unverified.append(item)
    return unlocated, unverified


def _supplement_directory_labels(document, page_index):
    """Read the printed contents heading and entries on this specific source page."""
    if not 0 <= page_index < document.page_count:
        return set()
    try:
        lines = document[page_index].get_text().splitlines()
    except (OSError, RuntimeError, ValueError):
        return set()
    heading = next((i for i, line in enumerate(lines) if _SUPPLEMENT_DIRECTORY.fullmatch(" ".join(line.split()))), None)
    if heading is None:
        return set()
    return {_label_key(match.group(0)) for line in lines[heading + 1:]
            if (match := _SUPPLEMENT_LIST_ENTRY.match(line.strip()))}


def unmatched_material_captions(items, pages, *, path=None):
    import pymupdf

    anchored = {item["caption_region_id"] for item in items if item.get("caption_region_id")}
    labels = {}
    for item in items:
        labels.setdefault(_label_key(item.get("label") or ""), []).append(item.get("page_index"))
    missing = []
    document = None
    with ExitStack() as opened:
        for page in pages:
            index = page["page_index"]
            candidates = []
            for region in page.get("regions") or []:
                if region.get("kind") != "caption":
                    continue
                text = region.get("label") or region.get("text") or ""
                printed = _MATERIAL_LABEL.match(text)
                if printed:
                    candidates.append((region, printed[0], _SUPPLEMENT_LIST_ENTRY.match(text)))
            native = set()
            if any(entry for _, _, entry in candidates):
                if path:
                    try:
                        document = opened.enter_context(pymupdf.open(path))
                    except (OSError, RuntimeError, ValueError):
                        pass
                    path = None
                if document is not None:
                    native = _supplement_directory_labels(document, index)
            for region, label, entry in candidates:
                if entry and _label_key(entry[0]) in native:
                    first = int(entry["first"])
                    last = int(entry["last"] or first)
                    if first <= last <= first + 100:
                        pages_by_number = [labels.get(_label_key(f"{entry['kind']} S{number}"), ())
                                           for number in range(first, last + 1)]
                        if all(len(matches) == 1 and matches[0] != index for matches in pages_by_number):
                            continue
                    label = entry[0]
                elif (region.get("region_id") in anchored or
                      any(near in labels.get(_label_key(label), ()) for near in (index - 1, index, index + 1))):
                    continue
                missing.append({"page_index": index, "label": label, "region_id": region.get("region_id")})
    return missing


def material_stage(items, page_indices, *, covered, pages=(), path=None):
    unlocated, unverified = material_locations(items, page_indices)
    missing = unmatched_material_captions(items, pages, path=path)
    return {"status": "ready" if covered and not unlocated and not unverified and not missing else "partial",
            "items": len(items), "unlocated": len(unlocated), "unverified_locations": len(unverified),
            "missing_materials": missing}


def references(pages: dict[int, dict], *, path=None, sha256: str = "") -> list[dict]:
    from open_webui.utils.library.bibliography import clean_doi
    from open_webui.utils.library.references import bibliography_indices, printed_reference_doi, printed_references, reconcile_printed_numbers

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
    items = reconcile_printed_numbers([items[index] for index in bibliography_indices(items, native)], native)
    numbered = {item["number"] for item in items}
    additions = [item for item in native if item["page_index"] in pages and item["number"] not in numbered]
    for item in additions:
        doi = printed_reference_doi(item)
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
                columns: bool = False, context: str = "", load_step=None, save_step=None,
                target_language: str = "zh-CN", max_scale=3.) -> list[dict]:
    from open_webui.utils.library.layout import vision_crop, merge_crop_regions
    from open_webui.utils.library.model_gateway import OutputTruncated

    has_columns = True if columns else None

    async def read_crop(bounds, depth):
        nonlocal has_columns
        step = cache_key("crop", bounds)
        saved = await load_step(step) if load_step else None
        if saved is not None and "regions" in saved:
            return list(saved["regions"])
        if saved is not None:
            # Halves run together; their regions keep the split order for merging.
            return await read_halves(saved["bounds"], depth + 1)
        crop = await asyncio.to_thread(vision_crop, path, page["page_index"], bounds,
            **({"max_scale": max_scale} if max_scale != 3. else {}))
        if crop.get("blank"):
            if save_step:
                await save_step(step, {"regions": []})
            return []
        details = await asyncio.to_thread(page_formula_details, path, page, bounds)
        for attempt in range(2):
            try:
                receipt = await complete(model_id, system, json.dumps({
                    "page": page["page_index"] + 1, **({"previous_page_end": context} if context else {}),
                    **({"formula_details": [{key: detail[key] for key in ("image_number", "primary_bbox", "native_glyphs")}
                                             for detail in details]} if details else {})},
                    ensure_ascii=False), images=[crop["image"], *[detail["image"] for detail in details]])
            except (OutputTruncated, TimeoutError) as error:
                if isinstance(error, OutputTruncated):
                    receipts.append({"usage": error.usage})
                if depth >= CROP_SPLIT_DEPTH:
                    raise
                full_width = bounds[0] == 0 and bounds[2] == 1
                if full_width and has_columns is None:
                    has_columns = await asyncio.to_thread(pdf_two_columns, path, page["page_index"])
                axis = 0 if full_width and has_columns else 1
                start, stop = bounds[axis], bounds[axis + 2]
                first, second = list(bounds), list(bounds)
                first[axis + 2] = round(start + .53 * (stop - start), 6)
                second[axis] = round(start + .47 * (stop - start), 6)
                if save_step:
                    await save_step(step, {"bounds": [first, second]})
                return await read_halves([first, second], depth + 1)
            receipts.append({key: value for key, value in receipt.items() if key != "text"})
            try:
                recognized = page_regions(json_response(receipt["text"]), bounds, ordered=False,
                                          require_translation=True, target_language=target_language)
            except ValueError as error:
                if attempt or str(error) == "guide_translation_missing":
                    raise
                continue
            if save_step:
                await save_step(step, {"regions": recognized})
            return recognized

    async def read_halves(halves, depth):
        # Both halves of a split crop run at once. A failed half does not cancel the other's
        # paid call: its saved step is reused by the retry. Regions keep the split order.
        tasks = [asyncio.create_task(read_crop(bounds, depth)) for bounds in halves]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return [region for result in results for region in result]

    regions = []
    for bounds in crops:
        regions.extend(await read_crop(bounds, 0))
    # Merge overlaps and establish the reading order after all crops have finished.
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
    """Split vertically only when the middle of the page contains no text."""
    boxes = [b.get("bbox") for b in blocks if b["page_index"] == page_index and b.get("bbox")]
    left = sum(1 for box in boxes if box[2] - box[0] < 0.55 and box[2] <= 0.53)
    right = sum(1 for box in boxes if box[2] - box[0] < 0.55 and box[0] >= 0.47)
    spanning = any(box[0] < .47 and box[2] > .53 for box in boxes)
    return left >= 2 and right >= 2 and not spanning


async def read_page(path, page: dict, *, model_id: str, system: str, complete, columns: bool = False,
                    context: str = "", load_step=None, save_step=None, target_language: str = "zh-CN",
                    rerecognize_source: bool = False) -> dict:
    """Read a page and reuse each completed crop, subdividing only answers cut off by the model."""
    from open_webui.utils.library.layout import page_crops

    receipts = []
    # Old checkpoints split the complete page. Their crop receipts still use the same keys.
    split = await load_step("split") if load_step else None
    bounds = split["bounds"] if split is not None else page_crops(page,
        **({"max_width": 425 if columns else 850, "max_height": 575} if rerecognize_source else {}))
    if rerecognize_source and split is None and save_step:
        await save_step("split", {"bounds": bounds})
    regions = await _read(path, page, bounds, model_id=model_id, system=system, complete=complete, receipts=receipts,
                          columns=columns, context=context, load_step=load_step, save_step=save_step,
                          target_language=target_language, max_scale=6. if rerecognize_source else 3.)
    regions = await asyncio.to_thread(calibrate_page_regions, path, page, regions)
    return {"regions": regions, "cost": sum(map(cost_of, receipts)),
            "tokens": sum(map(tokens_of, receipts)), "status": "ready"}


def calibrate_page_regions(path, page: dict, regions: list[dict]) -> list[dict]:
    """Local geometry verification also applied to reused, already billed AI page results."""
    if not regions:
        return []
    from open_webui.utils.library.geometry import calibrate_regions, distinct_regions

    # Paid paper evidence was anchored using the original recognition coordinates.
    # Establish those same IDs before correcting old caches that did not persist IDs.
    regions = _anchor_regions(regions, page["page_index"])
    regions = calibrate_regions(path, page["page_index"], regions, page_info=page)
    positioned = [{**region, **({"_position": region["bbox"]} if region.get("bbox_source") != "page" else {})}
                  for region in distinct_regions(regions)]
    return _anchor_regions(reading_order(positioned), page["page_index"])


def check_page_citations(regions: list[dict], styles: tuple[str, ...], previous_issues=(), *, printed_lines=()):
    """Check translated passages after native geometry has aligned their source lines."""
    from open_webui.utils.library.citation_style import (
        _author_year_markers, align_bracketed_citations, citation_sequence, correct_printed_citations,
        native_citation_text, printed_citation_line,
    )
    from open_webui.utils.library.paragraphs import join_lines

    previous = {issue["region_id"]: issue for issue in previous_issues}
    issues = []
    checked = []
    for region in regions:
        region = dict(region)
        draft = region.pop("citation_draft", "")
        prior_issue = previous.get(region.get("region_id"))
        if region["kind"] not in {"paragraph", "heading", "caption", "footnote"}:
            if prior_issue:
                issues.append(prior_issue)
            checked.append(region)
            continue
        text, translation = region["text"], region["translation"]
        lines = region.get("source_lines") if region.get("bbox_source") == "text_layer" else None
        native = join_lines([printed_citation_line(line, printed_lines) for line in lines]) if lines else ""
        region_styles = styles
        # Issue dates may have been the only evidence for the old author-year style.
        if ("author-year" not in styles and draft and prior_issue and prior_issue["status"] == "translation_mismatch"
                and any(_author_year_markers(text, dates=True)) and any(_author_year_markers(native, dates=True))):
            region_styles = (*styles, "author-year")
        if not region_styles:
            if prior_issue:
                issues.append(prior_issue)
            checked.append(region)
            continue
        if not translation:
            if not draft or not native:
                if prior_issue:
                    issues.append(prior_issue)
                checked.append(region)
                continue
            translation = draft
        if native:
            text, translation = align_bracketed_citations(text, translation, native, region_styles)
            native = native_citation_text(text, native)
            text, translation = correct_printed_citations(text, translation, native, region_styles)
        expected = citation_sequence(text, region_styles)
        if native and citation_sequence(native, region_styles) != expected:
            issues.append({"region_id": region["region_id"], "status": "source_unconfirmed"})
            translation = ""
        elif Counter(citation_sequence(translation, region_styles)) != Counter(expected):
            issues.append({"region_id": region["region_id"], "status": "translation_mismatch"})
            translation = ""
        checked.append({**region, "text": text, "translation": translation})
    return checked, {"citation_issues": issues}


def normalize_unresolved_page_citations(path, index, original_regions, regions, quality, styles, *, allow_source_only):
    """Recheck withheld drafts against the matching passage on the original page."""
    from open_webui.utils.library.citation_style import citation_sequence, recover_printed_citations

    issues = {issue["region_id"]: issue for issue in quality["citation_issues"]}
    for original, region in zip(original_regions, regions, strict=True):
        issue = issues.get(region["region_id"])
        if (not issue or issue["status"] not in {"source_unconfirmed", "translation_mismatch"}
                or region["kind"] != "paragraph" or region["translation"]):
            continue
        draft = original["translation"] or original.get("citation_draft", "")
        if not draft and not allow_source_only:
            continue
        try:
            recovered = recover_printed_citations(path, index, original["text"] if draft else region["text"], draft, styles)
        except (OSError, RuntimeError, ValueError, IndexError):
            break
        if recovered is None:
            continue
        text, translation = recovered
        if translation and Counter(citation_sequence(text, styles)) == Counter(citation_sequence(translation, styles)):
            region.update(text=text, translation=translation)
            del issues[region["region_id"]]
        elif allow_source_only and text != region["text"]:
            region["text"] = text
            issue["status"] = "translation_mismatch"
    quality["citation_issues"] = list(issues.values())


def prepare_page_materials(path, page, regions):
    """Keep the material crop from the guide in its reusable page receipt."""
    from open_webui.utils.library.geometry import repair_material_crops

    items = materials({page["page_index"]: {"regions": regions}})
    if not repair_material_crops(path, [{**page, "regions": regions}], items):
        return regions
    crops = {item["region_id"]: {key: item[key] for key in ("bbox", "bbox_source", "crop_available",
             "geometry_version", "geometry_status", "crop_repair") if key in item}
             for item in items if item.get("crop_repair")}
    return [{**region, **crops.get(region["region_id"], {})} for region in regions]


def _restore_page_drafts(db, saved, value, page):
    from open_webui.models.library import LibraryArtifact
    from open_webui.utils.library.layout import merge_crop_regions, page_crops

    missing = {issue["region_id"] for issue in value.get("quality", {}).get("citation_issues", [])}
    if not missing:
        return
    receipts = db.query(LibraryArtifact.data).filter_by(user_id=saved.user_id, paper_id=saved.paper_id,
        document_id=saved.document_id, source_version=saved.source_version, model_id=saved.model_id, kind="guide_page_step")
    parse_version = saved.source_version.partition(":")[2]

    def step_key(step):
        identity = (saved.cache_key, parse_version, "recognition_step", step)
        return cache_key(*identity, value["job_id"]) if value.get("job_id") else cache_key(*identity)

    split = receipts.filter_by(cache_key=step_key("split")).scalar()
    bounds = split["bounds"] if split is not None else page_crops(page)
    keys = [step_key(cache_key("crop", box)) for box in bounds]
    crops = {}
    while True:
        if pending := set(keys).difference(crops):
            crops.update({row.cache_key: row.data
                          for row in receipts.with_entities(LibraryArtifact.cache_key, LibraryArtifact.data)
                          .filter(LibraryArtifact.cache_key.in_(pending))})
            if pending.difference(crops):
                return
        expanded = [child for key in keys for child in (
            [step_key(cache_key("crop", box)) for box in crops[key]["bounds"]] if "bounds" in crops[key] else [key])]
        if expanded == keys:
            break
        keys = expanded
    originals = _anchor_regions(merge_crop_regions([region for key in keys for region in crops[key]["regions"]],
                                                  ordered=False), page["page_index"])
    drafts = {region["region_id"]: region for region in originals}
    # The pre-check draft may supply text only for the exact original region. The
    # same PDF citation checks still have to pass before saving it as a translation.
    for region in value["regions"]:
        identity = region.get("region_id")
        if identity in missing and not region["translation"] and identity in drafts and drafts[identity]["text"] == region["text"]:
            region["citation_draft"] = drafts[identity]["translation"]


def find_shared(key: str, *, page=None):
    """A finished page or paper result for the same PDF bytes, from any library, without its owner."""
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact

    with get_db() as db:
        row = db.query(LibraryArtifact).filter(LibraryArtifact.cache_key == key,
                                              LibraryArtifact.kind.in_(("guide_page", "guide_paper", "guide_paper_section"))).order_by(
                                                  LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).first()
        if row is None:
            return None
        value = dict(row.data)
        if page is not None and row.kind == "guide_page":
            value["regions"] = [dict(region) for region in value["regions"]]
            _restore_page_drafts(db, row, value, page)
        return value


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
                                                                  "source_lines", "source_text_extraction", "paragraph_start", "language") if key in region},
                                    **({"label": region["label"]} if region.get("label") else {}),
                                    **({"heading_id": region["heading_id"]} if region.get("heading_id") else {}),
                                    **({"material_region_ids": caption_materials[region["region_id"]]}
                                       if region["region_id"] in caption_materials else {}),
                                    **({"caption_region_id": material_captions[region["region_id"]]}
                                       if region["region_id"] in material_captions else {}),
                                    "formulas": [{"text": region["text"], "bbox": region["bbox"]}]
                                    if region["kind"] == "formula" else []}})
        page_meta.append({**meta_pages.get(index, {"page_index": index}),
                          "extraction": "vision" if all_regions else "blank",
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
            regions.sort(key=lambda region: (not (index == 0 and region["kind"] == "heading"),
                                             region.get("metadata_type") not in metadata_types))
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
    return "\n\n".join(parts)


def _strings(value, *, limit=50, length=500) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return list(dict.fromkeys(item.strip()[:length] for item in value[:limit]
                             if isinstance(item, str) and item.strip())) if isinstance(value, list) else []


def category_candidates(value) -> list[str]:
    """Keep short Chinese labels, including scientific prefixes such as DNA or 3D."""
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


_AUTHOR_ROLE_PHRASES = {
    "co_first": re.compile(r"\b(?:contribute[ds]?\s+equally|equal\s+contributions?|co[- ]first)\b"
                           r"|共同第一作者|同等贡献|同等貢獻|贡献相同|貢獻相同", re.I),
    "corresponding": re.compile(r"(?<![^\W\d_])(?:corresponding\s+authors?|correspondence|to whom.{0,30}(?:address|direct)\w*)\b"
                                r"|通讯作者|通訊作者|通信作者", re.I),
}
_AUTHOR_ROLE_CLAUSES = re.compile(r"(?<!\b[a-z0-9])(?<!\b[0-9]{2})\.(?=\s|$)|[。！!?]", re.I)
_AUTHOR_SYMBOLS = r"[*+†‡§¶‖✉]"
_AUTHOR_MARK = rf"(?:{_AUTHOR_SYMBOLS}|[0-9]{{1,2}}(?![0-9])|[a-z](?![a-z]))"
_MARK_GROUP = re.compile(r"\^\{([^{}]+)\}|<sup>([^<]+)</sup>", re.I)
_MARK_TOKENS = re.compile(_AUTHOR_MARK, re.I)
_MARK_SUFFIX = re.compile(rf"(?:[ \t]*,?[ \t]*{_AUTHOR_SYMBOLS}|\^\s*{_AUTHOR_MARK}|[ \t]*[0-9]{{1,2}}(?![0-9]))"
                          rf"(?:\s*,\s*{_AUTHOR_SYMBOLS}|{_AUTHOR_SYMBOLS})*", re.I)
_MARK_LEGEND = re.compile(rf"^\s*(?:\^\{{\s*({_AUTHOR_MARK})\s*\}}|({_AUTHOR_SYMBOLS})"
                          rf"|({_AUTHOR_MARK})(?=[.)：:])|\(\s*({_AUTHOR_MARK})\s*\))")
_NUMERIC_LEGEND = re.compile(r"^\s*([0-9]{1,2})(?=\s*Corresponding\s+authors?\b)", re.I)
_AUTHOR_NOTE_HEADING = re.compile(r"^\s*(?:Author Contributions|Corresponding Authors)\s*\n", re.I)
_AUTHOR_NOTE_START = re.compile(r"(?m)^[ \t]*(?=[*∗✉][ \t]*\n[ \t]*Correspondence\b)", re.I)
_CORRESPONDING_HEADING = re.compile(r"(?mi)^\s*Corresponding Authors\s*$")
_AUTHOR_SECTION_END = re.compile(r"(?mi)^\s*(?:Authors?|Present Address(?:es)?|Author Contributions|Funding|Notes)\s*$")
_EMAIL_ADDRESS = re.compile(r"[^\s<>()@,;:]+@[^\s<>()@,;:]+\.[\w-]+")
_EMAIL_NOTE = re.compile(r"^\s*(?:\*\s*)?e-?mail\s*:", re.I)


def _author_name_pattern(name):
    parts = re.findall(r"[^\W\d_]+", normalize("NFKC", name).casefold())
    text = r"[\W_]*".join(re.escape(part) for part in parts)
    if len(parts) == 1 and re.fullmatch(r"[\u3400-\u9fff]+", parts[0]):
        return re.compile(text)
    return re.compile(rf"(?<![^\W\d_]){text}(?![^\W\d_])") if text else re.compile(r"(?!)")


def _normalize_author_note(text):
    return normalize("NFKC", text).replace("∗", "*").replace("−", "-")


def _author_role_clauses(text, name):
    for sentence in _AUTHOR_ROLE_CLAUSES.split(text):
        parts = re.split(r"[;；]", sentence)
        # A semicolon can separate names in one explicitly labelled author list.
        heading = re.search(r"\bCorresponding authors?\s*[:：]", parts[0], re.I)
        for index, part in enumerate(parts):
            if index and heading and name.fullmatch(_normalize_author_note(part).strip(" \t\r\n().").casefold()):
                yield sentence
            else:
                yield part


def _author_byline_marks(text, name):
    text = _normalize_author_note(text).casefold()
    marks = set()
    for match in name.finditer(text):
        tail = text[match.end():]
        if group := _MARK_GROUP.match(tail.lstrip()):
            marks.update(token.group() for token in _MARK_TOKENS.finditer(group[1] or group[2]))
            tail = tail.lstrip()[group.end():]
        if printed := _MARK_SUFFIX.match(tail):
            marks.update(_MARK_TOKENS.findall(printed.group()))
    return marks


def _correspondence_sections(regions):
    headings = [region for region in regions.values()
                if region["kind"] == "heading" and region.get("bbox_source") != "page"]
    sections = {}
    for key, region in regions.items():
        if region.get("metadata_type") != "correspondence" or region.get("bbox_source") == "page":
            continue
        left, top, right, _ = region["bbox"]
        heading = max((item for item in headings if item["page_index"] == key[0]
                       and item["bbox"][3] <= top and left < item["bbox"][2] and item["bbox"][0] < right),
                      key=lambda item: item["bbox"][3], default=None)
        if heading and _CORRESPONDING_HEADING.fullmatch(heading["text"]):
            sections[key] = heading
    return sections


def _author_note_text(region, role):
    native = "\n".join(line["text"] for line in region.get("source_lines", []) if line.get("text"))
    normalized = _normalize_author_note(native)
    # A text layer can omit a printed symbol, as on a separately placed footnote mark.
    printed = _AUTHOR_NOTE_HEADING.sub("", normalized)
    recognized = _AUTHOR_NOTE_HEADING.sub("", _normalize_author_note(region["text"]))
    lost_mark = _MARK_LEGEND.match(recognized) and not _MARK_LEGEND.match(printed)
    if native and _AUTHOR_ROLE_PHRASES[role].search(normalized) and not lost_mark:
        return native
    return region["text"]


def _linked_author_roles(author, regions, byline, correspondence_sections):
    """Recover an explicit role linked to the author in the recognized PDF."""
    name = _author_name_pattern(author["name"])
    byline_marks = _author_byline_marks(byline, name)
    if len(list(name.finditer(_normalize_author_note(byline).casefold()))) != 1:
        return {}
    supported = {}
    for (page_index, region_id), region in regions.items():
        kind = region.get("metadata_type") or _metadata_type(region, region["text"], region["bbox"])
        for role, expected in (("co_first", "contribution"), ("corresponding", "correspondence")):
            if kind != expected or role in supported:
                continue
            if role == "corresponding" and "*" in byline_marks:
                section = correspondence_sections.get((page_index, region_id))
                contact = _normalize_author_note(region["text"]).casefold()
                if section and name.match(contact) and _EMAIL_ADDRESS.search(contact):
                    supported[role] = [
                        {"page_index": page_index, "region_id": section["region_id"], "text": section["text"], "role": role},
                        {"page_index": page_index, "region_id": region_id, "text": region["text"][:2000], "role": role},
                    ]
                    continue
            if role == "corresponding" and "*" in byline_marks and (heading := _CORRESPONDING_HEADING.search(region["text"])):
                contacts = _AUTHOR_SECTION_END.split(region["text"][heading.end():], maxsplit=1)[0]
                for line in re.finditer(r"[^\n]+", contacts):
                    if name.match(_normalize_author_note(line[0]).lstrip().casefold()):
                        text = region["text"][heading.start():heading.end() + line.end()]
                        if len(text) <= 2000:
                            supported[role] = [{"page_index": page_index, "region_id": region_id, "text": text.strip(), "role": role}]
                        break
                if role in supported:
                    continue
            for text in _author_role_clauses(_author_note_text(region, role), name):
                if start := _AUTHOR_NOTE_START.search(text):
                    text = text[start.start():]
                clause = _normalize_author_note(text)
                phrase = _AUTHOR_ROLE_PHRASES[role].search(clause)
                if not phrase or re.search(r"\b(?:not|never|neither)\b", clause[:phrase.start()], re.I):
                    continue
                statement = _AUTHOR_NOTE_HEADING.sub("", clause)
                marked = _MARK_LEGEND.match(statement) or (_NUMERIC_LEGEND.match(statement) if role == "corresponding" else None)
                legend = {mark.casefold() for mark in marked.groups() if mark} if marked else set()
                label = _normalize_author_note(region.get("label") or "").casefold()
                if not legend and _MARK_TOKENS.fullmatch(label):
                    legend.add(label)
                if legend & byline_marks or name.search(clause.casefold()):
                    supported[role] = [{"page_index": page_index, "region_id": region_id,
                                        "text": text.strip()[:2000], "role": role}]
                    break
    return supported


def evidence_roles(author: dict, regions: dict, byline: str) -> dict[str, bool]:
    """Bind a claimed role to an explicit name, or a printed mark and its role legend."""
    name = _author_name_pattern(author["name"])
    byline_marks = _author_byline_marks(byline, name)
    supported = {role: False for role in _AUTHOR_ROLE_PHRASES}
    for evidence in _evidence(author.get("evidence")):
        region = regions.get((evidence["page_index"], evidence["region_id"]), {})
        text = _normalize_author_note(evidence["text"])
        kind = region.get("metadata_type")
        claimed_correspondence = author.get("corresponding") is True and evidence.get("role") in (None, "corresponding")
        if kind == "authors":
            if claimed_correspondence and "✉" in _author_byline_marks(text, name):
                supported["corresponding"] = True
            continue
        if (kind == "correspondence" and claimed_correspondence and "✉" in byline_marks and text.lstrip().startswith("✉")
                and str(author.get("email") or "").casefold() in _EMAIL_ADDRESS.findall(text.casefold())):
            supported["corresponding"] = True
        if (kind == "correspondence" and claimed_correspondence and "*" in byline_marks and _normalize_author_note(byline).count("*") == 1
                and _EMAIL_NOTE.match(text) and isinstance(author.get("email"), str)):
            email = author["email"].strip().casefold()
            contacts = {addr for r in regions.values() if r.get("metadata_type") == "correspondence"
                        for addr in _EMAIL_ADDRESS.findall(r["text"].casefold())}
            star_used_for_contribution = any(r.get("metadata_type") == "contribution"
                                             and r["text"].lstrip().startswith("*") for r in regions.values())
            if contacts == {email} and email in _EMAIL_ADDRESS.findall(text.casefold()) and not star_used_for_contribution:
                supported["corresponding"] = True
        for clause in _author_role_clauses(text, name):
            legend = {token.casefold() for match in _MARK_LEGEND.finditer(clause) for token in match.groups() if token}
            for role, phrase in _AUTHOR_ROLE_PHRASES.items():
                expected = "contribution" if role == "co_first" else "correspondence"
                match = phrase.search(clause)
                if (evidence.get("role") in (None, role) and match
                        and not re.search(r"\b(?:not|never|neither)\b", clause[:match.start()], re.I)
                        and (name.search(clause.casefold()) or author.get(role) is True
                             and kind == expected and not legend.isdisjoint(byline_marks))):
                    supported[role] = True
    return supported


def paper_guide_sections(value) -> list[dict]:
    sections, seen_titles, seen_content = [], set(), set()
    for section in value if isinstance(value, list) else []:
        if isinstance(section, dict) and isinstance(section.get("content"), str) and section["content"].strip():
            title, content = str(section.get("title") or "").strip()[:40], section["content"].strip()[:4000]
            identity = re.sub(r"\s+", "", content)
            if title in seen_titles or identity in seen_content:
                continue
            seen_titles.add(title)
            seen_content.add(identity)
            sections.append({"title": title, "content": content})
    return sections[:8]


def paper_record(value: dict, *, pages: dict[int, dict] | None = None) -> dict:
    """Model output → bib fields, guide sections and keywords in both languages."""
    regions = {(index, region["region_id"]): region
               for index, page in (pages or {}).items() for region in _anchor_regions(page["regions"], index)}
    author_rows = [author for author in value.get("authors") or []
                   if isinstance(author, dict) and isinstance(author.get("name"), str) and author["name"].strip()]
    byline_pages = {}
    for (page_index, _), region in regions.items():
        if region.get("metadata_type") == "authors":
            byline_pages.setdefault(page_index, []).append(region["text"])
    names = [_author_name_pattern(author["name"]) for author in author_rows]
    candidates = ("\n".join(byline_pages[page_index]) for page_index in sorted(byline_pages))
    # Author directories and ORCID lists can repeat entries later in the article.
    def coverage(text):
        normalized = _normalize_author_note(text).casefold()
        return sum(bool(name.search(normalized)) for name in names)

    byline = max(candidates, key=coverage, default="")
    correspondence_sections = _correspondence_sections(regions)
    def checked_evidence(entries):
        entries = _evidence(entries)
        if pages is None:
            return entries
        return [entry for entry in entries if entry["text"] in regions.get((entry["page_index"], entry["region_id"]), {}).get("text", "")]

    bib = normalize_type_and_month({
        key: value.get(key) for key in ("item_type", "article_type", "title", "title_translation", "venue", "venue_short",
                                       "year", "month", "volume", "issue", "pages", "doi", "abstract",
                                       "language", "summary")
    })
    printed_types = [article_type for region in (pages or {}).get(0, {}).get("regions", [])
                     if region.get("kind") in {"header", "heading", "metadata"}
                     for line in region.get("text", "").splitlines()
                     if (article_type := normalize_article_type(line)) and article_type != "other"]
    if printed_types:
        bib["article_type"] = printed_types[0]
    authors = []
    for author in author_rows:
        author = {**author, "evidence": checked_evidence(author.get("evidence"))}
        roles = evidence_roles(author, regions, byline)
        for role, entries in _linked_author_roles(author, regions, byline, correspondence_sections).items():
            roles[role] = True
            author["evidence"] = [*entries, *(entry for entry in author["evidence"] if entry not in entries)]
        item = {"name": author["name"].strip()[:500], "affiliation": _strings(author.get("affiliation")),
                **roles}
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
    for author in authors:
        author["affiliation"] = author_affiliations(author, bib)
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
    result = {"bib": {key: item for key, item in bib.items() if item not in (None, "", [])},
              "guide": paper_guide_sections(value.get("guide"))}
    if isinstance(value.get("categories"), list):
        result["bib"]["categories"] = category_candidates(value["categories"])
        evidence = {}
        entries = value.get("category_evidence")
        for item in entries[:12] if isinstance(entries, list) else []:
            if not isinstance(item, dict) or item.get("label") not in result["bib"]["categories"]:
                continue
            for entry in _evidence([item]):
                region = regions.get((entry["page_index"], entry["region_id"]))
                if pages is not None and (not region or entry["text"] not in region.get("text", "")):
                    matches = [candidate for (page, _), candidate in regions.items()
                               if page == entry["page_index"] and entry["text"] in candidate.get("text", "")
                               and candidate.get("role") != "metadata" and candidate["kind"] not in {"reference", "footnote"}]
                    region = matches[0] if len(matches) == 1 else None
                    if region:
                        entry = {**entry, "region_id": region["region_id"]}
                if region and region.get("role") != "metadata" and region["kind"] not in {"reference", "footnote"}:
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
