"""SQL-side Library retrieval: cached vector recall, keyword candidate order and graph name matching."""

from contextlib import contextmanager

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from open_webui.models import library as models
from open_webui.utils.library import semantic, service


@pytest.fixture()
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'retrieval.sqlite'}")
    for table in (models.LibraryDocument, models.LibraryPaper, models.LibraryBlock,
                  models.LibraryArtifact, models.LibraryEmbedding, models.LibraryJob):
        table.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(semantic, "_vector_cache", type(semantic._vector_cache)())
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


def test_vector_recall_is_cached_scoped_and_refreshed_when_rows_change(db, monkeypatch):
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "token")
    monkeypatch.setattr(semantic, "_request", lambda *_args, **_kwargs: {
        "model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION, "dimension": semantic.DIMENSION,
        "vectors": [list(unit(0))]})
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
