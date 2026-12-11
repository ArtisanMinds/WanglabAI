"""SQL-side Library retrieval: cached vector recall, keyword candidate order and graph name matching."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import numpy as np
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from open_webui.models import library as models
from open_webui.utils.library import semantic, service
from open_webui.utils.library.embedding_profiles import validate_vector


@pytest.fixture()
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'retrieval.sqlite'}")
    for table in (models.LibraryDocument, models.LibraryPaper, models.LibraryBlock,
                  models.LibraryArtifact, models.LibraryEmbedding, models.LibraryJob):
        table.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(semantic, "_vector_cache", type(semantic._vector_cache)())
    monkeypatch.setattr(semantic, "_coverage_cache", type(semantic._coverage_cache)())
    monkeypatch.setattr(semantic, "_vector_cache_bytes", 0)
    monkeypatch.setattr(service, "_graph_name_cache", type(service._graph_name_cache)())
    with sessions() as session:
        yield session
    engine.dispose()


def add_paper(db, paper, texts, *, user="owner", vectors=None, created_at=1):
    db.add(models.LibraryDocument(id=f"doc-{paper}", user_id=user, sha256=f"sha-{paper}", storage_key="k",
        filename="p.pdf", size=1, page_count=1, parse_version="v1", status="ready", meta={}, created_at=1))
    db.add(models.LibraryPaper(id=paper, user_id=user, document_id=f"doc-{paper}", title=f"Paper {paper}", tags=[],
        favorite=False, read_progress={}, metadata_json={}, created_at=1, updated_at=1))
    for index, (identity, text) in enumerate(texts.items()):
        db.add(models.LibraryBlock(id=identity, user_id=user, document_id=f"doc-{paper}", page_index=0,
            block_index=index, text=text, kind="text", bbox=[0, 0, 1, 1], meta={}, parse_version="v1"))
        if vectors is not None:
            embed(db, paper, identity, vectors[identity], user=user, created_at=created_at)
    db.commit()


def embed(db, paper, block, vector, *, user="owner", created_at=1):
    db.add(models.LibraryEmbedding(id=f"vec-{block}", user_id=user, document_id=f"doc-{paper}", block_id=block,
        source_version=f"sha-{paper}:v1", model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION,
        dimension=semantic.DIMENSION, vector=list(map(float, vector)), created_at=created_at))


def unit(*indices):
    vector = np.zeros(semantic.DIMENSION)
    vector[list(indices)] = 1
    return vector / np.linalg.norm(vector)


@pytest.mark.parametrize("vector", [[1], [0, 0], [float("nan"), 1], [float("inf"), 1],
                                  ["1", 0], [True, 0], [10 ** 1000, 0]])
def test_embedding_validator_rejects_unusable_json(vector):
    with pytest.raises(ValueError, match="embedding_vector"):
        validate_vector(vector, 2)


@pytest.mark.asyncio
async def test_unusable_vectors_are_excluded_from_readiness_and_repaired_on_retry(db, monkeypatch):
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "token")
    monkeypatch.setattr(semantic, "get_db", lambda: single_session(db))
    monkeypatch.setattr(semantic.time, "time", lambda: 4)
    requests = []

    def request(_path, body, **_options):
        requests.append(body["texts"])
        return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                "dimension": semantic.DIMENSION, "vectors": [unit(0).tolist() for _ in body["texts"]]}

    monkeypatch.setattr(semantic, "_request", request)
    add_paper(db, "a", {"a1": "valid passage", "a2": "zero vector", "a3": "malformed vector",
                        "a4": "\n\t\u00a0", "a5": "wrong vector length"})
    for block, vector, created_at in [("a1", unit(1), 9), ("a2", np.zeros(semantic.DIMENSION), 4),
                                     ("a3", unit(0), 4), ("a4", unit(0), 4), ("a5", [1.], 4)]:
        embed(db, "a", block, vector, created_at=created_at)
    db.flush()
    db.get(models.LibraryEmbedding, "vec-a3").vector = ["unusable", *([0.] * (semantic.DIMENSION - 1))]
    db.commit()

    initial = semantic.readiness(db, "owner", paper_ids=["a"])
    assert initial["status"] == "partial"
    assert (initial["indexed_blocks"], initial["total_blocks"]) == (1, 4)
    assert semantic.recall(db, "owner", "q") == [("a1", 0.)]
    assert not semantic.recall(db, "owner", "q", paper_ids=[])

    result = await semantic.index_document("owner", "a")
    assert result["status"] == "ready"
    assert result["indexed_blocks"] == result["total_blocks"] == 4
    assert requests == [["q"], ["zero vector", "malformed vector", "wrong vector length"]]
    assert {identity for identity, _ in semantic.recall(db, "owner", "q")} == {"a1", "a2", "a3", "a5"}
    assert semantic.readiness(db, "owner", paper_ids=["a"])["status"] == "ready"
    semantic._coverage_cache.clear()
    semantic._vector_cache.clear()
    statements = []

    def capture_sql(_connection, _cursor, sql, *_args):
        statements.append(sql)

    event.listen(db.bind, "before_cursor_execute", capture_sql)
    try:
        assert semantic.readiness(db, "owner", paper_ids=["a"])["indexed_blocks"] == 4
        assert not any("library_embedding.vector" in sql for sql in statements)
    finally:
        event.remove(db.bind, "before_cursor_execute", capture_sql)


@contextmanager
def single_session(db):
    yield db


def test_published_readiness_uses_owned_frozen_version_and_batches_vector_checks(db, monkeypatch):
    from types import SimpleNamespace

    from open_webui.utils.library.graph_analysis import _published_readiness

    monkeypatch.setattr(semantic, "configured", lambda: True)
    add_paper(db, "a", {"a1": "First passage", "a2": "Second passage"},
              vectors={"a1": unit(0), "a2": np.zeros(semantic.DIMENSION)})
    add_paper(db, "b", {"b1": "Third passage"}, user="another", vectors={"b1": unit(0)})
    db.get(models.LibraryDocument, "doc-a").parse_version = "updated"
    db.get(models.LibraryEmbedding, "vec-b1").user_id = "wrong-owner"
    db.commit()
    frozen = [SimpleNamespace(id="doc-a", user_id="owner", sha256="sha-a", parse_version="v1"),
              SimpleNamespace(id="doc-b", user_id="another", sha256="sha-b", parse_version="v1")]
    assert _published_readiness(db, frozen)["indexed_blocks"] == 1
    status = _published_readiness(db, frozen)
    assert status["status"] == "partial" and status["total_blocks"] == 3
    assert not semantic._vector_cache


def test_vector_recall_is_cached_scoped_and_refreshed_when_rows_change(db, monkeypatch):
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "token")
    monkeypatch.setattr(semantic, "_request", lambda *_args, **_kwargs: {
        "model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION, "dimension": semantic.DIMENSION,
        "vectors": [unit(0).tolist()]})
    add_paper(db, "a", {"a1": "one", "a2": "two"}, vectors={"a1": unit(0), "a2": unit(0, 1)})
    add_paper(db, "b", {"b1": "three"}, vectors={"b1": 3 * unit(0, 1, 2)})
    add_paper(db, "x", {"x1": "foreign"}, user="other", vectors={"x1": unit(0)})

    found = semantic.recall(db, "owner", "q")
    assert [identity for identity, _ in found] == ["a1", "a2", "b1"]
    assert found[0][1] == pytest.approx(1) and found[2][1] == pytest.approx(3 ** -0.5, rel=1e-5)
    assert [identity for identity, _ in semantic.recall(db, "owner", "q", paper_ids=["b"])] == ["b1"]
    assert len(semantic._vector_cache) == 2

    # A cached document is reused, and a newly embedded block invalidates only that document.
    monkeypatch.setattr(semantic, "_matrix", lambda rows, original=semantic._matrix: loads.append(len(rows)) or original(rows))
    loads = []
    assert semantic.recall(db, "owner", "q", limit=2) == found[:2] and loads == []
    db.add(models.LibraryBlock(id="a3", user_id="owner", document_id="doc-a", page_index=0, block_index=2,
        text="new", kind="text", bbox=[0, 0, 1, 1], meta={}, parse_version="v1"))
    embed(db, "a", "a3", unit(0), created_at=5)
    db.commit()
    assert {identity for identity, _ in semantic.recall(db, "owner", "q")} == {"a1", "a2", "a3", "b1"} and loads == [3]

    db.get(models.LibraryPaper, "a").deleted_at = 1
    db.commit()
    assert [identity for identity, _ in semantic.recall(db, "owner", "q")] == ["b1"]

    monkeypatch.setattr(semantic, "_VECTOR_CACHE_BYTES", 4 * semantic.DIMENSION)
    db.get(models.LibraryPaper, "a").deleted_at = None
    db.commit()
    semantic._vector_cache.clear()
    semantic._vector_cache_bytes = 0
    assert len(semantic.recall(db, "owner", "q")) == 4
    assert semantic._vector_cache_bytes <= 4 * semantic.DIMENSION


def test_concurrent_readers_share_a_cold_document_without_blocking_other_users(db, monkeypatch):
    add_paper(db, "a", {"a1": "first"}, vectors={"a1": unit(0)})
    add_paper(db, "b", {"b1": "second"}, user="other", vectors={"b1": unit(1)})
    sessions = sessionmaker(db.bind)
    started, same_waiting, release = Event(), Event(), Event()
    original = semantic._matrix
    calls = []

    class TrackedFuture(semantic.Future):
        def result(self, *args, **kwargs):
            if not self.done():
                same_waiting.set()
            return super().result(*args, **kwargs)

    def matrix(rows):
        calls.append(rows[0][0])
        if rows[0][0] == "a1":
            started.set()
            assert release.wait(5)
        return original(rows)

    def load(owner):
        with sessions() as session:
            return semantic._document_matrices(session, owner, None)[0][1]

    monkeypatch.setattr(semantic, "Future", TrackedFuture)
    monkeypatch.setattr(semantic, "_matrix", matrix)
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(load, "owner")
        try:
            assert started.wait(3)
            duplicate = pool.submit(load, "owner")
            assert same_waiting.wait(3)
            assert pool.submit(load, "other").result(timeout=3) == ["b1"]
        finally:
            release.set()
        assert first.result() == duplicate.result() == ["a1"]
    assert calls == ["a1", "b1"]


def test_failed_matrix_load_leaves_document_retryable(db, monkeypatch):
    add_paper(db, "a", {"a1": "first"}, vectors={"a1": unit(0)})
    with monkeypatch.context() as patch:
        def fail(_rows):
            raise ValueError("load failed")
        patch.setattr(semantic, "_matrix", fail)
        with pytest.raises(ValueError, match="load failed"):
            semantic._document_matrices(db, "owner", None)
    assert not semantic._matrix_loads
    assert semantic._document_matrices(db, "owner", None)[0][1] == ["a1"]


def test_search_loads_legacy_vectors_once_for_coverage_and_recall(db, monkeypatch):
    monkeypatch.setattr(semantic, "configured", lambda: True)

    def request(path, body, **_options):
        if path == "embed":
            return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                    "dimension": semantic.DIMENSION, "vectors": [unit(0).tolist()]}
        return {"model_id": semantic.RERANK_MODEL, "revision": semantic.RERANK_REVISION,
                "scores": [0.9] * len(body["texts"])}

    monkeypatch.setattr(semantic, "_request", request)
    add_paper(db, "a", {"a1": "Diffraction experiment", "a2": "Unrelated instrument"},
              vectors={"a1": unit(0), "a2": np.zeros(semantic.DIMENSION)})
    add_paper(db, "b", {"b1": "Diffraction secret"}, user="other", vectors={"b1": unit(0)})
    queries = []

    def record(_connection, _cursor, statement, *_args):
        if "library_embedding.vector" in statement:
            queries.append(statement)

    event.listen(db.bind, "before_cursor_execute", record)
    try:
        first = service.search(db, "owner", "diffraction")
        assert first["semantic_index"]["indexed_blocks"] == 1
        assert first["semantic_index"]["total_blocks"] == 2
        assert first["semantic_index"]["retrieval"] == "used"
        assert [item["block_id"] for item in first["items"]] == ["a1"]
        assert len(queries) == 1
        assert service.search(db, "owner", "diffraction") == first
        assert len(queries) == 1
    finally:
        event.remove(db.bind, "before_cursor_execute", record)


@pytest.mark.asyncio
async def test_index_long_requests_yield_between_segments_and_pool_per_block(db, monkeypatch):
    monkeypatch.setattr(semantic, "configured", lambda: True)
    monkeypatch.setattr(semantic, "get_db", lambda: single_session(db))
    long = "a" * 16_000 + "b" * 16_000
    short = "c" * 20
    add_paper(db, "a", {"a1": long, "a2": short})
    requests = []

    def request(_path, body, **_options):
        requests.append(body["texts"])
        return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                "dimension": semantic.DIMENSION,
                "vectors": [unit("abc".index(segment[0])).tolist() for segment in body["texts"]]}

    monkeypatch.setattr(semantic, "_request", request)
    result = await semantic.index_document("owner", "a")
    assert result["status"] == "ready" and result["indexed_blocks"] == 2
    assert requests == [[long[:16_000]], [long[16_000:], short]]
    vectors = dict(db.query(models.LibraryEmbedding.block_id, models.LibraryEmbedding.vector))
    assert vectors == {"a1": pytest.approx(unit(0, 1)), "a2": pytest.approx(unit(2))}


def test_keyword_candidates_rank_rare_terms_before_the_truncation(db):
    # 1,300 blocks share a common word and sort before the one block that has the rare term.
    add_paper(db, "a", {f"a{index:04d}": f"The model number {index} is described." for index in range(1300)})
    add_paper(db, "z", {"zz-target": "Hysteresis appears in every tendon."})
    found = service.search(db, "owner", "model hysteresis")
    assert found["items"][0]["block_id"] == "zz-target"
    # Inflections reach the same block through the SQL prefilter and BM25.
    assert service.search(db, "owner", "tendons")["items"][0]["block_id"] == "zz-target"


def test_graph_artifacts_are_matched_by_decoded_names_and_aliases(db):
    add_paper(db, "a", {"a1": "The Koopman operator lifts the dynamics.", "a2": "Lifted states are linear."})
    graph = {"version": "g", "user_id": "owner", "document_id": "doc-a", "parse_version": "v1",
             "entities": [{"id": "e1", "label": "Koopman operator", "aliases": ["Koopman算子"], "type": "method",
                           "block_ids": ["a1"]},
                          {"id": "e2", "label": "lifted states", "type": "concept", "block_ids": ["a2"]}],
             "relations": [{"id": "r", "source": "e1", "target": "e2", "predicate": "produces",
                            "evidence": [{"block_id": "a2", "quote": "Lifted states are linear"}]}]}
    db.add(models.LibraryArtifact(id="graph-a", user_id="owner", paper_id="a", document_id="doc-a", kind="graph",
        cache_key="graph-a", model_id="m", source_version="sha-a:v1", data=graph, created_at=1))
    db.commit()
    # Only the Chinese alias names the entity; no block contains the query's words.
    found = service.search(db, "owner", "Koopman算子是什么")
    assert found["retrieval"]["graph_documents"] == 1
    assert {item["block_id"] for item in found["items"]} >= {"a1"}
    # JSON keys and structure words never select a graph.
    assert service.search(db, "owner", "entities block_ids")["retrieval"]["graph_documents"] == 0
    # An edited alias is seen on the next query.
    artifact = db.get(models.LibraryArtifact, "graph-a")
    artifact.data = {**graph, "entities": [{**graph["entities"][0], "aliases": ["库普曼算子"]}, graph["entities"][1]]}
    db.commit()
    assert service.search(db, "owner", "库普曼算子")["retrieval"]["graph_documents"] == 1


def test_float32_rows_match_the_legacy_json_matrix_and_old_rows_fall_back(db, monkeypatch):
    from sqlalchemy import update

    from open_webui.utils.library import embedding_backfill

    rng = np.random.default_rng(7)
    vectors = {f"a{index}": rng.normal(size=semantic.DIMENSION) for index in range(6)}
    add_paper(db, "a", {identity: f"passage {identity}" for identity in vectors}, vectors=vectors)
    assert all(row.vector_f32 is not None for row in db.query(models.LibraryEmbedding))
    stored = semantic._document_matrices(db, "owner", None)[0]

    # Rows saved before the binary column existed read the JSON vector, with identical values.
    table = models.LibraryEmbedding.__table__
    db.execute(update(table).values(vector_f32=None))
    db.commit()
    semantic._vector_cache.clear()
    semantic._vector_cache_bytes = 0
    legacy = semantic._document_matrices(db, "owner", None)[0]
    assert legacy[1] == stored[1]
    assert np.array_equal(legacy[2], stored[2]) and legacy[2].dtype == np.float32

    monkeypatch.setattr(embedding_backfill, "get_db", lambda: single_session(db))
    db.execute(update(table).where(table.c.id == "vec-a2").values(vector=["bad"]))
    db.commit()
    assert embedding_backfill.convert_binary(batch=2) == {"scanned": 6, "converted": 5, "unusable": 1}
    assert embedding_backfill.convert_binary(batch=2) == {"scanned": 1, "converted": 0, "unusable": 1}
    semantic._vector_cache.clear()
    semantic._vector_cache_bytes = 0
    converted = semantic._document_matrices(db, "owner", None)[0]
    keep = [index for index, identity in enumerate(stored[1]) if identity != "a2"]
    assert converted[1] == [stored[1][index] for index in keep]
    assert np.array_equal(converted[2], stored[2][keep])
    assert semantic._vector_cache_bytes == converted[2].nbytes


def test_unusable_float32_rows_are_skipped_and_counted_as_missing(db):
    add_paper(db, "a", {"a1": "one", "a2": "two", "a3": "three"},
              vectors={"a1": unit(0), "a2": unit(1), "a3": unit(2)})
    db.get(models.LibraryEmbedding, "vec-a2").vector_f32 = np.full(semantic.DIMENSION, np.nan, "<f4").tobytes()
    db.get(models.LibraryEmbedding, "vec-a3").vector_f32 = b"\0" * 8
    db.commit()
    assert semantic._document_matrices(db, "owner", None)[0][1] == ["a1"]
    semantic._coverage_cache.clear()
    assert semantic.readiness(db, "owner", paper_ids=["a"])["indexed_blocks"] == 1


def test_query_embedding_starts_before_vectors_load_and_timings_are_logged(db, monkeypatch, caplog):
    import httpx

    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "token")
    add_paper(db, "a", {"a1": "one"}, vectors={"a1": unit(0)})
    order, sent = [], Event()
    original = semantic._matrix

    def request(_path, _body, **_options):
        order.append("embed")
        sent.set()
        return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                "dimension": semantic.DIMENSION, "vectors": [unit(0).tolist()]}

    def matrix(rows):
        assert sent.wait(3)
        order.append("load")
        return original(rows)

    monkeypatch.setattr(semantic, "_request", request)
    monkeypatch.setattr(semantic, "_matrix", matrix)
    ranked, _state = semantic.start_recall(db, "owner", "private question")
    assert ranked() == [("a1", pytest.approx(1))] and order == ["embed", "load"]
    order.clear()
    assert semantic.start_recall(db, "owner", "q", paper_ids=[])[0]() == [] and order == []

    response = httpx.Response(200, headers={"Server-Timing": 'queue;dur=12.5, inference;dur=80.0;desc="cold"'})
    with caplog.at_level("INFO", logger=semantic.__name__):
        semantic._log_timing("embed", {"texts": ["private question"]}, "user:owner", response, 101.25)
    assert caplog.messages == [
        "Library retrieval embed status=200 texts=1 scope=user total=101.2ms queue=12.5ms inference=80.0ms(cold)"]
