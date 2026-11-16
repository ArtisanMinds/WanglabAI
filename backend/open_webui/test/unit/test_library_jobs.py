import asyncio
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from open_webui.utils.library import jobs, model_gateway


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from open_webui.internal import db as internal
    from open_webui.models import library as models
    from open_webui.utils.library import service, storage

    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.sqlite'}", connect_args={"check_same_thread": False})
    for table in (models.LibraryDocument, models.LibraryPaper, models.LibraryBlock,
                  models.LibraryArtifact, models.LibraryJob):
        table.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    @contextmanager
    def get_db():
        with sessions() as session:
            yield session
    monkeypatch.setattr(internal, "get_db", get_db)
    monkeypatch.setattr(service, "get_db", get_db)
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    with get_db() as db:
        db.add(models.LibraryDocument(id="doc", user_id="owner", sha256="hash", storage_key="objects/" + "a" * 32 + ".pdf",
                                     filename="paper.pdf", size=20, page_count=1, parse_version="v1", status="ready", meta={}, created_at=1))
        db.add(models.LibraryPaper(id="paper", user_id="owner", document_id="doc", title="Paper", tags=[], favorite=False,
                                  read_progress={}, metadata_json={}, created_at=1, updated_at=1))
        for index in range(2):
            db.add(models.LibraryBlock(id=f"b{index}", user_id="owner", document_id="doc", page_index=0, block_index=index,
                                      text=f"Paragraph {index}", kind="paragraph", bbox=[0, 0, 1, 1], meta={}, parse_version="v1"))
        db.commit()
    yield SimpleNamespace(db=get_db, models=models, service=service)
    engine.dispose()


def enqueue(store):
    with store.db() as db:
        job = store.service.enqueue_job(db, "owner", "paper", "translate", "text", {"target_language": "zh-CN"})
        db.commit()
        return job.id


def test_completed_job_is_idempotent_and_explicit_retry_reuses_saved_translations(store, monkeypatch):
    calls = []
    async def complete(model, system, prompt):
        calls.append(prompt)
        return {"text": json.dumps({"translation": "译文 " + json.loads(prompt)["paragraph"]}), "usage": {"total_tokens": 10}}
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    job_id = enqueue(store)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, job_id))
    asyncio.run(jobs.run_job(None, user, job_id))
    asyncio.run(jobs.run_job(None, user, enqueue(store)))
    assert len(calls) == 2
    with store.db() as db:
        assert db.query(store.models.LibraryArtifact).count() == 2
        assert db.get(store.models.LibraryJob, job_id).status == "completed"


def test_cancel_during_paid_call_stops_following_calls_and_cannot_publish(store, monkeypatch):
    calls, job_id = [], enqueue(store)
    async def complete(model, system, prompt):
        calls.append(prompt)
        with store.db() as db:
            store.service.cancel_job(db, "owner", job_id)
            db.commit()
        return {"text": '{"translation":"译文"}', "usage": {"total_tokens": 10}}
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    assert len(calls) == 1
    with store.db() as db:
        assert db.get(store.models.LibraryJob, job_id).status == "cancelled"
        assert db.query(store.models.LibraryArtifact).count() == 0


def test_partial_paid_work_survives_failure_and_is_not_charged_again(store, monkeypatch):
    calls = []
    async def complete(model, system, prompt):
        calls.append(json.loads(prompt)["paragraph"])
        if len(calls) == 2:
            raise ValueError("upstream_failed")
        return {"text": '{"translation":"译文"}', "usage": {"total_tokens": 10}}
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    first = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), first))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, first).status == "failed"
        assert db.query(store.models.LibraryArtifact).count() == 1
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), enqueue(store)))
    assert calls == ["Paragraph 0", "Paragraph 1", "Paragraph 1"]


def test_cancel_before_claim_never_constructs_completion_gateway(store, monkeypatch):
    job_id = enqueue(store)
    with store.db() as db:
        store.service.cancel_job(db, "owner", job_id)
        db.commit()
    def unexpected(*args, **kwargs):
        raise AssertionError("No model should be used for a cancelled job")
    monkeypatch.setattr(jobs, "openwebui_complete", unexpected)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))


def test_layout_uses_cpu_source_coordinates_without_a_model_download(tmp_path):
    from open_webui.utils.library import layout
    import pymupdf

    path = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 40), "Synthetic layout evidence")
        pdf.save(path)
    result = asyncio.run(layout.extract_layout_isolated(path))
    assert result["device"] == "cpu" and result["pages"][0]["page_index"] == 0
    assert result["pages"][0]["regions"][0]["bbox"][0] > 0
    assert list(tmp_path.iterdir()) == [path]


def test_local_work_is_cancelled_and_released():
    released = []
    async def run():
        stopped = asyncio.Event()
        async def worker():
            try:
                stopped.set()
                await asyncio.sleep(60)
            finally:
                released.append(True)
        with pytest.raises(jobs.JobStopped):
            await jobs._while_active(worker(), stopped)
    asyncio.run(run())
    assert released == [True]


def test_isolated_pdf_process_finishes_and_returns_source_blocks(tmp_path):
    import pymupdf
    from open_webui.utils.library.parse import parse_pdf_isolated
    from open_webui.utils.library.render import render_isolated

    path = tmp_path / "source.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 80), "Original research paragraph.", fontsize=12)
        pdf.save(path)
    result = asyncio.run(parse_pdf_isolated(path, document_id="doc", user_id="owner"))
    source = result["blocks"][0]
    mono, dual = tmp_path / "mono.pdf", tmp_path / "dual.pdf"
    export = asyncio.run(render_isolated(path, result["blocks"], [{"block_id": source["id"],
        "source": source["text"], "translation": "Translated research."}], mono, dual))
    assert result["status"] == export["status"] == "ready"
    assert len(export["page_map"]) == 1
    assert mono.exists() and dual.exists()


def saved_translations(store):
    with store.db() as db:
        for index in range(2):
            db.add(store.models.LibraryArtifact(id=f"translation{index}", paper_id="paper", user_id="owner",
                document_id="doc", kind="translation", cache_key=f"cache{index}", model_id="text",
                source_version="hash:v1", created_at=index + 1,
                data={"block_id": f"b{index}", "source": f"Paragraph {index}", "translation": "译文",
                      "model_id": "text", "target_language": "zh-CN", "glossary_hash": model_gateway.cache_key({}),
                      "version": model_gateway.TRANSLATION_VERSION}))
        db.commit()
    return {"user_id": "owner", "paper_id": "paper", "options": {
        "translation_artifact_ids": ["translation0", "translation1"]}}, {"id": "doc", "sha256": "hash", "parse_version": "v1"}


@pytest.mark.parametrize("column,value", [("source_version", "old:v0"), ("user_id", "other"),
    ("paper_id", "other"), ("document_id", "other"), ("kind", "graph")])
def test_render_selection_rejects_wrong_source_or_owner(store, column, value):
    job, document = saved_translations(store)
    with store.db() as db:
        setattr(db.get(store.models.LibraryArtifact, "translation1"), column, value)
        db.commit()
    with pytest.raises(ValueError, match="translation_artifact_not_found"):
        jobs._render_inputs(job, document)


@pytest.mark.parametrize("field,value", [("model_id", "wrong-model"), ("target_language", "en"),
    ("glossary_hash", "a" * 64), ("version", "old-prompt"), ("glossary_hash", None)])
def test_render_selection_rejects_mixed_translation_settings(store, field, value):
    job, document = saved_translations(store)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, field: value}
        db.commit()
    with pytest.raises(ValueError, match="translation_settings_mismatch"):
        jobs._render_inputs(job, document)


def test_render_selection_keeps_exact_chosen_version_and_source_attribution(store):
    job, document = saved_translations(store)
    values, layout, identity = jobs._render_inputs(job, document)
    assert len(values) == 2 and layout is None
    assert identity == ("text", "zh-CN", model_gateway.cache_key({}), model_gateway.TRANSLATION_VERSION)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, "block_id": "b0"}
        db.commit()
    with pytest.raises(ValueError, match="duplicate_block_translations"):
        jobs._render_inputs(job, document)


def test_render_cannot_publish_a_snapshot_edited_during_rendering(store):
    job, document = saved_translations(store)
    values, _layout, _identity = jobs._render_inputs(job, document)
    snapshot = {"translation_artifact_ids": job["options"]["translation_artifact_ids"],
                "translation_fingerprint": jobs._translation_fingerprint(values)}
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, "translation": "User correction", "revision": 2, "manually_edited": True}
        db.commit()
    with store.db() as db, pytest.raises(ValueError, match="translation_revision_changed"):
        jobs._save_artifact(job, document, "export-key", "pdf_export", snapshot, progress={})(db, SimpleNamespace())
    with store.db() as db:
        assert db.query(store.models.LibraryArtifact).filter_by(kind="pdf_export").count() == 0


@pytest.mark.parametrize("kind", ["parse", "recognize"])
def test_parser_version_change_preserves_manual_translation_and_source_blocks(store, kind):
    job, document = saved_translations(store)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, "translation": "User correction", "manually_edited": True}
        db.commit()
    if kind == "parse":
        apply = jobs._save_parse(job, document, {"revision_sha256": "hash", "parse_version": "new-parser"})
    else:
        apply = jobs._save_recognition(job, document, [], {
            "recognized_page_indices": [0], "blocks": [], "parse_version": "new-parser"})
    with store.db() as db, pytest.raises(ValueError, match="manual_translation_reparse_requires_review"):
        apply(db, SimpleNamespace())
    with store.db() as db:
        assert db.get(store.models.LibraryDocument, "doc").parse_version == "v1"
        assert db.query(store.models.LibraryBlock).count() == 2
        assert db.get(store.models.LibraryArtifact, "translation1").data["translation"] == "User correction"
