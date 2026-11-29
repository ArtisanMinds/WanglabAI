"""Reference cards: abstracts for a paper's bibliography, fetched once and cached with the paper.

The reference entries come from AI 导读 or the printed bibliography. Abstracts are not printed in the paper, so code
asks free, keyless public indexes, most authoritative first, and only for entries still missing one:

1. Crossref by DOI (the publisher's deposited abstract), batched with ORed DOI filters.
2. OpenAlex by DOI, 50 per request.
3. Semantic Scholar's batch endpoint by DOI, arXiv ID or PMID (one request a second without a key).
4. arXiv by arXiv ID and PubMed efetch by PMID, including IDs the indexes above reported.
5. Entries without a DOI are found by title on OpenAlex, else by Crossref's match of the printed
   entry, and accepted only when the normalized title, the year (±1) and the first author's family
   name agree. Such a match also supplies the missing DOI/PMID, and steps 1-4 run again for those
   entries; Semantic Scholar's title match is the last resort for entries still without any ID.

Printed articles without titles are matched by author, journal, year, volume and first page.
OpenAIRE can supply a repository abstract for a verified DOI and title.

A source that rate limits is paused for as long as it asks (OpenAlex pauses anonymous search under
load), so a run falls through to the next source instead of hammering it.

Each abstract keeps its source. An entry that is still missing one gets ``abstract_retry_at``:
soon after a network failure, then a day, a week and a month after every source answered without
one. Values already on an entry are never replaced. Nothing is sent but the entry's own
identifiers, title or printed citation, plus the admin's OpenAlex or Semantic Scholar key to that
index only (``reference_sources``). The reader can also verify abstracts from an additional online
source with its authorized Library model.
"""
from __future__ import annotations

import asyncio
import contextvars
import html
import re
import time


def from_document(document):
    from open_webui.utils.library import storage

    return [{**item, **({"doi": doi} if (doi := printed_reference_doi(item)) else {})}
            for item in printed_references(str(storage.get_document_path(document)), document.sha256)]


def bibliography_indices(items: list[dict], native: tuple[dict, ...] = ()) -> range:
    """Find a numbered tail from a previous article that precedes the paper's own bibliography."""
    all_items = range(len(items))
    boundary = next((index for index, item in enumerate(items) if item.get("number") == 1), len(items))
    if not boundary:
        return all_items
    prefix = items[:boundary]
    numbers = [item.get("number") for item in prefix]
    pages = [item.get("page_index") for item in prefix]
    if (not prefix or any(type(number) is not int or number < 2 for number in numbers)
            or any(type(page) is not int or page < 0 for page in pages)
            or any(item.get("edited") or item.get("manually_edited") for item in prefix)):
        return all_items
    distinct = list(dict.fromkeys(numbers))
    if (len(distinct) < 2 or numbers != sorted(numbers) or pages != sorted(pages)
            or distinct != list(range(distinct[0], distinct[-1] + 1))):
        return all_items
    if len(native) >= 3 and native[0]["number"] == 1:
        # The publisher's headed, sequential bibliography identifies its opening page.
        start_page = native[0]["page_index"]
        suffix_starts_here = boundary == len(items) or items[boundary].get("page_index") == start_page
        if pages[-1] < start_page and suffix_starts_here and distinct[-1] <= native[-1]["number"]:
            return range(boundary, len(items))
        return all_items
    suffix = items[boundary:]
    if (len(suffix) >= distinct[-1] and suffix[0].get("page_index") is not None
            and type(suffix[0]["page_index"]) is int and pages[-1] < suffix[0]["page_index"]
            and all(item.get("number") == number for number, item in enumerate(suffix, 1))):
        return range(boundary, len(items))
    return all_items


def reference_rows(db, paper, document):
    """Return the artifact, all its rows and the original indices for the paper's citations."""
    from open_webui.utils.library.service import current_artifact
    from open_webui.utils.library import storage

    guide = current_artifact(db, paper.id, paper.user_id, document, "references")
    items = list((guide.data or {}).get("items", [])) if guide else []
    # A list that already starts at 1 or uses author/year needs no native extraction here.
    if items:
        native = ()
        if type(items[0].get("number")) is int and items[0]["number"] > 1:
            native = printed_references(str(storage.get_document_path(document)), document.sha256)
        indices = bibliography_indices(items, native)
        if indices:
            return guide, items, indices
    printed = current_artifact(db, paper.id, paper.user_id, document, "printed_references")
    items = list((printed.data or {}).get("items", [])) if printed else from_document(document)
    return printed, items, range(len(items))


def visible_items(db, paper, document) -> dict[int, dict]:
    _, items, indices = reference_rows(db, paper, document)
    return {index: items[index] for index in indices}


class RateLimiter:
    """Limit reference lookups per user within this worker."""

    def __init__(self, interval: float):
        self.interval = interval
        self._last: dict[str, float] = {}

    def acquire(self, key: str) -> float:
        now = time.monotonic()
        if key in self._last:
            wait = self._last[key] + self.interval - now
            if wait > 0:
                return wait
        if len(self._last) > 10_000:
            self._last = {k: t for k, t in self._last.items() if now - t < self.interval}
        self._last[key] = now
        return 0.0
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

import httpx

from open_webui.utils.library import bibliography

CROSSREF = "https://api.crossref.org/works"
OPENALEX = "https://api.openalex.org/works"
SEMANTIC_SCHOLAR = "https://api.semanticscholar.org/graph/v1/paper/batch"
SEMANTIC_SCHOLAR_MATCH = "https://api.semanticscholar.org/graph/v1/paper/search/match"
ARXIV = "https://export.arxiv.org/api/query"
PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
OPENALEX_FIELDS = "id,doi,title,publication_year,authorships,abstract_inverted_index,cited_by_count,ids,type"
BATCH = {"crossref": 20, "openalex": 50, "semanticscholar": 100, "arxiv": 50, "pubmed": 100}
MAX_TITLE_SEARCHES = 120
MAX_TITLE_MATCHES = 10  # Semantic Scholar's last-resort title match, one a second
CONCURRENCY = 3
S2_INTERVAL = 1.05
TIMEOUT = httpx.Timeout(10, connect=4)
SLOW_TIMEOUT = httpx.Timeout(25, connect=4)  # arXiv's export API often takes 10 s or more
CACHE_TTL = 24 * 60 * 60
MISS_TTL = 60 * 60  # entries checked before retry markers existed
RETRY_SOON = 30 * 60  # a source was unreachable or kept rate limiting
RETRY_LATER = (24 * 60 * 60, 7 * 24 * 60 * 60, 30 * 24 * 60 * 60)  # every source answered without one
FOUND = ("title", "abstract", "abstract_source", "abstract_url", "doi", "doi_source", "pmid", "arxiv_id", "year", "openalex_id", "cited_by_count")
MARKERS = ("locator_checked_at", "abstract_checked_at", "abstract_retry_at", "abstract_attempts")
AI_MARKERS = ("abstract_ai_retry_at", "abstract_web_checked_at")
# Records that carry a work's title but describe something else (e.g. a review of the cited book).
NOT_THE_WORK = {"book-review", "peer-review", "erratum", "retraction", "paratext", "editorial", "letter"}
REVIEW_DOIS = ("10.5860/choice.",)  # Choice Reviews, indexed under the reviewed book's title and authors
_PMID = re.compile(r"\bPMID\s*:?\s*(\d{1,9})\b", re.I)
_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_s2_next = 0.0
_paused: dict[str, float] = {}  # source -> monotonic time its rate limit ends
_keys: contextvars.ContextVar[dict] = contextvars.ContextVar("library_reference_keys", default={})

_SECTION = re.compile(r"^\s*(?:\u25a0\s*)?(?:references(?: and notes)?|bibliography|参考文献)\s*$", re.I)
_RAISED_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_RAISE = str.maketrans("0123456789", _RAISED_DIGITS)
_ENTRY = re.compile(rf"^\s*(?P<label>\[\s*\d{{1,4}}\s*\]|\(\s*\d{{1,4}}\s*\)|\d{{1,4}}\s*\.(?!\d)"
                    rf"|(?P<raised>[{_RAISED_DIGITS}]{{1,4}}))\s*(?P<text>.*)$")
_END_SECTION = re.compile(
    r"^\s*(?:acknowledg(?:e)?ments?|author contributions?|competing interests?|"
    r"additional information|supplementary materials?|supporting online material|"
    r"publisher[’']?s note|extended data|open access)\b", re.I)
_BIOGRAPHY = re.compile(
    r"^[^\n]{2,100}?\s+(?:\([^()\n]*IEEE\)\s+)?re-?\s*ceived (?:his|her|the)\s+"
    r"(?:[BM]\s*\.\s*[A-Z]|Ph\s*\.\s*D|bachelor|master)", re.I)
_PAGE_FURNITURE = re.compile(r"\b(?:Page\s+)?\d+\s+of\s+\d+\b|\bDownloaded from\b|^Authorized licensed use\b"
                             r"|^Published under an exclusive license by\b"
                             r"|\(\d{4}\)\s+\d+\s*:\s*\d+\s*[-–—−]\s*\d+\s*$", re.I)


def is_reference_heading(text):
    return _SECTION.fullmatch(text) is not None


def _entry_number(match):
    return int(unicodedata.normalize("NFKC", match["label"].strip("[](). \t")))


def _entry_style(match):
    return "raised" if match["raised"] else match["label"].strip()[-1]


def _printed_reference_line(line):
    spans = line["spans"]
    texts = [span["text"] for span in spans]
    # The PDF may attach a separately printed, raised number to the first author's initial.
    if len(spans) > 1 and re.fullmatch(r"[0-9]{1,4}", texts[0].strip()):
        marker, prose = spans[:2]
        if (marker["size"] < .88 * prose["size"]
                and marker["origin"][1] < prose["origin"][1] - .12 * prose["size"]):
            texts[0] = texts[0].translate(_RAISE)
    return "".join(texts)


def _numbered_run(blocks, expected, style):
    for block in blocks:
        for line in block["lines"]:
            if is_reference_heading(line) and not expected:
                expected = 1
            match = _ENTRY.fullmatch(line)
            if expected and match and _entry_number(match) == expected and _entry_style(match) == (style or _entry_style(match)):
                style = _entry_style(match)
                expected += 1
    return expected


def printed_reference_doi(item):
    return item.get("doi") or bibliography.find_identifiers(item["text"])["doi"]


@lru_cache(maxsize=48)
def printed_references(path: str, sha256: str) -> tuple[dict, ...]:
    """Read an explicitly headed and sequential numbered bibliography from the native text layer."""
    import pymupdf

    from open_webui.utils.library.layout import reading_order
    from open_webui.utils.library.paragraphs import join_lines

    entries = []
    page_dois = defaultdict(set)
    current = None
    in_section = False
    style = None

    def finish_entries():
        for entry in entries:
            page = entry["page_index"]
            possible = page_dois[page] | page_dois[page + 1]
            if possible:
                key = _reference_key(entry["text"])
                matches = {doi for doi in possible if _reference_key(doi) in key}
                if len(matches) == 1:
                    entry["doi"] = matches.pop()
        return tuple(entries)

    try:
        with pymupdf.open(path) as document:
            for page in document:
                blocks = []
                for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
                    lines = [_printed_reference_line(line) for line in block.get("lines", []) if line["dir"][0] > .99]
                    if not lines:
                        continue
                    # Running heads and page numbers cannot extend a reference across pages.
                    bbox = [value / (page.rect.height if i % 2 else page.rect.width) for i, value in enumerate(block["bbox"])]
                    text = "\n".join(lines)
                    if (bbox[3] < .04 or bbox[1] > .94 or (bbox[1] < .09 or bbox[1] > .87)
                            and (bbox[2] - bbox[0] > .65 or re.fullmatch(r"\s*\d+(?:\s+\d+)*\s*", text)
                                 or _PAGE_FURNITURE.search(text))) and not any(
                            is_reference_heading(line) or _ENTRY.fullmatch(line) for line in lines):
                        continue
                    blocks.append({"bbox": bbox, "lines": lines})
                # Choose geometric order when the numbered sequence confirms the PDF stream reverses the columns.
                if in_section or any(is_reference_heading(line) for block in blocks for line in block["lines"]):
                    ordered = reading_order(blocks, separate_footers=False)
                    expected = len(entries) + 1 if in_section else 0
                    native_run = _numbered_run(blocks, expected, style)
                    ordered_run = _numbered_run(ordered, expected, style)
                    if ordered_run > native_run:
                        blocks = ordered
                    if not in_section and max(native_run, ordered_run) < 2:
                        continue
                    for link in page.get_links():
                        uri = link.get("uri", "")
                        if re.match(r"^https?://(?:dx\.)?doi\.org/", uri, re.I):
                            doi = bibliography.clean_doi(re.split(r"[?#]", uri, maxsplit=1)[0])
                            if doi:
                                page_dois[page.number].add(doi)
                for block in blocks:
                    if entries and _BIOGRAPHY.match(" ".join(block["lines"])):
                        return finish_entries()
                    for line in block["lines"]:
                        line = line.strip()
                        if is_reference_heading(line):
                            if entries:
                                return finish_entries()
                            in_section = True
                            continue
                        if not in_section:
                            continue
                        if _END_SECTION.match(line) and entries:
                            return finish_entries()
                        match = _ENTRY.fullmatch(line)
                        if match and _entry_number(match) == len(entries) + 1 and _entry_style(match) == (style or _entry_style(match)):
                            style = _entry_style(match)
                            current = {"label": re.sub(r"\s+", "", match["label"]), "number": _entry_number(match),
                                       "page_index": page.number, "text": match["text"].strip()}
                            entries.append(current)
                            continue
                        if (current is not None and line and not _PAGE_FURNITURE.search(line)
                                and not re.match(r"^Nature Biomedical Engineering\s*\|", line, re.I)
                                and len(current["text"]) < 2000):
                            current["text"] = join_lines([current["text"], line])
    except (OSError, RuntimeError, ValueError):
        return ()
    return finish_entries()


@lru_cache(maxsize=48)
def printed_bibliography_presence(path: str, sha256: str) -> bool | None:
    """Distinguish a missing extraction from a readable source without bibliography evidence."""
    import pymupdf

    from open_webui.utils.library.citation_style import citation_styles

    try:
        with pymupdf.open(path) as document:
            readable = bool(len(document))
            for page in document:
                lines = page.get_text().splitlines()
                if any(is_reference_heading(line) for line in lines):
                    return True
                if not re.search(r"[^\W\d_]{3,}", " ".join(lines), re.UNICODE):
                    readable = False
    except (OSError, RuntimeError, ValueError):
        return None
    return False if readable and not citation_styles(path, sha256) else None


@dataclass(eq=False)
class _Ref:
    item: dict
    doi: str | None = None
    arxiv: str | None = None
    pmid: str | None = None
    found: dict = field(default_factory=dict)
    asked: set = field(default_factory=set)
    failed: bool = False

    def __post_init__(self):
        item = self.item
        printed = bibliography.find_identifiers(" ".join(str(item.get(key) or "") for key in ("text", "venue")))
        self.doi = bibliography.clean_doi(item.get("doi")) or printed["doi"]
        self.arxiv = bibliography.clean_arxiv(item.get("arxiv_id")) or printed["arxiv_id"]
        if not self.arxiv and self.doi and self.doi.startswith("10.48550/arxiv."):
            self.arxiv = bibliography.clean_arxiv(self.doi.split("arxiv.", 1)[1])
        pmid = re.fullmatch(r"\d{1,9}", str(item.get("pmid") or "")) or _PMID.search(str(item.get("text") or ""))
        self.pmid = pmid.group(pmid.re.groups) if pmid else None
        # Identifiers printed in the entry but missing from its parsed fields are kept too.
        for key, value in (("doi", self.doi), ("arxiv_id", self.arxiv), ("pmid", self.pmid)):
            if value and not item.get(key):
                self.found.setdefault(key, value)
        if self.doi and not item.get("doi"):
            self.found.setdefault("doi_source", "printed")

    @property
    def done(self) -> bool:
        return bool(self.found.get("abstract"))

    def add(self, source: str, abstract=None, **ids):
        """Record what a source returned; the first abstract and the first value of each id win."""
        abstract = clean_abstract(abstract)
        if abstract and not self.done:
            self.found.update(abstract=abstract, abstract_source=source)
        for key, value in ids.items():
            if value in (None, "") or self.found.get(key) or self.item.get(key) or \
                    (key == "doi" and str(value).startswith(REVIEW_DOIS)):
                continue
            self.found[key] = value
            if key == "doi" and not self.doi:
                self.doi, self.found["doi_source"] = value, source
            elif key == "pmid":
                self.pmid = self.pmid or value
            elif key == "arxiv_id":
                self.arxiv = self.arxiv or value


def clean_abstract(value) -> str:
    """Plain text from JATS/HTML markup; a heading word or a placeholder line is not an abstract."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<(jats:)?title>.*?</(jats:)?title>", " ", value, flags=re.S | re.I)
    value = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</(jats:)?p>", "\n\n", value, flags=re.I)))
    value = "\n\n".join(" ".join(part.split()) for part in re.split(r"\n\s*\n", value) if part.strip())
    value = re.sub(r"^(abstract|summary)\s*[:.]?\s+", "", value, flags=re.I)
    return value[:12000] if len(value.split()) >= 8 else ""


def _abstract(inverted: dict | None) -> str:
    if not isinstance(inverted, dict):
        return ""
    words = sorted((position, word) for word, positions in inverted.items() if isinstance(word, str) and isinstance(positions, list)
                   for position in positions if isinstance(position, int) and not isinstance(position, bool) and position >= 0)
    return " ".join(word for _, word in words)


def normalize_title(value) -> str:
    value = unicodedata.normalize("NFKD", html.unescape(re.sub(r"<[^>]+>", "", str(value or ""))))
    value = "".join(char for char in value if not unicodedata.combining(char)).casefold()
    return " ".join(re.findall(r"[^\W_]+", value))


def _reference_key(text):
    return normalize_title(text).replace(" ", "")


def reconcile_printed_numbers(items: list[dict], native: tuple[dict, ...]) -> list[dict]:
    """Reconcile numbered entries against the original bibliography."""
    if not native:
        return items

    def entry_text(item):
        text = " ".join(item["text"].split())
        match = _ENTRY.fullmatch(text)
        return match["text"] if match and _entry_number(match) == item["number"] else text

    def close(left, right):
        return left == right or (min(len(left), len(right)) >= 40
                                 and SequenceMatcher(None, left, right, autojunk=False).ratio() >= .97)

    printed = {item["number"]: item for item in native}
    counts = Counter(item["number"] for item in items)
    result = []
    for item in items:
        number = item["number"]
        if number not in printed or item.get("edited") or item.get("manually_edited"):
            result.append(item)
            continue
        original = printed[number]
        text = _reference_key(entry_text(item))
        if (counts[number] == 1 and counts[number + 1] == 0 and number + 1 in printed
                and text and text != _reference_key(original["text"])):
            next_item = printed[number + 1]
            if item["page_index"] == original["page_index"] == next_item["page_index"] and text == _reference_key(next_item["text"]):
                label = _ENTRY.fullmatch(" ".join(item["text"].split()))
                item = {**item, "number": number + 1, "label": next_item["label"],
                        "text": next_item["text"] if label else item["text"]}
                counts[number + 1] += 1
        result.append(item)

    groups = defaultdict(list)
    for index, item in enumerate(result):
        if not item.get("edited") and not item.get("manually_edited"):
            groups[item["number"]].append(index)

    removed = set()
    for number, original in printed.items():
        page = original["page_index"]
        source = _reference_key(original["text"])
        indices = groups[number]
        heads = [(i, _reference_key(entry_text(result[i]))) for i in indices if result[i]["page_index"] == page]
        heads = [(i, text) for i, text in heads if len(text) >= 40 and close(text, source[:len(text)])]
        if len(heads) != 1:
            continue
        index, head = heads[0]
        first = result[index]
        raised = original["label"][0] in _RAISED_DIGITS
        for tail_index in (*indices, *groups[None]):
            tail = result[tail_index]
            if tail_index == index or tail_index in removed or tail["page_index"] not in (page, page + 1):
                continue
            fragment = entry_text(tail)
            if (tail["page_index"] == page and len(fragment) == 1 and fragment.isalpha()
                    and close(head, source) and not any(tail.get(key) for key in ("title", "authors", "doi"))):
                removed.add(tail_index)
                continue
            suffix = _reference_key(fragment)
            if len(suffix) < 35 or not close(suffix, source[-len(suffix):]):
                continue
            label = _ENTRY.fullmatch(tail["text"])
            # A continuation may start with the publication year. Require the exact printed join
            # before accepting a fragment that also looks like a numbered entry.
            if label and not (tail["page_index"] == page + 1 and re.fullmatch(r"(?:19|20)\d{2}\.", label["label"])
                              and head + suffix == source):
                continue
            if close(head, source):
                removed.add(tail_index)
            elif close(head + suffix, source):
                if raised:
                    native_head = original["text"].removesuffix(fragment)
                    # Raised numbering can hide the first author's initial from the transcription.
                    if (native_head == original["text"]
                            or head not in {_reference_key(native_head),
                                          _reference_key(re.sub(r"^[A-Z]\.\s+", "", native_head))}):
                        continue
                result[index] = _merge_reference_fragments(first, tail, original, fragment)
                removed.add(tail_index)
    return [item for index, item in enumerate(result) if index not in removed]


def _merge_reference_fragments(first, tail, original, fragment):
    merged = {**{key: tail[key] for key in ("venue", "year") if tail.get(key)}, **first}
    merged["text"] = f"{first['text'].rstrip()} {fragment}"
    first_title, tail_title = first.get("title"), tail.get("title")
    native_text = original["text"]
    if original["label"][0] in _RAISED_DIGITS and native_text.endswith(fragment):
        merged["text"] = native_text
        first_authors, tail_authors = first.get("authors"), tail.get("authors")
        if (first_authors and tail_authors and first["text"] == first_authors
                and fragment.startswith(tail_authors + ",")):
            merged["authors"] = f"{native_text.removesuffix(fragment)}{tail_authors}"
    if first_title and not tail_title and _reference_key(first["text"]).endswith(_reference_key(first_title)):
        if tail_venue := tail.get("venue"):
            tail_title = re.split(re.escape(tail_venue), fragment, maxsplit=1, flags=re.I)[0].rstrip(" ,.")
    if tail_title:
        title = f"{first_title} {tail_title}" if first_title else tail_title
        if _reference_key(title) in _reference_key(native_text):
            merged["title"] = title
    recognized_doi = bibliography.find_identifiers(fragment)["doi"]
    printed_doi = printed_reference_doi(original)
    if printed_doi:
        if recognized_doi and printed_doi != recognized_doi:
            merged["text"] = re.sub(re.escape(recognized_doi), lambda _: printed_doi, merged["text"], flags=re.I)
        merged["doi"] = printed_doi
        merged["doi_source"] = "printed"
    return merged


def same_title(a, b) -> bool:
    """Normalized titles agree, allowing a few changed characters or a subtitle after ":", "—", "(" or "."."""
    left, right = normalize_title(a), normalize_title(b)
    if not left or not right:
        return False
    if left == right or SequenceMatcher(None, left, right).ratio() >= 0.92:
        return True
    (short, _), (_, raw) = sorted(((left, a), (right, b)), key=lambda pair: len(pair[0]))
    return len(short.split()) >= 3 and any(normalize_title(str(raw)[:separator.start()]) == short
                                           for separator in re.finditer(r"\s*[:—–(.?]|\s+-\s+", str(raw)))


def _letters(value) -> str:
    return "".join(char for char in normalize_title(value) if char.isalpha())


def first_family(authors) -> str:
    """The first printed author's family name: "Y. LeCun", "LeCun Y", "LeCun, Y." or "Vaswani et al."."""
    first = re.split(r",|;|\band\b|&|\bet al\b", str(authors or ""), maxsplit=1)[0]
    words = [word for word in re.findall(r"[^\W\d_]+(?:[-‐'’][^\W\d_]+)*", first) if len(word) > 1]
    if len(words) > 1 and words[0].casefold() in {"da", "de", "del", "della", "den", "der", "di", "dos", "du", "la", "le", "van", "von"}:
        return _letters(" ".join(words))
    return _letters(max(words, key=len)) if words else ""


def same_work(item: dict, *, title, year=None, authors=()) -> bool:
    """A title-search hit is the cited work only when title, year (±1) and first author agree.

    Short titles such as "Biologically inspired robots" match many different works on title alone, so
    an entry without year and author must match its title exactly.
    """
    if not same_title(title, item.get("title")):
        return False
    printed = re.search(r"\d{4}", str(item.get("year") or ""))
    if printed and year and abs(int(printed.group(0)) - int(year)) > 1:
        return False
    family = first_family(item.get("authors"))
    names = [_letters(name) for name in authors if name][:3]
    # A name printed in another script (e.g. 王浩 for "Hao Wang") cannot be compared letter by letter.
    if family and family.isascii() and names and not any(family in name for name in names):
        return False
    return bool(printed or family) or normalize_title(title) == normalize_title(item.get("title"))


# Science-style references often omit the title and DOI but print a unique journal locator.
_LOCATOR = re.compile(r"\b(\d+)(?:\s*\(\d+\))?\s*[,：:]\s*([A-Za-z]?\d+)(?:[–−—-]\w+)?\s*\(((?:19|20)\d{2})\)", re.I)


def journal_locator(item):
    if item.get("title") or item.get("doi"):
        return None
    match = _LOCATOR.search(str(item.get("text") or ""))
    if match:
        before = item["text"][:match.start()].strip(" .,")
        family = first_family(item.get("authors") or re.sub(r"^\s*(?:\[\d+\]|\d+[.)])\s*", "", before))
        venue = normalize_title(item.get("venue") or before.rsplit(",", 1)[-1])
        if family and venue:
            return family, venue, *match.groups()
    return None


def journal_match(item, works):
    locator = journal_locator(item)
    if not locator:
        return None
    family, venue, volume, page, year = locator
    def words(name):
        return [word for word in normalize_title(name).split() if word not in {"the", "of", "and", "for", "in"}]
    abbreviated = words(venue)
    matches = {}
    for work in works:
        if not isinstance(work, dict) or work.get("type") != "journal-article":
            continue
        names = [words(name) for key in ("container-title", "short-container-title") for name in work.get(key) or []]
        authors = work.get("author") or []
        years = {str(parts[0]) for key in ("issued", "published-print", "published-online")
                 for parts in (work.get(key) or {}).get("date-parts") or [] if parts}
        doi = bibliography.clean_doi(work.get("DOI"))
        if (doi and (work.get("title") or [""])[0] and authors and _letters(authors[0].get("family")) == family
                and year in years and str(work.get("volume")) == volume
                and re.split(r"[–—−-]", str(work.get("page") or work.get("article-number") or ""))[0].casefold() == page.casefold()
                and abbreviated and any(len(abbreviated) == len(name) and all(full.startswith(short)
                    for short, full in zip(abbreviated, name)) for name in names)):
            matches[doi] = work
    return next(iter(matches.values())) if len(matches) == 1 else None


def due(item: dict, now: float | None = None) -> bool:
    """Missing an abstract and past its retry marker."""
    if item.get("abstract"):
        return False
    if not item.get("locator_checked_at") and journal_locator(item):
        return True
    retry = item.get("abstract_retry_at")
    if retry is None and item.get("abstract_checked_at"):
        retry = item["abstract_checked_at"] + MISS_TTL
    return (retry or 0) <= (time.time() if now is None else now)


def ai_due(item: dict, now: float | None = None) -> bool:
    return (not item.get("abstract") and bool(item.get("doi") or item.get("pmid") or item.get("title") or item.get("text"))
            and (not item.get("abstract_web_checked_at")
                 or (item.get("abstract_ai_retry_at") or 0) <= (time.time() if now is None else now)))


def reader_item(item, index):
    # Both lookup routes must be waiting before a reader can skip another request.
    retry = min(item.get("abstract_retry_at") or 0, item.get("abstract_ai_retry_at") or 0)
    result = {key: value for key, value in item.items() if key != "abstract_lookup_after"}
    return {**result, "index": index,
            **({"abstract_lookup_after": retry} if retry and not due(item) and not ai_due(item) else {})}


def merge_found(target: dict, source: dict) -> dict:
    """target plus source's lookup results: found values only fill gaps; retry markers follow source."""
    merged = {**target, **{key: source[key] for key in FOUND
                           if source.get(key) not in (None, "") and target.get(key) in (None, "")}}
    for key in MARKERS:
        if key in source:
            merged[key] = source[key]
        else:
            merged.pop(key, None)
    for key in AI_MARKERS:
        if merged.get("abstract"):
            merged.pop(key, None)
        elif key in source:
            merged[key] = source[key]
    return merged


def keep_known(items: list[dict], known: list[dict]) -> list[dict]:
    """Carry abstracts and retry markers from an earlier run over to the same entries, so a rerun
    neither empties filled cards nor asks again for entries that are waiting out a miss."""
    def identities(item):
        prefix = item.get("number") or item.get("label"), item.get("page_index")
        keys = [(prefix, field, item[field]) for field in ("text", "title") if item.get(field)]
        if item.get("text"):
            keys.append((item.get("page_index"), "text", item["text"]))
        return keys

    reusable = [entry for entry in sorted(known, key=lambda r: (bool(r.get("abstract")), r.get("abstract_checked_at") or 0))
                if entry.get("abstract") or entry.get("abstract_checked_at") or entry.get("abstract_ai_retry_at")]
    found = {key: entry for entry in reusable for key in identities(entry)}
    abstracts_by_doi = {entry["doi"]: entry for entry in reusable if entry.get("doi") and entry.get("abstract")}
    out = []
    for item in items:
        prior = next((found[key] for key in identities(item) if key in found and
                      all(not item.get(f) or not found[key].get(f) or item[f] == found[key][f] for f in ("doi", "title"))), None)
        if item.get("doi_source") == "printed" and not (prior and prior.get("abstract")):
            prior = abstracts_by_doi.get(item.get("doi"), prior)
        out.append(merge_found(item, prior) if prior and not item.get("abstract") and
                   (prior.get("abstract") or not item.get("abstract_checked_at")
                    or prior.get("abstract_checked_at", 0) > item.get("abstract_checked_at", 0)) else item)
    return out


# ---------------------------------------------------------------- sources

async def _request(client: httpx.AsyncClient, method: str, url: str, *, source: str, **kwargs) -> httpx.Response | None:
    """The response, or None when the source is unreachable or rate limited.

    429/503 are retried twice after the advertised wait; a source that asks for longer than 8 s, or
    still refuses, is paused for that long (at least a minute) and not asked again until then.
    """
    if _paused.get(source, 0) > time.monotonic():
        return None
    keys = _keys.get()
    if source.startswith("openalex") and keys.get("openalex"):
        kwargs["params"] = {**kwargs.get("params", {}), "api_key": keys["openalex"]}
    elif source == "semanticscholar" and keys.get("semantic_scholar"):
        kwargs["headers"] = {**kwargs.get("headers", {}), "x-api-key": keys["semantic_scholar"]}
    for attempt in range(3):
        try:
            response = await client.request(method, url, timeout=SLOW_TIMEOUT if source == "arxiv" else TIMEOUT, **kwargs)
        except httpx.HTTPError:
            return None
        if response.status_code not in (429, 503):
            return response if response.status_code in (200, 404, 410) else None
        try:
            delay = max(0.0, float(response.headers.get("retry-after") or 1.5 * 2 ** attempt))
        except ValueError:
            delay = 1.5 * 2 ** attempt
        if attempt == 2 or delay > 8:
            _paused[source] = time.monotonic() + min(15 * 60, max(60.0, delay))
            return None
        await asyncio.sleep(delay)
    return None


def _json(response: httpx.Response, *path):
    try:
        value = response.json()
        for key in path:
            value = value[key]
        return value
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def _records(response, *path):
    """Return a definite empty list for a miss and None for an unavailable source."""
    if response is None:
        return None
    if response.status_code in (404, 410):
        return []
    records = _json(response, *path)
    return records if isinstance(records, list) else None


def _chunks(values: list, size: int):
    return (values[start:start + size] for start in range(0, len(values), size))


def _bare_doi(value) -> str:
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", str(value or ""), flags=re.I).lower()


def _openalex_work(ref: _Ref, work: dict):
    ref.asked.add("openalex")
    ids = work.get("ids") or {}
    year = work.get("publication_year")
    ref.add("openalex", _abstract(work.get("abstract_inverted_index")), doi=_bare_doi(work.get("doi")) or None,
            pmid=str(ids.get("pmid") or "").rstrip("/").rsplit("/", 1)[-1] or None,
            openalex_id=work.get("id"), cited_by_count=work.get("cited_by_count"),
            year=str(year) if year else None)


async def _crossref(client, refs: list[_Ref]):
    pending = [ref for ref in refs if ref.doi and not ref.done and "crossref" not in ref.asked and "," not in ref.doi]
    for chunk in _chunks(pending, BATCH["crossref"]):
        # Crossref ORs repeated filters of the same name.
        response = await _request(client, "GET", CROSSREF, source="crossref", params={
            "filter": ",".join(f"doi:{ref.doi}" for ref in chunk), "rows": len(chunk), "select": "DOI,abstract"})
        records = _records(response, "message", "items")
        for ref in chunk:
            ref.asked.add("crossref")
            ref.failed |= records is None
        works = {str(work.get("DOI") or "").lower(): work for work in records or [] if isinstance(work, dict)}
        for ref in chunk:
            if ref.doi in works:
                ref.add("crossref", works[ref.doi].get("abstract"))


async def _openalex(client, refs: list[_Ref]):
    pending = [ref for ref in refs if ref.doi and not ref.done and "openalex" not in ref.asked and not re.search(r"[|,]", ref.doi)]
    for chunk in _chunks(pending, BATCH["openalex"]):
        response = await _request(client, "GET", OPENALEX, source="openalex", params={
            "filter": "doi:" + "|".join(ref.doi for ref in chunk), "per-page": BATCH["openalex"], "select": OPENALEX_FIELDS})
        records = _records(response, "results")
        for ref in chunk:
            ref.asked.add("openalex")
            ref.failed |= records is None
        works = {_bare_doi(work.get("doi")): work for work in records or [] if isinstance(work, dict)}
        for ref in chunk:
            if ref.doi in works:
                _openalex_work(ref, works[ref.doi])


async def _s2_turn():
    """Without a key Semantic Scholar allows about one request a second."""
    global _s2_next
    now = time.monotonic()
    wait, _s2_next = max(0.0, _s2_next - now), max(now, _s2_next) + S2_INTERVAL
    if wait:
        await asyncio.sleep(wait)


def _s2_paper(ref: _Ref, paper: dict):
    ids = paper.get("externalIds") or {}
    ref.add("semanticscholar", paper.get("abstract"), doi=bibliography.clean_doi(ids.get("DOI")),
            pmid=str(ids.get("PubMed") or "") or None, arxiv_id=bibliography.clean_arxiv(ids.get("ArXiv")))


async def _semantic_scholar(client, refs: list[_Ref]):
    pending = []
    for ref in refs:
        if ref.done or "semanticscholar" in ref.asked:
            continue
        key = f"DOI:{ref.doi}" if ref.doi and not ref.doi.startswith("10.48550/") else \
            f"ARXIV:{re.sub(r'v[0-9]+$', '', ref.arxiv)}" if ref.arxiv else f"PMID:{ref.pmid}" if ref.pmid else None
        if key:
            pending.append((key, ref))
    for chunk in _chunks(pending, BATCH["semanticscholar"]):
        await _s2_turn()
        response = await _request(client, "POST", SEMANTIC_SCHOLAR, source="semanticscholar", params={"fields": "title,abstract,externalIds,year"},
                                  json={"ids": [key for key, _ in chunk]})
        papers = _records(response)
        valid = papers is not None and (response.status_code != 200 or len(papers) == len(chunk))
        for position, (_, ref) in enumerate(chunk):
            ref.asked.add("semanticscholar")
            ref.failed |= not valid
            paper = papers[position] if isinstance(papers, list) and position < len(papers) else None
            if isinstance(paper, dict):
                _s2_paper(ref, paper)


_ATOM = "{http://www.w3.org/2005/Atom}"


async def _arxiv(client, refs: list[_Ref]):
    pending = [ref for ref in refs if ref.arxiv and not ref.done and "arxiv" not in ref.asked]
    for chunk in _chunks(pending, BATCH["arxiv"]):
        response = await _request(client, "GET", ARXIV, source="arxiv", params={
            "id_list": ",".join(ref.arxiv for ref in chunk), "max_results": len(chunk)})
        summaries = {}
        if response is not None and response.status_code == 200:
            try:
                for entry in ET.fromstring(response.content).findall(f"{_ATOM}entry"):
                    found = re.search(r"arxiv\.org/abs/(.+?)(v\d+)?$", entry.findtext(f"{_ATOM}id") or "")
                    if found:
                        summaries[found.group(1).lower()] = entry.findtext(f"{_ATOM}summary")
            except ET.ParseError:
                response = None
        for ref in chunk:
            ref.asked.add("arxiv")
            ref.failed |= response is None
            ref.add("arxiv", summaries.get(re.sub(r"v[0-9]+$", "", ref.arxiv).lower()))


async def _pubmed(client, refs: list[_Ref]):
    pending = [ref for ref in refs if ref.pmid and not ref.done and "pubmed" not in ref.asked]
    for chunk in _chunks(pending, BATCH["pubmed"]):
        response = await _request(client, "GET", PUBMED, source="pubmed", params={
            "db": "pubmed", "id": ",".join(ref.pmid for ref in chunk), "retmode": "xml", "tool": "WanglabAI-Library"})
        abstracts = {}
        if response is not None and response.status_code == 200:
            try:
                for article in ET.fromstring(response.content).iter("PubmedArticle"):
                    parts = [(part.get("Label") or "", " ".join("".join(part.itertext()).split()))
                             for part in article.iterfind("MedlineCitation/Article/Abstract/AbstractText")]
                    abstracts[article.findtext("MedlineCitation/PMID") or ""] = "\n\n".join(
                        f"{label.capitalize()}: {text}" if label else text for label, text in parts if text)
            except ET.ParseError:
                response = None
        for ref in chunk:
            ref.asked.add("pubmed")
            ref.failed |= response is None
            ref.add("pubmed", abstracts.get(ref.pmid))


async def _by_title(client, ref: _Ref, crossref_slot: asyncio.Semaphore):
    """OpenAlex title search, then Crossref's match of the printed entry when no DOI was found."""
    query = re.sub(r"[,|:]", " ", ref.item["title"])[:300]
    response = await _request(client, "GET", OPENALEX, source="openalex-search", params={
        "filter": f"title.search:{query}", "per-page": 5, "select": OPENALEX_FIELDS})
    records = _records(response, "results")
    ref.failed |= records is None
    works = [work for work in records or [] if isinstance(work, dict)
             and work.get("type") not in NOT_THE_WORK and same_work(
                 ref.item, title=work.get("title"), year=work.get("publication_year"),
                 authors=[(entry.get("author") or {}).get("display_name") for entry in work.get("authorships") or []])]
    # IDs from the published version over a preprint; the abstract from any matching record.
    works.sort(key=lambda work: (work.get("type") == "preprint", not work.get("doi"), not work.get("abstract_inverted_index")))
    for work in works[:1]:
        _openalex_work(ref, work)
    for work in works[1:]:
        ref.add("openalex", _abstract(work.get("abstract_inverted_index")))
    if ref.done or ref.doi:
        return
    async with crossref_slot:
        response = await _request(client, "GET", CROSSREF, source="crossref", params={
            "query.bibliographic": (ref.item.get("text") or ref.item["title"])[:500], "rows": 5,
            "select": "DOI,title,author,issued,abstract,type"})
    works = _records(response, "message", "items")
    ref.failed |= works is None
    for work in [work for work in works or [] if isinstance(work, dict) and work.get("type") not in NOT_THE_WORK]:
        issued = ((work.get("issued") or {}).get("date-parts") or [[None]])[0] or [None]
        authors = [" ".join(filter(None, (person.get("given"), person.get("family") or person.get("name"))))
                   for person in work.get("author") or [] if isinstance(person, dict)]
        if same_work(ref.item, title=(work.get("title") or [""])[0], year=issued[0], authors=authors):
            ref.asked.add("crossref")
            ref.add("crossref", work.get("abstract"), doi=bibliography.clean_doi(work.get("DOI")))
            return


async def _s2_title(client, ref: _Ref):
    await _s2_turn()
    response = await _request(client, "GET", SEMANTIC_SCHOLAR_MATCH, source="semanticscholar", params={
        "query": ref.item["title"][:300], "fields": "title,abstract,externalIds,year,authors"})
    papers = _records(response, "data")
    ref.failed |= papers is None
    for paper in [paper for paper in papers or [] if isinstance(paper, dict)][:1]:
        if same_work(ref.item, title=paper.get("title"), year=paper.get("year"),
                     authors=[author.get("name") for author in paper.get("authors") or [] if isinstance(author, dict)]):
            _s2_paper(ref, paper)


async def _by_ids(client, refs: list[_Ref]):
    for source in (_crossref, _openalex, _semantic_scholar, _arxiv, _pubmed):
        await source(client, refs)


async def _by_locator(client, ref):
    fields = "DOI,title,author,issued,published-print,published-online,abstract,type,container-title,short-container-title,volume,page,article-number"
    response = await _request(client, "GET", CROSSREF, source="crossref", params={
        "query.bibliographic": ref.item["text"][:500], "rows": 5, "select": fields})
    records = _records(response, "message", "items")
    ref.failed |= records is None
    ref.found["locator_checked_at"] = int(time.time())
    work = journal_match(ref.item, records or [])
    if work:
        ref.asked.add("crossref")
        ref.add("crossref", work.get("abstract"), title=work["title"][0], doi=bibliography.clean_doi(work["DOI"]))


async def _openaire(client, ref):
    response = await _request(client, "GET", "https://api.openaire.eu/graph/v1/researchProducts",
                             source="openaire", params={"pid": ref.doi, "pageSize": 2})
    records = _records(response, "results")
    ref.failed |= records is None
    for work in records or []:
        if (not any(pid.get("scheme") == "doi" and bibliography.clean_doi(pid.get("value")) == ref.doi
                    for pid in work.get("pids") or [])
                or not same_title(ref.found.get("title") or ref.item.get("title"), work.get("mainTitle"))):
            continue
        for value in work.get("descriptions") or []:
            if isinstance(value, str) and re.match(r"^\s*abstract\b", value, re.I):
                ref.add("openaire", value)
                if ref.done:
                    return


async def _resolve(client, refs: list[_Ref]):
    await _by_ids(client, refs)
    titled = [ref for ref in refs if not ref.done and not ref.doi and ref.item.get("title")][:MAX_TITLE_SEARCHES]
    slots, crossref_slot = asyncio.Semaphore(CONCURRENCY), asyncio.Semaphore(1)

    async def search(ref):
        async with slots:
            await _by_title(client, ref, crossref_slot)
    locators = [ref for ref in refs if not (ref.done or ref.doi) and journal_locator(ref.item)]
    async def located(ref):
        async with slots:
            await _by_locator(client, ref)
    await asyncio.gather(*(search(ref) for ref in titled), *(located(ref) for ref in locators))

    # A title match can supply a DOI or PMID that the ID sources know an abstract for.
    await _by_ids(client, [ref for ref in [*titled, *locators] if not ref.done])
    matched = [ref for ref in titled if not (ref.done or ref.doi or ref.arxiv or ref.pmid)][:MAX_TITLE_MATCHES]
    for ref in matched:
        await _s2_title(client, ref)
    await _by_ids(client, [ref for ref in matched if not ref.done])
    async def repository(ref):
        async with slots:
            await _openaire(client, ref)
    await asyncio.gather(*(repository(ref) for ref in refs if ref.doi and not ref.done
                           and (ref.item.get("title") or ref.found.get("title"))))


def _finish(ref: _Ref, now: int) -> dict:
    found = {key: value for key, value in ref.found.items() if value not in (None, "")}
    if ref.done:
        return merge_found(ref.item, {**found, "abstract_checked_at": now})
    attempts = int(ref.item.get("abstract_attempts") or 0) + (0 if ref.failed else 1)
    delay = RETRY_SOON if ref.failed else RETRY_LATER[min(attempts, len(RETRY_LATER)) - 1]
    return merge_found(ref.item, {**found, "abstract_checked_at": now, "abstract_retry_at": now + delay,
                                  "abstract_attempts": attempts})


def public_lookup_unavailable(item: dict) -> bool:
    checked = item.get("abstract_checked_at")
    return bool(checked and item.get("abstract_retry_at") == checked + RETRY_SOON)


def _key(item: dict) -> str:
    """The cache key: the DOI, else title|year|authors; "" (not cached) for an entry with neither."""
    doi = bibliography.clean_doi(item.get("doi"))
    if not doi and journal_locator(item):
        return "print:" + normalize_title(item["text"])
    return doi or ("|".join(str(item.get(field) or "").strip().casefold() for field in ("title", "year", "authors"))
                   if item.get("title") else "")


async def with_abstracts(items: list[dict], *, client: httpx.AsyncClient | None = None,
                         cache: OrderedDict | None = None, keys: dict | None = None) -> list[dict]:
    """items with abstracts filled where a public index has one; entries that are not due stay as they are.

    A function-owned client uses the process cache and the admin's index keys; an injected client
    (tests) uses ``cache`` and ``keys`` if given.
    """
    now, owned = int(time.time()), client is None
    cache = _cache if owned and cache is None else cache
    out, refs = list(items), []
    for position, item in enumerate(items):
        if not due(item, now):
            continue
        cached = cache.get(_key(item)) if cache is not None and _key(item) else None
        if cached and cached[0] > time.monotonic():
            out[position] = _finish(_Ref(item, found=dict(cached[1])), now)
        else:
            refs.append((position, _Ref(item)))
    if not refs:
        return out
    if keys is None and owned:
        from open_webui.utils.library import reference_sources
        keys = await asyncio.to_thread(reference_sources.load_keys)
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                         headers={"User-Agent": bibliography.USER_AGENT})
    token = _keys.set(keys or {})
    try:
        await _resolve(client, [ref for _, ref in refs])
    finally:
        _keys.reset(token)
        if owned:
            await client.aclose()
    for position, ref in refs:
        out[position] = _finish(ref, now)
        if cache is not None and _key(ref.item) and (ref.done or not ref.failed):
            cache[_key(ref.item)] = (time.monotonic() + (CACHE_TTL if ref.done else MISS_TTL), dict(ref.found))
            cache.move_to_end(_key(ref.item))
            while len(cache) > 2048:
                cache.popitem(last=False)
    return out
