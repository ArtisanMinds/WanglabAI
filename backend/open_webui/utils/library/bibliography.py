"""Bibliographic metadata: identifiers, Crossref/arXiv lookup, journal metrics and citation export.

Item types and field meanings follow Zotero's schema (subproject/zotero); the DOI pattern and its
unbalanced-bracket trimming are adapted from Zotero's DOI translator as copied in
chrome/content/zotero/xpcom/recognizeDocument.js (_getDOIsFromDocument). Journal metrics come from
the impact_factor project's SQLite table, copied to data/ (see data/IMPACT_FACTOR_NOTICE.txt).
"""

import csv
import functools
import hashlib
import html
import json
import re
import sqlite3
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

import httpx

ITEM_TYPES = ("journalArticle", "conferencePaper", "preprint", "bookSection", "book", "thesis", "report", "other")
ArticleType = Literal["research", "review", "report", "comment", "other"]
ARTICLE_TYPES = ("research", "review", "report", "comment", "other")
# int -> max string length, tuple -> inclusive int range, str -> structured normalizer below.
METADATA_FIELDS = {
    "item_type": "item_type", "article_type": "article_type", "title": 1000, "title_translation": 1000, "authors": "authors",
    "venue": 500, "venue_short": 200, "publisher": 300, "issn": "issn", "isbn": "isbn",
    "year": (1000, 2100), "month": "month", "day": (1, 31), "volume": 40, "issue": 40, "pages": 60,
    "doi": "doi", "arxiv_id": "arxiv_id", "url": "url", "abstract": 20000, "language": 20,
    "keywords": "keywords", "keywords_zh": "keywords", "keywords_en": "keywords",
    "affiliations": "affiliations", "funding": "funding", "references": "references",
}
MAX_AUTHORS, MAX_KEYWORDS, MAX_REFERENCES = 300, 50, 500
TIMEOUT = httpx.Timeout(10, connect=5)
USER_AGENT = "WanglabAI-Library/1.0"
IMPACT_FACTOR_DB = Path(__file__).with_name("data") / "impact_factor.2026.sqlite3"
IMPACT_FACTOR_YEAR = 2026
CAS_YEAR = 2025

_SPACE = re.compile(r"\s+")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]")
_DOI = re.compile(r"\b10\.\d{4,9}/[^\s&\"'<>\\${}]*[^\s&\"'<>\\${}.,;:]", re.I)
_ARXIV_NEW = r"\d{4}\.\d{4,5}(?:v\d+)?"
_ARXIV_OLD = r"[a-z]+(?:-[a-z]+)*(?:\.[a-z]{2})?/\d{7}(?:v\d+)?"
_ARXIV = re.compile(rf"(?:\barxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)({_ARXIV_NEW}|{_ARXIV_OLD})", re.I)
_ARXIV_ID = re.compile(rf"(?:{_ARXIV_NEW}|{_ARXIV_OLD})", re.I)
_ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")
_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u00ad": ""})
_CLOSERS = {")": "(", "]": "[", "}": "{"}
_FULL_MONTHS = ("january", "february", "march", "april", "may", "june",
                "july", "august", "september", "october", "november", "december")
_MONTHS = tuple(name[:3] for name in _FULL_MONTHS)
MONTH_NAMES = {name: number for number, names in enumerate(zip(_FULL_MONTHS, _MONTHS), 1) for name in names}
MONTH_NAMES["sept"] = 9
_ITEM_TYPES_BY_NAME = {item_type.lower(): item_type for item_type in ITEM_TYPES}
_ARTICLE_TYPES_BY_NAME = {
    **{value: value for value in ARTICLE_TYPES},
    "researcharticle": "research", "originalarticle": "research", "originalresearch": "research",
    "reviewarticle": "review", "systematicreview": "review", "metaanalysis": "review",
    "briefreport": "report", "researchreport": "report", "casereport": "report",
    "commentary": "comment",
}


# ---------------------------------------------------------------- normalization

def _text(value, limit):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    return _SPACE.sub(" ", value).strip()[:limit] or None


def _int(value, low, high):
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


def normalize_item_type(value):
    key = re.sub(r"[\s_-]+", "", value).lower() if isinstance(value, str) else ""
    return _ITEM_TYPES_BY_NAME.get(key, "other")


def normalize_article_type(value):
    key = re.sub(r"[\s_-]+", "", value).lower() if isinstance(value, str) else ""
    return _ARTICLE_TYPES_BY_NAME.get(key)


def normalize_month(value):
    if isinstance(value, str):
        value = value.strip()
        if value.isdecimal():
            digits = value.lstrip("0")
            return _int(digits, 1, 12) if len(digits) <= 2 else None
        return MONTH_NAMES.get(value.lower().rstrip("."))
    return _int(value, 1, 12)


def normalize_type_and_month(bib: dict) -> dict:
    """Canonicalize these fields on legacy records without filtering other data."""
    result = dict(bib)
    if result.get("item_type"):
        result["item_type"] = normalize_item_type(result["item_type"])
    if "article_type" in result:
        if article_type := normalize_article_type(result["article_type"]):
            result["article_type"] = article_type
        else:
            result.pop("article_type")
    if "month" in result:
        if month := normalize_month(result["month"]):
            result["month"] = month
        else:
            result.pop("month")
    return result


def _list(value):
    if isinstance(value, str):
        return [part for part in re.split(r"[,;]", value)]
    return value if isinstance(value, list) else []


def is_cjk(value) -> bool:
    return bool(value and _CJK.search(value))


def clean_doi(value):
    if not isinstance(value, str):
        return None
    match = _DOI.search(unquote(html.unescape(value.translate(_HYPHENS))))
    if not match:
        return None
    doi = match.group(0)
    while doi[-1] in ".,;:" or (doi[-1] in _CLOSERS and doi.count(doi[-1]) > doi.count(_CLOSERS[doi[-1]])):
        doi = doi[:-1]
    return doi.lower()


def clean_arxiv(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"^(?:https?://)?(?:export\.)?arxiv\.org/(?:abs|pdf)/|^arxiv\s*:\s*", "", value.strip(), flags=re.I)
    value = value.removesuffix(".pdf")
    return value if _ARXIV_ID.fullmatch(value) else None


def _issn(value):
    digits = re.sub(r"[^0-9X]", "", str(value or "").upper())
    return f"{digits[:4]}-{digits[4:]}" if re.fullmatch(r"\d{7}[\dX]", digits) else None


def _isbn(value):
    value = value[0] if isinstance(value, list) and value else value
    digits = re.sub(r"[^0-9X]", "", str(value or "").upper())
    return digits if len(digits) in (10, 13) else None


def _orcid(value):
    value = re.sub(r"^https?://(?:www\.)?orcid\.org/", "", str(value or "").strip(), flags=re.I).upper()
    return value if _ORCID.fullmatch(value) else None


def valid_orcid(value):
    """Canonical ORCID with the ISO 7064 check digit verified."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().upper()
    text = re.sub(r"^(?:ORCID:\s*|(?:(?:HTTPS?://)?(?:WWW\.)?ORCID\.ORG/))", "", text).rstrip("/")
    if re.fullmatch(r"[0-9]{15}[0-9X]", text):
        text = "-".join(text[index:index + 4] for index in range(0, 16, 4))
    identifier = _orcid(text) if text.isascii() else None
    if identifier:
        digits, total = identifier.replace("-", ""), 0
        for digit in digits[:-1]:
            total = (total + int(digit)) * 2
        if digits[-1] == "0123456789X"[(12 - total % 11) % 11]:
            return identifier
    return None


def clean_url(value):
    """Only explicit web links may become clickable metadata links."""
    value = _text(value, 2000)
    if not value or re.search(r"[\x00-\x20<>\\]", value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() in {"http", "https"} and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return None


def _email(value):
    value = _text(value, 254)
    return value if value and re.fullmatch(r"[^\s<>\"'@,;:?]+@[^\s<>\"'@,;:?]+\.[^\s<>\"'@,;:?]+", value) else None


def _identity(value):
    value = _text(value, 100)
    return value if value and re.fullmatch(r"[\w.-]+", value) else None


def _markers(value):
    return list(dict.fromkeys(filter(None, (_text(item, 16) for item in _list(value)[:20]))))


def _evidence(value):
    out = []
    for item in value[:20] if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        entry = {"page_index": _int(item.get("page_index"), 0, 100000),
                 "region_id": _text(item.get("region_id"), 200), "text": _text(item.get("text"), 1000),
                 "role": item.get("role") if item.get("role") in ("co_first", "corresponding", "affiliation") else None}
        entry = {key: value for key, value in entry.items() if value is not None}
        if entry.get("text"):
            out.append(entry)
    return out


def _affiliations(value):
    out = []
    for item in value[:100] if isinstance(value, list) else []:
        if not isinstance(item, dict) or not (name := _text(item.get("name"), 500)):
            continue
        entry = {"id": _identity(item.get("id")), "name": name,
                 "markers": _markers(item.get("markers")), "evidence": _evidence(item.get("evidence"))}
        out.append({key: value for key, value in entry.items() if value})
    return out


def author_affiliations(author: dict, bib: dict) -> list[str]:
    directory = {item["id"]: item["name"] for item in bib.get("affiliations") or []
                 if isinstance(item, dict) and item.get("id") and isinstance(item.get("name"), str)}
    references = author.get("affiliation_ids") or []
    names = [directory.get(name, name if name not in references else "")
             for name in author.get("affiliation") or [] if isinstance(name, str)]
    names.extend(directory[identity] for identity in references if identity in directory)
    return list(dict.fromkeys(" ".join(name.split()) for name in names if name.strip()))


def _funding(value):
    out = []
    for item in value[:100] if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        awards = list(dict.fromkeys(filter(None, (_text(number, 200) for number in _list(item.get("award_numbers"))[:50]))))
        entry = {"funder": _text(item.get("funder"), 500), "award_numbers": awards,
                 "recipient": _text(item.get("recipient"), 500), "text": _text(item.get("text"), 4000),
                 "evidence": _evidence(item.get("evidence"))}
        entry = {key: content for key, content in entry.items() if content}
        if entry.get("funder") or entry.get("text"):
            out.append(entry)
    return out


def display_name(given, family) -> str:
    if is_cjk(family) or is_cjk(given):
        return f"{family or ''}{given or ''}"
    return " ".join(part for part in (given, family) if part)


def _author(value):
    if isinstance(value, str):
        value = {"name": value}
    if not isinstance(value, dict):
        return None
    given, family = _text(value.get("given"), 200), _text(value.get("family"), 200)
    name = _text(value.get("name"), 300) or _text(display_name(given, family), 300)
    if not name:
        return None
    affiliation = [a for a in (_text(item, 300) for item in _list(value.get("affiliation"))[:10]) if a]
    author = {"id": _identity(value.get("id")), "given": given, "family": family, "name": name,
              "affiliation": list(dict.fromkeys(affiliation)), "affiliation_ids": _markers(value.get("affiliation_ids")),
              "markers": _markers(value.get("markers")), "evidence": _evidence(value.get("evidence")),
              "orcid": _orcid(value.get("orcid")), "email": _email(value.get("email")), "url": clean_url(value.get("url")),
              "co_first": value.get("co_first") is True or None, "corresponding": value.get("corresponding") is True or None}
    return {key: item for key, item in author.items() if item}


def _keywords(value):
    seen, out = set(), []
    for item in _list(value):
        item = _text(item, 100)
        if item and item.casefold() not in seen and len(out) < MAX_KEYWORDS:
            seen.add(item.casefold())
            out.append(item)
    return out


def _references(value):
    out = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        ref = {"doi": clean_doi(item.get("doi")), "title": _text(item.get("title"), 500),
               "year": _int(item.get("year"), 1000, 2100)}
        ref = {key: entry for key, entry in ref.items() if entry}
        if ref.get("doi") or ref.get("title"):
            out.append(ref)
        if len(out) >= MAX_REFERENCES:
            break
    return out


_NORMALIZERS = {
    "item_type": normalize_item_type, "article_type": normalize_article_type, "month": normalize_month,
    "authors": lambda value: [a for a in map(_author, _list(value)[:MAX_AUTHORS]) if a],
    "issn": lambda value: list(dict.fromkeys(filter(None, map(
        _issn, value if isinstance(value, list) else re.split(r"[,;\s]+", str(value))))))[:4],
    "isbn": _isbn, "doi": clean_doi, "arxiv_id": clean_arxiv, "url": clean_url,
    "keywords": _keywords, "affiliations": _affiliations, "funding": _funding, "references": _references,
}


def normalize(meta: dict) -> dict:
    """Canonical metadata: known keys only, bounded values, empty values omitted."""
    out = {}
    for field, spec in METADATA_FIELDS.items():
        value = meta.get(field) if isinstance(meta, dict) else None
        if value is None:
            continue
        if field in {"title", "title_translation"} and isinstance(value, str):
            value = html.unescape(value)
        if isinstance(spec, int):
            value = _text(value, spec)
        elif isinstance(spec, tuple):
            value = _int(value, *spec)
        else:
            value = _NORMALIZERS[spec](value)
        if value not in (None, "", []):
            out[field] = value
    for author in out.get("authors", []):
        names = author_affiliations(author, out)
        if names:
            author["affiliation"] = names
        else:
            author.pop("affiliation", None)
    return out


# ---------------------------------------------------------------- identifiers

def _best(found):
    counts = Counter(found)
    return max(counts, key=lambda value: (counts[value], -found.index(value))) if found else None


def find_identifiers(text: str, metadata: dict | None = None) -> dict:
    """DOI/arXiv ID of the paper itself; pages are separated by "\\f" and only page 1 (plus PDF metadata) counts."""
    page = (text or "").split("\f", 1)[0]
    if metadata:
        page = " ".join(str(v) for v in metadata.values() if isinstance(v, str)) + "\n" + page
    page = unquote(page.translate(_HYPHENS))
    dois = [clean_doi(match.group(0)) for match in _DOI.finditer(page)]
    arxiv = [match.group(1) for match in _ARXIV.finditer(page)]
    doi = _best([d for d in dois if d and not d.startswith("10.48550/arxiv.")])
    return {"doi": doi, "arxiv_id": _best(arxiv)}


_PUBLICATION_DOI = re.compile(
    r"^\s*(?:(?:doi\s*:\s*|digital object identifier\s+)(?:https?://(?:dx\.)?doi\.org/)?"
    r"|https?://(?:dx\.)?doi\.org/|published in final edited form as:.*?\bdoi\s*:\s*)",
    re.I,
)
_ARTICLE_HEADER = re.compile(r"^\s*(?:(?:original|research|review) )?(?:articles?|perspective|review)\s*$", re.I | re.M)
_ARTICLE_BODY = re.compile(r"^\s*(?:abstract|summary|references|introduction)\b", re.I | re.M)


def publication_doi(text: str, title: str) -> str | None:
    """Find an explicit DOI in the matched article's first-page masthead."""
    from unicodedata import normalize

    def key(value):
        return "".join(char for char in normalize("NFKC", value).casefold() if char.isalnum())

    text = normalize("NFKC", text).split("\f", 1)[0].translate(_HYPHENS)
    title = key(title)
    if len(title) < 12:
        return None
    # Any competing identifier makes attribution unsafe, including an adjacent article.
    values = {clean_doi(match.group(0)) for match in _DOI.finditer(text)}
    if len(values) != 1:
        return None
    doi = values.pop()
    if not doi or doi.startswith("10.48550/arxiv."):
        return None

    start = 0
    masthead = _ARTICLE_BODY.split(text, maxsplit=1)[0]
    lines = masthead.splitlines(keepends=True)
    title_start = None
    for index, line in enumerate(lines):
        if start > 1200:
            break
        if any(key("".join(lines[index:end])) == title for end in range(index + 1, min(index + 6, len(lines) + 1))):
            title_start = start
            break
        start += len(line)
    if title_start is None:
        return None
    start = 0
    for line in lines:
        if _PUBLICATION_DOI.match(line) and clean_doi(line) == doi:
            if title_start <= start <= title_start + 1000:
                return doi
            if 0 < title_start - start <= 400 and (
                _ARTICLE_HEADER.search(masthead[:start]) or line.lower().lstrip().startswith("published in final edited form as:")
            ):
                return doi
        start += len(line)
    return None


# ---------------------------------------------------------------- remote lookup

async def _get(url, *, client=None, params=None, headers=None):
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True)
    try:
        response = await client.get(url, params=params, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as error:
        raise ValueError("bibliography_unavailable") from error
    finally:
        if own:
            await client.aclose()
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise ValueError("bibliography_unavailable")
    return response


_CROSSREF_TYPES = {
    "journal-article": "journalArticle", "proceedings-article": "conferencePaper", "posted-content": "preprint",
    "book-chapter": "bookSection", "book-section": "bookSection", "book-part": "bookSection",
    "book": "book", "monograph": "book", "edited-book": "book", "reference-book": "book",
    "dissertation": "thesis", "report": "report", "report-component": "report",
}


def _first(value):
    return value[0] if isinstance(value, list) and value else value if isinstance(value, str) else None


def _crossref_date(message):
    for key in ("published-print", "published-online", "issued", "published"):
        parts = ((message.get(key) or {}).get("date-parts") or [[]])[0] or []
        if parts and parts[0]:
            return (list(parts) + [None, None])[:3]
    return [None, None, None]


def _jats_text(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"<jats:title>.*?</jats:title>", " ", value, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", value))


def crossref_metadata(message: dict) -> dict:
    """Map a Crossref /works message to canonical metadata."""
    title, subtitle = _first(message.get("title")), _first(message.get("subtitle"))
    if title and subtitle and subtitle.lower() not in title.lower():
        title = f"{title}: {subtitle}"
    original = _first(message.get("original-title"))
    year, month, day = _crossref_date(message)
    authors = [{"given": a.get("given"), "family": a.get("family"), "name": a.get("name"),
                "affiliation": [item.get("name") for item in a.get("affiliation") or [] if isinstance(item, dict)],
                "orcid": a.get("ORCID")} for a in message.get("author") or [] if isinstance(a, dict)]
    references = [{"doi": ref.get("DOI"), "year": ref.get("year"),
                   "title": ref.get("article-title") or ref.get("volume-title") or ref.get("unstructured")}
                  for ref in message.get("reference") or [] if isinstance(ref, dict)]
    institution = (message.get("institution") or [{}])[0]
    return normalize({
        "item_type": _CROSSREF_TYPES.get(message.get("type"), "other"),
        "title": title, "title_translation": original if original and original != title else None,
        "authors": authors, "venue": _first(message.get("container-title")) or
        (institution.get("name") if isinstance(institution, dict) else None),
        "venue_short": _first(message.get("short-container-title")), "publisher": message.get("publisher"),
        "issn": message.get("ISSN"), "isbn": message.get("ISBN"), "year": year, "month": month, "day": day,
        "volume": message.get("volume"), "issue": message.get("issue"), "pages": message.get("page"),
        "doi": message.get("DOI"), "url": message.get("URL"), "abstract": _jats_text(message.get("abstract")),
        "language": message.get("language"), "keywords": message.get("subject"), "references": references,
    })


async def crossref_lookup(doi, *, client=None, mailto=None) -> dict | None:
    doi = clean_doi(doi)
    if not doi:
        return None
    agent = f"{USER_AGENT} (mailto:{mailto})" if mailto else USER_AGENT
    response = await _get(f"https://api.crossref.org/works/{quote(doi, safe='/')}", client=client,
                          params={"mailto": mailto} if mailto else None, headers={"User-Agent": agent})
    if response is None:
        return None
    try:
        message = response.json()["message"]
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError("bibliography_unavailable") from error
    return crossref_metadata(message) if isinstance(message, dict) and clean_doi(message.get("DOI")) == doi else None


_ATOM, _ARXIV_NS = "{http://www.w3.org/2005/Atom}", "{http://arxiv.org/schemas/atom}"


def _split_name(name):
    parts = (name or "").split()
    if is_cjk(name) or len(parts) < 2:
        return {"name": name}
    return {"given": " ".join(parts[:-1]), "family": parts[-1], "name": " ".join(parts)}


async def arxiv_lookup(arxiv_id, *, client=None) -> dict | None:
    arxiv_id = clean_arxiv(arxiv_id)
    if not arxiv_id:
        return None
    response = await _get("https://export.arxiv.org/api/query", client=client,
                          params={"id_list": arxiv_id, "max_results": 1}, headers={"User-Agent": USER_AGENT})
    if response is None:
        return None
    try:
        entry = ET.fromstring(response.content).find(f"{_ATOM}entry")
    except ET.ParseError as error:
        raise ValueError("bibliography_unavailable") from error
    if entry is None or "api/errors" in (entry.findtext(f"{_ATOM}id") or "") or not entry.findtext(f"{_ATOM}title"):
        return None
    published = re.findall(r"\d+", entry.findtext(f"{_ATOM}published") or "")[:3]
    authors = [{**_split_name(author.findtext(f"{_ATOM}name")),
                "affiliation": [a.text for a in author.findall(f"{_ARXIV_NS}affiliation") if a.text]}
               for author in entry.findall(f"{_ATOM}author")]
    return normalize({
        "item_type": "preprint", "title": entry.findtext(f"{_ATOM}title"), "authors": authors,
        "venue": "arXiv", "publisher": "arXiv", "arxiv_id": arxiv_id,
        "year": published[0] if published else None, "month": published[1] if len(published) > 1 else None,
        "day": published[2] if len(published) > 2 else None, "abstract": entry.findtext(f"{_ATOM}summary"),
        "doi": entry.findtext(f"{_ARXIV_NS}doi") or f"10.48550/arXiv.{re.sub(r'v[0-9]+$', '', arxiv_id)}",
        "url": f"https://arxiv.org/abs/{arxiv_id}",
        "keywords": [c.get("term") for c in entry.findall(f"{_ATOM}category")],
    })


def same_title(a, b) -> bool:
    """Two titles name the same work: at least 80% of their words (or CJK characters) agree."""
    def words(value):
        value = unicodedata.normalize("NFKC", str(value or "")).lower()
        return set(re.findall(r"[a-z0-9]{3,}", value)) | set(_CJK.findall(value))
    left, right = words(a), words(b)
    return bool(left and right) and len(left & right) / max(len(left), len(right)) >= 0.8


async def crossref_search(title, *, client=None) -> dict | None:
    """The published record whose title matches; journal and proceedings records win over preprints."""
    title = _text(title, 300)
    if not title:
        return None
    response = await _get("https://api.crossref.org/works", client=client,
                          params={"query.bibliographic": title, "rows": 5}, headers={"User-Agent": USER_AGENT})
    try:
        items = response.json()["message"]["items"] if response is not None else []
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError("bibliography_unavailable") from error
    found = [crossref_metadata(item) for item in items if isinstance(item, dict)
             and same_title(_first(item.get("title")), title)]
    found.sort(key=lambda record: record.get("item_type") == "preprint")
    return found[0] if found else None


_OPENALEX_TYPES = {"article": "journalArticle", "preprint": "preprint", "book-chapter": "bookSection", "book": "book",
                   "dissertation": "thesis", "report": "report"}


def openalex_metadata(work: dict) -> tuple[dict, dict]:
    """(canonical metadata, citation counts) from an OpenAlex work."""
    source = ((work.get("primary_location") or {}).get("source") or {})
    biblio = work.get("biblio") or {}
    first, last = biblio.get("first_page"), biblio.get("last_page")
    date = re.findall(r"\d+", work.get("publication_date") or "")[:3]
    inverted = work.get("abstract_inverted_index")
    abstract = " ".join(word for _, word in sorted(
        (position, word) for word, positions in inverted.items() for position in positions)) \
        if isinstance(inverted, dict) else None
    kind = "conferencePaper" if source.get("type") == "conference" else _OPENALEX_TYPES.get(work.get("type"), "other")
    record = normalize({
        "item_type": kind, "title": work.get("title"), "venue": source.get("display_name"),
        "publisher": source.get("host_organization_name"), "issn": source.get("issn") or [],
        "year": work.get("publication_year"), "month": date[1] if len(date) > 1 else None,
        "day": date[2] if len(date) > 2 else None, "volume": biblio.get("volume"), "issue": biblio.get("issue"),
        "pages": f"{first}-{last}" if first and last and first != last else first,
        "doi": work.get("doi"), "abstract": abstract, "language": work.get("language"),
    })
    counts = {"cited_by_count": _int(work.get("cited_by_count"), 0, 10_000_000),
              "references_count": _int(work.get("referenced_works_count"), 0, 100_000)}
    return record, {key: value for key, value in counts.items() if value is not None}


async def openalex_lookup(doi=None, title=None, *, client=None) -> tuple[dict | None, dict]:
    """(record, citation counts) by DOI, else by title with a title check. Free, no key."""
    doi, headers = clean_doi(doi), {"User-Agent": USER_AGENT}
    try:
        if doi:
            response = await _get(f"https://api.openalex.org/works/doi:{quote(doi, safe='/')}", client=client,
                                  headers=headers)
            work = response.json() if response is not None else None
            if isinstance(work, dict) and clean_doi(work.get("doi")) != doi:
                return None, {}
        elif _text(title, 300):
            response = await _get("https://api.openalex.org/works", client=client, headers=headers,
                                  params={"search": _text(title, 300), "per-page": 5})
            results = response.json().get("results", []) if response is not None else []
            matches = [item for item in results if isinstance(item, dict) and same_title(item.get("title"), title)]
            matches.sort(key=lambda item: item.get("type") == "preprint")
            work = matches[0] if matches else None
        else:
            work = None
    except (TypeError, AttributeError, json.JSONDecodeError) as error:
        raise ValueError("bibliography_unavailable") from error
    return openalex_metadata(work) if isinstance(work, dict) else (None, {})


# ---------------------------------------------------------------- journal metrics

def _journal_key(value):
    value = unicodedata.normalize("NFKD", str(value or "")).lower().replace("&", " and ")
    value = _SPACE.sub(" ", re.sub(r"[^\w\s]", " ", value)).strip()
    return value.removeprefix("the ")


@functools.lru_cache(maxsize=1)
def _journal_index():
    with IMPACT_FACTOR_DB.with_name(f"cas_partitions.{CAS_YEAR}.csv").open(encoding="utf-8", newline="") as file:
        cas_by_issn = {row["issn"]: row["partition"] for row in csv.DictReader(file)}
    with closing(sqlite3.connect(f"{IMPACT_FACTOR_DB.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        rows = db.execute("SELECT journal, journal_abbr, issn, eissn, factor, jcr FROM factor").fetchall()
    by_issn, by_name, entries = {}, {}, []
    for journal, abbr, issn, eissn, factor, jcr in rows:
        partitions = {cas_by_issn[code] for code in (issn, eissn) if code in cas_by_issn}
        cas = partitions.pop() if len(partitions) == 1 else None
        entry = {"journal": journal, "journal_abbr": abbr, "impact_factor": factor or None,
                 "jcr_quartile": jcr if jcr in ("Q1", "Q2", "Q3", "Q4") else None,
                 "cas_quartile": f"{cas}区" if cas else None, "cas_year": CAS_YEAR if cas else None,
                 "year": IMPACT_FACTOR_YEAR}
        entries.append((abbr, entry))
        for value in (issn, eissn):
            if value := _issn(value):
                by_issn.setdefault(value, entry)
        by_name.setdefault(_journal_key(journal), entry)
    for abbr, entry in entries:  # full titles win over colliding abbreviations
        if key := _journal_key(abbr):
            by_name.setdefault(key, entry)
    return by_issn, by_name


def _journal_record(issn_list, venue=None, venue_short=None) -> dict | None:
    by_issn, by_name = _journal_index()
    issns = [issn_list] if isinstance(issn_list, str) else issn_list or []
    for issn in filter(None, map(_issn, issns)):
        if issn in by_issn:
            return by_issn[issn]
    for key in filter(None, map(_journal_key, (venue, venue_short))):
        if key in by_name:
            return by_name[key]
    return None


def journal_metrics(issn_list, venue=None, venue_short=None) -> dict | None:
    """Match by ISSN/eISSN, then title. JCR and CAS have independent editions."""
    entry = _journal_record(issn_list, venue, venue_short)
    return {key: value for key, value in entry.items() if key != "journal_abbr"} if entry else None


def venue_names(bib: dict) -> tuple[str, str]:
    """Return the venue title and a shorter name available from the bibliography or journal index."""
    metrics = bib.get("metrics")
    metric_title = metrics.get("journal") if isinstance(metrics, dict) else None
    venue, short, indexed_title = (_SPACE.sub(" ", value).strip() if isinstance(value, str) else ""
        for value in (bib.get("venue"), bib.get("venue_short"), metric_title))
    if normalize_item_type(bib.get("item_type")) == "journalArticle":
        if entry := _journal_record(bib.get("issn"), venue, short):
            full = entry["journal"]
            indexed_short = entry["journal_abbr"] or ""
            short = short or indexed_short
            if not venue or _journal_key(venue) == _journal_key(indexed_short) != _journal_key(full):
                venue = full
    name = venue or indexed_title or short
    return name, short if 0 < len(short) < len(name) and _journal_key(short) != _journal_key(name) else ""


# ---------------------------------------------------------------- citation export

_STOPWORDS = {"a", "an", "the", "on", "of", "in", "for", "and", "to", "toward", "towards", "with", "from", "via"}
_BIB_ESCAPES = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&", "%": r"\%", "$": r"\$",
                "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
_BIB_TYPES = {"journalArticle": "article", "conferencePaper": "inproceedings", "bookSection": "incollection",
              "book": "book", "thesis": "phdthesis", "report": "techreport"}
_RIS_TYPES = {"journalArticle": "JOUR", "conferencePaper": "CONF", "preprint": "GEN", "bookSection": "CHAP",
              "book": "BOOK", "thesis": "THES", "report": "RPRT", "other": "GEN"}
_CSL_TYPES = {"journalArticle": "article-journal", "conferencePaper": "paper-conference", "preprint": "article",
              "bookSection": "chapter", "book": "book", "thesis": "thesis", "report": "report", "other": "document"}
_GBT_MARKERS = {"journalArticle": "J", "conferencePaper": "C", "book": "M", "bookSection": "M", "thesis": "D",
                "report": "R", "preprint": "EB/OL"}
_FORMATS = {"bibtex": ("application/x-bibtex", "bib"), "ris": ("application/x-research-info-systems", "ris"),
            "csljson": ("application/vnd.citationstyles.csl+json", "json"),
            "gbt7714": ("text/plain; charset=utf-8", "txt"), "apa": ("text/plain; charset=utf-8", "txt")}


def _prepare(paper_title, meta):
    """Metadata title wins; the library paper title is the fallback."""
    meta = normalize(meta or {})
    meta["title"] = meta.get("title") or _text(paper_title, 1000) or "Untitled"
    meta.setdefault("item_type", "other")
    return meta


def _ascii(value):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower())


def citation_key(paper_title, meta) -> str:
    meta = _prepare(paper_title, meta)
    first = (meta.get("authors") or [{}])[0]
    family = _ascii(first.get("family") or (first.get("name") or "").split(" ")[-1]) or "anon"
    words = [w for w in re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", meta["title"]).encode(
        "ascii", "ignore").decode().lower()) if w not in _STOPWORDS]
    word = words[0] if words else hashlib.sha1(meta["title"].encode()).hexdigest()[:6]
    return f"{family}{meta.get('year', '')}{word}"


def _pages(value, dash):
    return re.sub(r"\s*[-–—]+\s*", dash, value) if value else None


def _bib(value):
    return re.sub(r"[\\{}&%$#_~^]", lambda match: _BIB_ESCAPES[match.group(0)], value)


def _bib_name(author):
    if not author.get("family"):
        return "{" + _bib(author["name"]) + "}"
    return _bib(f"{author['family']}, {author['given']}" if author.get("given") else author["family"])


def to_bibtex(paper_title, meta, key=None) -> str:
    meta = _prepare(paper_title, meta)
    kind = meta["item_type"]
    venue_field = {"journalArticle": "journal", "conferencePaper": "booktitle", "bookSection": "booktitle",
                   "preprint": "howpublished"}.get(kind)
    publisher_field = {"thesis": "school", "report": "institution"}.get(kind, "publisher")
    fields = [
        ("author", " and ".join(map(_bib_name, meta.get("authors", []))) or None),
        ("title", _bib(meta["title"])), (venue_field, meta.get("venue") and _bib(meta["venue"])),
        ("year", meta.get("year")), ("month", meta.get("month") and _MONTHS[meta["month"] - 1]),
        ("volume", meta.get("volume")), ("number", meta.get("issue")),
        ("pages", _pages(meta.get("pages"), "--")), (publisher_field, meta.get("publisher") and _bib(meta["publisher"])),
        ("issn", ", ".join(meta.get("issn", [])) or None), ("isbn", meta.get("isbn")),
        ("doi", meta.get("doi")), ("url", meta.get("url")),
        ("eprint", meta.get("arxiv_id")), ("archiveprefix", meta.get("arxiv_id") and "arXiv"),
        ("abstract", meta.get("abstract") and _bib(meta["abstract"])),
        ("keywords", ", ".join(map(_bib, meta.get("keywords", []))) or None),
        ("language", meta.get("language")),
    ]
    lines = [f"  {name} = {value}," if name == "month" else f"  {name} = {{{value}}},"
             for name, value in fields if name and value]
    return f"@{_BIB_TYPES.get(kind, 'misc')}{{{key or citation_key(paper_title, meta)},\n" + "\n".join(lines) + "\n}\n"


def to_ris(paper_title, meta, key=None) -> str:
    meta = _prepare(paper_title, meta)
    pages = _pages(meta.get("pages"), "-") or ""
    start, _, end = pages.partition("-")
    date = meta.get("year") and "/".join([str(meta["year"])] + [f"{meta[p]:02d}" if meta.get(p) else ""
                                                                 for p in ("month", "day")]) + "/"
    lines = [("TY", _RIS_TYPES[meta["item_type"]]), ("ID", key)]
    lines += [("AU", f"{a['family']}, {a['given']}" if a.get("family") and a.get("given") else a.get("family") or a["name"])
              for a in meta.get("authors", [])]
    lines += [("TI", meta["title"]), ("TT", meta.get("title_translation")), ("T2", meta.get("venue")),
              ("J2", meta.get("venue_short")), ("PY", meta.get("year")), ("DA", date),
              ("VL", meta.get("volume")), ("IS", meta.get("issue")), ("SP", start), ("EP", end),
              ("PB", meta.get("publisher"))]
    lines += [("SN", value) for value in meta.get("issn", []) + ([meta["isbn"]] if meta.get("isbn") else [])]
    lines += [("DO", meta.get("doi")), ("UR", meta.get("url")), ("AB", meta.get("abstract")),
              ("LA", meta.get("language"))] + [("KW", value) for value in meta.get("keywords", [])]
    return "".join(f"{tag}  - {value}\r\n" for tag, value in lines if value) + "ER  - \r\n"


def to_csl_json(paper_title, meta, key=None) -> dict:
    meta = _prepare(paper_title, meta)
    date = [meta[p] for p in ("year", "month", "day") if meta.get(p)]
    item = {
        "id": key or citation_key(paper_title, meta), "type": _CSL_TYPES[meta["item_type"]], "title": meta["title"],
        "author": [{"family": a["family"], **({"given": a["given"]} if a.get("given") else {})}
                   if a.get("family") else {"literal": a["name"]} for a in meta.get("authors", [])],
        "container-title": meta.get("venue"), "container-title-short": meta.get("venue_short"),
        "publisher": meta.get("publisher"), "ISSN": (meta.get("issn") or [None])[0], "ISBN": meta.get("isbn"),
        "issued": {"date-parts": [date]} if date else None, "volume": meta.get("volume"),
        "issue": meta.get("issue"), "page": _pages(meta.get("pages"), "-"), "DOI": meta.get("doi"),
        "URL": meta.get("url"), "abstract": meta.get("abstract"), "language": meta.get("language"),
        "keyword": ", ".join(meta.get("keywords", [])) or None,
        "number": f"arXiv:{meta['arxiv_id']}" if meta["item_type"] == "preprint" and meta.get("arxiv_id") else None,
    }
    return {name: value for name, value in item.items() if value not in (None, [], "")}


def _initials(given, *, dots):
    tokens = (given or "").replace(".", " ").split()
    if dots:
        return " ".join("-".join(p[0].upper() + "." for p in token.split("-") if p) for token in tokens)
    return " ".join(p[0].upper() for token in tokens for p in token.split("-") if p)


def _sentence(value):
    return value if value.endswith((".", "?", "!", "。", "？", "！")) else value + "."


def format_gbt7714(paper_title, meta) -> str:
    """GB/T 7714-2015 numeric entry without the [n] prefix."""
    meta = _prepare(paper_title, meta)
    kind, title, year = meta["item_type"], meta["title"], str(meta.get("year") or "")
    names = [a["name"] if not a.get("family") or is_cjk(a["name"])
             else f"{a['family'].upper()} {_initials(a.get('given'), dots=False)}".strip()
             for a in meta.get("authors", [])]
    if len(names) > 3:
        names = names[:3] + ["等" if is_cjk(title) or is_cjk(meta.get("venue")) else "et al"]
    marker = _GBT_MARKERS.get(kind) or ("EB/OL" if meta.get("url") or meta.get("doi") else "Z")
    pages = _pages(meta.get("pages"), "-")
    text = (", ".join(names) + ". " if names else "") + f"{title}[{marker}]"
    if kind == "journalArticle":
        issue = f"({meta['issue']})" if meta.get("issue") else ""
        text += ". " + ", ".join(p for p in (meta.get("venue"), year, (meta.get("volume") or "") + issue) if p)
        text += f": {pages}" if pages else ""
    elif kind in ("conferencePaper", "bookSection"):
        text += f"//{meta['venue']}" if meta.get("venue") else ""
        text += ". " + ", ".join(p for p in (meta.get("publisher"), year) if p) + (f": {pages}" if pages else "")
    elif marker == "EB/OL":
        source = f"arXiv:{meta['arxiv_id']}" if meta.get("arxiv_id") else meta.get("venue")
        text += ". " + ", ".join(p for p in (source, year) if p)
        text += f". {meta['url']}" if meta.get("url") else ""
    else:
        text += ". " + ", ".join(p for p in (meta.get("publisher"), year) if p)
    text = text.rstrip(". ")
    return text + (f". DOI:{meta['doi']}." if meta.get("doi") else ".")


def format_apa(paper_title, meta) -> str:
    """APA 7th edition reference entry (plain text, no italics)."""
    meta = _prepare(paper_title, meta)
    kind, title = meta["item_type"], meta["title"]
    names = [a["name"] if not a.get("family") or is_cjk(a["name"])
             else ", ".join(p for p in (a["family"], _initials(a.get("given"), dots=True)) if p)
             for a in meta.get("authors", [])]
    if len(names) > 20:
        authors = ", ".join(names[:19]) + ", . . . " + names[-1]
    elif len(names) > 1:
        authors = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        authors = "".join(names)
    date = f"({meta['year']})." if meta.get("year") else "(n.d.)."
    head = f"{_sentence(authors)} {date} {_sentence(title)}" if authors else f"{_sentence(title)} {date}"
    pages, venue, publisher = _pages(meta.get("pages"), "–"), meta.get("venue"), meta.get("publisher")
    if kind == "journalArticle":
        issue = f"({meta['issue']})" if meta.get("issue") else ""
        source = ", ".join(p for p in (venue, (meta.get("volume") or "") + issue, pages) if p)
    elif kind in ("conferencePaper", "bookSection"):
        source = (f"In {venue}" + (f" (pp. {pages})" if pages else "") if venue else "")
        source = ". ".join(p for p in (source, publisher) if p)
    elif kind == "thesis":
        head, source = head.rstrip(".") + f" [Thesis{', ' + publisher if publisher else ''}].", ""
    elif kind == "preprint":
        source = venue or ("arXiv" if meta.get("arxiv_id") else publisher)
    else:
        source = publisher or venue
    link = f"https://doi.org/{meta['doi']}" if meta.get("doi") else meta.get("url")
    return " ".join(p for p in (head, source and _sentence(source), link) if p)


def export(papers: list[tuple[str, dict]], fmt: str) -> tuple[str, str, str]:
    """(text, mime, extension) for fmt in bibtex|ris|csljson|gbt7714|apa; citation keys are unique per export."""
    if fmt not in _FORMATS:
        raise ValueError("unsupported_citation_format")
    keys, seen = [], Counter()
    for title, meta in papers:
        key = citation_key(title, meta)
        seen[key] += 1
        keys.append(key if seen[key] == 1 else f"{key}{chr(96 + seen[key])}" if seen[key] <= 26 else f"{key}{seen[key]}")
    items = list(zip(papers, keys))
    if fmt == "bibtex":
        text = "\n".join(to_bibtex(title, meta, key) for (title, meta), key in items)
    elif fmt == "ris":
        text = "\r\n".join(to_ris(title, meta, key) for (title, meta), key in items)
    elif fmt == "csljson":
        text = json.dumps([to_csl_json(title, meta, key) for (title, meta), key in items], ensure_ascii=False, indent=2) + "\n"
    elif fmt == "gbt7714":
        text = "".join(f"[{n}] {format_gbt7714(title, meta)}\n" for n, (title, meta) in enumerate(papers, 1))
    else:
        text = "".join(f"{line}\n" for line in sorted((format_apa(t, m) for t, m in papers), key=str.casefold))
    mime, extension = _FORMATS[fmt]
    return text, mime, extension


def citations(paper_title: str, meta: dict) -> dict[str, str]:
    """One paper's citation in every supported format, as shown in the paper information panel."""
    texts = {fmt: export([(paper_title, meta)], fmt)[0].strip() for fmt in _FORMATS}
    texts["gbt7714"] = re.sub(r"^\[1\]\s*", "", texts["gbt7714"])
    return texts
