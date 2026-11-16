"""Local embedding recall and reranking; original source/owner bounds remain SQL-owned."""

import asyncio
import hashlib
import heapq
import math
import os
import time

import httpx
from sqlalchemy import func

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryJob, LibraryPaper

EMBED_MODEL = "BAAI/bge-m3"
EMBED_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
RERANK_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
DIMENSION = 1024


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
    return {"status": state, "indexed_blocks": indexed, "total_blocks": total,
            "model_id": EMBED_MODEL, "revision": EMBED_REVISION, "retrieval": "not_used"}


def _request(path: str, body: dict, *, timeout=45):
    url = os.environ["LIBRARY_SEMANTIC_URL"].rstrip("/")
    token = os.environ["LIBRARY_SEMANTIC_TOKEN"]
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=3), trust_env=False) as client:
        response = client.post(f"{url}/{path}", headers={"Authorization": f"Bearer {token}"}, json=body)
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


async def index_document(user_id: str, paper_id: str, *, job_id=None, lease_token=None, block_ids=None) -> dict:
    """Checkpoint reusable vectors without a paid LLM call or a cross-user cache."""
    if not configured():
        return {"status": "unavailable", "blocks": 0}
    from open_webui.utils.library import service
    with get_db() as db:
        paper = service.require_paper(db, user_id, paper_id)
        document = service.require_document(db, paper)
        source = f"{document.sha256}:{document.parse_version}"
        document_id, parser = document.id, document.parse_version
        block_query = db.query(LibraryBlock).filter_by(user_id=user_id, document_id=document_id, parse_version=parser)
        if block_ids is not None:
            block_query = block_query.filter(LibraryBlock.id.in_(block_ids))
        blocks = [(block.id, block.text) for block in block_query.order_by(LibraryBlock.id)]
        existing = {row[0] for row in db.query(LibraryEmbedding.block_id).filter_by(
            user_id=user_id, document_id=document_id, source_version=source,
            model_id=EMBED_MODEL, model_revision=EMBED_REVISION)}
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
                value = await asyncio.to_thread(_request, "embed", {"texts": texts}, timeout=180)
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
                for (block_id, _), vector in zip(batch, pooled):
                    key = hashlib.sha256(f"{user_id}:{document_id}:{source}:{block_id}:{EMBED_REVISION}".encode()).hexdigest()
                    db.merge(LibraryEmbedding(id=key, user_id=user_id, document_id=document_id,
                        block_id=block_id, source_version=source, model_id=EMBED_MODEL,
                        model_revision=EMBED_REVISION, dimension=DIMENSION, vector=vector,
                        created_at=int(time.time())))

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
        return {"status": "unavailable", "blocks": completed}


def recall(db, user_id: str, query: str, *, paper_ids=None, limit=40):
    if not configured():
        return []
    rows = db.query(LibraryEmbedding).join(LibraryDocument,
        LibraryDocument.id == LibraryEmbedding.document_id).join(LibraryBlock,
        LibraryBlock.id == LibraryEmbedding.block_id).join(LibraryPaper,
        LibraryPaper.document_id == LibraryDocument.id).filter(
        LibraryEmbedding.user_id == user_id, LibraryDocument.user_id == user_id,
        LibraryBlock.user_id == user_id, LibraryPaper.user_id == user_id,
        LibraryPaper.deleted_at.is_(None), LibraryDocument.status.in_(("ready", "partial")),
        LibraryBlock.document_id == LibraryDocument.id,
        LibraryBlock.parse_version == LibraryDocument.parse_version,
        LibraryEmbedding.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version,
        LibraryEmbedding.model_id == EMBED_MODEL, LibraryEmbedding.model_revision == EMBED_REVISION,
        LibraryEmbedding.dimension == DIMENSION)
    if paper_ids:
        rows = rows.filter(LibraryPaper.id.in_(paper_ids))
    if rows.with_entities(LibraryEmbedding.id).first() is None:
        return []
    try:
        query_vector = _vectors(_request("embed", {"texts": [query]}), 1)[0]
        nearest = []
        # Stream each owner's vectors, without loading text or the entire corpus.
        for embedding in rows.yield_per(256):
            vector = embedding.vector
            if not isinstance(vector, list) or len(vector) != DIMENSION:
                continue
            score = sum(left * right for left, right in zip(query_vector, vector))
            if not math.isfinite(score):
                continue
            candidate = (score, embedding.block_id)
            if len(nearest) < min(40, limit):
                heapq.heappush(nearest, candidate)
            elif candidate > nearest[0]:
                heapq.heapreplace(nearest, candidate)
        return [(identity, score) for score, identity in sorted(nearest, reverse=True)]
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return []


def rerank(query: str, results: list[dict]) -> list[dict]:
    if not configured() or not results:
        return results
    candidates = results[:20]
    try:
        value = _request("rerank", {"query": query, "texts": [item["text"] for item in candidates]})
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
