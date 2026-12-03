"""Re-read a missing translation's source in its current original PDF."""

import asyncio
import re
from collections import Counter

from open_webui.models.library import LibraryArtifact, LibraryDocument
from open_webui.utils.library import citation_style, groups, guide, service
from open_webui.utils.library.model_gateway import (
    OutputTruncated, TRANSLATION_VERSION, cache_key, translate_passage, translation_key,
)


_RECOVERY_VERSION = "printed-source-v1"
_PLACEHOLDER = re.compile(r"⟪formula:[0-9a-f]+⟫")
_EQUATION_NUMBERS = re.compile(r"(?<!\w)(?:Eq(?:s|ns)?\.?|equations?)\s*(?P<numbers>\([1-9]\d*\)(?:\s*(?:(?:,\s*)?(?:and|or)\s+|[,–-]\s*)\([1-9]\d*\))*)", re.I)
_EQUATION_NUMBER = re.compile(r"\([1-9]\d*\)")


def _citation_spans(text, styles):
    spans = [(start, end) for start, end, _, _ in citation_style._recovery_markers(text, styles)]
    if "author-year" in styles:
        spans.extend(match.span() for match in citation_style._author_year_markers(text))
    return spans


def _protect(text, styles, block_id):
    citation_spans = set(_citation_spans(text, styles))
    equations = {number.span() for item in _EQUATION_NUMBERS.finditer(text)
                 for number in _EQUATION_NUMBER.finditer(text, *item.span("numbers"))}
    normalized = text.translate(citation_style._PRINTED_CHARS).translate(citation_style._RECOVERY_CHARS)
    numbered = {marker.span() for marker in citation_style._MARKER.finditer(normalized)
                if marker.lastgroup in styles}
    spans = sorted({*citation_spans, *numbered, *equations,
                    *(item.span() for item in citation_style._MATH.finditer(text)),
                    *(item.span() for item in citation_style._MEMBERSHIP_INTERVAL.finditer(normalized))},
                   key=lambda span: (span[0], -span[1]))
    parts, values, citations = [], {}, set()
    cursor = 0
    for start, end in spans:
        # An outer protected span already preserves an inner citation or equation token.
        if start < cursor:
            if end > cursor:
                raise ValueError("translation_source_unconfirmed")
            continue
        token = f"⟪formula:{cache_key(block_id, start, end)[:12]}⟫"
        parts.extend((text[cursor:start], token))
        values[token] = text[start:end]
        if any(start <= first and last <= end for first, last in citation_spans | equations):
            citations.add(token)
        cursor = end
    return "".join([*parts, text[cursor:]]), values, citations


async def _translate(block, source, styles, *, model_id, language, glossary, instructions, complete):
    protected, values, citations = _protect(source, styles, block["id"])
    guidance = " ".join(filter(None, (instructions,
        "Keep each citation placeholder with its original claim and preserve every citation number. "
        "Translate every sentence and keep scientific terms and units precise.")))
    value, receipt = await translate_passage(protected, model_id=model_id, target_language=language,
        glossary=glossary, instructions=guidance, kind=block["kind"], complete=complete, allow_split=False)
    markers = _PLACEHOLDER.findall(value)
    if (Counter(item for item in markers if item in citations) != Counter(item for item in values if item in citations)
            or _citation_spans(_PLACEHOLDER.sub("", value), styles)):
        raise ValueError("translation_citations_changed")
    return {"block_id": block["id"], "page_index": block["page_index"], "bbox": block.get("bbox"),
            "source": source, "source_block_text": block["text"],
            "translation": _PLACEHOLDER.sub(lambda match: values[match[0]], value),
            "target_language": language, "model_id": model_id, "glossary_hash": cache_key(glossary),
            **({"instructions_hash": cache_key(instructions)} if instructions else {}),
            "formulas": [], "version": TRANSLATION_VERSION, "native_repair": True,
            "receipt": {key: value for key, value in receipt.items() if key != "text"}}


def _save(job, document, key, translated, progress):
    from open_webui.utils.library.jobs import _save_artifact

    def apply(db, current):
        group_id = (current.options or {}).get("_guide_group_id")
        if group_id:
            groups._lock_group(db, group_id)
        paper = service.require_paper(db, current.user_id, current.paper_id, lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=paper.user_id).one()
        service.require_guide_retry_payer(db, paper, source, current.options)
        _save_artifact(job, document, key, "translation", translated, progress=progress)(db, current)
        db.flush()
        artifact = db.query(LibraryArtifact).filter_by(user_id=paper.user_id, paper_id=paper.id,
            document_id=source.id, kind="translation", cache_key=key).one()
        groups.refresh_shared_guide_evidence(db, paper, source, current, artifact)

    return apply


async def run(job, document, path, blocks, *, language, glossary, instructions, complete, checkpoint, ensure_active):
    from open_webui.utils.library.jobs import _cached, _save_artifact

    model_id = job["model_id"]
    styles = await asyncio.to_thread(citation_style.citation_styles, str(path), document["sha256"])
    completed, failed = 0, []
    page_info = {page["page_index"]: page for page in (document.get("meta") or {}).get("pages", [])}
    guide_pages = {}

    def progress():
        return {"completed": completed, "total": len(blocks), "failed_blocks": failed.copy(), "target_language": language}

    for block in blocks:
        await ensure_active()
        try:
            index = block["page_index"]
            if index not in guide_pages:
                page_key = guide.page_key(document["sha256"], model_id, language, glossary, index, instructions,
                    reasoning_effort=(job.get("options") or {}).get("_guide_cache_effort"))
                page = await asyncio.to_thread(guide.find_shared, page_key, page=page_info.get(index))
                if page:
                    printed = await asyncio.to_thread(citation_style.printed_citation_lines, path, index, styles)
                    checked, _ = guide.check_page_citations(page["regions"], styles,
                        (page.get("quality") or {}).get("citation_issues", []), printed_lines=printed)
                    guide_pages[index] = {region["region_id"]: {**region,
                        "citation_draft": original.get("citation_draft", ""), "source_block_text": original["text"]}
                        for original, region in zip(page["regions"], checked, strict=True)}
                else:
                    guide_pages[index] = {}
            region = guide_pages[index].get((block.get("meta") or {}).get("region_id"))
            source = await asyncio.to_thread(citation_style.verified_pdf_source, str(path), block, styles)
            if (not source and region and region["source_block_text"] == block["text"]
                    and region.get("bbox_source") == "text_layer" and region.get("source_lines")
                    and region.get("translation")):
                # Reuse the page's checked draft when native math fonts cannot round-trip.
                # check_page_citations above has reapplied the original printed citations.
                source = region["text"]
            if not source:
                raise ValueError("translation_source_unconfirmed")
            key = translation_key({**block, "text": source}, user_id=job["user_id"], revision=document["sha256"],
                model_id=model_id, target_language=language, glossary=glossary, instructions=instructions)
            cache = cache_key("translation-recovery", _RECOVERY_VERSION, key)
            saved = await asyncio.to_thread(_cached, job, cache)
            if saved:
                value = saved["data"]["translation"]
            else:
                value = None
                draft = (region.get("translation") or region.get("citation_draft")) if region else None
                if (region and region["source_block_text"] == block["text"] and draft
                        and Counter(citation_style.citation_sequence(source, styles))
                        == Counter(citation_style.citation_sequence(draft, styles))):
                    if (citation_style._MATH.search(block["text"])
                            and citation_style.citation_sequence(block["text"], styles)
                            == citation_style.citation_sequence(source, styles)):
                        source = block["text"]
                    value = {"block_id": block["id"], "page_index": index, "bbox": block.get("bbox"),
                        "source": source, "source_block_text": block["text"], "translation": draft,
                        "target_language": language, "model_id": model_id, "glossary_hash": cache_key(glossary),
                        **({"instructions_hash": cache_key(instructions)} if instructions else {}),
                        "formulas": [], "version": TRANSLATION_VERSION, "native_repair": True}
                if value is None:
                    attempt_key = cache_key(cache, "attempt", job["id"])
                    attempt = await asyncio.to_thread(_cached, job, attempt_key)
                    if attempt and not attempt["data"].get("receipt"):
                        raise ValueError("translation_recovery_attempted")
                    if not attempt:
                        await checkpoint(_save_artifact(job, document, attempt_key, "translation_recovery",
                            {"status": "attempted", "block_id": block["id"], "job_id": job["id"]}, progress=progress()))

                    async def recover_complete(*args, **kwargs):
                        if attempt:
                            return attempt["data"]["receipt"]
                        receipt = await complete(*args, **kwargs)
                        await checkpoint(_save_artifact(job, document, attempt_key, "translation_recovery",
                            {"status": "attempted", "block_id": block["id"], "job_id": job["id"],
                             "receipt": receipt}, progress=progress()))
                        return receipt

                    value = await _translate(block, source, styles, model_id=model_id, language=language, glossary=glossary,
                        instructions=instructions, complete=recover_complete)
                await checkpoint(_save_artifact(job, document, cache, "translation_recovery",
                    {"status": "ready", "translation": value, "block_id": block["id"], "job_id": job["id"]}, progress=progress()))
            completed += 1
            key = translation_key({**block, "text": value["source"]}, user_id=job["user_id"], revision=document["sha256"],
                model_id=model_id, target_language=language, glossary=glossary, instructions=instructions)
            await checkpoint(_save(job, document, key, value, progress()))
        except ValueError as error:
            if not isinstance(error, OutputTruncated) and str(error) not in {"translation_source_unconfirmed",
                    "translation_recovery_attempted", "translation_citations_changed", "translation_formula_changed",
                    "invalid_translation", "invalid_model_result"}:
                raise
            failed.append({"block_id": block["id"], "page_index": block["page_index"], "error": str(error)})
    return progress()
