"""On-demand Library jobs; no resident parser/model and no implicit paid retries.

Durable claim/checkpoint/cancel fencing is supplied by service.py. Every paid
block is cached as soon as it finishes; a new explicit task reuses those blocks.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid

from open_webui.utils.library.graph_index import GRAPH_VERSION, extract_graph, merge_graphs
from open_webui.utils.library.model_gateway import cache_key, openwebui_complete, translate_block, translation_key
from open_webui.utils.library.parse import PARSE_VERSION, parse_pdf_isolated

log = logging.getLogger(__name__)
_CPU_SLOTS = asyncio.Semaphore(1)
_AI_SLOTS = asyncio.Semaphore(2)


class JobStopped(Exception):
    pass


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
    from open_webui.utils.library.service import require_paper, require_document, record_dict
    from open_webui.utils.library.storage import get_document_path

    with get_db() as db:
        paper = require_paper(db, job["user_id"], job["paper_id"])
        document = require_document(db, paper)
        options = job["options"]
        if document.sha256 != options["_source_revision"]:
            raise ValueError("document_revision_changed")
        if job["kind"] != "parse" and document.parse_version != options["_parse_version"]:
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
        return record_dict(document), get_document_path(document), data


def _cached(job, key):
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact

    with get_db() as db:
        item = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                                                  cache_key=key).first()
        return {"id": item.id, "data": item.data} if item and not item.data.get("translation_stale") else None


def _translation_fingerprint(translations):
    return cache_key(sorted(translations, key=lambda value: value["block_id"]))


def _render_inputs(job, document):
    from open_webui.internal.db import get_db
    from open_webui.models.library import LibraryArtifact

    ids = job["options"].get("translation_artifact_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 20000:
        raise ValueError("select_saved_translations")
    with get_db() as db:
        rows = db.query(LibraryArtifact).filter(
            LibraryArtifact.id.in_(ids), LibraryArtifact.user_id == job["user_id"],
            LibraryArtifact.paper_id == job["paper_id"], LibraryArtifact.document_id == document["id"],
            LibraryArtifact.kind == "translation",
            LibraryArtifact.source_version == f"{document['sha256']}:{document['parse_version']}",
        ).all()
        if {row.id for row in rows} != set(ids):
            raise ValueError("translation_artifact_not_found")
        if any(not row.model_id or row.data.get("model_id") != row.model_id
               or not isinstance(row.data.get("target_language"), str)
               or not row.data["target_language"].strip()
               or not isinstance(row.data.get("version"), str) or not row.data["version"].strip()
               or not re.fullmatch(r"[a-f0-9]{64}", str(row.data.get("glossary_hash", "")))
               for row in rows):
            raise ValueError("translation_settings_mismatch")
        identities = {(row.model_id, row.data["target_language"], row.data["glossary_hash"], row.data["version"])
                      for row in rows}
        if len(identities) != 1:
            raise ValueError("translation_settings_mismatch")
        if len({row.data["block_id"] for row in rows}) != len(rows):
            raise ValueError("duplicate_block_translations")
        layout_row = db.query(LibraryArtifact).filter_by(
            user_id=job["user_id"], paper_id=job["paper_id"], kind="layout",
            source_version=f"{document['sha256']}:{document['parse_version']}",
        ).order_by(LibraryArtifact.created_at.desc()).first()
        layout = layout_row.data if layout_row else {"pages": [
            {"page_index": page["page_index"], "regions": page.get("regions", [])}
            for page in (document.get("meta") or {}).get("pages", [])]}
        if not layout.get("pages"):
            layout = None
        return [row.data for row in rows], layout, next(iter(identities))


def _save_artifact(job, document, key, kind, data, *, progress):
    def apply(db, current):
        from open_webui.models.library import LibraryArtifact, LibraryDocument

        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != document["sha256"] or source.parse_version != document["parse_version"]:
            raise ValueError("document_revision_changed")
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
        exists = db.query(LibraryArtifact).filter_by(user_id=job["user_id"], paper_id=job["paper_id"],
                                                    cache_key=key).first()
        if exists is None:
            db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=job["user_id"], paper_id=job["paper_id"],
                                  document_id=document["id"], kind=kind, cache_key=key,
                                  model_id=data.get("model_id") if kind == "pdf_export" else job["model_id"],
                                  source_version=f"{document['sha256']}:{document['parse_version']}",
                                  data={"revision": 1, **data} if kind == "translation" else data,
                                  created_at=int(time.time())))
        current.result = progress
    return apply


def _save_parse(job, document, parsed):
    def apply(db, current):
        from open_webui.models.library import LibraryBlock, LibraryDocument
        from open_webui.utils.library.service import enqueue_job, require_paper, settings_dict

        require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != parsed["revision_sha256"]:
            raise ValueError("document_revision_changed")
        _preserve_manual_translations(db, source, parsed["parse_version"])
        # Deterministic IDs make identical replay a replacement, not duplicate blocks.
        db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                        parse_version=parsed["parse_version"]).delete(synchronize_session=False)
        db.add_all([LibraryBlock(**block) for block in parsed["blocks"]])
        source.parse_version = parsed["parse_version"]
        source.page_count = parsed["page_count"]
        source.status = parsed["status"]
        source.meta = {**(source.meta or {}), **parsed["metadata"], "pages": parsed["pages"],
                       "outline": parsed["outline"]}
        missing = [page["page_index"] for page in parsed["pages"] if page.get("extraction") == "needs_ocr"]
        if missing and parsed["blocks"]:
            source.status = "partial"
        source.meta = {**source.meta, "needs_ocr_pages": missing, "failed_pages": []}
        settings = settings_dict(db, job["user_id"])
        if missing and settings.get("auto_recognize") and settings.get("recognition_model_id"):
            db.flush()
            enqueue_job(db, job["user_id"], job["paper_id"], "recognize",
                        model_id=settings["recognition_model_id"], options={"page_indices": missing},
                        idempotency_key=f"parse-recognize:{job['id']}")
        elif parsed["blocks"]:
            # Commit this free local task with the parsed blocks. The dispatcher
            # claims it after this owner's parse task finishes, never inline.
            db.flush()
            enqueue_job(db, job["user_id"], job["paper_id"], "embed",
                        idempotency_key=f"parse-embed:{job['id']}")
    return apply


def _preserve_manual_translations(db, source, next_version):
    from open_webui.models.library import LibraryArtifact

    if source.parse_version != next_version and db.query(LibraryArtifact.id).filter(
            LibraryArtifact.document_id == source.id, LibraryArtifact.user_id == source.user_id,
            LibraryArtifact.kind == "translation",
            LibraryArtifact.source_version == f"{source.sha256}:{source.parse_version}",
            LibraryArtifact.data["manually_edited"].as_boolean().is_(True)).first():
        raise ValueError("manual_translation_reparse_requires_review")


def _save_recognition(job, document, blocks, recognized):
    def apply(db, current):
        from open_webui.models.library import LibraryBlock, LibraryDocument
        from open_webui.utils.library.service import enqueue_job, require_paper

        require_paper(db, job["user_id"], job["paper_id"], lock=True)
        source = db.query(LibraryDocument).filter_by(id=document["id"], user_id=job["user_id"]).one()
        if source.sha256 != document["sha256"] or source.parse_version != document["parse_version"]:
            raise ValueError("document_revision_changed")
        replaced = set(recognized["recognized_page_indices"])
        merged = [block for block in blocks if block["page_index"] not in replaced] + recognized["blocks"]
        version = ("vision-" + cache_key(source.sha256, recognized["parse_version"],
            [(b["page_index"], b["block_index"], b["text"]) for b in merged])[:24]) if replaced else source.parse_version
        _preserve_manual_translations(db, source, version)
        if replaced:
            db.query(LibraryBlock).filter_by(document_id=source.id, user_id=source.user_id,
                                            parse_version=version).delete(synchronize_session=False)
            for block in merged:
                value = {**block, "parse_version": version,
                         "id": cache_key(source.id, version, block["page_index"], block["block_index"])[:32]}
                db.add(LibraryBlock(**value))
        pages = {page["page_index"]: dict(page) for page in (document.get("meta") or {}).get("pages", [])}
        pages.update({page["page_index"]: page for page in recognized["pages"]})
        missing = [i for i, page in pages.items() if page.get("extraction") in {"needs_ocr", "failed"}]
        failures = [i for i, page in pages.items() if page.get("extraction") == "failed"]
        source.parse_version = version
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
            enqueue_job(db, job["user_id"], job["paper_id"], "embed",
                        idempotency_key=f"recognize-embed:{job['id']}")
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


async def run_job(request, user, job_id: str) -> None:
    from open_webui.internal.db import get_db
    from open_webui.utils.library import service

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
        document, path, blocks = await asyncio.to_thread(_source, job)
        if job["kind"] == "parse":
            async with _CPU_SLOTS:
                await ensure_active()
                parsed = await _while_active(parse_pdf_isolated(path, document_id=document["id"], user_id=str(user.id),
                                                 expected_sha256=document["sha256"]), stopped)
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed",
                                    {"status": parsed["status"], "page_count": parsed["page_count"],
                                     "block_count": len(parsed["blocks"]), "parse_version": PARSE_VERSION},
                                    apply=_save_parse(job, document, parsed))
            return
        if not blocks and job["kind"] not in {"layout", "recognize"}:
            raise ValueError("no_source_blocks")
        if job["kind"] == "recognize":
            complete = openwebui_complete(request, user, job_id=job_id, purpose="recognize")
            async with _AI_SLOTS:
                recognized = await _while_active(_recognize(job, document, path, blocks, complete=complete,
                    checkpoint=checkpoint, ensure_active=ensure_active), stopped)
            await checkpoint(_save_recognition(job, document, blocks, recognized))
            # Preserve the authoritative merge result saved by the checkpoint.
            with get_db() as db:
                saved = service.require_job(db, str(user.id), job_id).result
            failed = bool(recognized["page_errors"]) and not recognized["recognized_page_indices"]
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token,
                                    "failed" if failed else "completed", saved,
                                    error="recognition_incomplete" if failed else None)
            return
        if job["kind"] == "research":
            from open_webui.utils.library.research import run_research

            complete = openwebui_complete(request, user, job_id=job_id, purpose="research")
            async with _AI_SLOTS:
                result = await _while_active(run_research(job, document, complete=complete,
                    checkpoint=checkpoint, ensure_active=ensure_active), stopped)
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
            return
        if job["kind"] == "embed":
            from open_webui.utils.library.semantic import index_document

            await ensure_active()
            result = await _while_active(index_document(
                str(user.id), job["paper_id"], job_id=job_id, lease_token=token,
                block_ids=[block["id"] for block in blocks]), stopped)
            if result.get("status") != "ready":
                raise ValueError("semantic_unavailable")
            await ensure_active()
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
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
                    result = await _while_active(render_isolated(path, blocks, translations,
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
        complete = openwebui_complete(request, user, job_id=job_id, purpose=job["kind"])
        async with _AI_SLOTS:
            await ensure_active()
            if job["kind"] == "translate":
                language = str(job["options"].get("target_language") or "zh-CN")
                glossary = job["options"].get("glossary") or {}
                if not isinstance(glossary, dict) or len(glossary) > 300 or any(
                        not isinstance(k, str) or not isinstance(v, str) or max(len(k), len(v)) > 500
                        for k, v in glossary.items()):
                    raise ValueError("invalid_glossary")
                for index, block in enumerate(blocks):
                    await ensure_active()
                    key = translation_key(block, user_id=str(user.id), revision=document["sha256"],
                                          model_id=job["model_id"], target_language=language, glossary=glossary)
                    cached = await asyncio.to_thread(_cached, job, key)
                    value = cached["data"] if cached else await translate_block(
                        block, model_id=job["model_id"], target_language=language, glossary=glossary, complete=complete)
                    await checkpoint(_save_artifact(job, document, key, "translation", value,
                        progress={"completed": index + 1, "total": len(blocks), "target_language": language}))
                result = {"completed": len(blocks), "total": len(blocks), "target_language": language}
            elif job["kind"] == "index":
                batches, batch, chars = [], [], 0
                for block in blocks:
                    if len(block["text"]) > 16000:
                        raise ValueError("paragraph_too_large")
                    if batch and (len(batch) >= 8 or chars + len(block["text"]) > 16000):
                        batches.append(batch)
                        batch, chars = [], 0
                    batch.append(block)
                    chars += len(block["text"])
                if batch:
                    batches.append(batch)
                graphs = []
                for index, batch in enumerate(batches):
                    await ensure_active()
                    key = cache_key(GRAPH_VERSION, str(user.id), document["sha256"], document["parse_version"],
                                    job["model_id"], [b["id"] for b in batch])
                    cached = await asyncio.to_thread(_cached, job, key)
                    graph = cached["data"] if cached else await extract_graph(batch, model_id=job["model_id"],
                        complete=complete, user_id=str(user.id), document_id=document["id"],
                        parse_version=document["parse_version"])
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
            await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "completed", result)
    except JobStopped:
        return
    except asyncio.CancelledError:
        await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "failed", error="interrupted")
        raise
    except Exception as error:
        # No PDF text, prompts, paths, or provider response bodies enter the log/UI.
        code = str(error) if isinstance(error, ValueError) and str(error).replace("_", "").isalnum() else "library_task_failed"
        log.warning("Library task %s failed (%s)", job_id, type(error).__name__)
        await asyncio.to_thread(service.finish_job, job_id, str(user.id), token, "failed", error=code)
    finally:
        pulse.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pulse
