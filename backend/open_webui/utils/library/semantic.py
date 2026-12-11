"""Local embedding recall and reranking; original source/owner bounds remain SQL-owned."""

import asyncio
import hashlib
import logging
import math
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import groupby, islice
from operator import itemgetter

import httpx
import numpy as np
from pydantic_core import from_json
from sqlalchemy import Text, case, cast, func, tuple_

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.utils.library.embedding_profiles import EMBEDDING_PROFILES, binary_rows, validate_vector

log = logging.getLogger(__name__)

EMBED_MODEL, EMBED_REVISION, DIMENSION, QUERY_INSTRUCTION = EMBEDDING_PROFILES[
    os.environ.get("LIBRARY_EMBED_PROFILE", "bge-m3")]
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
RERANK_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
_SOURCE_WHITESPACE = " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
_INDEX_BATCH_BLOCKS = 32
_INDEX_TEXT_LIMIT = 16_000
_INDEX_REQUEST_CHARACTERS = 24_000
_SERVER_TIMING = re.compile(r'([A-Za-z][\w-]*);dur=([0-9.]+)(?:;desc="([^"]*)")?')


def has_source_text():
    return func.length(func.trim(LibraryBlock.text, _SOURCE_WHITESPACE)) > 0


def configured() -> bool:
    return bool(os.environ.get("LIBRARY_SEMANTIC_URL") and os.environ.get("LIBRARY_SEMANTIC_TOKEN"))


def readiness(db, user_id: str, *, paper_ids=None, indexed_blocks=None) -> dict:
    documents = db.query(LibraryDocument.id).join(LibraryPaper,
        LibraryPaper.document_id == LibraryDocument.id).filter(
        LibraryDocument.user_id == user_id, LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial")))
    if paper_ids is not None:
        documents = documents.filter(LibraryPaper.id.in_(paper_ids))
    blocks = db.query(LibraryBlock).join(LibraryDocument,
        LibraryDocument.id == LibraryBlock.document_id).filter(
        LibraryBlock.document_id.in_(documents), LibraryBlock.user_id == user_id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
        has_source_text())
    total = blocks.count()
    indexed = indexed_blocks
    if indexed is None:
        indexed = sum(_embedding_counts(_current_embeddings(db, user_id, paper_ids)).values()) if total else 0
    pending = db.query(LibraryJob.id).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).join(
        LibraryDocument, LibraryDocument.id == LibraryPaper.document_id).filter(
        LibraryJob.user_id == user_id, LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.id.in_(documents),
        LibraryJob.kind == "embed", LibraryJob.status.in_(("queued", "running")),
        LibraryJob.options["_source_revision"].as_string() == LibraryDocument.sha256,
        LibraryJob.options["_parse_version"].as_string() == LibraryDocument.parse_version).first()
    state = ("ready" if total and indexed >= total else "pending" if pending else
             "partial" if indexed else "not_indexed")
    if not configured():
        state = "unavailable"
    revisions = db.query(LibraryDocument.sha256, LibraryDocument.parse_version).filter(
        LibraryDocument.id.in_(documents)).distinct().limit(2).all()
    source = f"{revisions[0][0]}:{revisions[0][1]}" if len(revisions) == 1 else None
    return {"status": state, "indexed_blocks": indexed, "total_blocks": total,
            "source_version": source, "model_id": EMBED_MODEL, "revision": EMBED_REVISION, "retrieval": "not_used"}


def retrieval_scope(db, user_id, paper_ids, *, task_group_id=None):
    """Assign the GPU queue scope for an owned set of papers or a server-owned job."""
    private = f"user:{user_id}"
    if not paper_ids:
        return private
    paper_ids = set(paper_ids)
    metadata = [row[0] or {} for row in db.query(LibraryPaper.metadata_json).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryPaper.id.in_(paper_ids))]
    if len(metadata) != len(paper_ids) or any("supplement_copy" in item for item in metadata):
        return private
    origins = [item.get("group_share_id") or (item.get("supplement_of") or {}).get("share_id") for item in metadata]
    share_ids = set(origins) - {None}
    shares = dict(db.query(LibraryGroupShare.id, LibraryGroupShare.group_id).filter(
        LibraryGroupShare.id.in_(share_ids), LibraryGroupShare.revoked_at.is_(None))) if share_ids else {}
    if share_ids - shares.keys():
        return private
    groups = {shares.get(origin) or item.get("group_upload") or task_group_id
              for item, origin in zip(metadata, origins, strict=True)}
    if len(groups) == 1:
        group = groups.pop()
        if group:
            return f"group:{group}"
    return private


def _request(path: str, body: dict, *, timeout=45, scope=None):
    url = os.environ["LIBRARY_SEMANTIC_URL"].rstrip("/")
    token = os.environ["LIBRARY_SEMANTIC_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    if scope:
        headers["X-Library-Scope"] = scope
    with httpx.Client(timeout=httpx.Timeout(max(timeout, 310) if QUERY_INSTRUCTION else timeout, connect=3),
                      trust_env=False) as client:
        started = time.monotonic()
        response = client.post(f"{url}/{path}", headers=headers, json=body)
        _log_timing(path, body, scope, response, (time.monotonic() - started) * 1000)
        response.raise_for_status()
        return response.json()


def _log_timing(path, body, scope, response, elapsed_ms):
    """Record the services' queue and inference phases; no text, query, or owner identity."""
    phases = " ".join(f"{name}={duration}ms" + (f"({desc})" if desc else "")
                      for name, duration, desc in _SERVER_TIMING.findall(response.headers.get("Server-Timing", "")))
    texts = body.get("texts")
    log.info("Library retrieval %s status=%s texts=%d scope=%s total=%.1fms %s", path, response.status_code,
             len(texts) if isinstance(texts, list) else 0, str(scope or "none").split(":", 1)[0], elapsed_ms,
             phases or "server_timing=none")


def _vectors(value, count):
    if (value.get("model_id") != EMBED_MODEL or value.get("revision") != EMBED_REVISION
            or value.get("dimension") != DIMENSION):
        raise ValueError("embedding_model_mismatch")
    vectors = value.get("vectors")
    if not isinstance(vectors, list) or len(vectors) != count:
        raise ValueError("embedding_count_mismatch")
    return [_normalize_vector(vector) for vector in vectors]


def _normalize_vector(vector):
    norm = validate_vector(vector, DIMENSION)
    return [value / norm for value in vector]


def _index_requests(batch):
    texts, owners, size = [], [], 0
    for index, (_, text) in enumerate(batch):
        for offset in range(0, len(text), _INDEX_TEXT_LIMIT):
            segment = text[offset:offset + _INDEX_TEXT_LIMIT]
            if len(texts) == _INDEX_BATCH_BLOCKS or size + len(segment) > _INDEX_REQUEST_CHARACTERS:
                yield texts, owners
                texts, owners, size = [], [], 0
            texts.append(segment)
            owners.append(index)
            size += len(segment)
    if texts:
        yield texts, owners


async def _index_document(user_id: str, paper_id: str, *, source, document_id, scope, blocks,
                          job_id=None, lease_token=None, block_ids=None) -> dict:
    """Checkpoint reusable vectors without a paid LLM call or a cross-user cache."""
    from open_webui.utils.library import service

    selected = {identity for identity, _ in blocks}
    with get_db() as db:
        rows = db.query(LibraryEmbedding.block_id, *_VECTOR_COLUMNS).filter_by(
            user_id=user_id, document_id=document_id, source_version=source,
            model_id=EMBED_MODEL, model_revision=EMBED_REVISION, dimension=DIMENSION)
        if block_ids is not None:
            rows = rows.filter(LibraryEmbedding.block_id.in_(selected))
        rows = [row for row in rows.all() if row[0] in selected]
        existing = {row[0] for row, usable in zip(rows, _usable([row[1:] for row in rows])) if usable}
    pending = [(identity, text) for identity, text in blocks if identity not in existing]
    completed = len(existing)
    try:
        for start in range(0, len(pending), _INDEX_BATCH_BLOCKS):
            batch = pending[start:start + _INDEX_BATCH_BLOCKS]
            pooled = [[0.0] * DIMENSION for _ in batch]
            # Yield the shared GPU queue between long requests while keeping the same checkpoints.
            for texts, owners in _index_requests(batch):
                value = await asyncio.to_thread(_request, "embed", {"texts": texts}, timeout=180,
                                                scope=scope)
                for owner, vector in zip(owners, _vectors(value, len(texts)), strict=True):
                    pooled[owner] = [left + right for left, right in zip(pooled[owner], vector)]
            pooled = _vectors({"model_id": EMBED_MODEL, "revision": EMBED_REVISION,
                               "dimension": DIMENSION, "vectors": pooled}, len(batch))

            def save(db, _job=None):
                paper = service.require_paper(db, user_id, paper_id)
                current = db.query(LibraryDocument).filter_by(id=paper.document_id, user_id=user_id).with_for_update().one()
                if current.id != document_id or f"{current.sha256}:{current.parse_version}" != source:
                    raise ValueError("document_parser_changed")
                saved = {row.block_id: row for row in db.query(LibraryEmbedding).filter_by(
                    user_id=user_id, document_id=document_id, source_version=source,
                    model_id=EMBED_MODEL, model_revision=EMBED_REVISION).filter(
                        LibraryEmbedding.block_id.in_([identity for identity, _ in batch]))}
                for (block_id, _), vector in zip(batch, pooled):
                    key = hashlib.sha256(f"{user_id}:{document_id}:{source}:{block_id}:{EMBED_MODEL}:{EMBED_REVISION}".encode()).hexdigest()
                    row = saved.get(block_id)
                    if row is None:
                        row = LibraryEmbedding(id=key, user_id=user_id, document_id=document_id,
                            block_id=block_id, source_version=source, model_id=EMBED_MODEL,
                            model_revision=EMBED_REVISION)
                        db.add(row)
                    row.dimension, row.vector = DIMENSION, vector
                    row.created_at = max(int(time.time()), (row.created_at or 0) + 1)

            if job_id and lease_token:
                if not await asyncio.to_thread(service.checkpoint_job, job_id, user_id, lease_token, save):
                    return {"status": "cancelled", "blocks": completed}
            else:
                with get_db() as db:
                    save(db)
                    db.commit()
            completed += len(batch)
        return {"status": "ready", "blocks": completed, "model_id": EMBED_MODEL, "revision": EMBED_REVISION}
    except (httpx.HTTPError, ValueError) as error:
        # Saved batches stay published as partial coverage; the task keeps the actual failure.
        code = str(error) if isinstance(error, ValueError) and str(error).replace("_", "").isalnum() else "semantic_unavailable"
        return {"status": "partial" if completed else "unavailable", "blocks": completed, "error": code}


async def index_document(user_id: str, paper_id: str, *, job_id=None, lease_token=None, block_ids=None,
                         expected_revision=None, task_group_id=None) -> dict:
    """Publish actual local index coverage for the exact source being embedded."""
    from open_webui.utils.library import guide, service

    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        document_id = document.id
        source = f"{document.sha256}:{document.parse_version}"
        if expected_revision is not None:
            if document.sha256 != expected_revision[0]:
                raise ValueError("document_revision_changed")
            if document.parse_version != expected_revision[1]:
                raise ValueError("document_parser_changed")
        available = configured()
        query = db.query(LibraryBlock.id, LibraryBlock.text).filter_by(user_id=user_id, document_id=document_id,
            parse_version=document.parse_version)
        if block_ids is not None:
            query = query.filter(LibraryBlock.id.in_(block_ids))
        selected = query.order_by(LibraryBlock.id).all() if available else ()
        blocks = [(identity, text) for identity, text in selected if text.strip()]
        total = len(blocks) if available else query.filter(has_source_text()).count()
        scope = retrieval_scope(db, user_id, [paper_id], task_group_id=task_group_id) if blocks else None
    if not available:
        value = {"status": "unavailable", "blocks": 0}
    elif block_ids is not None and set(block_ids) - {identity for identity, _ in selected}:
        value = {"status": "partial", "blocks": 0, "error": "source_block_not_found"}
    elif not blocks:
        value = {"status": "no_text", "blocks": 0}
    else:
        value = await _index_document(user_id, paper_id, source=source, document_id=document_id,
            scope=scope, blocks=blocks, job_id=job_id, lease_token=lease_token, block_ids=block_ids)
    value.update(source_version=source, total_blocks=total, indexed_blocks=value["blocks"])

    def publish(db, _job=None):
        paper = service.require_paper(db, user_id, paper_id, lock=True)
        document = db.query(LibraryDocument).filter_by(id=paper.document_id, user_id=user_id).with_for_update().one()
        if document.id != document_id or f"{document.sha256}:{document.parse_version}" != source:
            raise ValueError("document_parser_changed")
        if block_ids is None and value["status"] == "ready":
            scope = (user_id, document.id, source)
            signature = _embedding_signatures(_current_embeddings(db, user_id, [paper_id])).get(scope)
            if signature is not None and signature[0] == total == value["indexed_blocks"]:
                document.meta = {**(document.meta or {}), "embedding_coverage": _coverage_proof(scope, signature)}
        if _job is not None:
            _job.result = dict(value)
        state = dict((paper.metadata_json or {}).get("guide") or {})
        if state.get("source_version") != source:
            return
        # A subset embedding request cannot stand in for whole-source readiness.
        actual = readiness(db, user_id, paper_ids=[paper_id])
        pipeline = {name: dict(stage) for name, stage in state.get("pipeline", {}).items()}
        pipeline["embedding"] = {"status": actual["status"], "source_version": source,
            "job_id": job_id, "indexed_blocks": actual["indexed_blocks"], "total_blocks": actual["total_blocks"],
            "model_id": EMBED_MODEL, "revision": EMBED_REVISION}
        if value["status"] not in {"ready", "cancelled"} and actual["status"] != "ready":
            pipeline["embedding"]["status"] = value["status"]
        status = guide.pipeline_status(pipeline)
        state.update(pipeline=pipeline, status=status, complete=status == "ready")
        paper.metadata_json = {**(paper.metadata_json or {}), "guide": state}
        parent = db.query(LibraryJob).filter_by(id=state.get("job_id"), user_id=user_id,
            paper_id=paper_id, kind="guide").first()
        if parent and (parent.result or {}).get("source_version") == source:
            parent.result = {**(parent.result or {}), "pipeline": pipeline, "status": status,
                             "complete": status == "ready"}
    if job_id and lease_token:
        if not await asyncio.to_thread(service.checkpoint_job, job_id, user_id, lease_token, publish):
            return {**value, "status": "cancelled"}
    else:
        with get_db() as db:
            publish(db)
            db.commit()
    return value


# Per-worker matrices of each owned document's current vectors. A source/model change is a new
# key. Individual row times increase on repair; the sum detects an update even
# when that row does not hold the newest timestamp within the document.
_VECTOR_CACHE_BYTES = int(os.environ.get("LIBRARY_VECTOR_CACHE_MB", "256")) * 1024 ** 2
_vector_cache: OrderedDict = OrderedDict()
_matrix_loads: dict[tuple, Future] = {}
_coverage_cache: OrderedDict = OrderedDict()
_vector_cache_lock = threading.Lock()
_vector_cache_bytes = 0
_COVERAGE_CACHE_SIZE = 4096


def _eligible_embeddings(db):
    return db.query(LibraryEmbedding).join(LibraryDocument,
        LibraryDocument.id == LibraryEmbedding.document_id).join(LibraryBlock,
        LibraryBlock.id == LibraryEmbedding.block_id).filter(
        LibraryEmbedding.user_id == LibraryDocument.user_id, LibraryBlock.user_id == LibraryDocument.user_id,
        LibraryBlock.document_id == LibraryDocument.id, has_source_text(),
        LibraryEmbedding.source_version == LibraryDocument.sha256 + ":" + LibraryBlock.parse_version,
        LibraryEmbedding.model_id == EMBED_MODEL, LibraryEmbedding.model_revision == EMBED_REVISION,
        LibraryEmbedding.dimension == DIMENSION)


def _current_embeddings(db, user_id: str, paper_ids):
    documents = db.query(LibraryDocument.id).join(LibraryPaper,
        LibraryPaper.document_id == LibraryDocument.id).filter(
        LibraryDocument.user_id == user_id, LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial")))
    if paper_ids is not None:
        documents = documents.filter(LibraryPaper.id.in_(paper_ids))
    return _eligible_embeddings(db).filter(LibraryEmbedding.document_id.in_(documents),
        LibraryBlock.parse_version == LibraryDocument.parse_version)


def validated_document_counts(db, sources, *, check_legacy=True):
    """Count indexable passages and usable vectors for explicit owned source revisions."""
    sources = {(source.user_id, source.id, source.sha256, source.parse_version) for source in sources}
    if not sources:
        return {}
    blocks = db.query(LibraryBlock.user_id, LibraryBlock.document_id, LibraryBlock.parse_version, func.count()).filter(
        tuple_(LibraryBlock.user_id, LibraryBlock.document_id, LibraryBlock.parse_version).in_(
            [(user, document, parse) for user, document, _, parse in sources]), has_source_text()).group_by(
        LibraryBlock.user_id, LibraryBlock.document_id, LibraryBlock.parse_version)
    indexed = _embedding_counts(_eligible_embeddings(db).filter(_SCOPE.in_(
        [(user, document, f"{sha}:{parse}") for user, document, sha, parse in sources])),
        check_legacy=check_legacy)
    parse_counts = {(user, document, parse): count for user, document, parse, count in blocks}
    return {(user, document, f"{sha}:{parse}"): (indexed.get((user, document, f"{sha}:{parse}"), 0),
        parse_counts.get((user, document, parse), 0)) for user, document, sha, parse in sources}


_SCOPE_COLUMNS = (LibraryEmbedding.user_id, LibraryEmbedding.document_id, LibraryEmbedding.source_version)
_SCOPE = tuple_(*_SCOPE_COLUMNS)


def _embedding_signatures(query, *, with_proof=False):
    grouped = query.with_entities(*_SCOPE_COLUMNS, func.count(LibraryEmbedding.id).label("rows"),
        func.sum(LibraryEmbedding.created_at).label("timestamps")).group_by(*_SCOPE_COLUMNS)
    if not with_proof:
        return {(user, document, source): (count, int(timestamps)) for user, document, source, count, timestamps in grouped}
    rows = grouped.subquery()
    evidence = query.session.query(rows, LibraryDocument.meta["embedding_coverage"]).join(
        LibraryDocument, LibraryDocument.id == rows.c.document_id)
    return {(user, document, source): ((count, int(timestamps)), proof)
            for user, document, source, count, timestamps, proof in evidence}


def _cache_key(scope):
    return (*scope, EMBED_MODEL, EMBED_REVISION, DIMENSION)


def _coverage_proof(scope, signature):
    return dict(zip(("owner_id", "document_id", "source_version", "model_id", "revision", "dimension", "rows"),
                    (*_cache_key(scope), list(signature)), strict=True))


def _cache_coverage(key, signature, count):
    _coverage_cache[key] = (signature, count)
    _coverage_cache.move_to_end(key)
    while len(_coverage_cache) > _COVERAGE_CACHE_SIZE:
        _coverage_cache.popitem(last=False)


# Recall reads the float32 row; the JSON text is detoasted only for rows written before it existed.
_VECTOR_COLUMNS = (LibraryEmbedding.vector_f32.label("vector_f32"), case(
    (LibraryEmbedding.vector_f32.is_(None), cast(LibraryEmbedding.vector, Text)), else_=None).label("vector"))


def _decode_vector(encoded):
    vector = from_json(encoded)
    return vector, validate_vector(vector, DIMENSION)


def _decoded(rows):
    """For (float32 bytes, legacy JSON text) rows: the stored matrix mask, its rows and decoded JSON vectors."""
    stored, matrix = binary_rows([blob for blob, _ in rows], DIMENSION)
    legacy = {}
    for position, (blob, encoded) in enumerate(rows):
        if blob is None and encoded is not None:
            try:
                legacy[position] = _decode_vector(encoded)
            except ValueError:
                continue
    return stored, matrix, legacy


def _usable(rows):
    stored, _, legacy = _decoded(rows)
    return [bool(ok) or position in legacy for position, ok in enumerate(stored)]


def _embedding_counts(query, *, check_legacy=True):
    signatures = _embedding_signatures(query, with_proof=True)
    counts, missing = {}, []
    with _vector_cache_lock:
        for scope, (signature, proof) in signatures.items():
            key = _cache_key(scope)
            entry = _coverage_cache.get(key)
            if entry is not None and entry[0] == signature:
                _coverage_cache.move_to_end(key)
                counts[scope] = entry[1]
            elif proof == _coverage_proof(scope, signature):
                counts[scope] = signature[0]
            elif check_legacy:
                missing.append(scope)
                counts[scope] = 0
            else:
                counts[scope] = signature[0]
    for offset in range(0, len(missing), 200):
        rows = query.filter(_SCOPE.in_(missing[offset:offset + 200])).with_entities(
            *_SCOPE_COLUMNS, *_VECTOR_COLUMNS).yield_per(64)
        rows = iter(rows)
        while chunk := list(islice(rows, 512)):
            for row, usable in zip(chunk, _usable([row[3:] for row in chunk])):
                counts[tuple(row[:3])] += usable
    with _vector_cache_lock:
        for scope in missing:
            _cache_coverage(_cache_key(scope), signatures[scope][0], counts[scope])
    return counts


def _matrix(rows):
    """(block_id, float32 bytes, legacy JSON text) rows in their original order, unusable rows omitted."""
    stored, binary, legacy = _decoded([row[1:] for row in rows])
    kept = [position for position, ok in enumerate(stored) if ok or position in legacy]
    matrix = np.empty((len(kept), DIMENSION), dtype=np.float32)
    slot = {position: index for index, position in enumerate(kept)}
    matrix[[slot[position] for position in np.flatnonzero(stored)]] = binary
    if legacy:
        vectors = np.asarray([vector for vector, _ in legacy.values()], dtype=np.float64)
        vectors /= np.asarray([norm for _, norm in legacy.values()], dtype=np.float64)[:, None]
        matrix[[slot[position] for position in legacy]] = vectors.astype(np.float32)
    return [rows[position][0] for position in kept], matrix


def _document_matrices(db, user_id: str, paper_ids, *, before_load=None):
    query = _current_embeddings(db, user_id, paper_ids)
    found, pending, loading = [], [], {}
    signatures = _embedding_signatures(query)
    if signatures and before_load is not None:
        before_load()
    with _vector_cache_lock:
        for scope, signature in signatures.items():
            key = _cache_key(scope)
            entry = _vector_cache.get(key)
            if entry is not None and entry[0] == signature:
                _vector_cache.move_to_end(key)
                found.append(entry)
                continue
            load_key = (key, signature)
            future = _matrix_loads.get(load_key)
            if future is None:
                future = _matrix_loads[load_key] = Future()
                loading[scope] = load_key
            pending.append(future)

    def publish(scope, vectors):
        key, signature = loading[scope]
        entry = (signature, *_matrix(vectors))
        global _vector_cache_bytes
        with _vector_cache_lock:
            _cache_coverage(key, signature, len(entry[1]))
            previous = _vector_cache.pop(key, None)
            _vector_cache_bytes -= previous[2].nbytes if previous else 0
            _vector_cache[key] = entry
            _vector_cache_bytes += entry[2].nbytes
            while _vector_cache_bytes > _VECTOR_CACHE_BYTES and _vector_cache:
                _vector_cache_bytes -= _vector_cache.popitem(last=False)[1][2].nbytes
            _matrix_loads.pop(loading.pop(scope)).set_result(entry)

    scopes = list(loading)
    try:
        for offset in range(0, len(scopes), 200):
            batch = scopes[offset:offset + 200]
            rows = query.filter(_SCOPE.in_(batch)).with_entities(
                *_SCOPE_COLUMNS, LibraryEmbedding.block_id, *_VECTOR_COLUMNS
            ).order_by(*_SCOPE_COLUMNS).yield_per(256)
            for scope, items in groupby(rows, key=itemgetter(0, 1, 2)):
                publish(scope, [(row.block_id, row.vector_f32, row.vector) for row in items])
            for scope in batch:
                if scope in loading:
                    publish(scope, [])
    except BaseException as exc:
        with _vector_cache_lock:
            for load_key in loading.values():
                _matrix_loads.pop(load_key).set_exception(exc)
        raise
    # Complete this request's loads before waiting for a concurrent request.
    return found + [future.result() for future in pending]


def recall(db, user_id: str, query: str, *, paper_ids=None, limit=40):
    if not configured():
        return []
    matrices = _document_matrices(db, user_id, paper_ids)
    return _recall(db, user_id, query, paper_ids, matrices, limit)


def recall_with_readiness(db, user_id: str, query: str, *, paper_ids=None):
    ranked, state = start_recall(db, user_id, query, paper_ids=paper_ids)
    return ranked(), state


def start_recall(db, user_id: str, query: str, *, paper_ids=None):
    """Read the scope's vectors and readiness, then embed the query while the caller continues.
    The returned function waits for the embedding and ranks the vectors."""
    if not configured():
        return lambda: [], readiness(db, user_id, paper_ids=paper_ids)
    # A scope with stored vectors sends the query to the encoder before reading them, so the two overlap.
    embedding = []
    matrices = _document_matrices(db, user_id, paper_ids, before_load=lambda: embedding.append(
        _query_embedding(db, user_id, query, paper_ids)))
    indexed = sum(len(ids) for _, ids, _ in matrices)
    state = readiness(db, user_id, paper_ids=paper_ids, indexed_blocks=indexed)
    matrices = [(ids, matrix) for _, ids, matrix in matrices if ids]
    if not matrices:
        return lambda: [], state
    return (lambda: _rank(matrices, embedding[0], 40)), state


_query_embeddings = ThreadPoolExecutor(thread_name_prefix="library-query-embed")


def _query_embedding(db, user_id, query, paper_ids) -> Future:
    payload = {"texts": [query]}
    options = {}
    if QUERY_INSTRUCTION:
        payload["instruction"] = QUERY_INSTRUCTION
        options["scope"] = retrieval_scope(db, user_id, paper_ids)
    return _query_embeddings.submit(_request, "embed", payload, **options)


def _recall(db, user_id, query, paper_ids, matrices, limit):
    matrices = [(ids, matrix) for _, ids, matrix in matrices if ids]
    if not matrices:
        return []
    return _rank(matrices, _query_embedding(db, user_id, query, paper_ids), limit)


def _rank(matrices, embedding: Future, limit):
    try:
        query_vector = np.asarray(_vectors(embedding.result(), 1)[0], dtype=np.float32)
        ids = [identity for block_ids, _ in matrices for identity in block_ids]
        scores = np.concatenate([matrix @ query_vector for _, matrix in matrices])
        count = min(40, limit, len(ids))
        if count <= 0:
            return []
        top = np.argpartition(-scores, count - 1)[:count]
        return sorted(((ids[index], float(scores[index])) for index in top), key=lambda item: (-item[1], item[0]))
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return []


def rerank(query: str, results: list[dict], *, scope=None) -> list[dict]:
    if not configured() or not results:
        return results
    candidates = results[:20]
    try:
        value = _request("rerank", {"query": query, "texts": [item["text"] for item in candidates]},
                         **({"scope": scope} if scope else {}))
        scores = value.get("scores")
        if (value.get("model_id") != RERANK_MODEL or value.get("revision") != RERANK_REVISION
                or not isinstance(scores, list) or len(scores) != len(candidates)
                or not all(isinstance(score, (int, float)) and math.isfinite(score) for score in scores)):
            return results
        ranked = [{**item, "rerank_score": round(float(score), 6),
                   "routes": [*item["routes"], "rerank"]} for item, score in zip(candidates, scores)]
        return sorted(ranked, key=lambda item: (-item["rerank_score"], -item["score"], item["block_id"])) + results[20:]
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return results
