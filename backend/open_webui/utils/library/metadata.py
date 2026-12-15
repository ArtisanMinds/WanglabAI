"""Paper bibliographic details stored in LibraryPaper.metadata_json["bib"].

Workflow: after parsing, a free ``metadata`` task reads page 1 for the paper's own DOI/arXiv ID,
looks it up (Crossref/arXiv) and attaches journal metrics; the AI guide writes the rest.
Fields the reader edited are recorded in ``edited`` and are never overwritten automatically.
"""

import re
import time
from collections import Counter
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, and_, case, column, func, or_, select, true

from open_webui.utils.library import bibliography

EXTRA_LISTS = {"keywords_translation": 50, "categories": 20}
SOURCES = ("crossref", "arxiv", "openalex", "ai", "manual", "pdf")
FIRST_PAGES = 2
_WORD = re.compile(r"[^\W_]+")
_CJK = re.compile(r"[㐀-鿿]")
KeywordType = Literal["method", "task", "dataset", "concept"]
KEYWORD_TYPES = get_args(KeywordType)

CATALOG_BIB_FIELDS = ("title", "title_translation", "venue", "venue_short", "doi", "arxiv_id", "publisher")
CATALOG_TERM_LISTS = ("keywords_zh", "keywords_en", "keywords", "keywords_translation", "categories")
DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212"


def like_patterns(term: str) -> list[str]:
    """Escape LIKE characters and accept the typographic hyphens preserved by PDF parsing."""
    term = re.sub(f"[{DASHES}]", "-", term)
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return [f"%{escaped.replace('-', dash)}%" for dash in (DASHES if "-" in term else "-")]


def catalog_match(db, query: str, bib, *columns):
    """Match each query term in visible catalogue fields, including records with no search cache."""
    query = re.sub(r"\bdoi:\s+(?=10\.\d{4,9}/)", "", query, flags=re.IGNORECASE)
    terms = [bibliography.clean_doi(term) or term.rstrip(",") or term
             for term in query.split()[:8]]
    if not terms:
        return true()

    sqlite = db.get_bind().dialect.name == "sqlite"
    author_data = bib["authors"]
    if sqlite:
        authors = func.json_each(author_data).table_valued(column("value", JSON), "type")
        author = case((authors.c.type == "object", authors.c.value), else_="{}")
        legacy_name = case((authors.c.type == "text", authors.c.value))
        keywords = [func.json_each(bib[field]).table_valued("value", "type") for field in CATALOG_TERM_LISTS]
    else:
        author_array = case((func.json_typeof(author_data) == "array", author_data))
        authors = func.json_array_elements(author_array).table_valued(column("value", JSON)).render_derived()
        author = authors.c.value
        legacy_name = case((func.json_typeof(author) == "string", author.op("#>>")("{}")))
        keywords = [func.json_array_elements_text(case((func.json_typeof(bib[field]) == "array", bib[field])))
                    .table_valued("value").render_derived() for field in CATALOG_TERM_LISTS]

    fields = [*columns, *(bib[field].as_string() for field in CATALOG_BIB_FIELDS),
              bib["metrics"]["journal"].as_string()]
    names = [legacy_name, *(author[field].as_string() for field in ("name", "given", "family"))]
    abbreviations = [func.replace(bib[field].as_string(), ".", "") for field in ("venue", "venue_short")]
    conditions = []
    for term in terms:
        patterns = like_patterns(term)

        def matches(*values):
            return or_(*(value.ilike(pattern, escape="\\") for value in values for pattern in patterns))

        matches_author = select(1).select_from(authors).where(matches(*names)).exists()
        matches_keywords = [select(1).select_from(entries).where(
            matches(entries.c.value), *([entries.c.type == "text"] if sqlite else []),
        ).exists() for entries in keywords]
        abbreviation = term.replace(".", "")
        matches_abbreviation = [value.ilike(pattern, escape="\\") for pattern in like_patterns(abbreviation)
                                for value in abbreviations] if abbreviation else []
        conditions.append(or_(matches(*fields), *matches_abbreviation, matches_author, *matches_keywords))
    return and_(*conditions)


class KeywordFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    type: KeywordType
    term: str | None = Field(None, min_length=1, max_length=100)


def keyword_condition(db, bib, keyword_filter):
    """Match the type and optional bilingual term on the same catalogue entry."""
    items = bib["keywords_typed"]
    value = column("value", JSON)
    if db.get_bind().dialect.name == "sqlite":
        rows = func.json_each(items).table_valued(value, "type")
        entry = case((rows.c.type == "object", rows.c.value), else_="{}")
    else:
        array = case((func.json_typeof(items) == "array", items))
        rows = func.json_array_elements(array).table_valued(value).render_derived()
        entry = rows.c.value
    found = select(1).select_from(rows).where(entry["type"].as_string() == keyword_filter["type"])
    if term := keyword_filter.get("term"):
        found = found.where(or_(*(func.lower(entry[lang].as_string()) == func.lower(term) for lang in ("en", "zh"))))
    return found.exists()


def typed_keywords(bib, entries):
    """Keep unambiguous types for explicit, aligned bilingual keyword pairs."""
    if not isinstance(entries, list):
        return []
    pairs = {(en.casefold(), zh.casefold()): (en, zh) for en, zh in
             zip(bib.get("keywords_en") or [], bib.get("keywords_zh") or [])}
    types = {}
    for item in entries[:100]:
        if not isinstance(item, dict) or item.get("type") not in KEYWORD_TYPES:
            continue
        if not all(isinstance(item.get(lang), str) for lang in ("en", "zh")):
            continue
        key = tuple(item[lang].strip().casefold() for lang in ("en", "zh"))
        if key in pairs:
            types.setdefault(key, set()).add(item["type"])
    return [{"en": en, "zh": zh, "type": next(iter(types[key]))} for key, (en, zh) in pairs.items()
            if len(types.get(key, ())) == 1]


def reconcile_keyword_types(bib):
    if "keywords_typed" in bib:
        entries = bib.pop("keywords_typed")
        if typed := typed_keywords(keyword_fields(bib), entries):
            bib["keywords_typed"] = typed
    return bib


def keyword_language(value: str) -> str | None:
    """Recover Chinese/English legacy terms without calling another language Chinese."""
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]", value):
        return None
    if _CJK.search(value):
        return "zh"
    return "en" if re.search(r"[A-Za-z]", value) else None


def keyword_fields(bib: dict) -> dict:
    """Explicit language lists win; old source/translation lists remain readable."""
    out = {}
    for language in ("zh", "en"):
        field = f"keywords_{language}"
        if field in bib:
            out[field] = bibliography._keywords(bib.get(field))
            continue
        terms = []
        for legacy in ("keywords", "keywords_translation"):
            # A known third-language source list must not be relabelled as English.
            if legacy == "keywords" and bib.get("language") and not str(bib["language"]).lower().startswith(("en", "zh")):
                continue
            terms.extend(term for term in bibliography._keywords(bib.get(legacy)) if keyword_language(term) == language)
        if terms:
            out[field] = bibliography._keywords(terms)
    return out


def _protected_keywords(current: dict, edited: set) -> set:
    protected = {field for field in edited if field in {"keywords_zh", "keywords_en"}}
    for field in edited & {"keywords", "keywords_translation"}:
        languages = {keyword_language(term) for term in current.get(field) or []} - {None}
        protected.update(f"keywords_{language}" for language in (languages or {field[-2:] for field in protected} or {"zh", "en"}))
    return protected


def clean(bib: dict) -> dict:
    """Canonical bibliographic fields plus the Library's own bounded extras."""
    bib = bib if isinstance(bib, dict) else {}
    out = bibliography.normalize(bib)
    out.update(keyword_fields(bib))
    if typed := typed_keywords(out, bib.get("keywords_typed")):
        out["keywords_typed"] = typed
    for field, limit in EXTRA_LISTS.items():
        values = bibliography._keywords(bib.get(field))[:limit]
        if values:
            out[field] = values
    summary = bibliography._text(bib.get("summary"), 4000)
    if summary:
        out["summary"] = summary
    if isinstance(bib.get("metrics"), dict):
        out["metrics"] = bib["metrics"]
    if bib.get("source") in SOURCES:
        out["source"] = bib["source"]
    if isinstance(bib.get("updated_at"), int):
        out["updated_at"] = bib["updated_at"]
    citations = bib.get("citations")
    if isinstance(citations, dict):
        kept = {key: citations[key] for key in ("cited_by_count", "references_count", "checked_at")
                if isinstance(citations.get(key), int) and not isinstance(citations.get(key), bool)}
        if kept:
            out["citations"] = kept
    provenance = bib.get("provenance")
    if isinstance(provenance, dict):
        kept = {field: source for field, source in provenance.items()
                if field in bibliography.METADATA_FIELDS and source in SOURCES}
        if kept:
            out["provenance"] = kept
    edited = [field for field in bib.get("edited") or [] if field in bibliography.METADATA_FIELDS
              or field in EXTRA_LISTS or field == "summary"]
    if edited:
        out["edited"] = sorted(set(edited))
    return out


def with_metrics(bib: dict) -> dict:
    metrics = bibliography.journal_metrics(bib.get("issn") or [], bib.get("venue"), bib.get("venue_short")) \
        if bib.get("item_type", "journalArticle") in {"journalArticle", "other"} else None
    bib = {key: value for key, value in bib.items() if key != "metrics"}
    return {**bib, "metrics": metrics} if metrics else bib


def with_author_evidence(bib, extracted):
    """Attach verified byline evidence and roles to unique names on the same paper."""
    def named(authors):
        return [(" ".join(str(a.get("name") or "").split()).casefold() if isinstance(a, dict) else "")
                for a in authors]

    authors = bib.get("authors") or []
    source = extracted.get("authors") or []
    if not authors or not source:
        return bib
    names, printed = named(authors), named(source)
    unique = {key for key, count in Counter(names).items() if key and count == 1}
    unique &= {key for key, count in Counter(printed).items() if count == 1}
    matched = {key: row for key, row in zip(printed, source) if key in unique}
    result = list(authors)
    for index, (name, author) in enumerate(zip(names, authors)):
        if not (source_author := matched.get(name)):
            continue
        evidence = list(author.get("evidence") or [])
        roles = {}
        for entry in source_author.get("evidence") or []:
            if (isinstance(entry, dict) and type(entry.get("page_index")) is int and entry["page_index"] >= 0
                    and entry.get("region_id") and entry.get("text")):
                if entry not in evidence and len(evidence) < 20:
                    evidence.append(entry)
                role = entry.get("role")
                if role in {"co_first", "corresponding"} and source_author.get(role) is True and entry in evidence:
                    roles[role] = True
        if roles or evidence != (author.get("evidence") or []):
            result[index] = {**author, "evidence": evidence, **roles}
    return {**bib, "authors": result} if result != authors else bib


def merge(current: dict, incoming: dict, *, source: str, fill_only: bool = False) -> dict:
    """Apply fetched or suggested values without touching fields the reader edited."""
    current, incoming = clean(current), clean(incoming)
    edited = set(current.get("edited") or [])
    protected_keywords = _protected_keywords(current, edited)
    merged, changed = dict(current), False
    provenance = dict(current.get("provenance") or {})
    for field, value in incoming.items():
        if field in {"edited", "source", "updated_at", "metrics", "citations", "provenance"} or field in edited or field in protected_keywords:
            continue
        if field in {"keywords", "keywords_translation"} and any(
                f"keywords_{keyword_language(term)}" in protected_keywords for term in value):
            continue
        if fill_only and current.get(field):
            continue
        # A value the publisher corrected is not replaced by what a model reads off the page.
        if source == "ai" and field in provenance:
            continue
        if merged.get(field) != value:
            merged[field], changed = value, True
            provenance.pop(field, None)
    if source == "ai" and "authors" in provenance and "authors" not in edited:
        enriched = with_author_evidence(merged, incoming)
        changed |= enriched is not merged
        merged = enriched
    merged.pop("provenance", None)
    if provenance:
        merged["provenance"] = provenance
    if changed:
        # AI only fills gaps, so a publisher or reader source stays the record's provenance.
        keep = source == "ai" and current.get("source") in {"crossref", "arxiv", "manual"}
        merged.update(source=current["source"] if keep else source, updated_at=int(time.time()))
    return with_metrics(reconcile_keyword_types(merged))


def user_edit(current: dict, submitted: dict) -> dict:
    """The reader's save: changed fields become protected from automatic updates."""
    current = clean(current)
    submitted = dict(submitted)
    changed_languages = {language for language in ("zh", "en") if f"keywords_{language}" in submitted
                         and bibliography._keywords(submitted[f"keywords_{language}"]) != (current.get(f"keywords_{language}") or [])}
    # Old clients can still edit source/translation lists after canonical fields were added.
    for legacy in ("keywords", "keywords_translation"):
        if legacy in submitted and bibliography._keywords(submitted[legacy]) != (current.get(legacy) or []):
            languages = {keyword_language(term) for term in [*(current.get(legacy) or []), *bibliography._keywords(submitted[legacy])]} - {None}
            for language in languages:
                field = f"keywords_{language}"
                if submitted.get(field) == current.get(field):
                    submitted.pop(field, None)
    # Explicit language edits also update the old aliases used by older clients and exports.
    original_language = "zh" if str(submitted.get("language") or "").lower().startswith("zh") else "en"
    for legacy in ("keywords", "keywords_translation"):
        if legacy == "keywords" and submitted.get("language") and not str(submitted["language"]).lower().startswith(("en", "zh")):
            continue
        values = bibliography._keywords(submitted.get(legacy))
        languages = {keyword_language(term) for term in values} - {None}
        if not languages:
            languages = {original_language if legacy == "keywords" else ("en" if original_language == "zh" else "zh")}
        replaced = languages & changed_languages
        if replaced:
            submitted[legacy] = [term for term in values if keyword_language(term) not in replaced]
            for language in sorted(replaced):
                submitted[legacy].extend(bibliography._keywords(submitted.get(f"keywords_{language}")))
    submitted["keywords_typed"] = current.get("keywords_typed")
    submitted = clean(submitted)
    fields = (set(bibliography.METADATA_FIELDS) | set(EXTRA_LISTS) | {"summary"})
    changed = {field for field in fields if current.get(field) != submitted.get(field)}
    if "authors" in changed:
        # Persisting an opaque UI identity alone is not a reader's change to bibliographic facts.
        without_ids = lambda authors: [{key: value for key, value in author.items() if key != "id"}
                                       for author in authors or []]
        if without_ids(current.get("authors")) == without_ids(submitted.get("authors")):
            changed.discard("authors")
    result = {key: value for key, value in submitted.items()
              if key not in {"source", "updated_at", "edited", "citations", "provenance"}}
    # Counts and per-field sources are the server's; an edited field is the reader's from now on.
    result.update({key: current[key] for key in ("citations",) if key in current})
    provenance = {field: source for field, source in (current.get("provenance") or {}).items() if field not in changed}
    if provenance:
        result["provenance"] = provenance
    result["edited"] = sorted(set(current.get("edited") or []) | changed)
    result["source"] = "manual" if changed else current.get("source", "manual")
    result["updated_at"] = int(time.time()) if changed else current.get("updated_at", int(time.time()))
    return with_metrics(clean(result))


def page_text(blocks: list[dict], pages: int = FIRST_PAGES) -> str:
    """Page texts joined by form feeds, as bibliography.find_identifiers expects."""
    texts: dict[int, list[str]] = {}
    for block in blocks:
        if block["page_index"] < pages:
            texts.setdefault(block["page_index"], []).append(block["text"])
    return "\f".join("\n".join(texts.get(index, [])) for index in range(pages))


def title_matches(title: str, text: str) -> bool:
    """Check that the candidate title appears in the paper's extracted text."""
    if not title:
        return False
    text = text.casefold()
    if _CJK.search(title):
        characters = [c for c in title if _CJK.match(c)]
        return sum(c in text for c in characters) >= 0.7 * len(characters)
    title_words = _WORD.findall(title.casefold())
    if not title_words:
        return False
    printed_words = _WORD.findall(text)
    unwrapped_words = _WORD.findall(text.replace("-\n", "")) if "-\n" in text else printed_words
    significant = [word for word in title_words if len(word) >= 3]
    if len(significant) < 3:
        # A partial match can confuse a filename in the PDF watermark with its title.
        phrase = f" {' '.join(title_words)} "
        return any(phrase in f" {' '.join(words)} " for words in (printed_words, unwrapped_words))
    available = set(printed_words) | set(unwrapped_words)
    return sum(word in available for word in significant) >= 0.7 * len(significant)


def native_publication_doi(path, title):
    """Use the original PDF's first page, independent of recognized guide text."""
    import pymupdf

    if not title:
        return None
    try:
        with pymupdf.open(path) as pdf:
            if pdf.is_pdf and not pdf.needs_pass and pdf.page_count:
                return bibliography.publication_doi(pdf[0].get_text(), title)
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def apply_native_doi(bib: dict, doi: str | None) -> dict:
    """Record verified source text while retaining DOI edits and field provenance."""
    provenance = bib.get("provenance") or {}
    if not doi or "doi" in (bib.get("edited") or []) or "doi" in provenance:
        return bib
    return {**bib, "doi": doi, "provenance": {**provenance, "doi": "pdf"}}


async def lookup(identifier: dict, *, client=None) -> tuple[dict | None, str | None]:
    """(record, source) for {"doi", "arxiv_id"}; a journal DOI reported by arXiv is preferred."""
    if identifier.get("doi"):
        record = await bibliography.crossref_lookup(identifier["doi"], client=client)
        if record:
            return record, "crossref"
    if identifier.get("arxiv_id"):
        record = await bibliography.arxiv_lookup(identifier["arxiv_id"], client=client)
        if record and record.get("doi") and not record["doi"].startswith("10.48550/"):
            published = await bibliography.crossref_lookup(record["doi"], client=client)
            if published:
                return {**published, "arxiv_id": record.get("arxiv_id")}, "crossref"
        if record:
            return record, "arxiv"
    return None, None


# What a publisher record may correct, and what it only supplies when the paper has none.
REFRESH_FIELDS = ("item_type", "venue", "venue_short", "publisher", "issn", "isbn", "year", "month", "day",
                  "volume", "issue", "pages", "doi", "url", "references", "title", "abstract", "language", "authors")
REFRESH_FILL_ONLY = {"title", "abstract", "language", "authors", "venue_short", "url"}


async def refresh(bib: dict, title: str, *, client=None) -> tuple[dict | None, str | None, dict]:
    """(publisher record, its source, citation counts) for a paper, by DOI or else by title.

    Crossref gives the published record (a preprint found under its title is replaced by the
    journal or proceedings version); OpenAlex gives the citation counts and stands in when
    Crossref has no record. Both are free and receive only the DOI or the title.
    """
    doi = bib.get("doi")
    preprint = bool(doi and doi.startswith("10.48550/")) or (not doi and bool(bib.get("arxiv_id")))
    name = bib.get("title") or title
    record = source = None
    failures = 0
    try:
        if doi and not preprint:
            record = await bibliography.crossref_lookup(doi, client=client)
        if record is None and name:
            record = await bibliography.crossref_search(name, client=client)
            if record and preprint and record.get("item_type") == "preprint":
                record = None
        if record:
            source = "crossref"
    except ValueError:
        failures += 1
    counts = {}
    try:
        found = record.get("doi") if record else None
        other, counts = await bibliography.openalex_lookup(found or (None if preprint else doi),
                                                           None if found or (doi and not preprint) else name,
                                                           client=client)
        if record is None and other and not (preprint and other.get("item_type") == "preprint"):
            record, source = other, "openalex"
    except ValueError:
        failures += 1
    if failures == 2:
        raise ValueError("bibliography_unavailable")
    return record, source, counts


def apply_refresh(current: dict, record: dict | None, *, source: str | None, counts: dict) -> dict:
    """Merge a refresh: reader-edited fields stay, publisher values correct the rest, counts are dated."""
    current = clean(current)
    edited = set(current.get("edited") or [])
    out, provenance = dict(current), dict(current.get("provenance") or {})
    for field, value in clean(record or {}).items():
        if field not in REFRESH_FIELDS or field in edited or (field in REFRESH_FILL_ONLY and current.get(field)):
            continue
        if out.get(field) != value:
            out[field], provenance[field] = value, source
    if provenance:
        out["provenance"] = provenance
    if not out.get("source") and source:
        out["source"] = source
    out["citations"] = {**(current.get("citations") or {}), **counts, "checked_at": int(time.time())}
    if "references_count" not in out["citations"] and out.get("references"):
        out["citations"]["references_count"] = len(out["references"])
    return with_metrics(clean(out))


def automatic_title(title, document, bib):
    if document is None or "title" in (bib.get("edited") or []) or (bib.get("provenance") or {}).get("title"):
        return False
    if title in {document.filename, Path(document.filename).stem}:
        return True
    embedded = " ".join(str((getattr(document, "meta", None) or {}).get("title") or "").split())
    return bool(embedded and title == embedded == bib.get("title"))


def store(paper, document, bib: dict):
    """Save a fetched or suggested record on the paper."""
    from open_webui.utils.library.service import refresh_search

    previous = (paper.metadata_json or {}).get("bib") or {}
    if bib.get("title") and "title" not in (bib.get("edited") or []) and automatic_title(paper.title, document, previous):
        paper.title = bib["title"][:1000]
    paper.metadata_json = {**(paper.metadata_json or {}), "bib": bib}
    paper.title = bibliography.normalize({"title": paper.title}).get("title", paper.title)
    paper.updated_at = int(time.time())
    refresh_search(paper)


def store_parsed_title(db, paper, document, blocks):
    from open_webui.models.library import LibraryGroupShare

    title = " ".join(str((document.meta or {}).get("title") or "").split())
    placeholders = {document.filename, Path(document.filename).stem}
    if not title or title in placeholders or paper.title not in placeholders:
        return
    if not title_matches(title, page_text(blocks, 1)):
        return
    bib = merge((paper.metadata_json or {}).get("bib") or {}, {"title": title}, source="pdf", fill_only=True)
    store(paper, document, bib)
    if paper.title in placeholders or not (group := (paper.metadata_json or {}).get("group_upload")):
        return
    shares = db.query(LibraryGroupShare).filter_by(group_id=group, paper_id=paper.id, document_id=document.id,
                                                   sha256=document.sha256, revoked_at=None).filter(
        LibraryGroupShare.title.in_(placeholders)).with_for_update()
    for share in shares:
        share.title = paper.title
        data = share.data or {}
        share.data = {**data, "bib": {**{"title": paper.title}, **(data.get("bib") or {})}}


def _apply(job, update, result):
    def apply(db, current):
        from open_webui.models.library import LibraryDocument
        from open_webui.utils.library.service import require_paper

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        store(paper, db.get(LibraryDocument, paper.document_id), update(dict((paper.metadata_json or {}).get("bib") or {})))
        current.result = result
    return apply


async def run_metadata(job, document, blocks, *, client=None):
    """Free lookup; returns (result, apply) for finish_job."""
    text = page_text(blocks)
    pdf = {key: value for key, value in (document.get("meta") or {}).items()
           if key in {"title", "subject", "keywords", "doi"} and isinstance(value, str)}
    found = bibliography.find_identifiers(text, pdf)
    if not found["doi"] and not found["arxiv_id"]:
        return {"status": "no_identifier"}, None
    try:
        record, source = await lookup(found, client=client)
    except ValueError:
        return {"status": "unavailable", **found}, None
    if not record:
        return {"status": "not_found", **found}, \
            _apply(job, lambda bib: merge(bib, {k: v for k, v in found.items() if v}, source="pdf", fill_only=True),
                   {"status": "not_found", **found})
    if not title_matches(record.get("title", ""), text):
        return {"status": "unverified", **found}, None
    result = {"status": "found", "source": source, **found}
    return result, _apply(job, lambda bib: merge(bib, record, source=source), result)
