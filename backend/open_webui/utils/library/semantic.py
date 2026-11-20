"""Local embedding recall and reranking; original source/owner bounds remain SQL-owned."""

import asyncio
import hashlib
import math
import os
import threading
import time
from collections import OrderedDict

import httpx
import numpy as np
from sqlalchemy import func

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.utils.library.embedding_profiles import EMBEDDING_PROFILES

EMBED_MODEL, EMBED_REVISION, DIMENSION, QUERY_INSTRUCTION = EMBEDDING_PROFILES[
    os.environ.get("LIBRARY_EMBED_PROFILE", "bge-m3")]
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
RERANK_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


def configured() -> bool:
    return bool(os.environ.get("LIBRARY_SEMANTIC_URL") and os.environ.get("LIBRARY_SEMANTIC_TOKEN"))


def readiness(db, user_id: str, *, paper_ids=None) -> dict:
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
        func.length(func.trim(LibraryBlock.text)) > 0)
    total = blocks.count()
    indexed = blocks.join(LibraryEmbedding, LibraryEmbedding.block_id == LibraryBlock.id).filter(
        LibraryEmbedding.user_id == user_id, LibraryEmbedding.document_id == LibraryDocument.id,
        LibraryEmbedding.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version,
        LibraryEmbedding.model_id == EMBED_MODEL, LibraryEmbedding.model_revision == EMBED_REVISION,
        LibraryEmbedding.dimension == DIMENSION).count()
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


def retrieval_scope(db, user_id, paper_ids):
    """Use a group only for requests scoped to that group's reading entries."""
    if not QUERY_INSTRUCTION or not paper_ids:
        return f"user:{user_id}"
    metadata = [row[0] or {} for row in db.query(LibraryPaper.metadata_json).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryPaper.id.in_(paper_ids))]
    share_ids = {item["group_share_id"] for item in metadata if item.get("group_share_id")}
    shares = dict(db.query(LibraryGroupShare.id, LibraryGroupShare.group_id).filter(
        LibraryGroupShare.id.in_(share_ids), LibraryGroupShare.revoked_at.is_(None))) if share_ids else {}
    groups = {shares.get(item.get("group_share_id")) or item.get("group_upload") for item in metadata}
    if len(groups) == 1:
        group = groups.pop()
        if group:
            return f"group:{group}"
    return f"user:{user_id}"


def _request(path: str, body: dict, *, timeout=45, scope=None):
    url = os.environ["LIBRARY_SEMANTIC_URL"].rstrip("/")
    token = os.environ["LIBRARY_SEMANTIC_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    if scope:
        headers["X-Library-Scope"] = scope
    with httpx.Client(timeout=httpx.Timeout(max(timeout, 310) if QUERY_INSTRUCTION else timeout, connect=3),
                      trust_env=False) as client:
        response = client.post(f"{url}/{path}", headers=headers, json=body)
        response.raise_for_status()
        return response.json()


def _vectors(value, count):
    if (value.get("model_id") != EMBED_MODEL or value.get("revision") != EMBED_REVISION
            or value.get("dimension") != DIMENSION):
        raise ValueError("embedding_model_mismatch")
    vectors = value.get("vectors")
    if not isinstance(vectors, list) or len(vectors) != count:
        raise ValueError("embedding_count_mismatch")
    normalized = []
    for vector in vectors:
        if (not isinstance(vector, list) or len(vector) != DIMENSION
                or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vector)):
            raise ValueError("invalid_embedding_vector")
        norm = math.sqrt(sum(float(value) ** 2 for value in vector))
        if norm < 1e-9:
            raise ValueError("empty_embedding_vector")
        normalized.append([float(value) / norm for value in vector])
    return normalized


async def _index_document(user_id: str, paper_id: str, *, job_id=None, lease_token=None, block_ids=None) -> dict:
    """Checkpoint reusable vectors without a paid LLM call or a cross-user cache."""
    if not configured():
        return {"status": "unavailable", "blocks": 0}
    from open_webui.utils.library import service
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        source = f"{document.sha256}:{document.parse_version}"
        document_id, parser = document.id, document.parse_version
        scope = retrieval_scope(db, user_id, [paper_id])
        block_query = db.query(LibraryBlock).filter_by(user_id=user_id, document_id=document_id, parse_version=parser)
        if block_ids is not None:
            block_query = block_query.filter(LibraryBlock.id.in_(block_ids))
        selected = [(block.id, block.text) for block in block_query.order_by(LibraryBlock.id)]
        if block_ids is not None and set(block_ids) - {identity for identity, _ in selected}:
            return {"status": "partial", "blocks": 0, "error": "source_block_not_found"}
        blocks = [(identity, text) for identity, text in selected if text.strip()]
        if not blocks:
            return {"status": "no_text", "blocks": 0}
        existing = {row[0] for row in db.query(LibraryEmbedding.block_id).filter_by(
            user_id=user_id, document_id=document_id, source_version=source,
            model_id=EMBED_MODEL, model_revision=EMBED_REVISION, dimension=DIMENSION)}
        existing.intersection_update(identity for identity, _ in blocks)
    pending = [(identity, text) for identity, text in blocks if identity not in existing and text.strip()]
    completed = len(existing)
    try:
        for start in range(0, len(pending), 32):
            batch = pending[start:start + 32]
            # The worker windows by tokenizer. Only unusually oversized blocks
            # are split here to respect its HTTP text limit, then mean-pooled.
            segments, owners = [], []
            for index, (_, text) in enumerate(batch):
                for offset in range(0, len(text), 16000):
                    segments.append(text[offset:offset + 16000])
                    owners.append(index)
            vectors = []
            for offset in range(0, len(segments), 32):
                texts = segments[offset:offset + 32]
                value = await asyncio.to_thread(_request, "embed", {"texts": texts}, timeout=180,
                                                **({"scope": scope} if QUERY_INSTRUCTION else {}))
                vectors.extend(_vectors(value, len(texts)))
            pooled = [[0.0] * DIMENSION for _ in batch]
            for owner, vector in zip(owners, vectors):
                pooled[owner] = [left + right for left, right in zip(pooled[owner], vector)]
            pooled = _vectors({"model_id": EMBED_MODEL, "revision": EMBED_REVISION,
                               "dimension": DIMENSION, "vectors": pooled}, len(batch))

            def save(db, _job=None):
                current = service.require_document(db, service.require_paper(db, user_id, paper_id))
                if current.id != document_id or f"{current.sha256}:{current.parse_version}" != source:
                    raise ValueError("document_parser_changed")
                saved = {row.block_id: row for row in db.query(LibraryEmbedding).filter_by(
                    user_id=user_id, document_id=document_id, source_version=source,
                    model_id=EMBED_MODEL, model_revision=EMBED_REVISION).filter(
                        LibraryEmbedding.block_id.in_([identity for identity, _ in batch]))}
                for (block_id, _), vector in zip(batch, pooled):
                    key = hashlib.sha256(f"{user_id}:{document_id}:{source}:{block_id}:{EMBED_REVISION}".encode()).hexdigest()
                    row = saved.get(block_id)
                    if row is None:
                        row = LibraryEmbedding(id=key, user_id=user_id, document_id=document_id,
                            block_id=block_id, source_version=source, model_id=EMBED_MODEL,
                            model_revision=EMBED_REVISION)
                        db.add(row)
                    row.dimension, row.vector, row.created_at = DIMENSION, vector, int(time.time())

            if job_id and lease_token:
                if not await asyncio.to_thread(service.checkpoint_job, job_id, user_id, lease_token, save):
                    return {"status": "cancelled", "blocks": completed}
            else:
                with get_db() as db:
                    save(db)
                    db.commit()
            completed += len(batch)
        return {"status": "ready", "blocks": completed, "model_id": EMBED_MODEL, "revision": EMBED_REVISION}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        # Successful lexical/graph indexing remains useful when the GPU is absent.
        return {"status": "partial" if completed else "unavailable", "blocks": completed}


async def index_document(user_id: str, paper_id: str, *, job_id=None, lease_token=None, block_ids=None) -> dict:
    """Publish actual local index coverage for the exact source being embedded."""
    from open_webui.utils.library import guide, service

    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        source = f"{document.sha256}:{document.parse_version}"
        query = db.query(LibraryBlock.id).filter_by(user_id=user_id, document_id=document.id,
            parse_version=document.parse_version).filter(func.length(func.trim(LibraryBlock.text)) > 0)
        if block_ids is not None:
            query = query.filter(LibraryBlock.id.in_(block_ids))
        total = query.count()
    value = await _index_document(user_id, paper_id, job_id=job_id, lease_token=lease_token, block_ids=block_ids)
    value.update(source_version=source, total_blocks=total, indexed_blocks=value.get("blocks", 0))

    def publish(db, _job=None):
        paper = service.require_paper(db, user_id, paper_id, lock=True)
        document = service.require_document(db, paper)
        if f"{document.sha256}:{document.parse_version}" != source:
            raise ValueError("document_parser_changed")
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
# key; (row count, newest created_at) detects added or re-embedded rows within one source.
_VECTOR_CACHE_BYTES = int(os.environ.get("LIBRARY_VECTOR_CACHE_MB", "256")) * 1024 ** 2
_vector_cache: OrderedDict = OrderedDict()
_vector_cache_lock = threading.Lock()
_vector_cache_bytes = 0


def _current_embeddings(db, user_id: str, paper_ids):
    documents = db.query(LibraryDocument.id).join(LibraryPaper,
        LibraryPaper.document_id == LibraryDocument.id).filter(
        LibraryDocument.user_id == user_id, LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial")))
    if paper_ids:
        documents = documents.filter(LibraryPaper.id.in_(paper_ids))
    return db.query(LibraryEmbedding).join(LibraryDocument,
        LibraryDocument.id == LibraryEmbedding.document_id).join(LibraryBlock,
        LibraryBlock.id == LibraryEmbedding.block_id).filter(
        LibraryEmbedding.document_id.in_(documents), LibraryEmbedding.user_id == user_id,
        LibraryBlock.user_id == user_id, LibraryBlock.document_id == LibraryDocument.id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryEmbedding.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version,
        LibraryEmbedding.model_id == EMBED_MODEL, LibraryEmbedding.model_revision == EMBED_REVISION,
        LibraryEmbedding.dimension == DIMENSION)


def _matrix(rows):
    ids, vectors = [], []
    for block_id, vector in rows:
        if isinstance(vector, list) and len(vector) == DIMENSION:
            ids.append(block_id)
            vectors.append(vector)
    matrix = np.asarray(vectors, dtype=np.float32).reshape(len(vectors), DIMENSION)
    norms = np.linalg.norm(matrix, axis=1)
    keep = np.isfinite(matrix).all(axis=1) & (norms > 1e-9)
    return [identity for identity, kept in zip(ids, keep) if kept], matrix[keep] / norms[keep, None]


def _document_matrices(db, user_id: str, paper_ids):
    query = _current_embeddings(db, user_id, paper_ids)
    groups = query.with_entities(LibraryEmbedding.document_id, LibraryEmbedding.source_version,
        func.count(LibraryEmbedding.id), func.max(LibraryEmbedding.created_at)).group_by(
        LibraryEmbedding.document_id, LibraryEmbedding.source_version).all()
    found, stale = [], {}
    with _vector_cache_lock:
        for document_id, source, count, newest in groups:
            key = (user_id, document_id, source, EMBED_MODEL, EMBED_REVISION, DIMENSION)
            entry = _vector_cache.get(key)
            if entry is not None and entry[0] == (count, newest):
                _vector_cache.move_to_end(key)
                found.append(entry)
            else:
                stale[document_id] = (key, (count, newest))
    loaded = {}
    stale_ids = list(stale)
    for offset in range(0, len(stale_ids), 200):
        for document_id, block_id, vector in query.filter(
                LibraryEmbedding.document_id.in_(stale_ids[offset:offset + 200])).with_entities(
                LibraryEmbedding.document_id, LibraryEmbedding.block_id, LibraryEmbedding.vector):
            loaded.setdefault(document_id, []).append((block_id, vector))
    global _vector_cache_bytes
    with _vector_cache_lock:
        for document_id, (key, signature) in stale.items():
            entry = (signature, *_matrix(loaded.get(document_id, [])))
            found.append(entry)
            previous = _vector_cache.pop(key, None)
            _vector_cache_bytes -= previous[2].nbytes if previous else 0
            _vector_cache[key] = entry
            _vector_cache_bytes += entry[2].nbytes
        while _vector_cache_bytes > _VECTOR_CACHE_BYTES and _vector_cache:
            _vector_cache_bytes -= _vector_cache.popitem(last=False)[1][2].nbytes
    return found


def recall(db, user_id: str, query: str, *, paper_ids=None, limit=40):
    if not configured():
        return []
    try:
        matrices = [(ids, matrix) for _, ids, matrix in _document_matrices(db, user_id, paper_ids) if ids]
        if not matrices:
            return []
        payload = {"texts": [query]}
        options = {}
        if QUERY_INSTRUCTION:
            payload["instruction"] = QUERY_INSTRUCTION
            options["scope"] = retrieval_scope(db, user_id, paper_ids)
        query_vector = np.asarray(_vectors(_request("embed", payload, **options), 1)[0], dtype=np.float32)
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
