"""On-demand library jobs with durable checkpoints and bounded recovery.

Durable claim/checkpoint/cancel fencing is supplied by service.py. Every paid
block is cached as soon as it finishes; a new explicit task reuses those blocks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import time
import uuid
from functools import partial

from aiohttp import ClientConnectionError, ClientPayloadError
from fastapi import HTTPException

from open_webui.utils.library.graph_index import GRAPH_VERSION, extract_graph, merge_graphs
from open_webui.utils.library.model_gateway import (
    DEFAULT_MODEL_TASKS, OutputTruncated, cache_key, funded_model_catalog, json_response,
    openwebui_complete, translate_block, translation_key,
)
from open_webui.utils.library.parse import parse_pdf_isolated
from open_webui.utils.library.source_text import without_nul as _without_nul
from open_webui.utils.library.translation_source import same_language

log = logging.getLogger(__name__)
_CPU_SLOTS = asyncio.Semaphore(1)
_AI_SLOTS = asyncio.Semaphore(2)


class JobStopped(Exception):
    pass


def _guide_provider_failure(error, stage):
    """The OpenAI adapter wraps the original transport exception in HTTPException."""
    cause = error
    while cause is not None:
        if isinstance(cause, BaseExceptionGroup):
            failures = {_guide_provider_failure(item, stage) for item in cause.exceptions}
            if len(failures) == 1 and None not in failures:
                return failures.pop()
        if isinstance(cause, TimeoutError):
            return f"guide_{stage}_timeout"
        if isinstance(cause, (ClientConnectionError, ClientPayloadError, ConnectionError)):
            return f"guide_{stage}_disconnected"
        cause = cause.__cause__ or cause.__context__
    if isinstance(error, HTTPException) and (
        error.status_code in {408, 429, 502, 503, 504}
        or (error.status_code == 500 and error.detail == "library_provider_http_error")
    ):
        return f"guide_{stage}_unavailable"
    return None


async def _while_active(awaitable, stopped):
    """Stop local parser/GPU subprocesses promptly after a cancellation fence."""
    work = asyncio.ensure_future(awaitable)
    cancellation = asyncio.create_task(stopped.wait())
    try:
        await asyncio.wait((work, cancellation), return_when=asyncio.FIRST_COMPLETED)
        if cancellation.done() and stopped.is_set():
            work.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await work
            raise JobStopped()
        return await work
    finally:
        cancellation.cancel()
        if not work.done():
            work.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await work
        with contextlib.suppress(asyncio.CancelledError):
            await cancellation


def _source(job):
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryBlock
    from open_webui.utils.library import funding
    from open_webui.utils.library.service import GUIDE_RETRY_KEY, LEGACY_GUIDE_RETRY_KEY, SUPPLEMENT_TASKS, require_guide_retry_payer, require_paper, require_document, record_dict
    from open_webui.utils.library.storage import get_document_path

    with get_db() as db:
        paper = require_paper(db, job["user_id"], job["paper_id"])
        document = require_document(db, paper)
        if (paper.metadata_json or {}).get("supplement_of") and job["kind"] not in SUPPLEMENT_TASKS:
            raise ValueError("unsupported_supplement_task")
        options = job["options"]
        if job["kind"] in DEFAULT_MODEL_TASKS and (paper.metadata_json or {}).get("group_share_id"):
            group_id = funding.paper_task_group(db, paper)
            payer = funding.require_group_payer(db, group_id)
            if options.get("_payer_id", payer.id) != payer.id:
                raise HTTPException(409, funding.GROUP_PAYER_UNAVAILABLE)
            options.update(_payer_id=payer.id, _guide_group_id=group_id)
            job["shared_reader_payer"] = payer
        resuming_guide = job["kind"] == "guide" and options.get("_guide_resume")
        if (resuming_guide or (job["kind"] == "guide" and (job.get("idempotency_key") or "").startswith((GUIDE_RETRY_KEY, LEGACY_GUIDE_RETRY_KEY)))
                or (job["kind"] in {"translate", "guide"} and options.get("rerecognize_source") is True)):
            require_guide_retry_payer(db, paper, document, options)
        if document.sha256 != options["_source_revision"]:
            raise ValueError("document_revision_changed")
        parse_version = (options.get("_guide_saved_parse_version") or (job.get("result") or {}).get("parse_version")) if resuming_guide else None
        if job["kind"] != "parse" and document.parse_version != (parse_version or options["_parse_version"]):
            raise ValueError("document_parser_changed")
        blocks = db.query(LibraryBlock).filter_by(user_id=job["user_id"], document_id=document.id,
                                                  parse_version=document.parse_version)
        requested_ids = options.get("block_ids") if job["kind"] in {"translate", "index"} else None
        requested_pages = options.get("page_indices") if job["kind"] in {"translate", "index"} else None
        if requested_ids is not None:
            if not isinstance(requested_ids, list) or not requested_ids:
                raise ValueError("empty_block_selection")
            blocks = blocks.filter(LibraryBlock.id.in_(requested_ids))
        if requested_pages is not None:
            if not isinstance(requested_pages, list) or not requested_pages:
                raise ValueError("empty_page_selection")
            blocks = blocks.filter(LibraryBlock.page_index.in_(requested_pages))
        data = [record_dict(row) for row in blocks.order_by(LibraryBlock.page_index, LibraryBlock.block_index).all()]
        if requested_ids is not None and set(requested_ids) != {b["id"] for b in data}:
            raise ValueError("source_block_not_found")
        source_language = ((paper.metadata_json or {}).get("bib") or {}).get("language")
        return {**record_dict(document), "source_language": source_language}, get_document_path(document), data


def _cached(job, key):
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact

    with get_db() as db:
        item = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                                                  cache_key=key).first()
        return {"id": item.id, "data": item.data} if item and not item.data.get("translation_stale") else None


def _cached_translation(job, document, key, block, *, language, glossary, instructions, printed_source=None):
    """Recognized blocks can retain translations whose original cache key used old IDs."""
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact
    from open_webui.utils.library.model_gateway import TRANSLATION_VERSION
    from open_webui.utils.library.translation_source import saved_source

    with get_db() as db:
        rows = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
            document_id=document["id"], kind="translation", model_id=job["model_id"],
            source_version=f"{document['sha256']}:{document['parse_version']}").filter(
                LibraryArtifact.data["block_id"].as_string() == block["id"]).order_by(
                    LibraryArtifact.data["manually_edited"].as_boolean().is_(True).desc(),
                    (LibraryArtifact.cache_key == key).desc(),
                    LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc())
        for row in rows:
            data = row.data or {}
            source_matches = saved_source(data) == block["text"] or (
                "source_block_text" not in data and printed_source is not None and data.get("source") == printed_source)
            if (not data.get("translation_stale") and (data.get("translation") or "").strip() and source_matches
                    and data.get("model_id") == job["model_id"] and data.get("target_language") == language
                    and data.get("version") == TRANSLATION_VERSION and data.get("glossary_hash") == cache_key(glossary)
                    and data.get("instructions_hash") == (cache_key(instructions) if instructions else None)):
                return {"id": row.id, "data": data}
    return None


def _translation_fingerprint(translations):
    return cache_key(sorted(translations, key=lambda value: value["block_id"]))


def _render_inputs(job, document):
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact, LibraryBlock
    from open_webui.utils.library import service

    ids = job["options"].get("translation_artifact_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 20000:
        raise ValueError("select_saved_translations")
    with get_db() as db:
        selected = db.query(LibraryArtifact).filter(
            LibraryArtifact.id.in_(ids), LibraryArtifact.user_id == job["user_id"],
            LibraryArtifact.paper_id == job["paper_id"], LibraryArtifact.document_id == document["id"],
            LibraryArtifact.kind == "translation",
            LibraryArtifact.source_version == f"{document['sha256']}:{document['parse_version']}",
        )
        rows = selected.all()
        if {row.id for row in rows} != set(ids):
            raise ValueError("translation_artifact_not_found")
        languages = {row.data.get("target_language") for row in rows}
        if len(languages) != 1 or not all(isinstance(value, str) and value.strip() for value in languages):
            raise ValueError("translation_settings_mismatch")
        if len({row.data["block_id"] for row in rows}) != len(rows):
            raise ValueError("duplicate_block_translations")
        paper = service.require_paper(db, job["user_id"], job["paper_id"])
        source = service.require_document(db, paper)
        legacy = service.legacy_translation_ids(db, [(paper, source)], next(iter(languages)))
        matching = selected.join(LibraryBlock, service.translation_block_match(legacy)).filter(
            LibraryBlock.parse_version == document["parse_version"])
        if {row.id for row in matching} != set(ids):
            raise ValueError("translation_source_mismatch")
        identities = list(zip(*[(row.model_id, row.data["target_language"],
                               row.data.get("glossary_hash"), row.data.get("version")) for row in rows]))
        identity = tuple(values[0] if len(set(values)) == 1 else None for values in identities)
        layout_row = db.query(LibraryArtifact).filter_by(
            user_id=job["user_id"], paper_id=job["paper_id"], kind="layout",
            source_version=f"{document['sha256']}:{document['parse_version']}",
        ).order_by(LibraryArtifact.created_at.desc()).first()
        layout = layout_row.data if layout_row else {"pages": [
            {"page_index": page["page_index"], "regions": page.get("regions", [])}
            for page in (document.get("meta") or {}).get("pages", [])]}
        if not layout.get("pages"):
            layout = None
        return [row.data for row in rows], layout, identity


def _save_artifact(job, document, key, kind, data, *, progress, reviewed_from=None, verified_doi=None):
    def apply(db, current):
        from open_webui.models.library import LibraryArtifact, LibraryDocument

        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != document["sha256"] or source.parse_version != document["parse_version"]:
            raise ValueError("document_revision_changed")
        source_version = f"{source.sha256}:{source.parse_version}"
        if kind == "pdf_export":
            # Lock the selected translations through publication. An editor
            # either invalidates this export afterwards or wins before this check.
            selected = db.query(LibraryArtifact).filter(
                LibraryArtifact.id.in_(data["translation_artifact_ids"]),
                LibraryArtifact.user_id == job["user_id"], LibraryArtifact.paper_id == job["paper_id"],
                LibraryArtifact.document_id == document["id"], LibraryArtifact.kind == "translation",
                LibraryArtifact.source_version == f"{document['sha256']}:{document['parse_version']}",
            ).order_by(LibraryArtifact.id).with_for_update().all()
            if (len(selected) != len(set(data["translation_artifact_ids"]))
                    or _translation_fingerprint([row.data for row in selected]) != data["translation_fingerprint"]):
                raise ValueError("translation_revision_changed")
        existing = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"], cache_key=key)
        exists = (existing.with_for_update() if kind == "translation" else existing).first()
        corrected_page = (kind == "guide_page" and (job.get("options") or {}).get("rerecognize_source") is True
                          and data.get("job_id") == job["id"])
        created_at = int(time.time())
        if corrected_page:
            latest = db.query(LibraryArtifact.created_at).filter_by(kind=kind, cache_key=key).order_by(
                LibraryArtifact.created_at.desc()).first()
            created_at = max(created_at, latest[0] + 1) if latest else created_at
        if exists is None:
            db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
                                  document_id=document["id"], kind=kind, cache_key=key,
                                  model_id=data.get("model_id") if kind == "pdf_export" else job["model_id"],
                                  source_version=source_version,
                                  data={"revision": 1, **data} if kind == "translation" else data,
                                  created_at=created_at))
        elif kind == "translation" and exists.kind == kind and exists.document_id == source.id and exists.source_version == source_version:
            # A retry can fill a blank or withheld cache entry. A concurrent edit wins.
            previous = exists.data
            if not previous.get("manually_edited") and (
                previous.get("translation_stale") or not (previous.get("translation") or "").strip()
                or previous.get("source") != data.get("source")
                or previous.get("target_language") != data.get("target_language")
                or any(previous.get(field) != data.get(field) for field in
                       ("block_id", "model_id", "version", "glossary_hash", "instructions_hash", "source_block_text"))
            ):
                exists.data = {**data, "revision": (previous.get("revision") or 1) + 1}
            elif "source_block_text" in data and previous.get("source") == data.get("source"):
                exists.data = {**previous, "source_block_text": data["source_block_text"]}
        elif kind == "guide_page":
            # Page caches contain AI source data, never a reader's manual edits.
            exists.data = data
            if corrected_page:
                exists.source_version = source_version
                exists.created_at = created_at
        elif kind in {"guide_paper_repair", "guide_citation_repair", "translation_recovery"} and exists.data["status"] == "attempted":
            exists.data = data
        elif kind == "guide_paper" and (exists.document_id != source.id or exists.source_version != source_version):
            exists.document_id = source.id
            exists.source_version = source_version
            exists.data = data
        elif kind == "guide_paper" and exists.kind == kind:
            updated = dict(exists.data)
            bib = updated.get("bib") or {}
            if not bib.get("article_type") and "article_type" not in (bib.get("edited") or []):
                if article_type := (data.get("bib") or {}).get("article_type"):
                    updated["bib"] = {**bib, "article_type": article_type}
            if "categories" not in (bib.get("edited") or []):
                incoming_categories = (data.get("bib") or {}).get("categories") or []
                saved_categories = bib.get("categories") or []
                saved_evidence = set(saved_categories) & (updated.get("category_evidence") or {}).keys()
                incoming_evidence = set(incoming_categories) & (data.get("category_evidence") or {}).keys()
                if ((len(saved_categories) < 2 and len(incoming_categories) > len(saved_categories))
                        or len(saved_evidence) < 2 and len(incoming_evidence) > len(saved_evidence)):
                    updated["bib"] = {**(updated.get("bib") or {}), "categories": incoming_categories}
                    if data.get("category_evidence"):
                        updated["category_evidence"] = data["category_evidence"]
            if "categories" not in (bib.get("edited") or []) and data.get("category_evidence"):
                evidence = {label: proof for label, proof in data["category_evidence"].items()
                            if label in ((updated.get("bib") or {}).get("categories") or [])}
                if evidence:
                    updated["category_evidence"] = {**(updated.get("category_evidence") or {}), **evidence}
            if reviewed_from is not None and updated.get("graph_model") == data.get("graph_model") \
                    and updated.get("graph") == reviewed_from:
                updated["graph"] = data["graph"]
            if verified_doi:
                from open_webui.utils.library import metadata

                updated["bib"] = metadata.apply_native_doi(updated.get("bib") or {}, verified_doi)
            if updated != exists.data:
                exists.data = updated
        if progress is not None:
            current.result = progress
    return apply


def _save_parse(job, document, parsed, *, request=None, user=None):
    parsed = {key: _without_nul(value) if key in {"blocks", "pages", "metadata", "outline"} else value
              for key, value in parsed.items()}

    def apply(db, current):
        from open_webui.models.library import LibraryBlock, LibraryDocument
        from open_webui.utils.library.service import enqueue_job, reanchor_annotations, require_paper, settings_dict

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != parsed["revision_sha256"]:
            raise ValueError("document_revision_changed")
        if source.parse_version:
            carried = _reuse_unchanged_evidence(db, job, source, parsed["parse_version"], parsed["blocks"])
            _keep_manual_translations(db, job, source, parsed["parse_version"], parsed["blocks"], carried)
        # Deterministic IDs make identical replay a replacement, not duplicate blocks.
        db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                        parse_version=parsed["parse_version"]).delete(synchronize_session=False)
        db.add_all([LibraryBlock(**block) for block in parsed["blocks"]])
        reanchor_annotations(db, paper, source, parsed["blocks"])
        _supersede_embeddings(db, source, parsed["parse_version"])
        source.parse_version = parsed["parse_version"]
        source.page_count = parsed["page_count"]
        source.status = parsed["status"]
        source.meta = {**(source.meta or {}), **parsed["metadata"], "pages": parsed["pages"],
                       "outline": parsed["outline"]}
        missing = [page["page_index"] for page in parsed["pages"] if page.get("extraction") == "needs_ocr"]
        if missing and parsed["blocks"]:
            source.status = "partial"
        source.meta = {**source.meta, "needs_ocr_pages": missing, "failed_pages": []}
        if not (paper.metadata_json or {}).get("supplement_of"):
            from open_webui.utils.library.metadata import store_parsed_title

            store_parsed_title(db, paper, source, parsed["blocks"])
        local_index = bool(job["options"].get("local_index"))
        if local_index and parsed["blocks"]:
            from open_webui.utils.library import supplements

            supplements.save_local_graph(db, paper, source, parsed["blocks"])
        settings = settings_dict(db, job["user_id"])
        group_id = job["options"].get("_guide_group_id")
        recognition_model, effort = None, None
        supplement = bool((paper.metadata_json or {}).get("supplement_of"))
        if missing and not local_index and not supplement and settings.get("auto_recognize"):
            from open_webui.utils.library.model_gateway import (
                default_library_model, library_model_catalog, library_reasoning_effort,
            )

            catalog = library_model_catalog(request, user) if request is not None else {}
            recognition_model = settings.get("recognition_model_id") or default_library_model(catalog, "recognize")
            effort = library_reasoning_effort(catalog.get(recognition_model, {}), recognition_model, user=user)
        if missing and recognition_model:
            db.flush()
            enqueue_job(db, job["user_id"], job["paper_id"], "recognize",
                        model_id=recognition_model, options={"page_indices": missing},
                        idempotency_key=f"parse-recognize:{job['id']}",
                        reasoning_effort=effort, guide_group_id=group_id)
        elif parsed["blocks"] and (not supplement or local_index):
            db.flush()
            enqueue_job(db, job["user_id"], job["paper_id"], "embed",
                        idempotency_key=f"parse-embed:{job['id']}", guide_group_id=group_id)
    return apply


ORPHANED_CORRECTIONS = 200


def _supersede_embeddings(db, source, next_version):
    """Queued embeddings of the replaced text can never publish; the new version queues its own."""
    from open_webui.models.library import LibraryJob, LibraryPaper

    if source.parse_version == next_version:
        return
    papers = db.query(LibraryPaper.id).filter(LibraryPaper.user_id == source.user_id,
                                              LibraryPaper.document_id == source.id)
    db.query(LibraryJob).filter(
        LibraryJob.user_id == source.user_id, LibraryJob.paper_id.in_(papers), LibraryJob.kind == "embed",
        LibraryJob.status == "queued", LibraryJob.options["_parse_version"].as_string() != next_version,
    ).update({"status": "cancelled", "error": "document_parser_changed", "lease_until": 0,
              "updated_at": int(time.time())}, synchronize_session=False)


def _keep_manual_translations(db, job, source, next_version, merged, carried):
    """Edited translations follow their paragraph's unchanged text; the others stay on the paper to reapply."""
    from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryPaper
    from open_webui.utils.library.translation_source import matches_printed_source, saved_source

    if source.parse_version == next_version:
        return
    version = f"{source.sha256}:{next_version}"
    rows = db.query(LibraryArtifact).filter(
        LibraryArtifact.document_id == source.id, LibraryArtifact.user_id == source.user_id,
        LibraryArtifact.kind == "translation",
        LibraryArtifact.source_version == f"{source.sha256}:{source.parse_version}",
        LibraryArtifact.data["manually_edited"].as_boolean().is_(True)).order_by(LibraryArtifact.created_at).all()
    paragraphs = {}
    for block in merged:
        paragraphs.setdefault((block["page_index"], block["text"]), block)
    orphaned, pages, now = {}, {}, int(time.time())
    for row in rows:
        data = row.data or {}
        moved = carried.get(data.get("block_id")) if row.paper_id == job["paper_id"] else None
        if data.get("translation_stale"):
            continue
        original = saved_source(data)
        if not moved and "source_block_text" not in data:
            prior = db.get(LibraryBlock, data.get("block_id")) if data.get("block_id") else None
            if (prior and prior.user_id == source.user_id and prior.document_id == source.id
                    and prior.parse_version == source.parse_version and prior.text != original
                    and matches_printed_source(data, prior, source, pages)):
                original = prior.text
                data = {**data, "source_block_text": original}
        if moved and moved["text"] == original:
            continue
        block = paragraphs.get((data.get("page_index"), original))
        if block is not None:
            key = cache_key("manual-translation", row.cache_key, version, block["id"])
            if not db.query(LibraryArtifact.id).filter_by(user_id=source.user_id, paper_id=row.paper_id,
                                                         cache_key=key).first():
                db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=source.user_id, paper_id=row.paper_id,
                    document_id=source.id, kind="translation", cache_key=key, model_id=row.model_id,
                    source_version=version, created_at=now,
                    data={**data, "block_id": block["id"], "page_index": block["page_index"], "bbox": block.get("bbox")}))
            continue
        orphaned.setdefault(row.paper_id, []).append({
            "page_index": data.get("page_index"), "source": data.get("source") or "",
            "translation": data.get("translation") or "", "edited_at": data.get("updated_at") or row.created_at})
    for paper in db.query(LibraryPaper).filter(LibraryPaper.user_id == source.user_id,
                                               LibraryPaper.id.in_(list(orphaned))):
        metadata = paper.metadata_json or {}
        items = {(item.get("source"), item.get("translation")): item
                 for item in [*(metadata.get("orphaned_corrections") or []), *orphaned[paper.id]]}
        paper.metadata_json = {**metadata, "orphaned_corrections": list(items.values())[-ORPHANED_CORRECTIONS:]}


def _reuse_unchanged_evidence(db, job, source, next_version, merged) -> dict:
    """Move only this owner's exact, unchanged source evidence to the new block IDs.

    Returns the unchanged paragraphs: earlier block ID to the new block.
    """
    from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryEmbedding
    from open_webui.utils.library import guide, semantic
    from open_webui.utils.library.graph_index import rebind_graph
    from open_webui.utils.library.translation_source import matches_printed_source, saved_source

    if source.parse_version == next_version:
        return {}
    old_version = f"{source.sha256}:{source.parse_version}"
    version = f"{source.sha256}:{next_version}"
    positions = {(block["page_index"], block["block_index"], block["text"]): block for block in merged}
    unchanged = {row.id: positions[(row.page_index, row.block_index, row.text)]
        for row in db.query(LibraryBlock.id, LibraryBlock.page_index, LibraryBlock.block_index, LibraryBlock.text)
        .filter_by(user_id=source.user_id, document_id=source.id, parse_version=source.parse_version)
        if (row.page_index, row.block_index, row.text) in positions}
    if not unchanged:
        return unchanged
    id_map = {identity: block["id"] for identity, block in unchanged.items()}
    existing = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
        document_id=source.id, source_version=version).all()
    keys = {row.cache_key for row in existing}

    def translation_identity(row, data):
        return (data.get("block_id"), row.model_id, data.get("target_language"), data.get("glossary_hash"),
                data.get("instructions_hash"), data.get("version"))

    translations = {translation_identity(row, row.data or {}) for row in existing if row.kind == "translation"}
    graphs = {(row.kind, row.model_id) for row in existing if row.kind == "graph"}
    now, pages = int(time.time()), {}
    rows = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
        document_id=source.id, source_version=old_version).filter(
            LibraryArtifact.kind.in_(("translation", "graph", "graph_batch"))).order_by(
                LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).all()
    for row in rows:
        data = row.data or {}
        if row.kind == "translation":
            block = unchanged.get(data.get("block_id"))
            if block is None or data.get("translation_stale") or not (data.get("translation") or "").strip():
                continue
            if saved_source(data) != block["text"]:
                prior = db.get(LibraryBlock, data["block_id"])
                if not matches_printed_source(data, prior, source, pages):
                    continue
                data = {**data, "source_block_text": prior.text}
            data = {**data, "block_id": block["id"], "page_index": block["page_index"], "bbox": block.get("bbox")}
            identity = translation_identity(row, data)
            if identity in translations:
                continue
            key = (cache_key("guide-translation", block["id"], block["text"], row.model_id, data.get("target_language"))
                   if data.get("version") == guide.GUIDE_VERSION else
                   cache_key("recognition-translation", row.cache_key, version, block["id"]))
            translations.add(identity)
        else:
            if ((row.kind, row.model_id) in graphs or data.get("user_id") != source.user_id
                    or data.get("document_id") != source.id or data.get("parse_version") != source.parse_version):
                continue
            data = {**data, **rebind_graph(data, id_map, user_id=source.user_id,
                document_id=source.id, parse_version=next_version), "source_version": version,
                "complete": False, "status": "partial"}
            if not data["entities"]:
                continue
            key = cache_key("recognition-graph", row.cache_key, version)
            if row.kind == "graph":
                graphs.add((row.kind, row.model_id))
        if key in keys:
            continue
        db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
            document_id=source.id, kind=row.kind, cache_key=key, model_id=row.model_id,
            source_version=version, data=data, created_at=now))
        keys.add(key)

    indexed = {row.block_id for row in db.query(LibraryEmbedding.block_id).filter_by(
        user_id=source.user_id, document_id=source.id, source_version=version,
        model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION)}
    for row in db.query(LibraryEmbedding).filter_by(user_id=source.user_id, document_id=source.id,
        source_version=old_version, model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION,
        dimension=semantic.DIMENSION).yield_per(128):
        block_id = id_map.get(row.block_id)
        if block_id is None or block_id in indexed:
            continue
        db.add(LibraryEmbedding(id=str(uuid.uuid4()), user_id=source.user_id, document_id=source.id,
            block_id=block_id, source_version=version, model_id=row.model_id, model_revision=row.model_revision,
            dimension=row.dimension, vector=row.vector, created_at=now))
        indexed.add(block_id)
    return unchanged


def _save_recognition(job, document, blocks, recognized):
    recognized = {key: _without_nul(value) if key in {"blocks", "pages"} else value for key, value in recognized.items()}

    def apply(db, current):
        from open_webui.models.library import LibraryBlock, LibraryDocument, LibraryJob
        from open_webui.utils.library.service import enqueue_job, reanchor_annotations, require_paper

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != document["sha256"] or source.parse_version != document["parse_version"]:
            raise ValueError("document_revision_changed")
        replaced = set(recognized["recognized_page_indices"])
        merged = sorted([block for block in blocks if block["page_index"] not in replaced] + recognized["blocks"],
                        key=lambda block: (block["page_index"], block["block_index"]))
        version = ("vision-" + cache_key(source.sha256, recognized["parse_version"],
            [(b["page_index"], b["block_index"], b["text"]) for b in merged])[:24]) if replaced else source.parse_version
        if replaced:
            merged = [{**block, "parse_version": version,
                       "id": cache_key(source.id, version, block["page_index"], block["block_index"])[:32]}
                      for block in merged]
            carried = _reuse_unchanged_evidence(db, job, source, version, merged)
            _keep_manual_translations(db, job, source, version, merged, carried)
            db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                            parse_version=version).delete(synchronize_session=False)
            for block in merged:
                db.add(LibraryBlock(**block))
            reanchor_annotations(db, paper, source, merged)
        pages = {page["page_index"]: dict(page) for page in (document.get("meta") or {}).get("pages", [])}
        pages.update({page["page_index"]: page for page in recognized["pages"]})
        missing = [i for i, page in pages.items() if page.get("extraction") in {"needs_ocr", "failed"}]
        failures = [i for i, page in pages.items() if page.get("extraction") == "failed"]
        _supersede_embeddings(db, source, version)
        source.parse_version = version
        if "page_count" in recognized:
            source.page_count = recognized["page_count"]
        source.status = "ready" if merged and not missing else "partial" if merged else "no_text"
        source.meta = {**(source.meta or {}), "pages": [pages[i] for i in sorted(pages)],
                       "extraction": "mixed", "complete": not missing,
                       "needs_ocr_pages": missing, "needs_recognition_pages": missing, "failed_pages": failures}
        current.result = {"status": source.status, "recognized_pages": sorted(replaced),
                          "failed_pages": failures, "needs_ocr_pages": missing, "block_count": len(merged)}
        # A paid recognition request is never repeated by this continuation.
        # Only free local retrieval preparation follows the saved text.
        if merged:
            db.flush()
            key = f"recognize-embed:{job['id']}"
            options = job.get("options") or {}
            if options.get("_guide_resume"):
                prior = db.query(LibraryJob).filter_by(user_id=job["user_id"], idempotency_key=key).first()
                if prior is not None and prior.options.get("_parse_version") != version:
                    key = f"{key}:{version}"
            return enqueue_job(db, job["user_id"], job["paper_id"], "embed",
                               options={"parent_job_id": job["id"]}, idempotency_key=key,
                               guide_group_id=options.get("_guide_group_id")).id
    return apply


async def _recognize(job, document, path, blocks, *, complete, checkpoint, ensure_active):
    from open_webui.utils.library.vision import recognize_pdf, vision_version

    requested = job["options"].get("page_indices")
    existing = dict(document.get("meta") or {})
    if requested is None and not any("extraction" in page for page in existing.get("pages", [])):
        classified = await parse_pdf_isolated(path, document_id=document["id"], user_id=job["user_id"],
                                              expected_sha256=document["sha256"])
        existing.update(pages=classified["pages"], outline=classified["outline"])
    pages = requested if requested is not None else [page["page_index"]
        for page in existing.get("pages", [])
        if page.get("extraction") in {"needs_ocr", "failed"}]
    if (not isinstance(pages, list) or any(type(page) is not int or
            page < 0 or page >= (document["page_count"] or 0) for page in pages)):
        raise ValueError("invalid_page_selection")
    def page_key(index):
        return cache_key("recognition-page", document["sha256"], vision_version(job["model_id"]), index)
    cached = {}
    for page in pages:
        saved = await asyncio.to_thread(_cached, job, page_key(page))
        if saved:
            cached[str(page)] = saved["data"]

    async def on_page(index, value):
        await ensure_active()
        if value.get("status") == "ready":
            await checkpoint(_save_artifact(job, document, page_key(index), "recognition_page", value,
                progress={"stage": "recognizing", "page": index + 1, "total": len(pages)}))

    return await recognize_pdf(path, document_id=document["id"], user_id=job["user_id"],
        expected_sha256=document["sha256"], model_id=job["model_id"], complete=complete,
        page_indices=pages, on_page=on_page,
        existing={**existing, "blocks": blocks, "recognized_pages": cached})


def _known_references(job, document) -> list[dict]:
    from open_webui.internal.db import get_db

    with get_db() as db:
        return _saved_reference_items(db, job, document["id"], f"{document['sha256']}:{document['parse_version']}")


def _saved_reference_items(db, job, document_id, version):
    from open_webui.models.library import LibraryArtifact

    rows = db.query(LibraryArtifact.data).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
        document_id=document_id, source_version=version).filter(
        LibraryArtifact.kind.in_(("printed_references", "references"))).order_by(LibraryArtifact.created_at)
    return [item for (data,) in rows for item in (data or {}).get("items", [])]


def _save_reference_abstracts(job, document, found, *, path, version):
    """Fill the reference list this guide saved; manual lists and newer sources stay as they are."""
    def apply(db, current):
        from open_webui.models.library import LibraryArtifact, LibraryDocument
        from open_webui.utils.library import guide
        from open_webui.utils.library.references import keep_known
        from open_webui.utils.library.service import require_paper

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if f"{source.sha256}:{source.parse_version}" != version:
            return
        saved = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
            document_id=source.id, kind="references", source_version=version).order_by(
                LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).first()
        if saved is None or (saved.data or {}).get("manually_edited"):
            return
        items = (saved.data or {}).get("items", [])
        filled = keep_known(items, found)
        if filled == items:
            return
        saved.data = {**saved.data, "items": filled}
        state = dict((paper.metadata_json or {}).get("guide") or {})
        pipeline = {name: dict(value) for name, value in (state.get("pipeline") or {}).items()}
        if state.get("job_id") != job["id"] or "references" not in pipeline:
            return
        pipeline["references"] = {**guide.reference_stage(filled, path=path, sha256=source.sha256,
            recognition_complete=pipeline.get("recognition", {}).get("status") == "ready"), "source_version": version}
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": {**state, "pipeline": pipeline}}
        current.result = {**(current.result or {}), "pipeline": pipeline}
    return apply


async def _guide(request, payer, job, document, path, blocks, *, checkpoint, ensure_active):
    """Save reusable page evidence before full-paper synthesis and local indexing."""
    from open_webui.internal.db import get_db
    from open_webui.utils.library import byline, groups, guide, guide_citation_repair, metadata
    from open_webui.utils.library.funding import guide_call_payer
    from open_webui.utils.library.parse import parse_pdf_isolated
    from open_webui.utils.library.service import GUIDE_AUTO_RETRY_PAGE_ERRORS, require_paper

    options, model_id = job["options"], job["model_id"]
    graph_only = options.get("_guide_graph_only", False)
    language = str(options.get("target_language") or "zh-CN")[:80]
    glossary = options.get("glossary") or {}
    instructions = str(options.get("instructions") or "").strip()[:8000]
    glossary_hash, instructions_hash = cache_key(glossary), cache_key(instructions)
    cache_effort = options.get("_guide_cache_effort")
    step_parse_version = options.get("_guide_step_parse_version", options["_parse_version"])
    from open_webui.utils.library.usage import add_receipt

    def completion(reasoning_effort=options.get("_reasoning_effort"), **kwargs):
        async def call(*args, **call_options):
            current_payer = payer
            if str(payer.id) == job["user_id"] and not options.get("_guide_group_id"):
                current_payer = await asyncio.to_thread(guide_call_payer, job["id"], job["paper_id"], payer)
            provider = openwebui_complete(request, current_payer, job_id=job["id"], purpose="guide",
                                         reasoning_effort=reasoning_effort, **kwargs)
            return await provider(*args, **call_options)
        return call

    # Page reading transcribes and translates what the crop shows; it runs one level below the
    # guide's effort. Formula pages, re-recognition and the whole-paper synthesis keep the selection.
    selected_effort = options.get("_reasoning_effort")
    page_effort = {"max": "high", "high": "low"}.get(selected_effort, selected_effort)
    # Dense pages at high reasoning effort can finish after three minutes.
    provider_complete = completion(page_effort, timeout_seconds=300)
    previous_attempt = (job.get("result") or {}) if options.get("_guide_resume") else {}
    paper_policy = previous_attempt.get("paper_output_policy")
    usage = dict(previous_attempt.get("usage") or {})
    billed_cost = [0.0]

    def record_completion(receipt, *, paper):
        add_receipt(usage, receipt)
        cost = guide.cost_of(receipt)
        billed_cost[0] += cost
        if paper:
            spent["cost"] += cost
            spent["paper_cost"] += cost
            spent["tokens"] += guide.tokens_of(receipt)

    async def complete(*args, provider=provider_complete, paper=False, **kwargs):
        try:
            receipt = await provider(*args, **kwargs)
        except OutputTruncated as error:
            record_completion({"usage": error.usage}, paper=paper)
            await checkpoint(save_usage)
            raise
        record_completion(receipt, paper=paper)
        await checkpoint(save_usage)
        return receipt
    pages = (document.get("meta") or {}).get("pages") or []
    page_count = document.get("page_count")
    if (not pages or not page_count or len(pages) != page_count
            or any(not isinstance(page, dict) or type(page.get("page_index")) is not int
                   or not page.get("width") or not page.get("height") for page in pages)
            or {page["page_index"] for page in pages} != set(range(page_count))):
        pages = (await parse_pdf_isolated(path, document_id=document["id"], user_id=job["user_id"],
                                          expected_sha256=document["sha256"]))["pages"]
    pages = sorted(pages, key=lambda page: page["page_index"])
    document = {**document, "meta": {**(document.get("meta") or {}), "pages": pages}}
    all_pages = list(pages)
    everything = len(pages)
    cached_pages_only = options.get("_guide_cache_only", False)
    repair_budget = options.get("citation_repair_budget")
    repair_quote = (guide_citation_repair.quote(model_id)
                    if not cached_pages_only and type(repair_budget) in (int, float)
                    and 0 <= repair_budget < math.inf else None)
    repair_provider = (completion("off", max_output_tokens=guide_citation_repair.MAX_OUTPUT_TOKENS)
                       if repair_quote is not None and repair_quote <= repair_budget else None)
    requested = options.get("page_indices")
    if options.get("rerecognize_source") is True and requested is None:
        raise ValueError("invalid_page_selection")
    if requested is not None:
        if (not isinstance(requested, list) or not requested or any(type(index) is not int
                or index < 0 or index >= everything for index in requested)):
            raise ValueError("invalid_page_selection")
        wanted = set(requested)
        pages = [page for page in pages if page["page_index"] in wanted]
    serial = options.get("mode") == "serial"
    system = guide.prompt("page", target_language=language, glossary=glossary, instructions=instructions)
    from open_webui.utils.library.citation_style import citation_styles
    styles = await asyncio.to_thread(citation_styles, str(path), document["sha256"])
    if styles:
        system += "\nObserved in-text citation styles for this paper: " + ", ".join(styles) + "."
    # Pages can run in parallel. Give their readers the last available body passage from
    # the preceding page, without feeding a publisher footer or a translated sentence back in.
    page_tails = {}
    for block in blocks:
        box = block.get("bbox")
        if (block.get("kind") in {"text", "paragraph"} and (block.get("meta") or {}).get("role") != "metadata"
                and (not box or box[1] < .9) and len((tail := str(block.get("text") or "").strip())) >= 32):
            page_tails[block["page_index"]] = tail[-400:]
    done = {}
    failed = {int(index): code for index, code in (options.get("_guide_retry_previous_errors") or {}).items()}
    spent = {"cost": 0.0, "tokens": 0, "reused": 0, "paper_cost": 0.0}
    slots = asyncio.Semaphore(1 if serial else guide.PAGE_CONCURRENCY)
    repair_slot = asyncio.Lock()
    repair_key = cache_key("guide-citation-translation-repair", guide.GUIDE_VERSION, document["sha256"],
                           model_id, language, glossary_hash, instructions_hash, cache_effort)

    stage = ["pages"]

    def costs():
        total = max(spent["cost"], billed_cost[0]) + previous_attempt.get("cost", 0)
        paper_cost = spent["paper_cost"] + previous_attempt.get("paper_cost", 0)
        return {"cost": round(total, 6), "paper_cost": round(paper_cost, 6),
                "pages_cost": round(total - paper_cost, 6),
                "tokens": max(spent["tokens"] + previous_attempt.get("tokens", 0), usage.get("total_tokens", 0))}

    def progress():
        return {"stage": stage[0], "done": sorted(done), "failed": sorted(failed), "errors": {str(k): v for k, v in failed.items()},
                "total": everything, "requested_total": len(pages), "reused_pages": spent["reused"],
                **({"retry_done": len(wanted.intersection(done))} if requested is not None else {}),
                **({"paper_output_policy": paper_policy} if paper_policy else {}), **costs(), "usage": dict(usage)}

    def save_usage(db, current):
        current.result = {**(current.result or {}), **progress()}

    async def repair_citation(value, index, printed, *, allow_paid):
        from sqlalchemy import func

        from open_webui.models.library import LibraryArtifact

        issues = value["quality"]["citation_issues"]
        candidates = {issue["region_id"] for issue in issues if issue["status"] == "translation_mismatch"}
        if not candidates:
            return
        async with repair_slot:
            saved = await asyncio.to_thread(_cached, job, repair_key)
            data = saved["data"] if saved else None
            for position, region in enumerate(value["regions"]):
                if (region["region_id"] not in candidates or region.get("bbox_source") != "text_layer"
                        or not region.get("source_lines")):
                    continue
                source = {"page_index": index, "region_id": region["region_id"], "source": region["text"]}
                if data is None and allow_paid:
                    attempted = False
                    manually_edited = False
                    receipt = {}

                    async def bounded_complete(model, system, prompt):
                        nonlocal attempted
                        if attempted or len(system.encode()) + len(prompt.encode()) > guide_citation_repair.MAX_INPUT_BYTES:
                            raise ValueError("guide_citation_repair_limit")

                        def claim(db, current):
                            nonlocal attempted, manually_edited
                            require_paper(db, job["user_id"], job["paper_id"], lock=True)
                            if db.query(LibraryArtifact.id).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                                                                      cache_key=repair_key).first():
                                return
                            fields = LibraryArtifact.data
                            manually_edited = db.query(LibraryArtifact.id).filter_by(
                                user_id=job["user_id"], paper_id=job["paper_id"], document_id=document["id"],
                                source_version=f"{document['sha256']}:{document['parse_version']}", kind="translation",
                            ).filter(fields["page_index"].as_integer() == index,
                                fields["target_language"].as_string() == language,
                                fields["manually_edited"].as_boolean().is_(True),
                                fields["translation_stale"].as_boolean().is_not(True),
                                func.coalesce(fields["source_block_text"].as_string(), fields["source"].as_string()) == region["text"],
                            ).first() is not None
                            if manually_edited:
                                return
                            _save_artifact(job, document, repair_key, "guide_citation_repair",
                                           {**source, "status": "attempted", "job_id": job["id"]}, progress=progress())(db, current)
                            attempted = True

                        await ensure_active()
                        await checkpoint(claim)
                        if not attempted:
                            raise ValueError("guide_citation_repair_reserved")
                        try:
                            result = await repair_provider(model, system, prompt)
                        except OutputTruncated as error:
                            receipt["usage"] = error.usage
                            raise
                        receipt.update({k: result[k] for k in ("provider_response_id", "usage") if k in result})
                        return result

                    try:
                        translated = await guide_citation_repair.translate(region, index, model_id=model_id, language=language,
                            glossary=glossary, instructions=instructions, styles=styles, complete=bounded_complete)
                        _, quality = guide.check_page_citations([{**region, "translation": translated["translation"]}],
                                                                styles, printed_lines=printed)
                        if quality["citation_issues"]:
                            raise ValueError("translation_citations_changed")
                        data = {**source, "status": "ready", "translation": translated["translation"], "receipt": receipt}
                    except (ValueError, HTTPException, OSError, ClientConnectionError, ClientPayloadError) as error:
                        if not attempted:
                            if manually_edited or str(error) == "guide_citation_repair_limit":
                                continue
                            return
                        code = _guide_provider_failure(error, "page") or (
                            str(error) if isinstance(error, ValueError) and str(error).replace("_", "").isalnum()
                            else "translation_repair_failed")
                        data = {**source, "status": "failed", "error": code, "receipt": receipt}
                    if not attempted:
                        return
                    data["job_id"] = job["id"]
                    if receipt:
                        record_completion(receipt, paper=False)
                    await checkpoint(_save_artifact(job, document, repair_key, "guide_citation_repair", data, progress=progress()))
                if data is None or data["status"] != "ready":
                    return
                if any(data[field] != expected for field, expected in source.items()):
                    continue
                checked, quality = guide.check_page_citations([{**region, "translation": data["translation"]}],
                                                               styles, printed_lines=printed)
                if not quality["citation_issues"]:
                    value["regions"][position] = checked[0]
                    value["quality"]["citation_issues"] = [issue for issue in issues if issue["region_id"] != region["region_id"]]
                return

    async def read(page, *, cache_only=False):
        index = page["page_index"]
        key = guide.page_key(document["sha256"], model_id, language, glossary, index, instructions,
                             reasoning_effort=cache_effort)
        value = await asyncio.to_thread(guide.find_shared, key, page=page)
        rerecognize = options.get("rerecognize_source") is True and not (cache_only or cached_pages_only)
        if rerecognize and (not value or value.get("job_id") != job["id"]):
            value = None
        newly_read = value is None
        if value:
            # Geometry repairs reuse the billed recognition and its paper record.
            # Keep the original content fingerprint before coordinates are calibrated.
            value["recognition_key"] = value.get("recognition_key") or cache_key(value["regions"])
            value["regions"] = await asyncio.to_thread(guide.calibrate_page_regions, path, page, value["regions"])
            spent["reused"] += 1
        elif cache_only:
            return
        if not value:
            def step_key(step):
                identity = (key, step_parse_version, "recognition_step", step)
                return cache_key(*identity, job["id"]) if rerecognize else cache_key(*identity)

            async def load_step(step):
                saved = await asyncio.to_thread(_cached, job, step_key(step))
                return saved["data"] if saved else None

            async def save_step(step, data):
                await checkpoint(_save_artifact(job, document, step_key(step), "guide_page_step", data,
                                                progress=progress()))

        async def review(choices):
            await ensure_active()
            return await byline.review_page(path, index, choices, model_id, complete)

        try:
            async with slots:
                if not value:
                    await ensure_active()
                    previous = done.get(index - 1) if serial else None
                    body = [region for region in guide.text_regions(previous["regions"])
                            if region["kind"] not in {"reference", "footnote"}] if previous else []
                    context = body[-1]["text"][-600:] if body else page_tails.get(index - 1, "")
                    page_complete = complete
                    if rerecognize or any(region.get("kind") == "formula" for region in
                           [*page.get("structure_regions", []), *page.get("regions", [])]):
                        page_complete = partial(complete, provider=completion(timeout_seconds=300, preserve_reasoning=True))
                    value = await guide.read_page(path, page, model_id=model_id, system=system, complete=page_complete,
                                                  columns=guide.two_columns(blocks, index), context=context,
                                                  load_step=load_step, save_step=save_step, target_language=language,
                                                  rerecognize_source=rerecognize)
                    spent["cost"] += value.get("cost", 0)
                    spent["tokens"] += value.get("tokens", 0)
                    if rerecognize:
                        value["job_id"] = job["id"]
                if "recognition_key" not in value:
                    value["recognition_key"] = cache_key(value["regions"])
                reuse_saved_page = options.get("_guide_resume") and not newly_read
                resolved, changed = await byline.resolve(path, index, value["regions"],
                                                          review=None if cache_only or reuse_saved_page else review)
                if changed:
                    value["recognition_key"] = cache_key(value["recognition_key"],
                        [(r["region_id"], r["text"]) for r in resolved if r.get("byline_source")])
                value["regions"] = resolved
        except JobStopped:
            raise
        except Exception as error:
            if str(error) in {"vision_model_required", "text_model_required"}:
                raise
            if isinstance(error, HTTPException) and error.status_code in {401, 402, 403, 404}:
                raise
            failed[index] = _guide_provider_failure(error, "page") or (
                str(error) if isinstance(error, ValueError) and str(error).replace("_", "").isalnum()
                else "recognition_failed")
            log.warning("AI guide page %s of task %s failed (%s)", index + 1, job["id"], failed[index])
            snapshot = progress()

            def save_failed_progress(db, current):
                current.result = snapshot

            await checkpoint(save_failed_progress)
            return
        from open_webui.utils.library.citation_style import printed_citation_lines
        printed = await asyncio.to_thread(printed_citation_lines, path, index, styles)
        original_language_ids = set()
        for region in value["regions"]:
            source_language = region.get("language") or document.get("source_language")
            if source_language:
                region["language"] = source_language
            if same_language(source_language, language):
                region["translation"] = ""
                region.pop("citation_draft", None)
                original_language_ids.add(region.get("region_id"))
        original_regions = value["regions"]
        value["regions"], value["quality"] = guide.check_page_citations(
            original_regions, styles, [issue for issue in value.get("quality", {}).get("citation_issues", ())
                                      if issue.get("region_id") not in original_language_ids], printed_lines=printed)
        if value["quality"]["citation_issues"]:
            await asyncio.to_thread(guide.normalize_unresolved_page_citations, path, index,
                                    original_regions, value["regions"], value["quality"], styles,
                                    allow_source_only=not newly_read)
        if options.get("citation_repair_budget") is not None:
            await repair_citation(value, index, printed, allow_paid=bool(repair_provider and newly_read and not cache_only))
        value["regions"] = await asyncio.to_thread(guide.prepare_page_materials, path, page, value["regions"])
        # Native alignment can attach NULs to source lines after crop validation.
        # Clean the page before writing it or using it to publish reader artifacts.
        value = _without_nul(value)
        done[index] = value
        failed.pop(index, None)
        await checkpoint(_save_artifact(job, document, key, "guide_page",
                                        {"regions": value["regions"], "recognition_key": value["recognition_key"],
                                         **({"job_id": value["job_id"]} if value.get("job_id") else {}),
                                         "quality": value["quality"], "status": "ready"}, progress=progress()))

    if requested is not None and not cached_pages_only:
        # Count already-paid pages before starting the selected pages.
        await asyncio.gather(*(read(page, cache_only=True) for page in all_pages
                               if page["page_index"] not in wanted))
    if cached_pages_only:
        await asyncio.gather(*(read(page, cache_only=True) for page in all_pages))
        if len(done) != everything:
            raise ValueError("guide_page_cache_incomplete")
    elif serial:
        for page in pages:
            await read(page)
    else:
        reads = [asyncio.create_task(read(page)) for page in pages]
        try:
            await asyncio.gather(*reads)
        except (Exception, asyncio.CancelledError):
            for task in reads:
                task.cancel()
            await asyncio.gather(*reads, return_exceptions=True)
            raise
    if not done:
        raise ValueError(next((code for code in failed.values() if code in GUIDE_AUTO_RETRY_PAGE_ERRORS),
                              next(iter(failed.values()), "recognition_no_text")))
    if options.get("rerecognize_source") is True and failed:
        raise ValueError("recognition_incomplete")
    await ensure_active()
    record = None

    def staged(name, **fields):
        stage[0] = name
        snapshot = progress()

        def apply(db, current):
            current.result = {**(current.result or {}), **snapshot, **fields}
        return apply

    materials = guide.materials(done)
    cited = guide.references(done, path=path, sha256=document["sha256"])
    abstracts = None
    if cited:
        from open_webui.utils.library.references import keep_known, with_abstracts
        cited = keep_known(cited, await asyncio.to_thread(_known_references, job, document))
        # Public-index abstracts only fill reference cards. Save the pages first so the
        # summary, graph and embedding do not wait for Crossref/OpenAlex/S2/arXiv.
        abstracts = asyncio.create_task(with_abstracts(cited))
        # A failed guide drops the lookup result; its process cache still serves the retry.
        abstracts.add_done_callback(lambda task: task.cancelled() or task.exception())
    merged = guide.recognized(document, done, model_id)
    merged["page_count"] = everything
    merged["pages"].extend({**page, "extraction": "failed"} for page in pages if page["page_index"] in failed)
    spent["cost"] = max(spent["cost"], billed_cost[0])
    full_read = len(done) == everything and not failed
    result = {"status": "pending" if full_read else "partial", "recognition_complete": full_read,
              "total_pages": everything, "missing_pages": sorted(set(range(everything)) - set(done)),
              "pages": len(done), "failed_pages": sorted(failed), "errors": {str(k): v for k, v in failed.items()},
              "reused_pages": spent["reused"], "materials": len(materials), "references": len(cited),
              **({"paper_output_policy": paper_policy} if paper_policy else {}), **costs(), "target_language": language,
              "model_id": model_id, "usage": usage, "graph_mode": "guide"}

    def save_pages(db, current):
        from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryDocument
        from open_webui.utils.library.service import guide_translation_stage, legacy_translation_ids, require_paper, translation_block_match

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        embed_job_id = _save_recognition(job, document, blocks, merged)(db, current)
        db.flush()
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        version = f"{source.sha256}:{source.parse_version}"
        rows = db.query(LibraryBlock).filter(LibraryBlock.document_id == source.id,
            LibraryBlock.user_id == source.user_id, LibraryBlock.parse_version == source.parse_version,
            LibraryBlock.page_index.in_(sorted(done))).all()
        now = int(time.time())
        updated_translations = set()
        legacy = legacy_translation_ids(db, [(paper, source)], language)
        citation_issue_ids = {issue["region_id"] for page in done.values() for issue in page["quality"]["citation_issues"]}
        for row in rows:
            regions = guide.text_regions(done[row.page_index]["regions"])
            translation = regions[row.block_index]["translation"] if row.block_index < len(regions) else ""
            key = cache_key("guide-translation", row.id, row.text, model_id, language)
            if not translation:
                if (row.meta or {}).get("region_id") in citation_issue_ids:
                    saved = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                        document_id=source.id, source_version=version, kind="translation", cache_key=key).first()
                    if saved and not (saved.data.get("manually_edited") or saved.data.get("translation_stale")):
                        saved.data = {**saved.data, "translation_stale": True}
                        updated_translations.add(saved.id)
                continue
            if db.query(LibraryArtifact.id).join(LibraryBlock, translation_block_match(legacy)).filter(
                    LibraryArtifact.paper_id == job["paper_id"], LibraryArtifact.source_version == version,
                    LibraryArtifact.kind == "translation", LibraryBlock.id == row.id,
                    LibraryArtifact.data["target_language"].as_string() == language,
                    LibraryArtifact.data["manually_edited"].as_boolean().is_(True)).first():
                continue
            data = {"block_id": row.id, "page_index": row.page_index, "bbox": row.bbox,
                    "source": row.text, "translation": translation, "target_language": language,
                    "model_id": model_id, "glossary_hash": glossary_hash, "instructions_hash": instructions_hash,
                    "formulas": [], "version": guide.GUIDE_VERSION}
            saved = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                cache_key=key).first()
            if saved is None:
                db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
                    document_id=source.id, kind="translation", cache_key=key, model_id=model_id, source_version=version,
                    data={**data, "revision": 1}, created_at=now))
            elif saved.data.get("translation_stale") or any(saved.data.get(field) != value for field, value in data.items()):
                saved.data = {**data, "revision": (saved.data.get("revision") or 1) + 1}
                saved.created_at = now
                updated_translations.add(saved.id)
        if updated_translations:
            exports = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                document_id=source.id, source_version=version, kind="pdf_export")
            for export in exports:
                if updated_translations.intersection((export.data or {}).get("translation_artifact_ids") or []):
                    export.data = {**export.data, "translation_stale": True}
        stored_lists = {}
        for kind, items in (("materials", materials), ("references", cited)):
            # A page run replaces its finished pages and retains other current-source pages.
            previous_version = f"{document['sha256']}:{document['parse_version']}"
            current_list = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                document_id=source.id, kind=kind, source_version=version).order_by(
                    LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).first()
            if current_list is not None and (current_list.data or {}).get("manually_edited"):
                stored_lists[kind] = (current_list.data or {}).get("items", [])
                continue
            previous_list = current_list or db.query(LibraryArtifact).filter_by(
                user_id=job["user_id"], paper_id=job["paper_id"], document_id=source.id,
                kind=kind, source_version=previous_version).order_by(
                    LibraryArtifact.created_at.desc(), LibraryArtifact.id.desc()).first()
            retained = [dict(item) for item in (previous_list.data or {}).get("items", [])
                        if item.get("page_index") not in done] if previous_list else []
            combined = sorted([*retained, *items], key=lambda item: item.get("page_index", -1))
            if kind == "references" and combined:
                from open_webui.utils.library.references import keep_known
                for ver in dict.fromkeys((previous_version, version)):
                    combined = keep_known(combined, _saved_reference_items(db, job, source.id, ver))
            if kind == "materials":
                combined = [{**item, "index": index} for index, item in enumerate(combined)]
            stored_lists[kind] = combined
            artifact_data = {"items": combined}
            if kind == "materials":
                artifact_data["unlocated"] = [item["region_id"] for item in combined
                                               if item.get("geometry_status") == "page_only"]
            if current_list is not None:
                current_list.data = artifact_data
                current_list.model_id = model_id
                current_list.created_at = now
            else:
                db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
                    document_id=source.id, kind=kind, cache_key=cache_key("guide", kind, version), model_id=model_id,
                    source_version=version, data=artifact_data, created_at=now))
        previous = (paper.metadata_json or {}).get("guide") or {}
        # Page provenance survives subsequent recognition merges. Native parsed
        # pages are readable but cannot stand in for completed guide recognition.
        page_state = {page["page_index"]: dict(page) for page in (source.meta or {}).get("pages", [])}
        for index in done:
            page_state[index]["guide"] = {"version": guide.GUIDE_VERSION, "model_id": model_id,
                "target_language": language, "glossary_hash": glossary_hash,
                "instructions_hash": instructions_hash,
                "quality": done[index]["quality"],
                "recognition_key": done[index]["recognition_key"]}
        source.meta = {**(source.meta or {}), "pages": [page_state[index] for index in sorted(page_state)]}
        # Page caches predate targeted repairs. Their old warnings must not revive
        # after a later recognition carries a verified translation to this revision.
        repaired = db.query(LibraryBlock).join(LibraryArtifact, translation_block_match(legacy)).filter(
            LibraryArtifact.user_id == paper.user_id, LibraryArtifact.paper_id == paper.id,
            LibraryArtifact.document_id == source.id, LibraryArtifact.source_version == version,
            LibraryArtifact.kind == "translation", LibraryBlock.parse_version == source.parse_version,
            LibraryArtifact.data["native_repair"].as_boolean().is_(True),
            LibraryArtifact.data["target_language"].as_string() == language).all()
        for block in repaired:
            source.meta = groups._clear_translation_issue(source.meta, block)
        page_state = {page["page_index"]: page for page in source.meta["pages"]}
        coverage = sorted(index for index, page in page_state.items()
            if (page.get("guide") or {}).get("version") == guide.GUIDE_VERSION
            and page["guide"].get("model_id") == model_id and page["guide"].get("target_language") == language
            and page["guide"].get("glossary_hash") == glossary_hash
            and page["guide"].get("instructions_hash", cache_key("")) == instructions_hash)
        missing = sorted(set(range(everything)) - set(coverage))
        db.flush()
        covered = not (missing or failed)
        citation_issues = sum(len((page_state[index]["guide"].get("quality") or {}).get("citation_issues") or [])
                              for index in coverage)
        reference_stage = guide.reference_stage(stored_lists["references"], path=path, sha256=source.sha256,
                                                recognition_complete=covered)
        pipeline = {"recognition": {"status": "partial" if missing or failed else "ready", "done_pages": coverage,
                        "total_pages": everything},
                    "metadata": {"status": "pending" if full_read else "partial"},
                    "materials": guide.material_stage(stored_lists["materials"], range(everything), covered=covered,
                                                      pages=page_state.values(), path=path),
                    "references": reference_stage,
                    "translations": guide_translation_stage(db, paper, source, language, covered=covered,
                                                           citation_issues=citation_issues),
                    "graph": {"status": "pending" if full_read else "partial"},
                    "embedding": {"status": "pending" if embed_job_id else "not_indexed", "job_id": embed_job_id}}
        pipeline = {name: {**state, "source_version": version} for name, state in pipeline.items()}
        # Sections are retained for display but their current-source stage is
        # explicit until the new full-paper record and graph are published.
        published_cost = 0
        if previous.get("job_id") == job["id"]:
            published_cost = previous.get("job_pages_cost", previous_attempt.get("pages_cost", 0))
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": {
            "sections": previous.get("sections", []), "model_id": model_id, "target_language": language,
            "mode": "serial" if serial else "parallel", "version": guide.GUIDE_VERSION,
            "source_revision": source.sha256, "parse_version": source.parse_version, "source_version": version,
            "job_id": job["id"], "embedding_job_id": embed_job_id,
            "status": guide.pipeline_status(pipeline), "complete": False, "pipeline": pipeline,
            "cost": round(previous.get("cost", 0) + result["pages_cost"] - published_cost, 6),
            "job_pages_cost": result["pages_cost"], "pages": coverage,
            "missing_pages": missing, "failed_pages": sorted(failed), "created_at": now}}
        result.update(source_version=version, parse_version=source.parse_version,
                      embedding_job_id=embed_job_id, pipeline=pipeline)
        current.options = {**current.options, "_guide_saved_parse_version": source.parse_version}
        current.result = {**result, **progress()}

    await checkpoint(staged("saving_pages"))
    await checkpoint(save_pages)

    # Whole-paper synthesis has no authority over a missing/failed page. The
    # finished page caches and reader data above remain reusable after failure.
    verified_doi = None
    if full_read:
        from open_webui.utils.library.service import GUIDE_RETRY_KEY

        text = guide.paper_text(done)
        segmented = (everything >= 25 or len(text) > guide.PAPER_SECTION_LENGTH or options.get("_guide_segmented", False)
                     or paper_policy == guide.PAPER_OUTPUT_POLICY)
        retry_key = job.get("idempotency_key") or ""
        if not segmented and not graph_only and retry_key.startswith(GUIDE_RETRY_KEY):
            # Old queued retries may have been submitted before this policy existed.
            from open_webui.models.library import LibraryJob

            def retries_paper_output():
                with get_db() as db:
                    original = db.get(LibraryJob, retry_key.removeprefix(GUIDE_RETRY_KEY))
                    return original is not None and (
                        original.error in guide.PAPER_SPLIT_RETRY_ERRORS
                        or (original.result or {}).get("paper_output_policy") == guide.PAPER_OUTPUT_POLICY
                    )

            segmented = await asyncio.to_thread(retries_paper_output)
        paper_policy = guide.PAPER_OUTPUT_POLICY if segmented else guide.SINGLE_PAPER_OUTPUT_POLICY
        result["paper_output_policy"] = paper_policy
        await checkpoint(staged("graph" if graph_only else "paper"))

        categories_edited = False
        def read_vocabulary():
            nonlocal categories_edited
            with get_db() as db:
                paper = require_paper(db, job["user_id"], job["paper_id"])
                categories_edited = "categories" in (((paper.metadata_json or {}).get("bib") or {}).get("edited") or [])
                group_id = options.get("_guide_group_id")
                if group_id:
                    groups.require_member(db, paper.user_id, group_id)
                    return groups.guide_vocabulary(db, paper, group_id=group_id)
                return groups.guide_vocabulary(db, paper)

        from open_webui.utils.library import graph_client
        local_graph = graph_client.configured()
        if graph_only and not local_graph:
            raise ValueError("graph_process_unavailable")
        vocabulary = await asyncio.to_thread(read_vocabulary)
        key = guide.paper_key(document["sha256"], model_id, language,
                              [done[i]["recognition_key"] for i in sorted(done)], reasoning_effort=cache_effort,
                              vocabulary=vocabulary)
        if local_graph:
            key = cache_key(key, graph_client.MODEL, graph_client.REVISION, GRAPH_VERSION)
        paid_body = None
        if graph_only:
            def original_summary():
                from open_webui.models.library import LibraryArtifact, LibraryJob

                with get_db() as db:
                    original = db.query(LibraryJob).filter_by(id=retry_key.removeprefix(GUIDE_RETRY_KEY),
                        user_id=job["user_id"], paper_id=job["paper_id"], kind="guide", model_id=model_id).first()
                    prior = (original.result or {}) if original else {}
                    version = f"{document['sha256']}:{document['parse_version']}"
                    if prior.get("source_version") != version:
                        raise ValueError("document_revision_changed")
                    if prior.get("paper_key"):
                        return prior["paper_key"], None
                    timing = prior.get("timing") or {}
                    start, end = timing.get("paper"), timing.get("graph")
                    if not (isinstance(start, (int, float)) and isinstance(end, (int, float)) and start <= end):
                        raise ValueError("guide_summary_cache_incomplete")
                    sections = db.query(LibraryArtifact.data).filter_by(user_id=job["user_id"],
                        paper_id=job["paper_id"], document_id=document["id"], model_id=model_id,
                        source_version=version, kind="guide_paper_section").filter(
                            LibraryArtifact.created_at >= start, LibraryArtifact.created_at <= end).all()
                    if segmented or len(sections) != 1:
                        raise ValueError("guide_summary_cache_incomplete")
                    return key, guide.require_paper_output("paper", sections[0][0])

            key, paid_body = await asyncio.to_thread(original_summary)
        result["paper_key"] = key
        await checkpoint(staged("graph" if graph_only else "paper", paper_key=key))

        def read_record():
            owned = _cached(job, key)
            return owned["data"] if owned else guide.find_shared(key)

        record = await asyncio.to_thread(read_record)
        if (record is not None and options.get("_guide_group_id") and not categories_edited
                and len(record["bib"].get("categories") or []) < 2):
            for section_key in (cache_key(key, "body-record"), cache_key(key, guide.PAPER_OUTPUT_POLICY, "paper_guide")):
                raw = await asyncio.to_thread(guide.find_shared, section_key)
                if raw is not None and "categories" in raw:
                    restored = guide.paper_record(raw, pages=done)
                    record = {**record, "bib": {**record["bib"], "categories": restored["bib"].get("categories", [])},
                              "category_evidence": restored.get("category_evidence", {})}
                    break
        source = {**document, "parse_version": result["parse_version"]}
        reviewed_from = None
        if record is None:
            provider = completion(timeout_seconds=600)

            async def synthesize(section, text):
                if graph_only:
                    raise ValueError("guide_summary_cache_incomplete")
                await ensure_active()
                try:
                    section_prompt = "paper_without_graph" if local_graph and section == "paper" else section
                    receipt = await complete(model_id, guide.prompt(section_prompt, target_language=language, vocabulary=vocabulary),
                                             text, provider=provider, paper=True)
                except Exception as error:
                    if transient := _guide_provider_failure(error, "summary"):
                        raise ValueError(transient) from error
                    raise
                return guide.require_paper_output(section, json_response(receipt["text"]))

            async def synthesize_paper():
                nonlocal paper_policy
                if not segmented:
                    try:
                        body_key = cache_key(key, "body-record")
                        combined = paid_body
                        if combined is None and local_graph:
                            combined = await asyncio.to_thread(guide.find_shared, body_key)
                        if combined is None:
                            combined = await synthesize("paper", text)
                            if local_graph:
                                await checkpoint(_save_artifact(job, source, body_key, "guide_paper_section", combined,
                                    progress={**result, **progress()}))
                        return combined
                    except ValueError as error:
                        if str(error) not in guide.PAPER_SPLIT_RETRY_ERRORS:
                            raise
                        paper_policy = guide.PAPER_OUTPUT_POLICY
                        result.update(paper_output_policy=paper_policy, paper_output_fallback=str(error))
                        await checkpoint(staged("paper", paper_output_fallback=result["paper_output_fallback"]))
                combined = {}
                for section, fields in guide.PAPER_SECTIONS.items():
                    if section == "paper_graph" and local_graph:
                        continue
                    section_key = cache_key(key, guide.PAPER_OUTPUT_POLICY, section)
                    value = await asyncio.to_thread(guide.find_shared, section_key)
                    if value is None:
                        if section == "paper_graph":
                            await checkpoint(staged("graph"))
                        response = await synthesize(section, guide.paper_text(done, bounded=True,
                                                                             bibliography=section == "paper_bibliography"))
                        value = {field: response[field] for field in fields if field in response}
                        await checkpoint(_save_artifact(job, source, section_key, "guide_paper_section", value,
                            progress={**result, **progress()}))
                    combined.update(value)
                return combined

            async def build_graph():
                # The source pages are already saved and do not depend on the summary.
                started = time.monotonic()
                graph = await _local_graph(job, source, done, checkpoint, None, language)
                return graph, round(time.monotonic() - started, 3)

            extraction = asyncio.create_task(build_graph()) if local_graph and not graph_only else None
            try:
                combined = await synthesize_paper()
                if graph_only:
                    extraction = asyncio.create_task(build_graph())
                if extraction is not None:
                    if not graph_only and (not extraction.done() or extraction.cancelled() or extraction.exception() is not None):
                        await checkpoint(staged("graph"))
                    started = time.monotonic()
                    combined["graph"], result["graph_extraction_seconds"] = await extraction
                    result["graph_wait_seconds"] = round(time.monotonic() - started, 3)
            finally:
                if extraction is not None:
                    extraction.cancel()
                    await asyncio.gather(extraction, return_exceptions=True)
            record = guide.paper_record(combined, pages=done)
            if local_graph:
                record["graph_model"] = graph_client.MODEL
        elif local_graph and record.get("graph_model") == graph_client.MODEL:
            graph = record.get("graph")
            if isinstance(graph, dict) and graph.get("relations") == [] and len(graph.get("entities") or []) >= 2:
                reviewed = await _local_graph(job, source, done, checkpoint, {**result, **progress()}, language,
                                              cached_graph=graph, start=staged)
                if reviewed.get("relations"):
                    reviewed_from = graph
                    record = {**record, "graph": reviewed}
        if not record["bib"].get("article_type") and 0 in done:
            article_type = guide.paper_record({}, pages={0: done[0]})["bib"].get("article_type")
            if article_type:
                record = {**record, "bib": {**record["bib"], "article_type": article_type}}
        verified_doi = await asyncio.to_thread(metadata.native_publication_doi, path, record["bib"].get("title"))
        if verified_doi:
            record = {**record, "bib": metadata.apply_native_doi(record["bib"], verified_doi)}
        await checkpoint(_save_artifact(job, source, key, "guide_paper", record,
            progress={**result, **progress()}, reviewed_from=reviewed_from, verified_doi=verified_doi))
        sections = guide.normalize_guide_sections(record["guide"], language)
        quality = guide.metadata_stage(record["bib"], sections, language, pages=done)
        supported_categories = [label for label in record["bib"].get("categories") or []
                                if label in vocabulary or label in (record.get("category_evidence") or {})]
        missing_categories = bool(options.get("_guide_group_id") and not categories_edited and len(supported_categories) < 2)
        if (quality["sections"] != len(guide.GUIDE_TITLES) or quality["missing_sections"]
                or quality["invalid_section_pages"] or any(not section["title"].strip() for section in sections) or missing_categories):
            # Normalization may be published even when the repair is rejected.
            # Use the normalized input so its next run has the same identity.
            repair_key = cache_key("guide-paper-repair-v1", key, sections,
                                   *([{"categories": True}] if missing_categories else []))
            cached = await asyncio.to_thread(_cached, job, repair_key)
            repair = cached["data"] if cached else None
            if repair is None and not graph_only:
                await checkpoint(staged("paper"))
                # Keep the paid draft and reserve the only repair before sending another request.
                await checkpoint(_save_artifact(job, source, repair_key, "guide_paper_repair", {"status": "attempted"},
                                                progress={**result, **progress()}))
                await ensure_active()
                draft = json.dumps({"guide": sections, "missing_sections": quality["missing_sections"],
                                    "invalid_section_pages": quality["invalid_section_pages"],
                                    **({"missing_categories": 2 - len(supported_categories), "categories": supported_categories}
                                       if missing_categories else {})}, ensure_ascii=False)
                error_code = None
                category_update = {}
                try:
                    receipt = await complete(model_id, guide.prompt("paper_guide_repair", target_language=language, vocabulary=vocabulary),
                                             draft + "\n\n" + guide.paper_text(done, bounded=True),
                                             provider=completion(timeout_seconds=300), paper=True)
                    response = json_response(receipt["text"])
                    proposed = (sections if not quality["missing_sections"] and not quality["invalid_section_pages"]
                                and quality["sections"] == len(guide.GUIDE_TITLES) else
                                guide.merge_guide_repair(sections, response.get("guide"), quality["invalid_section_pages"], language))
                    if missing_categories:
                        candidates = guide.paper_record(response, pages=done)
                        evidence = {**(record.get("category_evidence") or {}), **candidates.get("category_evidence", {})}
                        categories = list(dict.fromkeys([*supported_categories,
                            *(label for label in candidates["bib"].get("categories", []) if label in vocabulary or label in evidence)]))[:3]
                        category_update = {"categories": categories, "category_evidence": evidence}
                        if len(categories) < 2:
                            log.warning("AI guide task %s retained %s supported categories after its repair", job["id"], len(categories))
                    if guide.metadata_stage(record["bib"], proposed, language, pages=done)["status"] != "ready":
                        error_code = "invalid_guide_repair"
                except (ValueError, HTTPException, TimeoutError, ClientConnectionError, ClientPayloadError, ConnectionError) as error:
                    error_code = _guide_provider_failure(error, "repair")
                    if error_code is None and isinstance(error, HTTPException):
                        error_code = "guide_repair_unavailable"
                    elif error_code is None and str(error) in {"invalid_model_result", "model_output_truncated",
                                                              "model_content_filtered", "text_model_required"}:
                        error_code = str(error)
                    if error_code is None:
                        raise
                repair = {"status": "failed", "error": error_code} if error_code else {"status": "ready", "guide": proposed, **category_update}
                await checkpoint(_save_artifact(job, source, repair_key, "guide_paper_repair", repair,
                                                progress={**result, **progress()}))
            if repair is not None:
                result["guide_repair"] = {field: repair[field] for field in ("status", "error") if field in repair}
                if repair["status"] == "ready":
                    sections = repair["guide"]
                    if "categories" in repair:
                        record = {**record, "bib": {**record["bib"], "categories": repair["categories"]},
                                  "category_evidence": repair.get("category_evidence", {})}
                        await checkpoint(_save_artifact(job, source, key, "guide_paper", record, progress={**result, **progress()}))
        result["paper_key"] = key
    if abstracts is not None:
        found = await abstracts
        await ensure_active()
        await checkpoint(_save_reference_abstracts(job, document, found, path=path, version=result["source_version"]))
    result.update(costs())

    def apply(db, current):
        from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryDocument
        from open_webui.utils.library.service import guide_translation_stage, record_dict
        from open_webui.utils.library.graph_index import graph_from_guide

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        version = f"{source.sha256}:{source.parse_version}"
        if version != result["source_version"]:
            raise ValueError("document_revision_changed")
        now = int(time.time())
        state = dict((paper.metadata_json or {}).get("guide") or {})
        pipeline = {name: dict(value) for name, value in state.get("pipeline", {}).items()}
        if record is not None:
            saved = (paper.metadata_json or {}).get("bib") or {}
            incoming = record["bib"]
            if "categories" in incoming:
                scope = {"group_id": options["_guide_group_id"]} if options.get("_guide_group_id") else {}
                if scope:
                    groups.require_member(db, paper.user_id, scope["group_id"])
                evidence = record.get("category_evidence", {})
                labels = groups.normalize_guide_categories(db, paper, incoming["categories"], verified_labels=evidence, **scope)
                state["category_evidence"] = evidence
                incoming = {**incoming, "categories": labels}
                if not labels and "categories" not in (saved.get("edited") or []) and "categories" not in (saved.get("provenance") or {}):
                    saved = {key: value for key, value in saved.items() if key != "categories"}
            bib = metadata.apply_native_doi(metadata.merge(saved, incoming, source="ai"), verified_doi)
            metadata.store(paper, source, bib)
            pipeline["translations"] = {**guide_translation_stage(db, paper, source, language,
                covered=pipeline.get("recognition", {}).get("status") == "ready",
                citation_issues=pipeline.get("translations", {}).get("citation_issues", 0)), "source_version": version}
            saved_record = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                kind="guide_paper", cache_key=result["paper_key"]).with_for_update().one()
            if not categories_edited and "categories" in incoming:
                saved_record.data = {**saved_record.data,
                    "bib": {**saved_record.data["bib"], "categories": record["bib"].get("categories", [])},
                    **({"category_evidence": record["category_evidence"]} if record.get("category_evidence") else {})}
            if saved_record.data["guide"] == record["guide"] and sections != record["guide"]:
                saved_record.data = {**saved_record.data, "guide": sections}
            state["sections"] = saved_record.data["guide"]
            state["paper_key"] = result["paper_key"]
            pipeline["metadata"] = {**guide.metadata_stage(bib, state["sections"], language, pages=done), "source_version": version}
            rows = db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                                    parse_version=source.parse_version).all()
            graph = graph_from_guide(record.get("graph"), [record_dict(row) for row in rows],
                user_id=job["user_id"], document_id=source.id, parse_version=source.parse_version)
            graph["source_version"] = version
            if record.get("graph_model"):
                graph["model"] = record["graph_model"]
            key = cache_key("guide-graph", guide.GUIDE_VERSION, source.sha256, source.parse_version)
            current_graphs = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                document_id=source.id, source_version=version, kind="graph").all()
            manual = max((row for row in current_graphs if (row.data or {}).get("manually_edited")),
                         key=lambda row: (row.created_at, row.id), default=None)
            if manual is not None:
                graph = manual.data
            else:
                for row in current_graphs:
                    db.delete(row)
                db.flush()
                db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
                    document_id=source.id, kind="graph", cache_key=key, model_id=record.get("graph_model", model_id),
                    source_version=version, data=graph, created_at=now))
            result.update(entities=len(graph["entities"]), relations=len(graph["relations"]))
            pipeline["graph"] = {"status": graph.get("status") or ("ready" if graph.get("complete") else "partial"),
                "source_version": version, "entities": len(graph["entities"]), "relations": len(graph["relations"])}
        status = guide.pipeline_status(pipeline)
        state.update(pipeline=pipeline, status=status, complete=status == "ready",
                     cost=round(state.get("cost", 0) + result["paper_cost"], 6))
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": state}
        result.update(pipeline=pipeline, status=status, complete=status == "ready")
        current.result = dict(result)
    return result, apply


def _fail_guide_pipeline(job, error):
    """Retain paid page work and mark only this guide's unfinished synthesis."""
    def apply(db, current):
        from open_webui.utils.library.service import require_paper

        paper = require_paper(db, job["user_id"], job["paper_id"], lock=True)
        state = dict((paper.metadata_json or {}).get("guide") or {})
        if state.get("job_id") != job["id"]:
            return
        pipeline = {name: dict(value) for name, value in state.get("pipeline", {}).items()}
        for name in ("metadata", "graph"):
            if pipeline.get(name, {}).get("status") == "pending":
                pipeline[name] = {**pipeline[name], "status": "failed", "error": error}
        state.update(status="failed", complete=False, pipeline=pipeline)
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": state}
        current.result = {**(current.result or {}), "status": "failed", "complete": False, "pipeline": pipeline}
    return apply


async def _local_graph(job, source, pages, checkpoint, progress, language, *, cached_graph=None, start=None):
    from open_webui.utils.library import graph_client

    group = job["options"].get("_guide_group_id")
    scope = f"group:{group}" if group else f"user:{job['user_id']}"

    async def read_batch(key):
        saved = await asyncio.to_thread(_cached, job, key)
        return saved["data"] if saved else None

    def save_batch(key, data):
        return _save_artifact({**job, "model_id": graph_client.MODEL}, source, key,
                              "guide_local_graph_batch", data, progress=None)

    async def write_batch(key, data):
        await checkpoint(save_batch(key, data))

    async def report_progress(plan, done, total, *, artifact):
        def apply(db, current):
            if artifact is not None:
                save_batch(*artifact)(db, current)
            saved = current.result or {}
            previous = saved.get("graph_batches_done", 0) if saved.get("_graph_batch_plan") == plan else 0
            current.result = {**saved, "_graph_batch_plan": plan, "graph_batches_done": max(previous, done),
                              "graph_batches_total": total}
            if progress is not None:
                current.result = {**current.result, **progress, "stage": "graph"}

        await checkpoint(apply)

    options = dict(scope=scope, language=language, read_cache=read_batch, write_cache=write_batch, request_id=job["id"])
    if cached_graph is None:
        return await graph_client.from_pages(pages, report_progress=report_progress, **options)

    def has_manual_graph():
        from open_webui.internal.db import get_db
        from open_webui.models.library import LibraryArtifact

        with get_db() as db:
            return db.query(LibraryArtifact.id).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                document_id=source["id"], source_version=f"{source['sha256']}:{source['parse_version']}",
                kind="graph").filter(LibraryArtifact.data["manually_edited"].as_boolean().is_(True)).first() is not None

    if await asyncio.to_thread(has_manual_graph):
        return cached_graph
    if start:
        await checkpoint(start("graph"))
    return await graph_client.review_relations(pages, cached_graph, **options)


async def run_job(request, user, job_id: str) -> None:
    from open_webui.internal.db import get_db
    from open_webui.utils.library import funding, service

    job = await asyncio.to_thread(service.claim_job, job_id, str(user.id))
    if not job:
        return
    token, stopped = job["lease_token"], asyncio.Event()

    async def checkpoint(apply):
        if stopped.is_set() or not await asyncio.to_thread(service.checkpoint_job,
                job_id, str(user.id), token, apply):
            raise JobStopped()

    async def ensure_active():
        if stopped.is_set() or not await asyncio.to_thread(service.heartbeat_job,
                job_id, str(user.id), token):
            raise JobStopped()

    async def heartbeat():
        while True:
            await asyncio.sleep(20)
            try:
                active = await asyncio.to_thread(service.heartbeat_job, job_id, str(user.id), token)
            except Exception:
                active = False
            if not active:
                stopped.set()
                return

    pulse = asyncio.create_task(heartbeat())
    try:
        if job["kind"] == "embed":
            from open_webui.utils.library.semantic import index_document

            options = job["options"]
            await ensure_active()
            try:
                result = await _while_active(index_document(
                    str(user.id), job["paper_id"], job_id=job_id, lease_token=token,
                    expected_revision=(options["_source_revision"], options["_parse_version"]),
                    task_group_id=options.get("_guide_group_id")), stopped)
            except ValueError as error:
                if str(error) != "document_parser_changed":
                    raise
                # A guide replaced this text while the embedding waited; the new text queues its own.
                await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "cancelled",
                                        error="document_parser_changed")
                return
            if result["status"] == "no_text":
                raise ValueError("no_source_blocks")
            if result["status"] != "ready":
                raise ValueError(result.get("error") or "semantic_unavailable")
            await ensure_active()
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
            return
        document, path, blocks = await asyncio.to_thread(_source, job)
        # Model calls are billed to the payer: the group PI for a member's group paper, otherwise the owner.
        shared_payer = job.get("shared_reader_payer")
        payer = shared_payer or user
        if shared_payer is None and job["options"].get("_payer_id") not in (None, str(user.id)):
            from open_webui.models.users import Users
            payer = await asyncio.to_thread(Users.get_user_by_id, job["options"]["_payer_id"])
            if payer is None:
                raise ValueError("group_payer_unavailable")
        if shared_payer is not None and job["model_id"] not in await asyncio.to_thread(
            funded_model_catalog, request, user, payer,
        ):
            raise ValueError("text_model_required")
        if job["kind"] == "parse":
            async with _CPU_SLOTS:
                await ensure_active()
                ocr_language = {"ocr_language": "chi_sim+eng"} if job["options"].get("local_index") else {}
                parsed = await _while_active(parse_pdf_isolated(path, document_id=document["id"], user_id=str(user.id),
                                                 expected_sha256=document["sha256"], **ocr_language), stopped)
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed",
                                    {"status": parsed["status"], "page_count": parsed["page_count"],
                                     "block_count": len(parsed["blocks"]), "parse_version": parsed["parse_version"]},
                                    apply=_save_parse(job, document, parsed, request=request, user=user))
            return
        if job["kind"] == "guide":
            result, apply = await _while_active(_guide(request, payer, job, document, path, blocks,
                checkpoint=checkpoint, ensure_active=ensure_active), stopped)
            incomplete = bool(result.get("failed_pages"))
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token,
                                    "failed" if incomplete else "completed", result,
                                    error="recognition_incomplete" if incomplete else None, apply=apply,
                                    retry_guide=incomplete and bool(service.GUIDE_AUTO_RETRY_PAGE_ERRORS.intersection(result["errors"].values())))
            return
        if not blocks and job["kind"] not in {"layout", "recognize"}:
            raise ValueError("no_source_blocks")
        from open_webui.utils.library import graph_client
        if job["kind"] == "index" and job["model_id"] == graph_client.MODEL and graph_client.configured():
            from open_webui.utils.library import guide
            from open_webui.utils.library.graph_index import graph_from_guide

            pages, anchored = {}, []
            for block in blocks:
                metadata = block.get("meta") or {}
                region = guide._anchor_regions([{**metadata, "kind": block["kind"], "text": block["text"],
                    "bbox": block.get("bbox")}], block["page_index"])[0]
                pages.setdefault(block["page_index"], {"regions": []})["regions"].append(region)
                anchored.append({**block, "meta": {**metadata, "region_id": region["region_id"]}})
            raw = await _while_active(_local_graph(job, document, pages, checkpoint, {},
                job["options"].get("target_language") or "zh-CN"), stopped)
            graph = graph_from_guide(raw, anchored, user_id=job["user_id"], document_id=document["id"],
                                     parse_version=document["parse_version"])
            graph.update(method="local_model", model=graph_client.MODEL)
            key = cache_key(GRAPH_VERSION, graph_client.REVISION, document["sha256"], document["parse_version"],
                            [b["id"] for b in blocks])
            result = {"entities": len(graph["entities"]), "relations": len(graph["relations"]), "cost": 0}
            await checkpoint(_save_artifact(job, document, key, "graph", graph, progress=result))
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
            return
        if job["kind"] == "recognize":
            effort = job["options"].get("_reasoning_effort")
            formula_pages = any(region.get("kind") == "formula"
                                for page in (document.get("meta") or {}).get("pages", [])
                                for region in [*page.get("structure_regions", []), *page.get("regions", [])])
            complete = openwebui_complete(request, payer, job_id=job_id, purpose="recognize",
                                          preserve_reasoning=formula_pages,
                                          **({"reasoning_effort": effort} if effort is not None else {}))
            async with _AI_SLOTS:
                recognized = await _while_active(_recognize(job, document, path, blocks, complete=complete,
                    checkpoint=checkpoint, ensure_active=ensure_active), stopped)
            await checkpoint(_save_recognition(job, document, blocks, recognized))
            # Preserve the authoritative merge result saved by the checkpoint.
            with get_db() as db:
                saved = service.require_job(db, str(user.id), job_id).result
            failed = bool(recognized["page_errors"])
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token,
                                    "failed" if failed else "completed", saved,
                                    error="recognition_incomplete" if failed else None)
            return
        if job["kind"] == "metadata":
            from open_webui.utils.library.metadata import run_metadata

            await ensure_active()
            result, apply = await _while_active(run_metadata(job, document, blocks), stopped)
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result,
                                    apply=apply)
            return
        if job["kind"] == "render":
            from open_webui.utils.library.render import render_isolated, RENDER_VERSION
            from open_webui.utils.library.storage import artifact_path

            translations, layout, identity = await asyncio.to_thread(_render_inputs, job, document)
            key = cache_key("pdf_export", RENDER_VERSION, document["sha256"], document["parse_version"],
                            sorted(job["options"]["translation_artifact_ids"]), identity,
                            _translation_fingerprint(translations),
                            cache_key(layout) if layout else None)
            cached = await asyncio.to_thread(_cached, job, key)
            if cached:
                await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", cached["data"])
                return
            export_id = uuid.uuid4().hex
            mono_key, dual_key = f"artifacts/{export_id}-mono.pdf", f"artifacts/{export_id}-dual.pdf"
            mono_path, dual_path = artifact_path(mono_key), artifact_path(dual_key)
            try:
                async with _CPU_SLOTS:
                    await ensure_active()
                    source_blocks = {block["id"]: block["text"] for block in blocks}
                    render_translations = [{**item, "source_block_text": source_blocks[item["block_id"]]}
                                           for item in translations]
                    result = await _while_active(render_isolated(path, blocks, render_translations,
                                                 mono_path, dual_path, layout), stopped)
                result.update({"mono_key": mono_key, "dual_key": dual_key,
                               "translation_artifact_ids": job["options"]["translation_artifact_ids"],
                               "translation_fingerprint": _translation_fingerprint(translations),
                               "model_id": identity[0], "target_language": identity[1], "glossary_hash": identity[2],
                               "translation_version": identity[3]})
                await checkpoint(_save_artifact(job, document, key, "pdf_export", result,
                                 progress={"rendered": len(result["rendered_block_ids"])}))
            except BaseException:
                mono_path.unlink(missing_ok=True)
                dual_path.unlink(missing_ok=True)
                raise
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
            return
        if job["kind"] == "layout":
            from open_webui.utils.library.layout import extract_layout_isolated
            from open_webui.utils.library.storage import library_root

            await ensure_active()
            layout = await _while_active(extract_layout_isolated(path, library_root() / "models",
                                         job["options"].get("page_indices")), stopped)
            key = cache_key("layout", document["sha256"], layout["version"],
                            job["options"].get("page_indices"))
            await checkpoint(_save_artifact(job, document, key, "layout", layout,
                             progress={"completed": len(layout["pages"])}))
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed",
                                    {"pages": len(layout["pages"]), "version": layout["version"]})
            return
        billed = openwebui_complete(request, payer, job_id=job_id, purpose=job["kind"],
                                    reasoning_effort=job["options"].get("_reasoning_effort"))
        spent = [0.0]

        async def complete(*args, **kwargs):
            from open_webui.utils.library.guide import cost_of
            try:
                receipt = await billed(*args, **kwargs)
            except OutputTruncated as error:
                spent[0] += cost_of({"usage": error.usage})  # a cut-off answer is still billed
                raise
            spent[0] += cost_of(receipt)
            return receipt
        async with _AI_SLOTS:
            await ensure_active()
            if job["kind"] == "translate":
                language = str(job["options"].get("target_language") or "zh-CN")
                glossary = job["options"].get("glossary") or {}
                instructions = str(job["options"].get("instructions") or "")[:8000]
                source_count = len(blocks)
                blocks = [block for block in blocks if not same_language(
                    (block.get("meta") or {}).get("language") or document.get("source_language"), language)]
                if not blocks:
                    await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed",
                        {"completed": 0, "total": 0, "failed_blocks": [], "target_language": language,
                         "source_language": document.get("source_language"), "not_required": bool(source_count), "cost": 0})
                    return
                if job["options"].get("rerecognize_source") is True:
                    from open_webui.utils.library import translation_recovery

                    result = await translation_recovery.run(job, document, path, blocks, language=language,
                        glossary=glossary, instructions=instructions, complete=complete,
                        checkpoint=checkpoint, ensure_active=ensure_active)
                    result["cost"] = round(spent[0], 6)
                    failures = bool(result["failed_blocks"])
                    await asyncio.to_thread(service.finish_job, job_id, str(user.id), token,
                        "failed" if failures else "completed", result,
                        error="translation_incomplete" if failures else None)
                    return
                from open_webui.utils.library.citation_style import anchored_citation_source, citation_styles, printed_citation_lines
                styles = await asyncio.to_thread(citation_styles, str(path), document["sha256"])
                completed, failures = 0, []
                printed = {}
                for block in blocks:
                    await ensure_active()
                    index = block["page_index"]
                    if index not in printed and (block.get("meta") or {}).get("source_lines"):
                        printed[index] = await asyncio.to_thread(printed_citation_lines, path, index, styles)
                    source = anchored_citation_source(block, styles, printed_lines=printed.get(index, ()))
                    translation_block = {**block, "text": source} if source != block.get("text") else block
                    key = translation_key(translation_block, user_id=str(user.id), revision=document["sha256"],
                                          model_id=job["model_id"], target_language=language, glossary=glossary,
                                          instructions=instructions)
                    cached = await asyncio.to_thread(_cached_translation, job, document, key, block,
                        language=language, glossary=glossary, instructions=instructions, printed_source=source)
                    try:
                        value = cached["data"] if cached else await translate_block(
                            translation_block, model_id=job["model_id"], target_language=language, glossary=glossary,
                            complete=complete, instructions=instructions, citation_styles=styles)
                    except ValueError as error:
                        if str(error) not in {"invalid_translation", "invalid_translation_table",
                                "translation_table_changed", "translation_table_values_changed",
                                "translation_formula_changed", "translation_citations_changed", "invalid_model_result",
                                "model_output_truncated"}:
                            raise
                        failures.append({"block_id": block["id"], "page_index": block["page_index"], "error": str(error)})
                        continue
                    if source != block["text"] and value.get("source") == source:
                        value = {**value, "source_block_text": block["text"]}
                    completed += 1
                    await checkpoint(_save_artifact(job, document, key, "translation", value,
                        progress={"completed": completed, "total": len(blocks),
                                  "failed_blocks": failures.copy(), "target_language": language}))
                result = {"completed": completed, "total": len(blocks),
                          "failed_blocks": failures, "target_language": language}
                if failures:
                    await ensure_active()
                    await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "failed", result,
                                            error="translation_incomplete")
                    return
            elif job["kind"] == "index":
                batches, batch, chars = [], [], 0
                for block in blocks:
                    if batch and (len(batch) >= 8 or chars + len(block["text"]) > 16000):
                        batches.append(batch)
                        batch, chars = [], 0
                    batch.append(block)
                    chars += len(block["text"])
                if batch:
                    batches.append(batch)
                graphs = []

                async def batch_graph(batch):
                    # A batch whose answer is cut off is extracted again in two halves.
                    try:
                        return [await extract_graph(batch, model_id=job["model_id"], complete=complete,
                                                    user_id=str(user.id), document_id=document["id"],
                                                    parse_version=document["parse_version"])]
                    except OutputTruncated:
                        if len(batch) < 2:
                            raise
                        middle = len(batch) // 2
                        return [*await batch_graph(batch[:middle]), *await batch_graph(batch[middle:])]

                for index, batch in enumerate(batches):
                    await ensure_active()
                    key = cache_key(GRAPH_VERSION, str(user.id), document["sha256"], document["parse_version"],
                                    job["model_id"], [b["id"] for b in batch])
                    cached = await asyncio.to_thread(_cached, job, key)
                    graph = cached["data"] if cached else merge_graphs(await batch_graph(batch))
                    graphs.append(graph)
                    await checkpoint(_save_artifact(job, document, key, "graph_batch", graph,
                        progress={"completed": index + 1, "total": len(batches)}))
                merged = merge_graphs(graphs)
                key = cache_key("graph", GRAPH_VERSION, document["sha256"], document["parse_version"],
                                job["model_id"], [b["id"] for b in blocks])
                await checkpoint(_save_artifact(job, document, key, "graph", merged,
                    progress={"completed": len(batches), "total": len(batches)}))
                result = {"entities": len(merged["entities"]), "relations": len(merged["relations"])}
            else:
                raise ValueError("unsupported_library_task")
            await ensure_active()
            result = {**result, "cost": round(spent[0], 6)}
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
    except JobStopped:
        return
    except asyncio.CancelledError:
        if job["kind"] == "guide":
            await asyncio.to_thread(service.interrupt_guide_job, job_id, str(user.id), token)
        else:
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "failed", error="interrupted")
        raise
    except Exception as error:
        # No PDF text, prompts, paths, or provider response bodies enter the log/UI.
        code = str(error) if isinstance(error, ValueError) and str(error).replace("_", "").isalnum() else "library_task_failed"
        if isinstance(error, HTTPException):
            from open_webui.utils.credit.utils import DEFAULT_NO_CREDIT_MESSAGE_EN, DEFAULT_NO_CREDIT_MESSAGE_ZH
            if error.detail == funding.GROUP_PAYER_UNAVAILABLE:
                code = "group_payer_unavailable"
            elif error.detail in (DEFAULT_NO_CREDIT_MESSAGE_ZH, DEFAULT_NO_CREDIT_MESSAGE_EN):
                code = ("group_funding_required" if job["options"].get("_payer_id") not in (None, job["user_id"])
                        else "insufficient_credit")
            elif error.status_code == 402 and error.detail == "library_provider_http_error":
                code = "library_provider_insufficient_quota"
        log.warning("Library task %s failed (%s)", job_id, type(error).__name__)
        await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "failed", error=code,
                                apply=_fail_guide_pipeline(job, code) if job["kind"] == "guide" else None,
                                retry_guide=job["kind"] == "guide" and code in
                                service.GUIDE_AUTO_RETRY_PAGE_ERRORS | service.GUIDE_TRANSIENT_SUMMARY_ERRORS)
    finally:
        pulse.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pulse
