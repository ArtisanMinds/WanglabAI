"""Resolve discrepancies in a page's author information before paper synthesis."""
import asyncio
import json
import re

import pymupdf

from open_webui.utils.library import bibliography
from open_webui.utils.library.citation_style import printed_citation_line, printed_superscript_lines
from open_webui.utils.library.model_gateway import json_response
from open_webui.utils.library.paragraphs import join_lines

EMAIL = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")


def _names(text):
    text = re.sub(r"\^\{[^{}]*\}|</?sup>", " ", text, flags=re.I)
    return [word for word in re.findall(r"[^\W\d_]+", text.casefold()) if word != "and"]


def _page_details(path, index):
    with pymupdf.open(path) as pdf:
        page = pdf[index]
        notes = [" ".join(block[4].replace("\u200b", "").replace(".\n", ".").split())
                 for block in page.get_text("blocks") if "@" in block[4]]
        first = pdf[0].get_text()
        identifiers = bibliography.find_identifiers(pdf.get_xml_metadata() or "")
        doi = identifiers["doi"] or bibliography.find_identifiers(first, pdf.metadata)["doi"]
    return doi, first, notes


async def resolve(path, index, regions, *, review=None):
    """Return updated regions and whether their text supplied to synthesis changed."""
    from open_webui.utils.library.metadata import title_matches

    disputed = {}
    contacts = []
    for i, region in enumerate(regions):
        if region.get("byline_source"):
            continue
        if region.get("metadata_type") == "authors" and region.get("bbox_source") == "text_layer":
            native = join_lines([line["text"] for line in region.get("source_lines", [])])
            if native and _names(native) != _names(region["text"]):
                disputed[i] = native
        elif region.get("metadata_type") == "correspondence" and "@" in region["text"]:
            contacts.append(i)
    if not (disputed or contacts):
        return regions, False

    regions = list(regions)
    changed = False

    def select(i, text, source):
        nonlocal changed
        changed |= text != regions[i]["text"]
        regions[i] = {**regions[i], "text": text, "byline_source": source}

    doi, first, notes = await asyncio.to_thread(_page_details, path, index)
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
                        if candidate == native:
                            printed = await asyncio.to_thread(printed_superscript_lines, path, index)
                            candidate = join_lines([printed_citation_line(line, printed)
                                                    for line in regions[i]["source_lines"]])
                        select(i, candidate, "crossref")
                        del disputed[i]
                        break

    for i in contacts:
        text = regions[i]["text"]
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
        "printed text with names, affiliation marks and emails in order. Return a JSON object keyed by region ID.",
        json.dumps(choices, ensure_ascii=False), images=[crop["image"]])
    return json_response(receipt["text"])
