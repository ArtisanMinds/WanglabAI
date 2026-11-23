"""Resolve discrepancies in a page's author information before paper synthesis."""
import asyncio
import json
import re
from itertools import groupby

import pymupdf

from open_webui.utils.library import bibliography
from open_webui.utils.library.model_gateway import json_response
from open_webui.utils.library.paragraphs import join_lines

EMAIL = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
AFFILIATION_MARKS = re.compile(r"\^\{[^{}]*\}|\^[a-z](?:,[a-z])*(?![a-z])|\^\d+(?:,\d+)*"
                               r"|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|<sup>[^<]*</sup>", re.I)


def _names(text):
    text = AFFILIATION_MARKS.sub(" ", text)
    return [word for word in re.findall(r"[^\W\d_]+", text.casefold()) if word != "and"]


def _contact_label(text):
    return re.sub(r"[\s|]+", "", EMAIL.sub("@", text)).casefold()


def _native_author_text(page, lines):
    """Preserve raised affiliation glyphs from the region's matched PDF lines."""
    printed = []
    width, height = page.cropbox.width, page.cropbox.height
    for line in lines:
        text = line["text"]
        if box := line.get("bbox"):
            clip = pymupdf.Rect(box[0] * width - .01, box[1] * height - .01,
                                box[2] * width + .01, box[3] * height + .01)
            blocks = page.get_text("dict", clip=clip, flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
            spans = [span for block in blocks for item in block.get("lines", []) for span in item["spans"]]
            if "".join(span["text"] for span in spans).split() == text.split():
                runs = [(raised, "".join(span["text"] for span in run))
                        for raised, run in groupby(spans, lambda span: bool(span["flags"] & 1))]
                text = "".join("^{" + run.strip() + "}" if raised and run.strip() else run
                               for raised, run in runs)
        printed.append(text)
    return join_lines(printed)


def _page_details(path, index, author_lines):
    with pymupdf.open(path) as pdf:
        page = pdf[index]
        notes = [" ".join(block[4].replace("\u200b", "").replace(".\n", ".").split())
                 for block in page.get_text("blocks") if "@" in block[4]]
        first = pdf[0].get_text()
        identifiers = bibliography.find_identifiers(pdf.get_xml_metadata() or "")
        doi = identifiers["doi"] or bibliography.find_identifiers(first, pdf.metadata)["doi"]
        page.set_rotation(0)
        bylines = {i: _native_author_text(page, lines) for i, lines in author_lines.items()}
    return doi, first, notes, bylines


async def resolve(path, index, regions, *, review=None):
    """Return updated regions and whether their text supplied to synthesis changed."""
    from open_webui.utils.library.metadata import title_matches

    author_lines = {}
    contacts = []
    for i, region in enumerate(regions):
        if region.get("byline_source"):
            continue
        if region.get("metadata_type") == "authors" and region.get("bbox_source") == "text_layer":
            lines = region.get("source_lines", [])
            native = join_lines([line["text"] for line in lines])
            if native and _names(native) != _names(region["text"]):
                author_lines[i] = lines
        elif region.get("metadata_type") == "correspondence" and "@" in region["text"]:
            contacts.append(i)
    if not (author_lines or contacts):
        return regions, False

    regions = list(regions)
    changed = False

    def select(i, text, source):
        nonlocal changed
        changed |= text != regions[i]["text"]
        regions[i] = {**regions[i], "text": text, "byline_source": source}

    doi, first, notes, bylines = await asyncio.to_thread(_page_details, path, index, author_lines)
    disputed = {i: native for i, native in bylines.items() if _names(native) != _names(regions[i]["text"])}
    if disputed and doi:
        try:
            record = await bibliography.crossref_lookup(doi)
        except ValueError as error:
            if str(error) != "bibliography_unavailable":
                raise
            record = None
        if record and title_matches(record.get("title"), first):
            published = _names(" ".join(author["name"] for author in record.get("authors", [])))
            for i, native in list(disputed.items()):
                for candidate in (native, regions[i]["text"]):
                    if _names(candidate) == published:
                        select(i, candidate, "crossref")
                        del disputed[i]
                        break

    for i in contacts:
        region = regions[i]
        text = region["text"]
        if region.get("bbox_source") == "text_layer":
            native = join_lines([line["text"] for line in region.get("source_lines", [])])
            if _contact_label(text) == _contact_label(native):
                if EMAIL.findall(text) != EMAIL.findall(native):
                    select(i, native, "pdf")
                continue
        if not notes or any(text in note for note in notes):
            continue
        pattern = EMAIL.pattern.join(map(re.escape, EMAIL.split(text)))
        matches = {match[0] for note in notes for match in re.finditer(pattern, note)}
        if len(matches) == 1:
            select(i, matches.pop(), "pdf")
        elif not set(EMAIL.findall(text)) <= {address for note in notes for address in EMAIL.findall(note)}:
            disputed[i] = "\n".join(notes)

    if disputed and review:
        choices = {regions[i]["region_id"]: {"vision": regions[i]["text"], "pdf": native}
                   for i, native in disputed.items()}
        result = await review(choices)
        for i in disputed:
            text = result.get(regions[i]["region_id"])
            if not isinstance(text, str) or not text.strip():
                raise ValueError("invalid_model_result")
            select(i, text.strip(), "vision_review")
    return regions, changed


async def review_page(path, index, choices, model_id, complete):
    from open_webui.utils.library.layout import vision_crop

    crop = await asyncio.to_thread(vision_crop, path, index, [0, 0, 1, 1])
    receipt = await complete(model_id,
        "Read the printed byline or correspondence in the image. For each disputed region, return its full "
        "printed text with names, affiliation marks and emails in order. Return a single JSON object. "
        "Copy each input region ID as a key and put the printed text directly in its string value.",
        json.dumps(choices, ensure_ascii=False), images=[crop["image"]])
    return json_response(receipt["text"])
