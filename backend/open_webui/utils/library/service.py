"""Owner-scoped Library persistence and fenced, explicitly requested jobs."""

import time
import uuid

from fastapi import HTTPException
from sqlalchemy import Text, case, cast, func, or_, select
from sqlalchemy.exc import IntegrityError

from open_webui.internal.db import get_db
from open_webui.models.library import (
    LibraryAnnotation, LibraryArtifact, LibraryBlock, LibraryDocument,
    LibraryJob, LibraryNote, LibraryPaper, LibrarySetting,
)
from open_webui.utils.library.storage import StoredPDF, discard_staged_pdf


def require_paper(db, user_id: str, paper_id: str, *, lock: bool = False):
    query = db.query(LibraryPaper).filter_by(id=paper_id, user_id=user_id, deleted_at=None)
    if lock:
        query = query.with_for_update()
    paper = query.first()
    if paper is None:
        raise HTTPException(404, "Paper not found")
    return paper


def require_document(db, paper):
    document = db.query(LibraryDocument).filter_by(id=paper.document_id, user_id=paper.user_id).first()
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


def paper_scope_for_chat(user_id: str, chat_id: str) -> dict:
    """Resolve only the server-created personal paper/conversation association.

    Callers gate this lookup behind ENABLE_LIBRARY. Chat transcript JSON and
    client-supplied context are deliberately absent from this query.
    """
    from open_webui.models.chats import Chat

    with get_db() as db:
        rows = db.query(LibraryPaper.id).outerjoin(
            Chat, Chat.id == LibraryPaper.metadata_json["library_chat_id"].as_string(),
        ).filter(LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None),
                 LibraryPaper.metadata_json["library_chat_id"].as_string() == chat_id,
                 or_(Chat.user_id == user_id,
                     Chat.id.is_(None) & LibraryPaper.metadata_json["library_chat_id"].as_string().like("draft-%")),
        ).order_by(LibraryPaper.id).limit(100).all()
        return {"paper_ids": [row.id for row in rows]}


def paper_dict(paper, document) -> dict:
    return {
        "id": paper.id, "user_id": paper.user_id, "document_id": paper.document_id,
        "folder_id": paper.folder_id,
        "title": paper.title, "filename": document.filename, "size": document.size,
        "page_count": document.page_count, "status": document.status,
        "parse_version": document.parse_version, "tags": paper.tags,
        "favorite": paper.favorite, "read_progress": paper.read_progress,
        "metadata": {**(document.meta or {}), **(paper.metadata_json or {})},
        "created_at": paper.created_at, "updated_at": paper.updated_at,
    }


def record_dict(record) -> dict:
    return {column.name: getattr(record, column.name) for column in record.__table__.columns}


def block_dict(block, *, paper_id: str) -> dict:
    return {
        **record_dict(block), "paper_id": paper_id,
        "source_id": f"library:{paper_id}:{block.id}",
        "page": block.page_index + 1,
    }


def create_paper(db, user_id: str, stored: StoredPDF, *, source: dict | None = None, folder_id: str | None = None):
    """Retain the copy before advertising it. Deduplication is private to its owner."""
    now = int(time.time())
    document = db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).with_for_update().first()
    reused = document is not None
    if document is None:
        document = LibraryDocument(
            id=str(uuid.uuid4()), user_id=user_id, sha256=stored.sha256,
            storage_key=stored.storage_key, filename=stored.filename, size=stored.size,
            status="uploaded", meta={}, created_at=now,
        )
        # A concurrent upload with the same owner and bytes must share one revision.
        try:
            with db.begin_nested():
                db.add(document)
                db.flush()
        except IntegrityError:
            document = db.query(LibraryDocument).filter_by(user_id=user_id, sha256=stored.sha256).with_for_update().one()
            reused = True
    if reused:
        discard_staged_pdf(stored)
    paper = db.query(LibraryPaper).filter_by(
        user_id=user_id, document_id=document.id, deleted_at=None,
    ).order_by(LibraryPaper.created_at).first()
    if paper is None:
        from open_webui.utils.library.workspace import ensure_library_folder, require_library_folder
        folder = require_library_folder(db, user_id, folder_id) if folder_id else ensure_library_folder(db, user_id)
        paper = LibraryPaper(
            id=str(uuid.uuid4()), user_id=user_id, document_id=document.id,
            folder_id=folder.id,
            title=stored.filename[:-4], tags=[], favorite=False, read_progress={},
            metadata_json={"source": source} if source else {}, created_at=now, updated_at=now,
        )
        db.add(paper)
        db.flush()
    return paper, document, reused


def list_papers(db, user_id: str, *, page=1, page_size=30, query=None, favorite=None, folder_id=None):
    rows = db.query(LibraryPaper, LibraryDocument).join(
        LibraryDocument, LibraryDocument.id == LibraryPaper.document_id,
    ).filter(LibraryPaper.user_id == user_id, LibraryDocument.user_id == user_id,
             LibraryPaper.deleted_at.is_(None))
    if query:
        escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = rows.filter(or_(LibraryPaper.title.ilike(f"%{escaped}%", escape="\\"),
                               LibraryDocument.filename.ilike(f"%{escaped}%", escape="\\")))
    if favorite is not None:
        rows = rows.filter(LibraryPaper.favorite == favorite)
    if folder_id:
        from open_webui.utils.library.workspace import require_library_folder
        require_library_folder(db, user_id, folder_id)
        rows = rows.filter(LibraryPaper.folder_id == folder_id)
    total = rows.count()
    items = rows.order_by(LibraryPaper.updated_at.desc(), LibraryPaper.id).offset(
        (page - 1) * page_size,
    ).limit(page_size).all()
    return {"items": [paper_dict(paper, document) for paper, document in items],
            "total": total, "page": page, "page_size": page_size}


def delete_paper(db, user_id: str, paper_id: str):
    paper = require_paper(db, user_id, paper_id, lock=True)
    now = int(time.time())
    paper.deleted_at = now
    paper.updated_at = now
    db.query(LibraryJob).filter(
        LibraryJob.paper_id == paper_id, LibraryJob.user_id == user_id,
        LibraryJob.status.in_(("queued", "running")),
    ).update({"status": "cancelled", "lease_token": None, "lease_until": 0, "updated_at": now},
             synchronize_session=False)
    for job in db.query(LibraryJob).filter(LibraryJob.user_id == user_id, LibraryJob.kind == "research",
            LibraryJob.status.in_(("queued", "running"))):
        if paper_id in (job.options or {}).get("paper_ids", []):
            job.status, job.lease_token, job.lease_until, job.updated_at = "cancelled", None, 0, now
    # Originals/annotations are retained for explicit recovery, not unlinked by a cache policy.


def enqueue_job(db, user_id: str, paper_id: str, kind: str, model_id=None,
                options=None, idempotency_key=None):
    paper = require_paper(db, user_id, paper_id, lock=True)
    document = require_document(db, paper)
    if kind not in {"parse", "layout", "recognize", "translate", "index", "embed", "render", "research"}:
        raise HTTPException(422, "Unsupported Library task")
    if kind in {"translate", "index", "recognize", "research"} and not model_id:
        raise HTTPException(422, "Choose a model for this task")
    readable_statuses = {"ready", "no_text", "needs_ocr", "partial"} if kind in {"layout", "recognize", "embed", "research"} else {"ready", "partial"}
    if kind != "parse" and (document.status not in readable_statuses or not document.parse_version):
        raise HTTPException(409, "Parse this PDF before starting this task")
    # The server owns source identity; a client cannot replay another revision.
    supplied_options = {key: value for key, value in (options or {}).items() if not key.startswith("_")}
    requested = {**supplied_options, "_source_revision": document.sha256,
                 "_parse_version": document.parse_version}
    if kind == "research":
        from open_webui.utils.library.research import source_revisions
        requested["_source_revisions"] = source_revisions(db, user_id, supplied_options.get("paper_ids"))
    if kind in {"translate", "index", "research", "render"}:
        scope = supplied_options.get("paper_ids", [paper_id]) if kind == "research" else [paper_id]
        preparing = db.query(LibraryJob.id).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).join(
            LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
            LibraryJob.user_id == user_id, LibraryJob.paper_id.in_(scope),
            LibraryJob.kind.in_(("parse", "recognize")), LibraryJob.status.in_(("queued", "running")),
            LibraryJob.options["_parse_version"].as_string() == LibraryDocument.parse_version).first()
        if preparing:
            raise HTTPException(409, "Wait for document recognition to finish before starting this task")
    if idempotency_key:
        previous = db.query(LibraryJob).filter_by(user_id=user_id, idempotency_key=idempotency_key).first()
        if previous is not None:
            previous_public = {k: v for k, v in (previous.options or {}).items() if not k.startswith("_")}
            if (previous.paper_id, previous.kind, previous.model_id, previous_public) != (
                paper_id, kind, model_id, supplied_options,
            ):
                raise HTTPException(409, "This request identifier belongs to a different task")
            return previous
    now = int(time.time())
    job = LibraryJob(id=str(uuid.uuid4()), user_id=user_id, paper_id=paper_id,
                     kind=kind, model_id=model_id, options=requested, status="queued",
                     idempotency_key=idempotency_key, lease_until=0,
                     created_at=now, updated_at=now)
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        if not idempotency_key:
            raise
        # Same-owner submissions can race from separate tabs.
        return enqueue_job(db, user_id, paper_id, kind, model_id, supplied_options, idempotency_key)
    return job


def require_job(db, user_id: str, job_id: str):
    job = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id).first()
    if job is None:
        raise HTTPException(404, "Task not found")
    require_paper(db, user_id, job.paper_id)
    if job.kind == "research":
        for paper_id in (job.options or {}).get("paper_ids", []):
            require_paper(db, user_id, paper_id)
    return job


def recover_interrupted_jobs(db, user_id: str, *, paper_id=None):
    """Expose abandoned work without automatically repeating a paid request."""
    now = int(time.time())
    rows = db.query(LibraryJob).filter(
        LibraryJob.user_id == user_id, LibraryJob.status == "running", LibraryJob.lease_until < now,
    )
    if paper_id:
        rows = rows.filter_by(paper_id=paper_id)
    return rows.update({"status": "failed", "error": "interrupted", "lease_token": None,
                        "lease_until": 0, "updated_at": now}, synchronize_session=False)


def cancel_job(db, user_id: str, job_id: str):
    job = require_job(db, user_id, job_id)
    if job.status in {"queued", "running"}:
        db.query(LibraryJob).filter(LibraryJob.id == job_id, LibraryJob.user_id == user_id,
                                   LibraryJob.status.in_(("queued", "running"))).update({
            "status": "cancelled", "lease_token": None, "lease_until": 0,
            "updated_at": int(time.time()),
        }, synchronize_session=False)
        db.flush()
        db.refresh(job)
    return job


def claim_job(job_id: str, user_id: str, lease_seconds: int = 300):
    now = int(time.time())
    token = str(uuid.uuid4())
    with get_db() as db:
        # Reuse the storage reservation locking pattern for per-owner fairness
        # across WebUI workers, not only an in-process semaphore.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"library-jobs:{user_id}"))))
        else:
            from open_webui.models.storage import _begin_sqlite_write
            _begin_sqlite_write(db)
        job = require_job(db, user_id, job_id)
        active = db.query(LibraryJob.id).filter(
            LibraryJob.user_id == user_id, LibraryJob.status == "running", LibraryJob.lease_until >= now,
        ).first()
        if active is not None:
            return None
        # A lost paid call is not automatically retried: that could charge twice.
        changed = db.query(LibraryJob).filter_by(id=job_id, user_id=user_id, status="queued").update({
            "status": "running", "lease_token": token,
            "lease_until": now + lease_seconds, "updated_at": now,
        }, synchronize_session=False)
        db.commit()
        if not changed:
            return None
        db.refresh(job)
        return record_dict(job)


def heartbeat_job(job_id: str, user_id: str, lease_token: str, lease_seconds: int = 300) -> bool:
    now = int(time.time())
    with get_db() as db:
        changed = db.query(LibraryJob).filter(
            LibraryJob.id == job_id, LibraryJob.user_id == user_id,
            LibraryJob.status == "running", LibraryJob.lease_token == lease_token,
            LibraryJob.lease_until >= now,
        ).update({"lease_until": now + lease_seconds, "updated_at": now}, synchronize_session=False)
        db.commit()
        return bool(changed)


def checkpoint_job(job_id: str, user_id: str, lease_token: str, apply, *, lease_seconds=300) -> bool:
    return _write_job(job_id, user_id, lease_token, apply=apply, lease_seconds=lease_seconds)


def finish_job(job_id: str, user_id: str, lease_token: str, status: str,
               result=None, error=None, apply=None) -> bool:
    if status not in {"completed", "failed", "cancelled"}:
        raise ValueError("Invalid completed task status")
    return _write_job(job_id, user_id, lease_token, status=status, result=result,
                      error=error, apply=apply)


def _write_job(job_id, user_id, lease_token, *, status=None, result=None,
               error=None, apply=None, lease_seconds=300):
    now = int(time.time())
    with get_db() as db:
        job = db.query(LibraryJob).filter(
            LibraryJob.id == job_id, LibraryJob.user_id == user_id,
            LibraryJob.status == "running", LibraryJob.lease_token == lease_token,
            LibraryJob.lease_until >= now,
        ).with_for_update().first()
        if job is None:
            return False
        require_paper(db, user_id, job.paper_id)
        if apply is not None:
            apply(db, job)
        job.updated_at = now
        job.lease_until = 0 if status else now + lease_seconds
        if status:
            job.status = status
            job.lease_token = None
            job.result = result
            job.error = error
        db.commit()
        return True


def settings_dict(db, user_id: str):
    from open_webui.utils.library.workspace import library_folder_id
    record = db.get(LibrarySetting, user_id)
    return {"translation_model_id": None, "index_model_id": None,
            "recognition_model_id": None, "auto_recognize": False,
            "target_language": "zh-CN", "glossary": {}, "enabled": True,
            **((record.data or {}) if record else {}), "folder_id": library_folder_id(user_id)}


def search(db, user_id: str, query: str, *, paper_ids=None, limit=8):
    """Select bounded, owned current-revision candidates before graph ranking."""
    from open_webui.utils.library.search import search_library
    from open_webui.utils.library import semantic
    from open_webui.utils.user_memory.text import normalize_term, tokenize

    tokens = list(dict.fromkeys(tokenize(query)))[:24]
    semantic_index = semantic.readiness(db, user_id, paper_ids=paper_ids)
    if not tokens:
        return {"status": "no_results", "items": [], "results": [], "semantic_index": semantic_index}

    def contains(column, value):
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return column.ilike(f"%{escaped}%", escape="\\")

    scope = [LibraryPaper.user_id == user_id, LibraryDocument.user_id == user_id,
             LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial"))]
    if paper_ids:
        scope.append(LibraryPaper.id.in_(paper_ids))
    rows = db.query(LibraryBlock, LibraryPaper, LibraryDocument).join(
        LibraryDocument, LibraryDocument.id == LibraryBlock.document_id,
    ).join(LibraryPaper, LibraryPaper.document_id == LibraryDocument.id).filter(
        *scope, LibraryBlock.user_id == user_id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
    )
    matches = [contains(LibraryBlock.text, token) for token in tokens]
    weighted = sum(case((match, 1), else_=0) for match in matches)
    candidates = rows.filter(or_(*matches)).order_by(weighted.desc(), LibraryBlock.id).limit(1200).all()
    by_id = {block.id: block for block, _, _ in candidates}
    doc_papers = {doc.id: paper for _, paper, doc in candidates}
    # Saved translations are an additional lexical route into the original
    # evidence, never replacement evidence or an implicit translation request.
    translation_column = LibraryArtifact.data["translation"].as_string()
    translated_matches = [contains(translation_column, token) for token in tokens]
    translated_weight = sum(case((match, 1), else_=0) for match in translated_matches)
    translated_rows = db.query(LibraryArtifact, LibraryBlock, LibraryPaper, LibraryDocument).join(
        LibraryBlock, LibraryBlock.id == LibraryArtifact.data["block_id"].as_string(),
    ).join(LibraryDocument, LibraryDocument.id == LibraryBlock.document_id).join(
        LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id,
    ).filter(
        *scope, LibraryArtifact.user_id == user_id, LibraryBlock.user_id == user_id,
        LibraryArtifact.kind == "translation", LibraryArtifact.document_id == LibraryDocument.id,
        LibraryPaper.document_id == LibraryDocument.id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryArtifact.source_version == (LibraryDocument.sha256 + ":" + LibraryDocument.parse_version),
        LibraryArtifact.data["source"].as_string() == LibraryBlock.text,
        LibraryArtifact.data["model_id"].as_string() == LibraryArtifact.model_id,
        or_(*translated_matches),
    ).order_by(translated_weight.desc(), LibraryArtifact.created_at.desc(), LibraryArtifact.id).limit(400).all()
    search_translations = {}
    for artifact, block, paper, document in translated_rows:
        text = (artifact.data or {}).get("translation")
        if not isinstance(text, str) or not text.strip():
            continue
        by_id[block.id] = block
        doc_papers[document.id] = paper
        variants = search_translations.setdefault(block.id, [])
        if text not in variants and len(variants) < 3:
            variants.append(text[:50_000])

    vector_rank = semantic.recall(db, user_id, query, paper_ids=paper_ids)
    semantic_index["retrieval"] = ("used" if vector_rank else "unavailable"
                                    if semantic_index["indexed_blocks"] else "not_used")
    if vector_rank:
        for block, paper, document in rows.filter(LibraryBlock.id.in_([identity for identity, _ in vector_rank])).all():
            by_id[block.id] = block
            doc_papers[document.id] = paper

    # Search the whole authorized corpus in SQL, then read bounded graph artifacts.
    # A recently-added document cannot push older relevant papers out of scope.
    graph_rows = db.query(LibraryArtifact, LibraryPaper, LibraryDocument).join(
        LibraryPaper, LibraryPaper.id == LibraryArtifact.paper_id,
    ).join(LibraryDocument, LibraryDocument.id == LibraryArtifact.document_id).filter(
        *scope, LibraryArtifact.user_id == user_id, LibraryArtifact.kind == "graph",
        LibraryArtifact.data["parse_version"].as_string() == LibraryDocument.parse_version,
        LibraryArtifact.source_version == (LibraryDocument.sha256 + ":" + LibraryDocument.parse_version),
        or_(LibraryArtifact.document_id.in_(list(doc_papers)),
            *(contains(cast(LibraryArtifact.data, Text), token) for token in tokens)),
    ).order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id).limit(64).all()
    graphs, seen_documents, related_blocks = [], set(), set()
    normalized_query = normalize_term(query)
    for artifact, paper, document in graph_rows:
        if artifact.document_id in seen_documents:
            continue
        seen_documents.add(artifact.document_id)
        doc_papers[document.id] = paper
        graph = {**(artifact.data or {}), "user_id": user_id, "document_id": artifact.document_id}
        graphs.append(graph)
        relevant_entities = set()
        for entity in graph.get("entities", []):
            label = normalize_term(entity.get("label"))
            if len(label) >= 2 and (label in normalized_query or any(term in label for term in tokens)):
                relevant_entities.add(entity.get("id"))
                related_blocks.update(entity.get("block_ids") or [])
        for relation in graph.get("relations", []):
            if relation.get("source") in relevant_entities or relation.get("target") in relevant_entities:
                related_blocks.update(item.get("block_id") for item in relation.get("evidence", []))
    if related_blocks:
        remaining = max(0, 2000 - len(by_id))
        wanted = sorted(related_blocks - set(by_id) - {None})[:remaining]
        for block, paper, document in rows.filter(LibraryBlock.id.in_(wanted)).limit(remaining).all():
            by_id[block.id] = block
            doc_papers[document.id] = paper
    blocks = [{**block_dict(row, paper_id=doc_papers[row.document_id].id),
               "title": doc_papers[row.document_id].title,
               "search_translations": search_translations.get(row.id, [])} for row in by_id.values()]
    result = search_library(query, blocks, graphs, user_id=user_id,
                            document_ids=set(doc_papers), limit=20 if vector_rank else limit,
                            token_budget=16000 if vector_rank else 4000, vector_rank=vector_rank)
    if vector_rank:
        from open_webui.utils.user_memory.text import estimate_tokens
        ranked, used = [], 0
        for item in semantic.rerank(query, result["results"]):
            cost = estimate_tokens(item["text"])
            if used + cost > 4000:
                continue
            ranked.append(item)
            used += cost
            if len(ranked) >= limit:
                break
        result["results"] = ranked
        result["status"] = "ready" if ranked else "no_results"
    return {**result, "items": result["results"], "semantic_index": semantic_index}
