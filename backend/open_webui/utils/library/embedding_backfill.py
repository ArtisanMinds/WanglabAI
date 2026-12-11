"""Fill an embedding revision for active documents without publishing guide state."""

import argparse
from collections import defaultdict
import hashlib
import json
import time

from pydantic_core import from_json
from sqlalchemy import Text, bindparam, cast, func, select, update
from sqlalchemy.dialects.postgresql import insert

from open_webui.internal.db import get_db
from open_webui.models.library import LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryPaper
from open_webui.utils.library import semantic
from open_webui.utils.library.embedding_profiles import encode_vector, is_valid_vector


def coverage(db):
    return [(str(model), str(revision), dimension, count) for model, revision, dimension, count in
            db.query(LibraryEmbedding.model_id, LibraryEmbedding.model_revision, LibraryEmbedding.dimension,
                     func.count()).group_by(LibraryEmbedding.model_id, LibraryEmbedding.model_revision,
                                            LibraryEmbedding.dimension).all()]


def active_blocks():
    b, d, p = LibraryBlock, LibraryDocument, LibraryPaper
    return (select(b.id, b.text, d.id.label("document_id"), d.user_id, d.sha256, d.parse_version)
        .join(d, (b.document_id == d.id) & (b.user_id == d.user_id) & (b.parse_version == d.parse_version))
        .where(d.status.in_(("ready", "partial")), semantic.has_source_text(),
            select(p.id).where(p.document_id == d.id, p.user_id == d.user_id, p.deleted_at.is_(None)).exists()))


def source_version(block):
    return f"{block.sha256}:{block.parse_version}"


def identity(block):
    return hashlib.sha256(json.dumps([block.user_id, block.document_id, source_version(block),
        block.id, semantic.EMBED_MODEL, semantic.EMBED_REVISION]).encode()).hexdigest()


def embed_texts(texts):
    segments, owners = [], []
    for index, text in enumerate(texts):
        for offset in range(0, len(text), 16000):
            segments.append(text[offset:offset + 16000])
            owners.append(index)
    vectors = []
    for start in range(0, len(segments), 24):
        batch = segments[start:start + 24]
        value = semantic._request("embed", {"texts": batch}, timeout=180, scope="maintenance:embedding-backfill")
        vectors.extend(semantic._vectors(value, len(batch)))
    pooled = [[0.0] * semantic.DIMENSION for _ in texts]
    for owner, vector in zip(owners, vectors, strict=True):
        pooled[owner] = [a + b for a, b in zip(pooled[owner], vector, strict=True)]
    return semantic._vectors({"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
        "dimension": semantic.DIMENSION, "vectors": pooled}, len(texts))


def index_active(*, limit=None):
    if not semantic.QUERY_INSTRUCTION:
        raise ValueError("set_LIBRARY_EMBED_PROFILE_to_the_new_revision")
    e = LibraryEmbedding
    with get_db() as db:
        active = db.execute(active_blocks().order_by(LibraryBlock.id)).all()
        keys = {(row.user_id, row.document_id, row.id, source_version(row)): (row.sha256, row.text) for row in active}
        already = {}
        cached = {}
        for user, document, block_id, version, vector in db.query(
            e.user_id, e.document_id, e.block_id, e.source_version, e.vector).filter_by(
            model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION
        ).yield_per(128):
            key = keys.get((user, document, block_id, version))
            if key is not None and is_valid_vector(vector, semantic.DIMENSION):
                already[block_id] = version
                cached[key] = vector
        previous = coverage(db)
    pending = defaultdict(list)
    for row in active:
        if already.get(row.id) != source_version(row):
            pending[row.sha256, row.text].append(row)
    originals = list(pending)
    print(json.dumps({"active_blocks": len(active), "pending_blocks": sum(map(len, pending.values())),
                      "unique_inputs": len(originals), "previous": previous}), flush=True)
    inserted = 0
    if limit is not None:
        originals = originals[:limit]
    for begin in range(0, len(originals), 24):
        inputs = originals[begin:begin + 24]
        missing = [key for key in inputs if key not in cached]
        cached.update(zip(missing, embed_texts([key[1] for key in missing]) if missing else [], strict=True))
        rows = [row for key in inputs for row in pending[key]]
        with get_db() as db:
            fresh = {item.id: item for item in db.execute(active_blocks().where(
                LibraryBlock.id.in_([row.id for row in rows])))}
            values = [
                {"id": identity(row), "user_id": row.user_id, "document_id": row.document_id,
                 "block_id": row.id, "source_version": source_version(row), "model_id": semantic.EMBED_MODEL,
                 "model_revision": semantic.EMBED_REVISION, "dimension": semantic.DIMENSION,
                 "vector": cached[row.sha256, row.text],
                 "vector_f32": encode_vector(cached[row.sha256, row.text]), "created_at": int(time.time())}
                for row in rows if fresh.get(row.id) == row]
            if values:
                statement = insert(e).values(values)
                result = db.execute(statement.on_conflict_do_update(constraint="uq_library_embedding_revision",
                    set_={"dimension": statement.excluded.dimension, "vector": statement.excluded.vector,
                          "vector_f32": statement.excluded.vector_f32,
                          "created_at": func.greatest(statement.excluded.created_at, e.created_at + 1)}))
                inserted += result.rowcount
                db.commit()
        if (begin // 24) % 10 == 0:
            print(json.dumps({"inputs_processed": min(begin + 24, len(originals)),
                              "inputs_total": len(originals), "inserted": inserted}), flush=True)
    with get_db() as db:
        documents = db.query(LibraryDocument).filter(LibraryDocument.id.in_(select(active_blocks().subquery().c.document_id)))
        counts = semantic.validated_document_counts(db, documents).values()
        print(json.dumps({"active_blocks": sum(total for _, total in counts),
                          "covered_blocks": sum(indexed for indexed, _ in counts),
                          "inserted": inserted, "revisions": coverage(db)}), flush=True)


def convert_binary(*, batch=500, limit=None):
    """Add the float32 row to current vectors written before it existed; rerunnable after interruption.

    Only rows recall can read are converted: the active profile and each document's current source.
    created_at is unchanged, so loaded matrices stay valid; their values are identical.
    """
    e = LibraryEmbedding
    table = e.__table__
    store = update(table).where(table.c.id == bindparam("row_id"), table.c.vector_f32.is_(None)).values(
        vector_f32=bindparam("blob"))
    last, scanned, converted, unusable = "", 0, 0, 0
    while limit is None or scanned < limit:
        with get_db() as db:
            rows = semantic._eligible_embeddings(db).filter(e.vector_f32.is_(None), e.id > last).with_entities(
                e.id, cast(e.vector, Text)).order_by(e.id).limit(batch if limit is None else min(batch, limit - scanned)).all()
            if not rows:
                break
            values = []
            for identity, encoded in rows:
                try:
                    blob = encode_vector(from_json(encoded)) if encoded is not None else None
                except ValueError:
                    blob = None
                if blob is None or len(blob) != semantic.DIMENSION * 4:
                    unusable += 1
                else:
                    values.append({"row_id": identity, "blob": blob})
            if values:
                converted += db.execute(store, values).rowcount
            db.commit()
        last, scanned = rows[-1][0], scanned + len(rows)
        print(json.dumps({"scanned": scanned, "converted": converted, "unusable": unusable}), flush=True)
    return {"scanned": scanned, "converted": converted, "unusable": unusable}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--binary", action="store_true",
                        help="store float32 rows for current vectors saved before the binary column")
    arguments = parser.parse_args()
    if arguments.binary:
        convert_binary(limit=arguments.limit)
    else:
        index_active(limit=arguments.limit)
