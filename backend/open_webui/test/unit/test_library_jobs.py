import asyncio
import json
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from open_webui.utils.library import jobs, model_gateway

SUMMARY = ("Stevens 理工学院的 Guoqing Zhang 与 Long Wang 团队在 TRO 提出一种连续体机器人形状估计方法。"
            "该方法用多项式系数描述机器人整段弯曲，以多种复杂度的模型并行计算，再根据末端测量实时加权融合，推断出整条轮廓。"
            "仿真与样机实验结果表明，仅凭单末端测量即可重建连续体机器人整段形状，在不同工况下，精度和稳定性均优于传统常曲率模型。")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from open_webui.internal import db as internal
    from open_webui.models import library as models
    from open_webui.utils.library import service, storage

    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.sqlite'}", connect_args={"check_same_thread": False})
    for table in (models.LibraryDocument, models.LibraryPaper, models.LibraryBlock,
                  models.LibraryArtifact, models.LibraryEmbedding, models.LibraryJob, models.LibraryAnnotation,
                  models.LibrarySetting, models.LibraryGroupShare):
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


@pytest.mark.parametrize("mixed", [False, True])
def test_same_language_translation_is_not_billed_and_mixed_abstract_uses_explicit_block_language(store, monkeypatch, mixed):
    from open_webui.utils.library import groups

    calls = []
    async def complete(model, system, prompt):
        calls.append(json.loads(prompt)["paragraph"])
        return {"text": '{"translation":"这是英文摘要的译文。"}', "usage": {"total_tokens": 10}}
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        paper.metadata_json = {"bib": {"language": "zh"}}
        first = db.get(store.models.LibraryBlock, "b0")
        first.text = "从机器人到微纳机器人：改变的不止是尺寸。"
        second = db.get(store.models.LibraryBlock, "b1")
        second.text = "This is an English abstract." if mixed else "磁吸附爬壁机器人研究进展及其应用探索。"
        if mixed:
            second.meta = {"language": "en"}
        db.commit()
        document = db.get(store.models.LibraryDocument, "doc")
        stage = store.service.guide_translation_stage(db, paper, document, "zh-CN", covered=True)
        assert stage["total_blocks"] == int(mixed)
        assert stage["not_required"] is not mixed and stage["source_language"] == "zh"
        assert stage["missing_block_ids"] == (["b1"] if mixed else [])
        progress = groups.translation_progress(db, "owner", [(paper, document)], target_language="zh-CN", group_id="group")[paper.id]
        assert progress["total"] == int(mixed) and progress["not_required"] is not mixed
    job_id = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    assert calls == (["This is an English abstract."] if mixed else [])
    with store.db() as db:
        task = db.get(store.models.LibraryJob, job_id)
        assert task.status == "completed", task.error
        assert task.result["total"] == int(mixed)
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").count() == int(mixed)
        stage = store.service.guide_translation_stage(db, db.get(store.models.LibraryPaper, "paper"),
            db.get(store.models.LibraryDocument, "doc"), "zh-CN", covered=True)
        assert stage["status"] == "ready" and not stage["missing_block_ids"]
        progress = groups.translation_progress(db, "owner", [(db.get(store.models.LibraryPaper, "paper"),
            db.get(store.models.LibraryDocument, "doc"))], target_language="zh-CN", group_id="group")["paper"]
        assert (progress["completed"], progress["total"]) == (int(mixed), int(mixed))


@pytest.mark.parametrize("saved_bib,incoming,expected", [
    ({"title": "Original title"}, "report", "report"),
    ({"title": "Original title", "article_type": "review"}, "report", "review"),
    ({"title": "Original title", "article_type": "comment", "edited": ["article_type"]}, "report", "comment"),
    ({"title": "Original title", "edited": ["article_type"]}, "report", None),
    ({"title": "Original title"}, None, None),
])
def test_same_source_guide_cache_fills_only_missing_article_type(store, saved_bib, incoming, expected):
    from open_webui.utils.library import groups, metadata

    saved = {"bib": saved_bib, "guide": [{"title": "Summary", "content": "Existing guide"}],
             "graph": {"entities": [], "relations": []}}
    with store.db() as db:
        db.add(store.models.LibraryArtifact(id="cached-guide", user_id="owner", paper_id="paper", document_id="doc",
            kind="guide_paper", cache_key="cached-guide", source_version="hash:v1", model_id="model", data=saved,
            created_at=1))
        db.commit()
        document = store.service.record_dict(db.get(store.models.LibraryDocument, "doc"))
        job = {"user_id": "owner", "paper_id": "paper", "model_id": "model"}
        update = {**saved, "bib": {"title": "New model title", "article_type": incoming}}
        jobs._save_artifact(job, document, "cached-guide", "guide_paper", update, progress=None)(db, SimpleNamespace())
        db.commit()
    with store.db() as db:
        cached = db.get(store.models.LibraryArtifact, "cached-guide")
        assert cached.data["bib"].get("article_type") == expected
        assert cached.data["bib"]["title"] == "Original title"
        assert cached.data["guide"] == saved["guide"] and cached.data["graph"] == saved["graph"]
        assert groups.shared_bib_fields(cached.data["bib"]).get("article_type") == expected
        manual = {"article_type": "research", "edited": ["article_type"]}
        assert metadata.merge(manual, cached.data["bib"], source="ai")["article_type"] == "research"
        assert "article_type" not in metadata.merge({"edited": ["article_type"]}, cached.data["bib"], source="ai")


def test_completed_guide_retry_only_queues_missing_translation_blocks(store):
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        original = store.service.enqueue_job(db, "owner", paper.id, "guide", "model", {"target_language": "zh-CN"},
                                             guide_cache_effort="low")
        original.status = "completed"
        original.result = {"recognition_complete": True, "source_version": "hash:v1"}
        paper.metadata_json = {"guide": {"job_id": original.id}}
        db.add(store.models.LibraryArtifact(id="known", user_id="owner", paper_id=paper.id, document_id="doc",
            kind="translation", cache_key="known", source_version="hash:v1", created_at=1,
            data={"block_id": "b0", "source": "Paragraph 0", "translation": "译文", "target_language": "zh-CN"}))
        db.flush()
        retried, created = store.service.retry_guide_job(db, "owner", original.id)
        assert created and retried.kind == "translate" and retried.options["block_ids"] == ["b1"]
        assert retried.options["rerecognize_source"] is True
        assert retried.options["_guide_cache_effort"] == "low"
        duplicate, created = store.service.retry_guide_job(db, "owner", original.id)
        assert not created and duplicate.id == retried.id


@pytest.mark.parametrize("error,current_source,kind", [
    ("translation_source_unconfirmed", True, "guide"),
    ("translation_citations_changed", True, "guide"),
    ("translation_formula_changed", True, "guide"),
    ("translation_source_unconfirmed", False, "translate"),
    ("invalid_model_result", True, "translate"),
])
def test_translation_retry_rereads_failed_source_pages_without_repeating_text_recovery(store, error, current_source, kind):
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        db.get(store.models.LibraryDocument, "doc").page_count = 2
        db.get(store.models.LibraryBlock, "b1").page_index = 1
        original = store.service.enqueue_job(db, "owner", paper.id, "guide", "model",
            {"target_language": "zh-CN", "instructions": "Keep technical names", "glossary": {"robot": "机器人"}},
            guide_cache_effort="low", reasoning_effort="medium")
        original.status = "completed"
        original.result = {"recognition_complete": True, "source_version": "hash:v1"}
        paper.metadata_json = {"guide": {"job_id": original.id}}
        db.add(store.models.LibraryArtifact(id="known", user_id="owner", paper_id=paper.id, document_id="doc",
            kind="translation", cache_key="known", source_version="hash:v1", created_at=1,
            data={"block_id": "b0", "source": "Paragraph 0", "translation": "译文", "target_language": "zh-CN"}))
        db.flush()
        failed, _ = store.service.retry_guide_job(db, "owner", original.id)
        failed.status = "failed"
        failed.result = {"failed_blocks": [{"block_id": "b1", "page_index": 1, "error": error},
            {"block_id": "b0", "page_index": 0, "error": error}]}
        if not current_source:
            failed.options = {**failed.options, "_parse_version": "old"}
        db.flush()
        retried, created = store.service.retry_guide_job(db, "owner", original.id)
        assert created and retried.kind == kind and retried.model_id == original.model_id
        if kind == "guide":
            assert retried.options["page_indices"] == [1]
            assert "block_ids" not in retried.options
            assert retried.idempotency_key == store.service.GUIDE_RETRY_KEY + original.id
        else:
            assert retried.options["block_ids"] == ["b1"]
        assert retried.options["rerecognize_source"] is True
        assert retried.options["_guide_cache_effort"] == "low"
        assert retried.options["_reasoning_effort"] == "medium"
        assert "_payer_id" not in retried.options
        assert retried.options["glossary"] == {"robot": "机器人"}
        duplicate, created = store.service.retry_guide_job(db, "owner", original.id)
        assert not created and duplicate.id == retried.id


def test_completed_guide_missing_translation_keeps_resolved_share_payer(store, monkeypatch):
    from open_webui.utils.library import funding

    assignment = {"payer_id": "pi", "group_id": "lab"}
    monkeypatch.setattr(funding, "shared_guide_assignment", lambda *args: assignment)
    checked = []
    monkeypatch.setattr(store.service, "require_guide_retry_payer", lambda db, paper, doc, options: checked.append(options))
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        original = store.service.enqueue_job(db, "owner", paper.id, "guide", "model", {"target_language": "zh-CN"})
        original.status = "completed"
        original.result = {"recognition_complete": True, "source_version": "hash:v1"}
        paper.metadata_json = {"guide": {"job_id": original.id}}
        retried, created = store.service.retry_guide_job(db, "owner", original.id)
        assert created and retried.kind == "translate"
        assert retried.options["_payer_id"] == checked[0]["_payer_id"] == "pi"
        assert retried.options["_guide_group_id"] == checked[0]["_guide_group_id"] == "lab"
        assert "_payer_id" not in original.options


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


def test_translation_citation_mismatch_saves_other_passages_and_retries_only_the_failure(store, monkeypatch):
    from open_webui.utils.library import citation_style

    with store.db() as db:
        db.get(store.models.LibraryBlock, "b0").text = "Previous work [12] supports this."
        db.get(store.models.LibraryBlock, "b1").text = "Other research [13] agrees."
        db.commit()
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    calls = []

    async def complete(model, system, prompt):
        source = json.loads(prompt)["paragraph"]
        calls.append(source)
        if "[12]" in source:
            translation = "既有研究［12］支持这一结果。"
        else:
            translation = "其他研究［99］结果一致。" if len(calls) == 2 else "其他研究［13］结果一致。"
        return {"text": json.dumps({"translation": translation})}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    user = SimpleNamespace(id="owner")
    first = enqueue(store)
    asyncio.run(jobs.run_job(None, user, first))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, first)
        assert job.status == "failed"
        assert job.result["failed_blocks"] == [{"block_id": "b1", "page_index": 0, "error": "translation_citations_changed"}]
        assert [row.data["block_id"] for row in db.query(store.models.LibraryArtifact)] == ["b0"]

    retry = enqueue(store)
    asyncio.run(jobs.run_job(None, user, retry))
    assert calls == ["Previous work [12] supports this.", "Other research [13] agrees.", "Other research [13] agrees."]
    with store.db() as db:
        assert db.get(store.models.LibraryJob, retry).status == "completed"
        assert {row.data["block_id"] for row in db.query(store.models.LibraryArtifact)} == {"b0", "b1"}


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


@pytest.mark.parametrize("value", ["en", None, ""])
def test_render_selection_rejects_mixed_target_languages(store, value):
    job, document = saved_translations(store)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, "target_language": value}
        db.commit()
    with pytest.raises(ValueError, match="translation_settings_mismatch"):
        jobs._render_inputs(job, document)


@pytest.mark.parametrize("field,value", [("model_id", "previous-model"),
    ("glossary_hash", "a" * 64), ("version", "old-prompt"), ("glossary_hash", None)])
def test_render_selection_reuses_readable_saved_translations_across_settings(store, field, value):
    job, document = saved_translations(store)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, field: value, "manually_edited": True}
        if field == "model_id":
            row.model_id = value
        db.commit()
    values, _, identity = jobs._render_inputs(job, document)
    assert len(values) == 2 and values[1]["translation"] == "译文"
    assert identity[1] == "zh-CN"
    assert identity[{"model_id": 0, "glossary_hash": 2, "version": 3}[field]] is None


@pytest.mark.parametrize("changes", [{"source": "Unrelated source"}, {"translation_stale": True}, {"translation": "\n\t"}])
def test_render_selection_rejects_unreadable_translations(store, changes):
    job, document = saved_translations(store)
    with store.db() as db:
        row = db.get(store.models.LibraryArtifact, "translation1")
        row.data = {**row.data, **changes}
        db.commit()
    with pytest.raises(ValueError, match="translation_source_mismatch"):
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


def edited_translations(store):
    job, document = saved_translations(store)
    with store.db() as db:
        for index in range(2):
            row = db.get(store.models.LibraryArtifact, f"translation{index}")
            row.data = {**row.data, "page_index": 0, "translation": f"My correction {index}",
                        "manually_edited": True, "updated_at": 50 + index}
        db.commit()
    return {**job, "id": "reparse"}, document


def reparsed(texts):
    blocks = [{"id": f"new{index}", "document_id": "doc", "user_id": "owner", "page_index": 0, "block_index": index,
               "text": text, "kind": "paragraph", "bbox": [0, index / 10, 1, index / 10 + .05], "meta": {},
               "parse_version": "new-parser"} for index, text in enumerate(texts)]
    return {"revision_sha256": "hash", "parse_version": "new-parser", "blocks": blocks, "page_count": 1,
            "status": "ready", "metadata": {}, "pages": [{"page_index": 0}], "outline": []}


def manual_translations(store, version):
    with store.db() as db:
        return {row.data["block_id"]: row.data["translation"] for row in db.query(store.models.LibraryArtifact).filter_by(
            kind="translation", source_version=version) if row.data.get("manually_edited")}


def test_reparse_carries_edited_translations_of_unchanged_paragraphs(store):
    job, document = edited_translations(store)
    # Paragraph 0 keeps its place; Paragraph 1 moves below a newly split paragraph.
    with store.db() as db:
        jobs._save_parse(job, document, reparsed(["Paragraph 0", "Inserted", "Paragraph 1"]))(db, SimpleNamespace())
        db.commit()
    assert manual_translations(store, "hash:new-parser") == {"new0": "My correction 0", "new2": "My correction 1"}
    with store.db() as db:
        assert db.get(store.models.LibraryDocument, "doc").parse_version == "new-parser"
        assert "orphaned_corrections" not in db.get(store.models.LibraryPaper, "paper").metadata_json


def test_reparse_keeps_edited_translations_of_changed_paragraphs_on_the_paper(store):
    job, document = edited_translations(store)
    with store.db() as db:
        jobs._save_parse(job, document, reparsed(["Paragraph 0", "Paragraph 1, extracted differently"]))(
            db, SimpleNamespace())
        db.commit()
    assert manual_translations(store, "hash:new-parser") == {"new0": "My correction 0"}
    with store.db() as db:
        orphaned = db.get(store.models.LibraryPaper, "paper").metadata_json["orphaned_corrections"]
    assert orphaned == [{"page_index": 0, "source": "Paragraph 1", "translation": "My correction 1", "edited_at": 51}]

    # Recognition follows the same rule; a repeated correction is listed once.
    with store.db() as db:
        document = store.service.record_dict(db.get(store.models.LibraryDocument, "doc"))
        blocks = [store.service.record_dict(row) for row in db.query(store.models.LibraryBlock).filter_by(
            parse_version="new-parser")]
    recognized = {"parse_version": "vision", "recognized_page_indices": [0], "pages": [], "blocks": [
        {**block, "text": block["text"] + " (recognized)"} for block in blocks]}
    with store.db() as db:
        jobs._save_recognition(job, document, blocks, recognized)(db, SimpleNamespace())
        db.commit()
    with store.db() as db:
        orphaned = db.get(store.models.LibraryPaper, "paper").metadata_json["orphaned_corrections"]
    assert [item["translation"] for item in orphaned] == ["My correction 1", "My correction 0"]


def test_one_invalid_table_does_not_hide_later_translations_and_retry_reuses_successes(store, monkeypatch):
    with store.db() as db:
        first = db.get(store.models.LibraryBlock, 'b0')
        first.kind = 'table'
        first.text = '| Name | Count |\n| --- | --- |\n| Sample | 18 |'
        db.commit()
    attempts = []
    async def complete(model, system, prompt):
        payload = json.loads(prompt)
        attempts.append('cells' if 'cells' in payload else payload['paragraph'])
        if 'cells' in payload and len(attempts) == 1:
            return {'text': '{"cells":{}}'}
        return {'text': json.dumps({'cells': payload['cells']} if 'cells' in payload else {'translation': '译文'}), 'usage': {'total_tokens': 10}}
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    first = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), first))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, first)
        assert job.status == 'failed' and job.error == 'translation_incomplete'
        assert job.result['completed'] == 1 and job.result['failed_blocks'][0]['block_id'] == 'b0'
        assert db.query(store.models.LibraryArtifact).count() == 1
    retry = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), retry))
    assert attempts == ['cells', 'Paragraph 1', 'cells']
    with store.db() as db:
        assert db.get(store.models.LibraryJob, retry).status == 'completed'
        assert db.query(store.models.LibraryArtifact).count() == 2


def test_long_translation_retries_only_the_unfinished_block(store, monkeypatch):
    from open_webui.utils.library import model_gateway

    sentence = "Each observation preserves its final qualification and the reported measurement."
    source = " ".join([sentence] * 250)
    with store.db() as db:
        db.get(store.models.LibraryBlock, "b0").text = source
        db.commit()
    attempts = []

    async def complete(_model, _system, prompt):
        part = json.loads(prompt)["paragraph"]
        attempts.append(part)
        if part != "Paragraph 1" and not finish_long:
            raise model_gateway.OutputTruncated()
        return {"text": json.dumps({"translation": part.replace("Each observation", "每项观测")}), "usage": {}}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    finish_long = False
    first = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), first))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, first)
        assert job.status == "failed" and job.result["failed_blocks"][0]["error"] == "model_output_truncated"
        [saved] = db.query(store.models.LibraryArtifact).all()
        assert saved.data["block_id"] == "b1"

    finish_long = True
    second = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), second))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, second).status == "completed"
        translations = {item.data["block_id"]: item.data["translation"] for item in db.query(store.models.LibraryArtifact)}
    assert attempts.count("Paragraph 1") == 1
    assert translations["b0"] == source.replace("Each observation", "每项观测")


def test_parse_results_drop_nul_characters_rejected_by_postgres():
    from open_webui.utils.library.jobs import _without_nul

    assert _without_nul({"text": "Micro\x00robot", "meta": {"spans": ["a\x00", 1]}}) == {
        "text": "Microrobot", "meta": {"spans": ["a", 1]}}


def test_ai_guide_reads_pages_in_parallel_merges_translations_and_reuses_identical_pdfs(store, monkeypatch):
    from open_webui.utils.library import guide, metadata

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.page_count = 2
        document.meta = {"pages": [{"page_index": i, "width": 612, "height": 792} for i in range(2)]}
        db.commit()
    reads, paper_calls, calibrated = [], [], []
    correspondence = {"kind": "metadata", "text": "Corresponding author: Long Wang.", "translation": "",
                      "bbox": [.06, .85, .48, .9], "role": "metadata", "metadata_type": "correspondence"}
    correspondence_id = guide._anchor_regions([correspondence], 0)[0]["region_id"]

    async def read_page(path, page, *, model_id, system, complete, columns=False, context="", **_steps):
        reads.append(page["page_index"])
        assert "two-column layout" in system and "zh-CN" in system
        return {"regions": [{"kind": "heading", "text": f"Title {page['page_index']}", "translation": f"标题 {page['page_index']}",
                             "bbox": [0.1, 0.1, 0.9, 0.2]},
                            {"kind": "formula", "text": "x = y", "translation": "x = y", "bbox": [0.1, 0.3, 0.9, 0.4]},
                            dict(correspondence)],
                "cost": 0.01, "tokens": 100, "status": "ready"}

    async def complete(model, system, prompt, images=None):
        paper_calls.append(model)
        assert "[Page 1]" in prompt and "summary" in system
        return {"text": json.dumps({"title": "Shape estimation", "venue_short": "TRO", "summary": SUMMARY,
            "authors": [{"name": "Guoqing Zhang", "affiliation": ["Stevens"], "co_first": False, "corresponding": False},
                        {"name": "Long Wang", "affiliation": ["Stevens"], "corresponding": True,
                         "evidence": [{"page_index": 0, "region_id": correspondence_id,
                                       "text": "Corresponding author: Long Wang.", "role": "corresponding"}]}],
            "keywords": [{"source": "continuum robots", "translation": "连续体机器人"}],
            "guide": [{"title": title, "content": f"{title}的说明 (第 1 页)"} for title in guide.GUIDE_TITLES]}),
            "usage": {"total_cost": 0.02, "prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(metadata, "lookup", lambda *args, **kwargs: None)
    with store.db() as db:
        job = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"target_language": "zh-CN"})
        db.commit()
        job_id = job.id
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, job_id)
        assert job.status == "completed", job.error
        assert job.result["pages"] == 2 and job.result["cost"] == 0.04 and sorted(reads) == [0, 1]
        document = db.get(store.models.LibraryDocument, "doc")
        blocks = db.query(store.models.LibraryBlock).filter_by(parse_version=document.parse_version).all()
        assert sorted(block.text for block in blocks) == ["Title 0", "Title 1", "x = y", "x = y"]
        translations = db.query(store.models.LibraryArtifact).filter_by(kind="translation").all()
        assert sorted(item.data["translation"] for item in translations) == ["x = y", "x = y", "标题 0", "标题 1"]
        assert all(item.source_version == f"hash:{document.parse_version}" for item in translations)
        paper = db.get(store.models.LibraryPaper, "paper")
        bib = paper.metadata_json["bib"]
        assert paper.title == "Paper" and bib["authors"][1]["corresponding"] is True
        assert bib["keywords_translation"] == ["连续体机器人"]
        assert [section["title"] for section in paper.metadata_json["guide"]["sections"]] == list(guide.GUIDE_TITLES)
        assert db.query(store.models.LibraryJob).filter_by(kind="index", model_id="vision").count() == 0
        assert db.query(store.models.LibraryArtifact).filter_by(kind="graph").count() == 1

    # Legacy cached pages can repair coordinates without paying for a new paper record.
    def calibrate(path, page, regions):
        calibrated.append(page["page_index"])
        return [{**region, "bbox": [.05, .05, .45, .15], "bbox_source": "text_layer"} for region in regions]

    monkeypatch.setattr(guide, "calibrate_page_regions", calibrate)
    # Another library with the same PDF bytes reuses finished pages without model calls.
    with store.db() as db:
        for artifact in db.query(store.models.LibraryArtifact).filter_by(kind="guide_page"):
            artifact.data = {key: value for key, value in artifact.data.items() if key != "recognition_key"}
        db.add(store.models.LibraryDocument(id="doc2", user_id="other", sha256="hash", storage_key="objects/" + "b" * 32 + ".pdf",
            filename="copy.pdf", size=20, page_count=2, parse_version="v1", status="ready",
            meta={"pages": [{"page_index": i, "width": 612, "height": 792} for i in range(2)]}, created_at=1))
        db.add(store.models.LibraryPaper(id="paper2", user_id="other", document_id="doc2", title="copy", tags=[], favorite=False,
            read_progress={}, metadata_json={}, created_at=1, updated_at=1))
        db.add(store.models.LibraryBlock(id="c0", user_id="other", document_id="doc2", page_index=0, block_index=0,
            text="old", kind="paragraph", bbox=[0, 0, 1, 1], meta={}, parse_version="v1"))
        job = store.service.enqueue_job(db, "other", "paper2", "guide", "vision", {"target_language": "zh-CN"})
        db.commit()
        other_id = job.id
    reads.clear()
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="other"), other_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, other_id)
        assert job.status == "completed" and reads == [] and job.result["reused_pages"] == 2 and job.result["cost"] == 0
        assert paper_calls == ["vision"] and sorted(calibrated) == [0, 1]
        repaired = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page", user_id="other").all()
        assert all(item.data["recognition_key"] and item.data["regions"][0]["bbox_source"] == "text_layer" for item in repaired)
        assert "group" not in json.dumps(job.result) and db.get(store.models.LibraryPaper, "paper2").metadata_json["bib"]["title"]


def test_chinese_guide_still_saves_source_guide_and_graph_and_queues_embeddings(store, monkeypatch):
    from open_webui.utils.library import guide, metadata

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.meta = {"pages": [{"page_index": 0, "width": 612, "height": 792}]}
        db.commit()

    async def read_page(path, page, **kwargs):
        assert kwargs["target_language"] == "zh-CN"
        return {"regions": guide.page_regions({"regions": [
            {"kind": "heading", "language": "zh", "text": "磁吸附爬壁机器人研究进展", "translation": "", "bbox": [50, 50, 950, 150]},
            {"kind": "paragraph", "language": "zh", "text": "本文总结磁吸附爬壁机器人的运动控制与应用。", "translation": "", "bbox": [50, 200, 950, 500]},
        ]}, [0, 0, 1, 1], require_translation=True), "cost": .01, "status": "ready"}

    async def complete(model, system, prompt, images=None):
        return {"text": json.dumps({"title": "磁吸附爬壁机器人研究进展", "language": "zh", "article_type": "review",
            "summary": SUMMARY, "guide": [{"title": title, "content": f"{title}的说明（第1页）"} for title in guide.GUIDE_TITLES]}),
            "usage": {"total_cost": .02}}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(metadata, "lookup", lambda *args, **kwargs: None)
    with store.db() as db:
        job = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"target_language": "zh-CN"})
        db.commit()
        job_id = job.id
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, job_id)
        assert job.status == "completed", job.error
        stage = job.result["pipeline"]["translations"]
        assert stage["status"] == "ready" and stage["not_required"] and stage["total_blocks"] == 0
        assert stage["source_language"] == "zh"
        document = db.get(store.models.LibraryDocument, "doc")
        blocks = db.query(store.models.LibraryBlock).filter_by(parse_version=document.parse_version).all()
        assert len(blocks) == 2 and all(block.meta["language"] == "zh" for block in blocks)
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").count() == 0
        assert db.query(store.models.LibraryArtifact).filter_by(kind="graph").count() == 1
        assert db.query(store.models.LibraryJob).filter_by(kind="embed", status="queued").count() == 1
        assert len(db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]["sections"]) == 6


@pytest.mark.parametrize("fill_second", [True, False])
def test_group_guide_completes_missing_categories_once_without_rewriting_guide(store, monkeypatch, fill_second):
    from open_webui.utils.library import groups, guide

    calls = []
    pages = {0: {"regions": [{"kind": "paragraph", "text": "DNA polycubes self-assemble through inverse design.",
              "translation": "DNA多立方体通过逆向设计进行自组装。", "bbox": [.1, .1, .9, .3]}], "cost": 0, "status": "ready"}}
    anchor = guide._anchor_regions(pages[0]["regions"], 0)[0]
    sections = [{"title": title, "content": f"{title}内容（第1页）"} for title in guide.GUIDE_TITLES]
    def evidence(label):
        return {"label": label, "page_index": 0, "region_id": anchor["region_id"], "text": anchor["text"]}
    async def read_page(path, page, **kwargs):
        return pages[0]
    async def complete(model, system, prompt, **kwargs):
        if 'Complete the existing reading guide' in system:
            calls.append("repair")
            request = json.loads(prompt.split("\n\n", 1)[0])
            assert request["missing_categories"] == 1 and request["categories"] == ["DNA自组装"]
            labels = ["DNA自组装", "逆向设计"] if fill_second else ["DNA自组装"]
            return {"text": json.dumps({"guide": [], "categories": labels,
                    "category_evidence": [evidence(label) for label in labels]}), "usage": {"total_cost": .01}}
        calls.append("paper")
        return {"text": json.dumps({"title": "DNA polycubes", "summary": SUMMARY, "guide": sections,
                "categories": ["DNA自组装"], "category_evidence": [evidence("DNA自组装")]}), "usage": {"total_cost": .02}}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(groups, "require_member", lambda *args, **kwargs: None)
    monkeypatch.setattr(groups, "guide_vocabulary", lambda *args, **kwargs: [])
    monkeypatch.setattr(groups, "normalize_guide_categories", lambda db, paper, candidates, **kwargs: candidates)
    monkeypatch.setattr(groups, "_lock_group", lambda *args: None)
    monkeypatch.setattr(groups, "publish_finished_guide", lambda *args: None)
    with store.db() as db:
        db.get(store.models.LibraryDocument, "doc").meta = {"pages": [{"page_index": 0, "width": 612, "height": 792}]}
        db.commit()
    for _ in range(2):
        with store.db() as db:
            task = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"target_language": "zh-CN"}, guide_group_id="lab")
            db.commit()
            identity = task.id
        asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), identity))
        with store.db() as db:
            task = db.get(store.models.LibraryJob, identity)
            assert task.status == "completed", task.error
            record = db.get(store.models.LibraryPaper, "paper").metadata_json
            assert len(record["bib"]["categories"]) == (2 if fill_second else 1)
            assert record["guide"]["sections"] == sections
            assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_repair").count() == 1
    assert calls == ["paper", "repair"]


def test_guide_group_vocabulary_changes_only_whole_paper_synthesis(store, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import groups, guide

    vocabulary = ["超声成像"]
    page_reads, calls = [], []

    def normal_categories(db, paper, candidates, *, verified_labels):
        assert candidates == ["超声导航"]
        return list(vocabulary)

    async def read_page(path, page, **kwargs):
        page_reads.append(page["page_index"])
        return {"regions": [{"kind": "paragraph", "text": "Ultrasound navigation",
                             "translation": "Ultrasound navigation", "bbox": [.1, .1, .9, .2]}],
                "cost": .01, "tokens": 10, "status": "ready"}

    async def complete(model, system, prompt):
        assert "is in English" in system
        calls.append(system.rsplit("Controlled vocabulary for categories: ", 1)[1])
        return {"text": json.dumps({"title": "Paper", "summary": "Ultrasound navigation.",
            "categories": ["超声导航"], "keywords_zh": ["超声图像引导的自主导航"],
            "guide": [{"title": title, "content": f"{title} details (p. 1)"} for title in
                      ("Conclusion", "Problem", "Method", "Results", "Contribution", "Limitations")]}),
            "usage": {"total_cost": .02}}

    monkeypatch.setattr(groups, "guide_vocabulary", lambda db, paper: list(vocabulary))
    monkeypatch.setattr(groups, "normalize_guide_categories", normal_categories)
    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    with store.db() as db:
        db.get(store.models.LibraryPaper, "paper").tags = ["手填标签"]
        db.get(store.models.LibraryDocument, "doc").meta = {"pages": [{"page_index": 0, "width": 612, "height": 792}]}
        db.commit()

    def run_guide():
        with store.db() as db:
            job = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"target_language": "en"})
            db.commit()
        asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job.id))
        with store.db() as db:
            result = db.get(store.models.LibraryJob, job.id)
            assert result.status == "completed", result.error
            return result.result["cost"]

    assert run_guide() == .03
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        doc = db.get(store.models.LibraryDocument, "doc")
        terms = {"glossary": {}, "instructions": ""}
        estimate = library_metadata._estimate(db, paper, doc, "vision", "en", terms=terms)
        assert estimate["total"] == 0 and estimate["reusable"] == 1
        vocabulary[:] = ["超声导航"]
        estimate = library_metadata._estimate(db, paper, doc, "vision", "en", terms=terms)
        assert estimate["total"] > 0 and estimate["reusable"] == 1

    assert run_guide() == .02
    assert run_guide() == 0
    assert page_reads == [0]
    assert calls == ['["超声成像"]', '["超声导航"]']
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        assert paper.tags == ["手填标签"]
        assert store.service.paper_tags(paper) == ["手填标签", "超声导航"]
        assert paper.metadata_json["bib"]["keywords_zh"] == ["超声图像引导的自主导航"]
        assert {tuple(artifact.data["bib"]["categories"]) for artifact in db.query(store.models.LibraryArtifact).filter_by(
            kind="guide_paper")} == {("超声导航",)}


def test_ai_guide_serial_mode_passes_previous_page_end_and_single_page_keeps_record(store, monkeypatch):
    from open_webui.utils.library import guide

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.page_count = 2
        document.meta = {"pages": [{"page_index": i, "width": 612, "height": 792} for i in range(2)]}
        db.commit()
    contexts = []

    async def read_page(path, page, *, model_id, system, complete, columns=False, context="", **_steps):
        contexts.append((page["page_index"], context))
        return {"regions": [{"kind": "paragraph", "text": f"End of page {page['page_index']}", "translation": "译",
                             "bbox": [0, 0, 1, 1]}], "cost": 0, "tokens": 0, "status": "ready"}

    async def complete(*args, **kwargs):
        return {"text": json.dumps({"title": "Paper", "summary": SUMMARY, "guide": []}), "usage": {}}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    with store.db() as db:
        serial = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"mode": "serial"})
        db.commit()
        serial_id = serial.id
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), serial_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, serial_id)
        assert job.status == "completed", job.error
        assert contexts == [(0, ""), (1, "End of page 0")]
        guide_meta = db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]
        assert guide_meta["mode"] == "serial" and guide_meta["pages"] == [0, 1]

    # Retranslating one page keeps the paper record and skips the paper call.
    async def no_paper(*args, **kwargs):
        raise AssertionError("a single page does not rewrite the paper record")

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: no_paper)
    with store.db() as db:
        single = store.service.enqueue_job(db, "owner", "paper", "guide", "vision2", {"page_indices": [1]})
        db.commit()
        single_id = single.id
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), single_id))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, single_id).status == "completed"


def test_reference_abstract_lookup_runs_beside_the_paper_summary(store, monkeypatch):
    from open_webui.utils.library import guide, references

    task_id = _guide_task(store, pages=1)
    order, summary_started = [], asyncio.Event()

    async def read_page(path, page, **kwargs):
        return {"regions": [*_guide_page(0)["regions"], {"kind": "reference", "label": "[1]", "text": "A. Example, Study (2010).",
                "translation": "", "bbox": [.1, .8, .9, .9]}], "cost": .01, "tokens": 10, "status": "ready"}

    async def complete(model, system, prompt, images=None):
        order.append("summary")
        summary_started.set()
        return _paper_response()

    async def slow_index(items):
        # Public indexes answer after the summary has started; the pages are already saved.
        await asyncio.wait_for(summary_started.wait(), 5)
        order.append("abstracts")
        return [{**item, "abstract": "Indexed abstract.", "abstract_checked_at": 1} for item in items]

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(references, "with_abstracts", slow_index)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        assert job.status == "completed", job.error
        assert order[:2] == ["summary", "abstracts"] and "references" not in job.result["timing"]
        cited = db.query(store.models.LibraryArtifact).filter_by(kind="references").one().data["items"]
        assert [item["abstract"] for item in cited] == ["Indexed abstract."]
        state = db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]
        assert state["pipeline"]["references"]["abstracts"] == 1 == job.result["pipeline"]["references"]["abstracts"]


def test_single_page_guides_save_merge_and_replace_only_finished_page_lists(store, monkeypatch):
    from open_webui.utils.library import guide, references

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.page_count = 3
        document.meta = {"pages": [{"page_index": index, "width": 612, "height": 792} for index in range(3)]}
        # Same-paper IDs cannot let stale revisions or another owner's lists leak into this one.
        for identity, owner, version in (("foreign", "other", "hash:v1"), ("stale", "owner", "hash:v0")):
            for kind in ("materials", "references"):
                db.add(store.models.LibraryArtifact(id=f"{identity}-{kind}", user_id=owner, paper_id="paper",
                    document_id="doc", kind=kind, cache_key=f"{identity}-{kind}", source_version=version,
                    data={"items": [{"page_index": 1, "text": identity}]}, created_at=9999999999))
        db.commit()

    reads = []

    async def read_page(path, page, *, model_id, **kwargs):
        index = page["page_index"]
        reads.append((index, model_id))
        regions = [{"kind": "paragraph", "text": f"Body of page {index}", "translation": f"正文{index}", "bbox": [0, 0, 1, .2]}]
        count = 2 if model_id == "vision-first" else 1
        for position in range(count):
            regions.append({"kind": "formula", "text": f"x_{index}_{position} = y", "translation": f"x_{index}_{position} = y",
                            "bbox": [0, .2 + position * .1, 1, .3 + position * .1], "material": True,
                            "label": f"Equation {index}-{position}-{model_id}"})
        if model_id != "vision-replace":
            regions.append({"kind": "reference", "text": f"Synthetic reference {index}", "translation": "",
                            "bbox": [0, .8, 1, .9], "label": f"[{index + 1}]"})
        return {"regions": regions, "cost": 0, "tokens": 0, "status": "ready"}

    async def no_model(*args, **kwargs):
        raise AssertionError("A partial guide must not start a paper or graph model call")

    async def local_references(items):
        return items

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: no_model)
    monkeypatch.setattr(references, "with_abstracts", local_references)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)

    def run(page, model):
        with store.db() as db:
            task = store.service.enqueue_job(db, "owner", "paper", "guide", model, {"page_indices": [page]})
            db.commit()
            task_id = task.id
        asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
        with store.db() as db:
            saved = db.get(store.models.LibraryJob, task_id)
            assert saved.status == "completed", saved.error
            document = db.get(store.models.LibraryDocument, "doc")
            version = f"hash:{document.parse_version}"
            lists = {row.kind: row.data["items"] for row in db.query(store.models.LibraryArtifact).filter_by(
                user_id="owner", paper_id="paper", document_id="doc", source_version=version).filter(
                    store.models.LibraryArtifact.kind.in_(("materials", "references")))}
            translations = [row.data for row in db.query(store.models.LibraryArtifact).filter_by(
                user_id="owner", paper_id="paper", kind="translation", source_version=version)]
            return lists, translations, saved.result

    first, _, result = run(0, "vision-first")
    assert result["materials"] == 2 and len(first["materials"]) == 2
    assert [item["page_index"] for item in first["references"]] == [0]
    second, translations, _ = run(2, "vision-next")
    assert [item["page_index"] for item in second["materials"]] == [0, 0, 2]
    assert [item["index"] for item in second["materials"]] == [0, 1, 2]
    assert [item["page_index"] for item in second["references"]] == [0, 2]
    assert any(item["page_index"] == 0 and item["translation"] == "正文0" for item in translations)
    final, _, _ = run(0, "vision-replace")
    assert [item["page_index"] for item in final["materials"]] == [0, 2]
    assert [item["index"] for item in final["materials"]] == [0, 1]
    assert "vision-replace" in final["materials"][0]["label"]
    assert [item["page_index"] for item in final["references"]] == [2]
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        translation = db.query(store.models.LibraryArtifact).filter_by(user_id="owner", paper_id="paper",
            source_version=f"hash:{document.parse_version}", kind="translation", model_id="vision-replace").filter(
                store.models.LibraryArtifact.data["source"].as_string() == "Body of page 0").one()
        translation.cache_key = "manual-retained"
        translation.data = {**translation.data, "translation": "My correction", "manually_edited": True}
        db.commit()
    _, translations, _ = run(0, "vision-replace")
    assert [item["translation"] for item in translations
            if item["source"] == "Body of page 0" and item["model_id"] == "vision-replace"] == ["My correction"]
    assert reads == [(0, "vision-first"), (2, "vision-next"), (0, "vision-replace")]


def test_recognition_reuses_only_unchanged_owned_source_caches_and_keeps_newer_corrections(store, monkeypatch):
    from open_webui.utils.library import graph_index, semantic

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.page_count = 3
        document.meta = {"pages": [{"page_index": index, "width": 612, "height": 792} for index in range(3)]}
        db.get(store.models.LibraryBlock, "b0").text = "Method uses Dataset"
        for identity, page, text in (("changed", 1, "Original changed paragraph"), ("moved", 2, "Moved paragraph")):
            db.add(store.models.LibraryBlock(id=identity, user_id="owner", document_id="doc", page_index=page,
                block_index=0, text=text, kind="paragraph", bbox=[0, 0, 1, 1], meta={}, parse_version="v1"))
        db.flush()
        blocks = [store.service.record_dict(row) for row in db.query(store.models.LibraryBlock).order_by(
            store.models.LibraryBlock.page_index, store.models.LibraryBlock.block_index)]
        for block in blocks:
            db.add(store.models.LibraryArtifact(id=f"translation-{block['id']}", user_id="owner", paper_id="paper",
                document_id="doc", kind="translation", cache_key=f"translation-{block['id']}", model_id="text",
                source_version="hash:v1", data={"block_id": block["id"], "source": block["text"],
                    "translation": f"Saved {block['id']}", "target_language": "zh-CN", "model_id": "text",
                    "glossary_hash": model_gateway.cache_key({}), "version": model_gateway.TRANSLATION_VERSION}, created_at=1))
            db.add(store.models.LibraryEmbedding(id=f"vector-{block['id']}", user_id="owner", document_id="doc",
                block_id=block["id"], source_version="hash:v1", model_id=semantic.EMBED_MODEL,
                model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION,
                vector=[1.0] + [0.0] * (semantic.DIMENSION - 1), created_at=1))
        graph = graph_index.validate_graph({"entities": [
            {"name": "Method", "type": "method", "block_ids": ["b0"]},
            {"name": "Dataset", "type": "dataset", "block_ids": ["b0"]},
            {"name": "Original", "type": "concept", "block_ids": ["changed"]}],
            "relations": [{"source": "Method", "target": "Dataset", "predicate": "uses",
                           "evidence": [{"block_id": "b0", "quote": "Method uses Dataset"}]}]}, blocks,
            user_id="owner", document_id="doc", parse_version="v1")
        db.add(store.models.LibraryArtifact(id="graph", user_id="owner", paper_id="paper", document_id="doc",
            kind="graph", cache_key="graph", model_id="graph-model", source_version="hash:v1", data=graph, created_at=1))
        for identity, owner, version in (("foreign", "other", "hash:v1"), ("stale", "owner", "hash:v0")):
            db.add(store.models.LibraryArtifact(id=identity, user_id=owner, paper_id="paper", document_id="doc",
                kind="translation", cache_key=identity, model_id=identity, source_version=version,
                data={"block_id": "b0", "source": "Method uses Dataset", "translation": identity}, created_at=10))
            db.add(store.models.LibraryEmbedding(id=f"{identity}-vector", user_id=owner, document_id="doc", block_id="b0",
                source_version=version, model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION,
                dimension=semantic.DIMENSION, vector=[9.0] * semantic.DIMENSION, created_at=10))
        snapshot = store.service.record_dict(document)
        db.commit()

    recognized = {"parse_version": "synthetic-recognition", "recognized_page_indices": [1, 2], "pages": [], "blocks": [
        {**blocks[2], "text": "Updated changed paragraph"}, {**blocks[3], "block_index": 1}]}
    task = {"id": "synthetic-recognition-task", "user_id": "owner", "paper_id": "paper"}
    # A prior visit to the same destination version can already contain a user's correction.
    with store.db() as db:
        jobs._save_recognition(task, snapshot, blocks, recognized)(db, SimpleNamespace())
        document = db.get(store.models.LibraryDocument, "doc")
        next_version = document.parse_version
        new_blocks = {row.block_index: row.id for row in db.query(store.models.LibraryBlock).filter_by(
            user_id="owner", document_id="doc", parse_version=next_version, page_index=0)}
        db.rollback()
    with store.db() as db:
        db.add(store.models.LibraryArtifact(id="newer-correction", user_id="owner", paper_id="paper", document_id="doc",
            kind="translation", cache_key="newer-correction", model_id="text", source_version=f"hash:{next_version}",
            data={"block_id": new_blocks[1], "source": "Paragraph 1", "translation": "Keep my correction",
                  "target_language": "zh-CN", "model_id": "text", "glossary_hash": model_gateway.cache_key({}),
                  "version": model_gateway.TRANSLATION_VERSION, "manually_edited": True, "revision": 2}, created_at=2))
        db.add(store.models.LibraryEmbedding(id="existing-vector", user_id="owner", document_id="doc", block_id=new_blocks[1],
            source_version=f"hash:{next_version}", model_id=semantic.EMBED_MODEL, model_revision=semantic.EMBED_REVISION,
            dimension=semantic.DIMENSION, vector=[0.0, 1.0] + [0.0] * (semantic.DIMENSION - 2), created_at=2))
        db.commit()
    with store.db() as db:
        jobs._save_recognition(task, snapshot, blocks, recognized)(db, SimpleNamespace())
        db.commit()
    with store.db() as db:
        current = f"hash:{next_version}"
        translations = db.query(store.models.LibraryArtifact).filter_by(user_id="owner", paper_id="paper",
            source_version=current, kind="translation").all()
        assert {row.data["translation"] for row in translations} == {"Saved b0", "Keep my correction"}
        assert db.get(store.models.LibraryArtifact, "newer-correction").data["revision"] == 2
        rebound = db.query(store.models.LibraryArtifact).filter_by(user_id="owner", paper_id="paper",
            source_version=current, kind="graph").one().data
        assert rebound["parse_version"] == next_version and {item["label"] for item in rebound["entities"]} == {"Method", "Dataset"}
        assert rebound["relations"][0]["evidence"] == [{"block_id": new_blocks[0], "quote": "Method uses Dataset"}]
        vectors = db.query(store.models.LibraryEmbedding).filter_by(user_id="owner", document_id="doc", source_version=current).all()
        assert {row.block_id for row in vectors} == set(new_blocks.values())
        assert db.get(store.models.LibraryEmbedding, "existing-vector").vector[1] == 1.0
        assert all(row.vector[0] != 9.0 for row in vectors)
        translated = store.service.enqueue_job(db, "owner", "paper", "translate", "text",
            {"target_language": "zh-CN", "block_ids": [new_blocks[0]]})
        db.commit()
        translated_id = translated.id

    async def no_model(*args, **kwargs):
        raise AssertionError("An unchanged translation must not make another paid call")

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: no_model)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), translated_id))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, translated_id).status == "completed"
        document = store.service.record_dict(db.get(store.models.LibraryDocument, "doc"))
        block = store.service.record_dict(db.get(store.models.LibraryBlock, new_blocks[0]))
    assert jobs._cached_translation({**task, "model_id": "text"}, document, "different-settings", block,
        language="zh-CN", glossary={"Method": "方法"}, instructions="") is None
    assert jobs._cached_translation({**task, "model_id": "text"}, document, "different-instructions", block,
        language="zh-CN", glossary={}, instructions="Use another style") is None


def test_ai_guide_pairs_captions_with_materials_and_keeps_references_untranslated():
    from open_webui.utils.library import guide

    page = guide.page_regions({"regions": [
        {"kind": "header", "text": "IEEE TRANSACTIONS ON ROBOTICS", "translation": ""},
        {"kind": "figure", "label": "Fig. 2", "bbox": [100, 100, 900, 500], "text": "", "translation": ""},
        {"kind": "caption", "label": "Fig. 2", "text": "Fig. 2. Robot prototype.", "translation": "图 2. 机器人样机。"},
        {"kind": "formula", "label": "(3)", "bbox": [100, 600, 900, 650], "text": "x = Ay", "translation": "ignored"},
        {"kind": "paragraph", "text": "Body text.", "translation": "正文。", "bbox": [1, 2, 3, 4]},
        {"kind": "reference", "label": "[12]", "text": "G. Zhang, Shape.", "translation": "不应翻译",
         "ref": {"title": "Shape", "year": 2024}}]}, [0, 0, 1, 1])
    assert [r["kind"] for r in page] == ["figure", "caption", "formula", "paragraph", "reference", "header"]
    assert page[-1]["role"] == "metadata"
    assert page[0]["bbox"] == [0.1, 0.1, 0.9, 0.5] and page[3]["bbox"] == [0.001, 0.002, 0.003, 0.004] and "material" not in page[3]
    assert page[2]["translation"] == "x = Ay" and page[4]["translation"] == ""
    assert [r["kind"] for r in guide.text_regions(page)] == ["caption", "formula", "paragraph", "reference"]
    items = guide.materials({0: {"regions": page}})
    assert [(i["kind"], i["label"], i["caption"]) for i in items] == [("figure", "Fig. 2", "Fig. 2. Robot prototype."),
                                                                      ("formula", "(3)", "")]
    assert guide.references({0: {"regions": page}}) == [{"label": "[12]", "number": 12, "text": "G. Zhang, Shape.",
                                                         "page_index": 0, "title": "Shape", "year": "2024"}]


def test_graph_batch_cut_off_by_the_output_limit_is_extracted_again_in_halves(store, monkeypatch):
    sizes = []
    async def extract(batch, **kwargs):
        sizes.append(len(batch))
        if len(batch) > 1:
            raise model_gateway.OutputTruncated({"total_cost": 0.01})
        return {"version": "g", "user_id": "owner", "document_id": "doc", "parse_version": "v1",
                "entities": [{"id": batch[0]["id"], "name": batch[0]["text"], "block_ids": [batch[0]["id"]]}], "relations": []}
    monkeypatch.setattr(jobs, "extract_graph", extract)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: None)
    with store.db() as db:
        job = store.service.enqueue_job(db, "owner", "paper", "index", "text", {})
        db.commit()
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job.id))
    assert sizes == [2, 1, 1]
    with store.db() as db:
        row = db.get(store.models.LibraryJob, job.id)
        assert row.status == "completed" and row.result["entities"] == 2


def test_ai_guide_short_summary_is_rewritten_once_without_a_sentence_template():
    from open_webui.utils.library import guide

    good = SUMMARY
    assert guide.summary_problems(good, "zh-CN") == []
    assert guide.summary_problems("本文提出了一种方法。", "zh-CN") == ["length"]
    assert guide.summary_problems("Anything goes.", "en") == []
    calls = []
    async def complete(model, system, prompt):
        calls.append(json.loads(prompt)["summary"])
        return {"text": json.dumps({"summary": good}, ensure_ascii=False), "usage": {"total_cost": 0.002}}
    record, cost = asyncio.run(guide.fixed_summary({"bib": {"summary": "本文提出了一种方法。", "venue": "TRO"}},
                                                   model_id="m", target_language="zh-CN", complete=complete))
    assert record["bib"]["summary"] == good and cost == 0.002 and calls == ["本文提出了一种方法。"]
    record, cost = asyncio.run(guide.fixed_summary(record, model_id="m", target_language="zh-CN", complete=complete))
    assert cost == 0.0 and len(calls) == 1


def test_only_one_ai_guide_runs_per_paper_and_the_next_waits_in_the_queue(store, monkeypatch):
    import time as clock
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    now = int(clock.time())
    with store.db() as db:
        for index, status in enumerate(("running", "queued", "queued")):
            db.add(store.models.LibraryJob(id=f"guide-{index}", user_id="owner", paper_id="paper", kind="guide",
                                           status=status, model_id="vision", options={}, created_at=now + index,
                                           updated_at=now, lease_until=now + 300 if status == "running" else 0,
                                           lease_token="lease" if status == "running" else None))
        db.commit()
    assert store.service.claim_job("guide-1", "owner") is None
    assert dispatcher.pending_jobs() == []
    with store.db() as db:
        assert db.get(store.models.LibraryJob, "guide-1").status == "queued"
        db.get(store.models.LibraryJob, "guide-0").status = "completed"
        db.commit()
    assert dispatcher.pending_jobs() == [{"id": "guide-1", "user_id": "owner"}]
    assert store.service.claim_job("guide-1", "owner")["status"] == "running"
    assert store.service.claim_job("guide-2", "owner") is None


def test_distinct_guides_fill_available_slots_while_yielding_to_other_owners(store, monkeypatch):
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    with store.db() as db:
        for owner, name, document in (("owner", "first", "d1"), ("owner", "duplicate", "d1"),
                                      ("owner", "second", "d2"), ("owner", "third", "d3"),
                                      ("other", "fourth", "d4")):
            db.add(store.models.LibraryPaper(id=name, user_id=owner, document_id=document, title=name,
                                             created_at=1, updated_at=1))
            db.add(store.models.LibraryJob(id=name, user_id=owner, paper_id=name, kind="guide",
                                          status="queued", created_at=1, updated_at=1))
        db.commit()
    first = store.service.claim_job("first", "owner")
    assert first["result"]["timing"]["started_at"]
    assert store.service.claim_job("duplicate", "owner") is None
    assert [job["id"] for job in dispatcher.pending_jobs(available={"guide": 2})] == ["fourth", "second"]
    second = store.service.claim_job("second", "owner")
    assert second and store.service.claim_job("third", "owner")
    with store.db() as db:
        db.add(store.models.LibraryJob(id="embedding", user_id="owner", paper_id="second",
            kind="embed", status="queued", created_at=5, updated_at=5))
        db.commit()
    assert store.service.checkpoint_job("second", "owner", second["lease_token"],
        lambda db, job: setattr(job, "result", {"stage": "paper"}))
    assert store.service.finish_job("second", "owner", second["lease_token"], "completed", {"complete": True})
    with store.db() as db:
        assert set(db.get(store.models.LibraryJob, "second").result["timing"]) == {"started_at", "paper", "completed"}
    assert store.service.claim_job("embedding", "owner")
    assert [job["id"] for job in dispatcher.pending_jobs()] == ["fourth"]


def test_guide_concurrency_is_per_person_or_group_including_direct_claims(store, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    scopes = (("personal-a", None), ("personal-b", None), ("group-a", "a"), ("group-b", "b"))
    with store.db() as db:
        for scope, group in scopes:
            for index in range(4):
                identity = f"{scope}-{index}"
                owner = ("owner" if index % 2 == 0 else "member") if group else scope
                db.add(store.models.LibraryPaper(id=identity, user_id=owner, document_id=identity,
                    title=identity, metadata_json={}, created_at=1, updated_at=1))
                db.add(store.models.LibraryJob(id=identity, user_id=owner, paper_id=identity, kind="guide",
                    status="queued", options={"_guide_group_id": group} if group else {},
                    created_at=index + 1, updated_at=1, lease_until=0))
        db.commit()
    selected = dispatcher.pending_jobs(available={"guide": 3})
    assert len(selected) == 12
    for scope, _ in scopes:
        assert {job["id"] for job in selected if job["id"].startswith(scope + "-")} == {
            f"{scope}-{index}" for index in range(3)}
    for scope, group in scopes:
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(lambda index: store.service.claim_job(f"{scope}-{index}",
                ("owner" if index % 2 == 0 else "member") if group else scope), range(4)))
        assert sum(claim is not None for claim in claims) == 3
    assert dispatcher.pending_jobs(available={"guide": 3}) == []
    assert dispatcher.pending_jobs() == []
    with store.db() as db:
        running = db.query(store.models.LibraryJob).filter_by(kind="guide", status="running").all()
        released = next(job for job in running if job.id.startswith("group-a-"))
        released.status = "completed"
        db.commit()
    selected = dispatcher.pending_jobs(available={"guide": 3})
    assert len(selected) == 1 and selected[0]["id"].startswith("group-a-")
    assert store.service.claim_job(selected[0]["id"], selected[0]["user_id"])


def test_guide_slot_is_released_after_its_page_stage(store, monkeypatch):
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    with store.db() as db:
        for index in range(5):
            db.add(store.models.LibraryPaper(id=f"p{index}", user_id="owner", document_id=f"d{index}",
                title=f"p{index}", metadata_json={}, created_at=1, updated_at=1))
            db.add(store.models.LibraryJob(id=f"g{index}", user_id="owner", paper_id=f"p{index}", kind="guide",
                status="queued", options={"_guide_group_id": "a"}, created_at=index + 1, updated_at=1,
                # A resumed attempt carries the previous attempt's later stage until it is claimed.
                result={"stage": "paper"} if index == 3 else None, lease_until=0))
        db.commit()
    claims = [store.service.claim_job(f"g{index}", "owner") for index in range(3)]
    assert all(claims) and store.service.claim_job("g3", "owner") is None
    assert dispatcher.pending_jobs(available={"guide": 3}) == []
    # Synthesis and graph stages make at most one model call; the page slot goes to the next paper.
    for stage, claim in zip(("saving_pages", "paper"), claims):
        assert store.service.checkpoint_job(claim["id"], "owner", claim["lease_token"],
            lambda db, job, stage=stage: setattr(job, "result", {**job.result, "stage": stage}))
    assert [job["id"] for job in dispatcher.pending_jobs(available={"guide": 3})] == ["g3", "g4"]
    resumed = store.service.claim_job("g3", "owner")
    assert resumed and resumed["result"]["stage"] == "pages"
    assert store.service.claim_job("g4", "owner")
    assert dispatcher.pending_jobs(available={"guide": 3}) == []
    with store.db() as db:
        assert db.query(store.models.LibraryJob).filter_by(status="running").count() == 5


def test_guides_for_one_pi_rotate_waiting_groups(store, monkeypatch):
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    with store.db() as db:
        paper_ids = [f"group-paper-{index}" for index in range(4)]
        for paper_id in paper_ids:
            db.add(store.models.LibraryPaper(id=paper_id, user_id="owner", document_id=paper_id,
                                             title=paper_id, created_at=1, updated_at=1))
        for index, (scope, state) in enumerate((("a", "completed"), ("a", "queued"), ("b", "queued"), ("b", "queued"))):
            db.add(store.models.LibraryJob(id=f"group-guide-{index}", user_id="owner", paper_id=paper_ids[index],
                kind="guide", status=state, model_id="vision", options={"_guide_group_id": scope},
                created_at=index + 1, updated_at=index + 1, lease_until=0))
        db.commit()
    assert dispatcher.pending_jobs()[0]["id"] == "group-guide-2"
    with store.db() as db:
        finished = db.get(store.models.LibraryJob, "group-guide-2")
        finished.status, finished.updated_at = "completed", 99
        db.commit()
    assert dispatcher.pending_jobs()[0]["id"] == "group-guide-1"


@pytest.mark.asyncio
async def test_dispatcher_runs_other_papers_while_embeddings_and_parser_are_busy(store, monkeypatch):
    from open_webui.utils.library import dispatcher, semantic

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    monkeypatch.setattr(dispatcher.Users, "get_user_by_id", lambda owner: SimpleNamespace(id=owner, role="user"))
    queued = (
        ("embed-a1", "embed", "group-a", "pdf-a1"),
        ("embed-a2", "embed", "group-a", "pdf-a2"),
        ("embed-b", "embed", "group-b", "pdf-b"),
        ("translate-a1", "translate", "group-a", "pdf-a1"),
        ("translate-a2", "translate", "group-a", "pdf-a2"),
        ("translate-b", "translate", "group-b", "pdf-b"),
        ("guide-personal", "guide", None, "paper"),
        ("guide-a1", "guide", "group-a", "guide-pdf-a1"),
        ("guide-a2", "guide", "group-a", "guide-pdf-a2"),
        ("guide-a3", "guide", "group-a", "guide-pdf-a3"),
        ("guide-a4", "guide", "group-a", "guide-pdf-a4"),
        ("guide-b", "guide", "group-b", "guide-pdf-b"),
        ("parse-a", "parse", "group-a", "unparsed-a"),
        ("parse-b", "parse", "group-b", "unparsed-b"),
    )
    documents = {}
    with store.db() as db:
        for index, (identity, kind, group, paper_id) in enumerate(queued):
            if paper_id not in documents:
                if paper_id == "paper":
                    documents[paper_id] = "doc"
                else:
                    document_id = documents[paper_id] = f"document-{paper_id}"
                    db.add(store.models.LibraryDocument(id=document_id, user_id="owner", sha256=paper_id,
                        storage_key="objects/" + "a" * 32 + ".pdf", filename="paper.pdf", size=20,
                        page_count=1, parse_version="v1", status="ready", meta={}, created_at=1))
                    db.add(store.models.LibraryPaper(id=paper_id, user_id="owner", document_id=document_id,
                        title=paper_id, metadata_json={"group_upload": group}, created_at=1, updated_at=1))
                    db.add(store.models.LibraryBlock(id=f"block-{paper_id}", user_id="owner", document_id=document_id,
                        page_index=0, block_index=0, text="A paragraph.", kind="paragraph", parse_version="v1"))
            db.add(store.models.LibraryJob(id=identity, user_id="owner", paper_id=paper_id,
                kind=kind, status="queued", model_id="text", options={
                    "_source_revision": "hash" if paper_id == "paper" else paper_id, "_parse_version": "v1",
                }, created_at=index + 1, updated_at=1))
        db.commit()

    running = {identity: asyncio.Event() for identity, *_ in queued}
    hold = asyncio.Event()

    async def block(identity):
        running[identity].set()
        await hold.wait()

    async def index(*args, job_id, **kwargs):
        await block(job_id)

    def gateway(*args, job_id, **kwargs):
        async def complete(*args, **kwargs):
            await block(job_id)
        return complete

    async def guide(request, payer, job, *args, **kwargs):
        await block(job["id"])

    async def parse(*args, document_id, **kwargs):
        await block("parse-a" if document_id == documents["unparsed-a"] else "parse-b")

    monkeypatch.setattr(semantic, "index_document", index)
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    monkeypatch.setattr(jobs, "_guide", guide)
    monkeypatch.setattr(jobs, "parse_pdf_isolated", parse)
    worker = dispatcher.LibraryDispatcher(SimpleNamespace(state=SimpleNamespace()), poll_seconds=0.05)
    worker.capacity["embedding"] = 2
    await worker.start()
    try:
        started = {"embed-a1", "embed-b", "translate-a1", "translate-b", "guide-personal", "parse-a",
                   "guide-a1", "guide-a2", "guide-a3", "guide-b"}
        try:
            await asyncio.wait_for(asyncio.gather(*(running[identity].wait() for identity in started)), timeout=3)
        except TimeoutError:
            pytest.fail(f"Started tasks: {sorted(identity for identity, event in running.items() if event.is_set())}")
        assert {identity for identity, event in running.items() if event.is_set()} == started
        with store.db() as db:
            assert {job.id for job in db.query(store.models.LibraryJob).filter_by(status="queued")} == {
                "embed-a2", "translate-a2", "parse-b", "guide-a4"}
    finally:
        await worker.stop()


def test_parse_completion_queues_guide_before_its_embeddings_can_claim(store, monkeypatch):
    from open_webui.utils.library import dispatcher

    monkeypatch.setattr(dispatcher, "get_db", store.db)
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, "paper")
        paper.metadata_json = {"auto_guide": {"model_id": "vision", "glossary": {}, "share_group_id": "group"}}
        parse = store.service.enqueue_job(db, "owner", paper.id, "parse", guide_group_id="group")
        db.commit()
    claim = store.service.claim_job(parse.id, "owner")

    def apply(db, _job):
        store.service.enqueue_job(db, "owner", "paper", "embed", idempotency_key="parse-embed", guide_group_id="group")

    assert store.service.finish_job(parse.id, "owner", claim["lease_token"], "completed", apply=apply)
    with store.db() as db:
        embed = db.query(store.models.LibraryJob).filter_by(kind="embed").one()
        guide = db.query(store.models.LibraryJob).filter_by(kind="guide").one()
        assert guide.options["_guide_group_id"] == embed.options["_guide_group_id"] == "group"
    assert dispatcher.pending_jobs(available={"embedding": 1, "guide": 1}) == [
        {"id": guide.id, "user_id": "owner", "resource": "guide"}]
    assert store.service.claim_job(embed.id, "owner") is None


def test_native_embedding_waits_while_a_guide_waits_for_its_slot_or_retry(store):
    with store.db() as db:
        guide = store.service.enqueue_job(db, "owner", "paper", "guide", "vision")
        # An automatic retry keeps the guide queued until its claim time.
        guide.lease_until = int(time.time()) + 60
        embed = store.service.enqueue_job(db, "owner", "paper", "embed", idempotency_key="parse-embed")
        db.commit()
    assert store.service.claim_job(embed.id, "owner") is None
    with store.db() as db:
        db.get(store.models.LibraryJob, guide.id).status = "failed"
        db.commit()
    # Without a guide to replace it, the native text is indexed as before.
    assert store.service.claim_job(embed.id, "owner") is not None


@pytest.mark.parametrize("saved_version, claimable", [("v1", True), (None, False), ("v0", False)])
def test_embedding_of_the_source_a_running_guide_saved_runs_beside_the_guide(store, saved_version, claimable):
    with store.db() as db:
        guide = store.service.enqueue_job(db, "owner", "paper", "guide", "vision")
        embed = store.service.enqueue_job(db, "owner", "paper", "embed", idempotency_key="recognize-embed")
        db.commit()
    assert store.service.claim_job(guide.id, "owner") is not None
    with store.db() as db:
        running = db.get(store.models.LibraryJob, guide.id)
        if saved_version:
            running.options = {**running.options, "_guide_saved_parse_version": saved_version}
        db.commit()
    assert (store.service.claim_job(embed.id, "owner") is not None) is claimable
    with store.db() as db:
        follow_up = store.service.enqueue_job(db, "owner", "paper", "translate", "text", {"target_language": "zh-CN"})
        db.commit()
    assert store.service.claim_job(follow_up.id, "owner") is None


def test_a_run_stopped_by_an_empty_balance_reports_insufficient_credit(store, monkeypatch):
    from fastapi import HTTPException
    from open_webui.utils.credit.utils import DEFAULT_NO_CREDIT_MESSAGE_ZH

    async def complete(model, system, prompt):
        raise HTTPException(403, DEFAULT_NO_CREDIT_MESSAGE_ZH)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    job_id = enqueue(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    with store.db() as db:
        row = db.get(store.models.LibraryJob, job_id)
        assert (row.status, row.error) == ("failed", "insufficient_credit")


def test_ai_guide_puts_equations_and_figures_back_in_reading_order():
    from open_webui.utils.library import guide

    crop = [0, 0, 1, 1]
    regions = {"regions": [
        {"kind": "heading", "bbox": [100, 20, 900, 50], "text": "Title", "translation": "标题"},
        {"kind": "paragraph", "bbox": [60, 100, 480, 200], "text": "Left one introduces", "translation": "左一"},
        {"kind": "paragraph", "bbox": [60, 260, 480, 400], "text": "Left two", "translation": "左二"},
        {"kind": "paragraph", "bbox": [520, 100, 940, 300], "text": "Right one", "translation": "右一"},
        {"kind": "figure", "bbox": [60, 700, 940, 900], "label": "Fig. 1", "text": "", "translation": ""},
        {"kind": "paragraph", "bbox": [60, 910, 480, 980], "text": "Left after figure", "translation": "图后左"},
        {"kind": "formula", "bbox": [80, 210, 470, 250], "label": "(1)", "text": "x = y \\tag{1}", "translation": ""},
    ]}
    order = [region.get("label") or region["text"] for region in guide.page_regions(regions, crop)]
    assert order == ["Title", "Left one introduces", "(1)", "Left two", "Right one", "Fig. 1", "Left after figure"]
    paragraph = next(region for region in guide.page_regions(regions, crop) if region["text"] == "Left two")
    assert paragraph["bbox"] == [.06, .26, .48, .4] and "_position" not in paragraph and "material" not in paragraph
    regions["regions"][2].pop("bbox")
    assert [region["text"] for region in guide.page_regions(regions, crop)][-1] == "x = y \\tag{1}"


def test_ai_guide_page_read_again_in_halves_keeps_whole_page_reading_order(monkeypatch):
    from open_webui.utils.library import guide, layout

    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)

    monkeypatch.setattr(layout, "vision_crop", lambda path, index, bounds: {"image": "data:image/png;base64,AA=="})
    monkeypatch.setattr(guide, "pdf_two_columns", lambda path, index: False)
    answers = iter([
        model_gateway.OutputTruncated({"total_cost": 0.01}),
        # Top half (y 0–0.53 of the page): both columns' upper parts.
        {"regions": [{"kind": "paragraph", "bbox": [50, 100, 480, 900], "text": "Left top", "translation": "左上"},
                     {"kind": "paragraph", "bbox": [520, 100, 950, 900], "text": "Right top", "translation": "右上"}]},
        # Bottom half (y 0.47–1): the rest of both columns, with the equation in the right column.
        {"regions": [{"kind": "paragraph", "bbox": [50, 100, 480, 900], "text": "Left bottom", "translation": "左下"},
                     {"kind": "paragraph", "bbox": [520, 100, 950, 300], "text": "Right intro", "translation": "右引"},
                     {"kind": "formula", "bbox": [520, 320, 950, 380], "label": "(1)", "text": "x = y", "translation": ""},
                     {"kind": "paragraph", "bbox": [520, 400, 950, 900], "text": "Right where", "translation": "其中"}]},
    ])

    async def complete(model, system, prompt, images=None):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return {"text": json.dumps(answer), "usage": {"total_cost": 0.01}}

    result = asyncio.run(guide.read_page("x.pdf", {"page_index": 0, "width": 612, "height": 792},
                                         model_id="m", system="s", complete=complete))
    assert [region.get("label") or region["text"] for region in result["regions"]] == [
        "Left top", "Left bottom", "Right top", "Right intro", "(1)", "Right where"]
    assert all("_position" not in region for region in result["regions"])
    assert result["regions"][0]["bbox"] == [.05, .053, .48, .477] and result["cost"] == 0.03  # cut-off answer + two halves


def test_ai_guide_retains_publisher_notices_outside_the_reader_body():
    from open_webui.utils.library import guide

    regions = guide.page_regions({"regions": [
        {"kind": "paragraph", "text": "Body text.", "translation": "正文。"},
        {"kind": "footnote", "text": "Authorized licensed use limited to: Southeast University. Downloaded on November 16,2026 at 11:08:52 UTC from IEEE Xplore.  Restrictions apply.", "translation": ""},
    ]}, [0, 0, 1, 1])
    assert [region["text"] for region in guide.text_regions(regions)] == ["Body text."]
    assert regions[-1]["role"] == "metadata" and regions[-1]["metadata_type"] == "publisher"


def test_failed_guide_retains_actual_receipts_without_starting_graph(store, monkeypatch):
    from open_webui.utils.library import guide

    with store.db() as db:
        document = db.get(store.models.LibraryDocument, 'doc')
        document.meta = {'pages': [{'page_index': 0, 'width': 612, 'height': 792}]}
        db.commit()

    async def complete(*args, **kwargs):
        return {'text': 'unusable output', 'usage': {'prompt_tokens': 100, 'completion_tokens': 10,
                                                    'total_cost': 0.0123}}

    async def read_page(path, page, *, complete, **kwargs):
        await complete('vision', 'system', 'synthetic page')
        raise ValueError('invalid_model_result')

    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    with store.db() as db:
        job = store.service.enqueue_job(db, 'owner', 'paper', 'guide', 'vision')
        db.commit()
        identity = job.id
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), identity))
    with store.db() as db:
        saved = db.get(store.models.LibraryJob, identity)
        assert saved.status == 'failed'
        assert saved.result['cost'] == 0.0123
        assert saved.result['usage']['model_calls'] == 1
        assert saved.result['usage']['total_tokens'] == 110
        assert saved.result['failed'] == [0]
        assert db.query(store.models.LibraryJob).filter_by(kind='index').count() == 0


def _guide_task(store, *, pages=2, options=None, reasoning_effort=None):
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, 'doc')
        document.page_count = pages
        document.meta = {'pages': [{'page_index': index, 'width': 612, 'height': 792} for index in range(pages)]}
        task = store.service.enqueue_job(db, 'owner', 'paper', 'guide', 'vision', options or {},
                                         reasoning_effort=reasoning_effort)
        db.commit()
        return task.id


def _guide_page(index):
    return {'regions': [{'kind': 'paragraph', 'text': f'Method Alpha uses Dataset Beta. Page {index}.',
                         'translation': f'方法Alpha使用数据集Beta。第{index}页。', 'bbox': [.1, .1, .8, .2]}],
            'cost': .01, 'tokens': 10, 'status': 'ready'}


@pytest.mark.parametrize("saved_pages,reparse", [([1, 0], False), ([0, 0], True), ([0, 3], True)])
def test_serial_guide_validates_cached_page_manifest_before_model_reads(store, monkeypatch, saved_pages, reparse):
    from open_webui.utils.library import guide, parse

    task = _guide_task(store, options={"mode": "serial"})
    def page(index):
        return {"page_index": index, "width": 612, "height": 792}

    with store.db() as db:
        db.get(store.models.LibraryDocument, "doc").meta = {"pages": [page(i) for i in saved_pages]}
        db.commit()

    local_reads, paid_pages = [], []
    async def local_parse(_path, **kwargs):
        local_reads.append(kwargs["expected_sha256"])
        return {"pages": [page(0), page(1)]}

    async def read_page(_path, info, **_kwargs):
        paid_pages.append(info["page_index"])
        return _guide_page(info["page_index"])

    async def paper(*_args, **_kwargs):
        return _paper_response()

    monkeypatch.setattr(parse, "parse_pdf_isolated", local_parse)
    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *_args, **_kwargs: paper)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    with store.db() as db:
        result = db.get(store.models.LibraryJob, task)
        assert result.status == "completed", result.error
        assert result.result["pipeline"]["recognition"]["done_pages"] == [0, 1]
        assert [p["page_index"] for p in db.get(store.models.LibraryDocument, "doc").meta["pages"]] == [0, 1]
    assert local_reads == (["hash"] if reparse else [])
    assert paid_pages == [0, 1]


@pytest.mark.parametrize("correcting", [False, True])
def test_guide_preserves_selected_reasoning_for_formula_pages(store, monkeypatch, correcting):
    from open_webui.utils.library import guide

    calls = []
    task_id = _guide_task(store, reasoning_effort="high",
        options={"rerecognize_source": True, "page_indices": [0, 1]} if correcting else None)
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        pages = [dict(page) for page in document.meta["pages"]]
        pages[0]["structure_regions"] = [{"kind": "formula"}]
        document.meta = {"pages": pages}
        db.commit()

    def gateway(*_args, **options):
        async def provider(_model, _system, prompt, **_kwargs):
            calls.append((prompt, options.get("preserve_reasoning", False), options["reasoning_effort"]))
            return _paper_response()
        return provider

    async def read_page(_path, page, *, complete, **_kwargs):
        await complete("vision", "Read page", str(page["page_index"]), images=["image"])
        return _guide_page(page["page_index"])

    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    monkeypatch.setattr(guide, "read_page", read_page)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    assert ("0", True, "high") in calls
    # An ordinary page is read one level lower; re-recognition keeps the selected level.
    assert ("1", correcting, "high" if correcting else "low") in calls
    assert all(effort == "high" for prompt, _, effort in calls if prompt not in {"0", "1"})
    with store.db() as db:
        assert db.get(store.models.LibraryJob, task_id).status == "completed"


@pytest.mark.parametrize(("selected", "page"), [("max", "high"), ("high", "low"), ("low", "low"), (None, None)])
def test_guide_reads_ordinary_pages_one_level_below_the_selected_effort(store, monkeypatch, selected, page):
    from open_webui.utils.library import guide

    calls = []

    def gateway(*_args, reasoning_effort=None, **_kwargs):
        async def provider(_model, system, prompt, **kwargs):
            calls.append(("page" if kwargs.get("images") else "paper", reasoning_effort))
            return _paper_response()
        return provider

    async def read_page(_path, page_info, *, complete, **_kwargs):
        await complete("vision", "Read page", str(page_info["page_index"]), images=["image"])
        return _guide_page(page_info["page_index"])

    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    monkeypatch.setattr(guide, "read_page", read_page)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), _guide_task(store, reasoning_effort=selected)))
    assert sorted(calls, key=str) == sorted([("page", page), ("page", page), ("paper", selected)], key=str)


@pytest.mark.parametrize(("failure", "output"), [
    ("model_output_truncated", None),
    ("invalid_model_result", "invalid JSON"),
    ("invalid_model_result", '{"title": "Paper", "summary": "  "}'),
])
def test_guide_retries_invalid_compact_summary_once_in_sections(store, monkeypatch, failure, output):
    from open_webui.utils.library import guide, model_gateway

    reads, calls = [], []

    async def read_page(_path, page, **_kwargs):
        reads.append(page["page_index"])
        return _guide_page(page["page_index"])

    def gateway(*_args, reasoning_effort, **_kwargs):
        async def complete(_model, system, _source):
            assert reasoning_effort == "high"
            section = next((name for name, instruction in guide.PAPER_SECTION_INSTRUCTIONS.items()
                            if instruction in system), "paper")
            calls.append(section)
            if section == "paper":
                usage = {"completion_tokens": 30_000, "total_cost": .07}
                if failure == "model_output_truncated":
                    raise model_gateway.OutputTruncated(usage)
                return {"text": output, "usage": usage}
            return _paper_response()
        return complete

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    task_id = _guide_task(store, reasoning_effort="high")
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))

    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == "completed"
        assert task.result["paper_output_policy"] == guide.PAPER_OUTPUT_POLICY
        assert task.result["paper_output_fallback"] == failure
        assert task.result["usage"]["model_calls"] == 4
        assert task.result["usage"]["output_tokens"] == 30_000
        assert task.result["pages_cost"] == .02 and task.result["paper_cost"] == .13 and task.result["cost"] == .15
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").count() == 2
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_section").count() == 3
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").count() == 1
    assert sorted(reads) == [0, 1]
    assert calls == ["paper", "paper_bibliography", "paper_guide", "paper_graph"]


def test_guide_rerun_refreshes_generated_translations_and_preserves_manual_edits(store, monkeypatch):
    from open_webui.utils.library import guide, model_gateway

    async def read_page(_path, page, *, system, **_kwargs):
        response = _guide_page(page["page_index"])
        if "Use requested terminology" in system:
            response["regions"][0]["translation"] = "新的术语"
        return response

    async def complete(*_args, **_kwargs):
        return _paper_response()

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, _guide_task(store)))
    with store.db() as db:
        rows = db.query(store.models.LibraryArtifact).filter_by(kind="translation").all()
        original = next(row for row in rows if row.data["page_index"] == 0)
        edited = next(row for row in rows if row.data["page_index"] == 1)
        edited.data = {**edited.data, "translation": "人工修订", "revision": 2, "manually_edited": True}
        original_id, edited_id = original.id, edited.id
        db.add(store.models.LibraryArtifact(id="guide-translation-export", user_id="owner", paper_id="paper",
            document_id="doc", kind="pdf_export", source_version=original.source_version, cache_key="guide-export",
            data={"translation_artifact_ids": [original.id]}, created_at=1))
        db.commit()

    instructions = "Use requested terminology"
    options = {"instructions": instructions, "glossary": {"Method Alpha": "新方法"}}
    asyncio.run(jobs.run_job(None, user, _guide_task(store, options=options)))
    with store.db() as db:
        original = db.get(store.models.LibraryArtifact, original_id)
        edited = db.get(store.models.LibraryArtifact, edited_id)
        export = db.get(store.models.LibraryArtifact, "guide-translation-export")
        assert original.data["translation"] == "新的术语" and original.data["revision"] == 2
        assert original.data["instructions_hash"] == model_gateway.cache_key(instructions)
        assert original.data["glossary_hash"] == model_gateway.cache_key(options["glossary"])
        assert edited.data["translation"] == "人工修订" and edited.data["revision"] == 2
        assert export.data["translation_stale"] is True
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").count() == 2


@pytest.fixture()
def guide_clock(store, monkeypatch):
    from open_webui.utils.library import dispatcher

    clock = SimpleNamespace(now=1000)
    timer = SimpleNamespace(time=lambda: clock.now)
    monkeypatch.setattr(store.service, "time", timer)
    monkeypatch.setattr(dispatcher, "time", timer)
    monkeypatch.setattr(dispatcher, "get_db", store.db)
    return clock


@pytest.mark.parametrize("failure", ["timeout", "invalid_model_result"])
def test_segmented_guide_resumes_from_saved_sections_with_original_reasoning(store, monkeypatch, guide_clock, failure):
    from open_webui.utils.library import guide

    calls = []
    reads = []

    async def read_page(_path, page, **_kwargs):
        reads.append(page["page_index"])
        return _guide_page(page["page_index"])

    def gateway(*args, reasoning_effort, **kwargs):
        async def complete(_model, system, source):
            assert reasoning_effort == "high"
            assert "[Page 2]" in source
            section = next((key for key, instruction in guide.PAPER_SECTION_INSTRUCTIONS.items()
                            if instruction in system), "paper")
            calls.append(section)
            if section == "paper":
                return {"text": "invalid JSON", "usage": {"total_cost": .03, "completion_tokens": 100}}
            if calls == ["paper", "paper_bibliography", "paper_guide"]:
                if failure == "timeout":
                    raise TimeoutError
                raise ValueError("invalid_model_result")
            return _paper_response()
        return complete

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda _path, _page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.page_count = 2
        document.meta = {"pages": [{"page_index": index, "width": 612, "height": 792} for index in range(2)]}
        task = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", reasoning_effort="high")
        db.commit()
        original_id = task.id

    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), original_id))
    with store.db() as db:
        original = db.get(store.models.LibraryJob, original_id)
        assert (original.status, original.error) == ("failed", "guide_summary_timeout" if failure == "timeout" else failure)
        assert original.result["paper_output_policy"] == guide.PAPER_OUTPUT_POLICY
        assert original.result["paper_output_fallback"] == "invalid_model_result"
        assert original.result["pages_cost"] == .02 and original.result["paper_cost"] == .05
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_section").count() == 1
        if failure == "timeout":
            retry_id = original.result["automatic_retry_id"]
            retry = db.get(store.models.LibraryJob, retry_id)
            assert retry.options["_guide_auto_retry_attempt"] == 1
        else:
            assert "automatic_retry_id" not in original.result
            retry, created = store.service.retry_guide_job(db, "owner", original_id)
            assert created and "_guide_auto_retry_attempt" not in retry.options
            db.commit()
            retry_id = retry.id
        assert retry.status == "queued" and retry.options["_guide_cache_only"] and retry.options["_guide_segmented"]

    guide_clock.now += 5
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), retry_id))
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert retry.status == "completed"
        assert retry.result["reused_pages"] == 2 and retry.result["pages_cost"] == 0
        assert retry.result["paper_cost"] == .04 and retry.result["usage"]["model_calls"] == 2
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_section").count() == 3
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").count() == 1
    assert sorted(reads) == [0, 1]
    assert calls == ["paper", "paper_bibliography", "paper_guide", "paper_guide", "paper_graph"]


@pytest.mark.parametrize("repeat_timeout", [False, True])
@pytest.mark.parametrize("disconnected", [False, True, "grouped"])
def test_guide_automatically_retries_failed_pages_with_delay_and_limit(store, monkeypatch,
                                                                        guide_clock, repeat_timeout, disconnected):
    from open_webui.utils.library import dispatcher, guide

    reads, summaries = [], []

    async def read_page(_path, page, **_kwargs):
        index = page["page_index"]
        reads.append(index)
        if index == 1 and (reads.count(index) == 1 or repeat_timeout):
            if disconnected:
                from aiohttp import ServerDisconnectedError
                from fastapi import HTTPException
                connection_error = ServerDisconnectedError()
                if disconnected == "grouped":
                    connection_error = ExceptionGroup('stream errors', [connection_error])
                raise HTTPException(500, "Open WebUI: Server Connection Error") from connection_error
            raise TimeoutError
        return _guide_page(index)

    def gateway(*args, reasoning_effort, **kwargs):
        async def complete(*args, **kwargs):
            assert reasoning_effort == "high"
            summaries.append(True)
            return _paper_response()
        return complete

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda _path, _page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    original_id = _guide_task(store, reasoning_effort="high")
    user = SimpleNamespace(id="owner")
    retry_id = original_id
    attempts = 5 if repeat_timeout else 1
    for attempt in range(1, attempts + 1):
        asyncio.run(jobs.run_job(None, user, retry_id))
        with store.db() as db:
            original = db.get(store.models.LibraryJob, retry_id)
            assert (original.status, original.error) == ("failed", "recognition_incomplete")
            assert original.result["errors"]["1"] == ("guide_page_disconnected" if disconnected else "guide_page_timeout")
            retry_id = original.result["automatic_retry_id"]
            retry = db.get(store.models.LibraryJob, retry_id)
            assert retry.status == "queued" and retry.options["page_indices"] == [1]
            assert retry.options["_guide_auto_retry_attempt"] == attempt
            ready_at = original.result["automatic_retry_at"]
            assert ready_at == retry.lease_until == guide_clock.now + 5
            repeated, created = store.service.retry_guide_job(db, "owner", original.id)
            assert repeated.id == retry_id and not created
            other_jobs = tuple(row.id for row in db.query(store.models.LibraryJob.id).filter(
                store.models.LibraryJob.kind != "guide"))
        guide_clock.now += 4
        assert store.service.claim_job(retry_id, "owner") is None
        assert dispatcher.pending_jobs(active_ids=other_jobs, include_retry_at=True) == ([], ready_at)
        guide_clock.now += 1
        assert dispatcher.pending_jobs(active_ids=other_jobs) == [{"id": retry_id, "user_id": "owner"}]

    asyncio.run(jobs.run_job(None, user, retry_id))
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert retry.status == ("failed" if repeat_timeout else "completed")
        assert retry.result["reused_pages"] == 1
        assert "automatic_retry_id" not in retry.result
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == attempts + 1
        if repeat_timeout:
            manual, created = store.service.retry_guide_job(db, "owner", retry_id)
            assert created and manual.lease_until == 0 and "_guide_auto_retry_attempt" not in manual.options
    assert sorted(reads) == [0] + [1] * (attempts + 1)
    assert summaries == ([] if repeat_timeout else [True])


@pytest.mark.parametrize("truncated", [False, True])
@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError])
def test_guide_reuses_a_paid_crop_and_retries_only_the_missing_crop(store, monkeypatch, guide_clock, truncated, failure):
    from open_webui.utils.library import guide, layout

    renders, requests = [], []
    first, second = [0, 0, 1, .53], [0, .47, 1, 1]
    upper, lower = [0, .47, 1, .7509], [0, .7191, 1, 1]
    missing = lower if truncated else second
    monkeypatch.setattr(layout, "page_crops", lambda page: [first, second])
    monkeypatch.setattr(guide, "pdf_two_columns", lambda path, index: False)

    def vision_crop(path, page, bounds):
        renders.append(bounds)
        return {"image": json.dumps(bounds)}

    async def complete(model, system, prompt, images=None):
        if images is None:
            requests.append("paper")
            return _paper_response()
        bounds = json.loads(images[0])
        requests.append(bounds)
        if truncated and bounds == second:
            raise model_gateway.OutputTruncated({"total_cost": .01, "prompt_tokens": 8, "completion_tokens": 2})
        if bounds == missing and requests.count(missing) == 1:
            raise failure
        return {"text": json.dumps({"regions": [{"kind": "paragraph", "bbox": [50, 100, 850, 900],
                 "text": f"Research passage {bounds[1]}", "translation": f"研究内容 {bounds[1]}"}]}),
                "usage": {"total_cost": .01, "total_tokens": 10}}

    monkeypatch.setattr(layout, "vision_crop", vision_crop)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    identity = _guide_task(store, pages=1)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, identity))
    with store.db() as db:
        original = db.get(store.models.LibraryJob, identity)
        if failure is TimeoutError:
            assert original.status == "completed", original.error
            assert original.result["pages_cost"] == (.05 if truncated else .03)
            assert "automatic_retry_id" not in original.result
            assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page_step").count() == (6 if truncated else 4)
            assert requests.count(first) == requests.count(second) == 1
            assert requests.count(missing) == 1 and requests[-1] == "paper"
            return
        assert original.result["pages_cost"] == (.03 if truncated else .01)
        retry_id = original.result["automatic_retry_id"]
    guide_clock.now += 5
    asyncio.run(jobs.run_job(None, user, retry_id))
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert retry.status == "completed", retry.error
        assert retry.result["pages_cost"] == .01
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page_step").count() == (4 if truncated else 2)
    expected = [first, second, upper, lower, lower] if truncated else [first, second, second]
    assert renders == expected
    assert requests == [*expected, "paper"]


@pytest.mark.parametrize("origin", ["model", "pdf-text-layer"])
def test_guide_saves_page_and_crop_caches_without_nul(store, monkeypatch, origin):
    from open_webui.utils.library import guide, layout

    source = _guide_page(0)["regions"][0]
    recognized = {**source, "bbox": [100, 100, 800, 200]}
    if origin == "model":
        recognized.update(text=source["text"].replace("Method", "Meth\x00od"),
                          translation=source["translation"].replace("方法", "方\x00法"))
    native_text = source["text"].replace("Dataset", "Data\x00set") if origin == "pdf-text-layer" else source["text"]
    calls = []

    async def complete(model, system, prompt, images=None):
        calls.append("page" if images else "paper")
        if images:
            return {"text": json.dumps({"regions": [recognized]})}
        return _paper_response()

    def calibrate(path, page, regions):
        region, = guide._anchor_regions(regions, page["page_index"])
        return [{**region, "bbox_source": "text_layer",
                 "source_lines": [{"text": native_text, "bbox": region["bbox"], "words": []}]}]

    monkeypatch.setattr(layout, "vision_crop", lambda *_: {"image": "page"})
    monkeypatch.setattr(guide, "calibrate_page_regions", calibrate)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    user = SimpleNamespace(id="owner")
    task_id = _guide_task(store, pages=1)
    asyncio.run(jobs.run_job(None, user, task_id))

    key = guide.page_key("hash", "vision", "zh-CN", {}, 0)
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == "completed", task.error
        artifacts = db.query(store.models.LibraryArtifact)
        crop = artifacts.filter_by(kind="guide_page_step").one().data["regions"][0]
        saved = artifacts.filter_by(kind="guide_page", cache_key=key).one()
        page = saved.data
        translation = artifacts.filter_by(kind="translation").one().data
        assert crop["text"] == page["regions"][0]["text"] == translation["source"] == source["text"]
        assert crop["translation"] == page["regions"][0]["translation"] == translation["translation"] == source["translation"]
        assert page["regions"][0]["source_lines"][0]["text"] == source["text"]
        fingerprint = page["recognition_key"]
        paper_key = task.result["paper_key"]
        if origin == "pdf-text-layer":
            # A paid page saved by an older worker can carry the same native NUL.
            legacy_region = {**page["regions"][0], "source_lines": [{"text": native_text, "words": []}]}
            saved.data = {**page, "regions": [legacy_region]}
            db.commit()

    retry = _guide_task(store, pages=1)
    asyncio.run(jobs.run_job(None, user, retry))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, retry)
        assert task.status == "completed", task.error
        assert task.result["reused_pages"] == 1
        assert task.result["paper_key"] == paper_key
        page = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page", cache_key=key).one().data
        assert page["recognition_key"] == fingerprint
        assert page["regions"][0]["source_lines"][0]["text"] == source["text"]
    assert calls == ["page", "paper"]


@pytest.mark.parametrize("recovers", [True, False], ids=["recovers", "retry-limit"])
def test_guide_missing_translation_retries_only_unfinished_crops(store, monkeypatch, guide_clock, recovers):
    from fastapi import HTTPException
    from open_webui.utils.library import guide, layout

    first, second = [0, 0, 1, .53], [0, .47, 1, 1]
    monkeypatch.setattr(layout, "page_crops",
                        lambda page: [first, second] if page["page_index"] == 1 else [[0, 0, 1, 1]])
    monkeypatch.setattr(layout, "vision_crop", lambda path, index, bounds: {"image": json.dumps(bounds)})
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    calls = []

    async def complete(model, system, prompt, images=None):
        assert model == "vision"
        if images is None:
            calls.append("summary")
            return _paper_response()
        index = json.loads(prompt)["page"] - 1
        bounds = json.loads(images[0])
        calls.append((index, bounds))
        translation = f"研究段落 {index} {bounds[1]}"
        if index == 1 and bounds == second and (not recovers or calls.count((index, second)) == 1):
            translation = ""
        return {"text": json.dumps({"regions": [{"kind": "paragraph", "bbox": [50, 100, 850, 900],
                    "text": f"Research passage {index} {bounds[1]}", "translation": translation}]}),
                "usage": {"total_cost": .01, "total_tokens": 10}}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    job_id = _guide_task(store)
    user = SimpleNamespace(id="owner")
    attempts = 1 if recovers else 5
    for attempt in range(1, attempts + 1):
        asyncio.run(jobs.run_job(None, user, job_id))
        with store.db() as db:
            job = db.get(store.models.LibraryJob, job_id)
            assert job.status == "failed" and job.error == "recognition_incomplete"
            assert job.result["errors"] == {"1": "guide_translation_missing"}
            assert job.result["pages_cost"] == (.03 if attempt == 1 else .01)
            assert job.result["usage"]["model_calls"] == (3 if attempt == 1 else 1)
            retry = db.get(store.models.LibraryJob, job.result["automatic_retry_id"])
            assert retry.options["page_indices"] == [1]
            assert retry.options["_guide_step_parse_version"] == "v1"
            assert retry.result["done"] == [0]
            assert retry.options["_guide_auto_retry_attempt"] == attempt
            assert retry.lease_until == guide_clock.now + 5
            repeated, created = store.service.retry_guide_job(db, "owner", job_id)
            assert repeated.id == retry.id and not created
            job_id = retry.id
        guide_clock.now += 4
        assert store.service.claim_job(job_id, "owner") is None
        guide_clock.now += 1

    asyncio.run(jobs.run_job(None, user, job_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, job_id)
        assert job.result["reused_pages"] == 1 and job.result["pages_cost"] == .01
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page_step").count() == (3 if recovers else 2)
        if recovers:
            assert job.status == "completed" and job.result["recognition_complete"]
            assert job.result["usage"]["model_calls"] == 2
        else:
            assert job.status == "failed" and "automatic_retry_id" not in job.result
            assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 6
            with pytest.raises(HTTPException, match="no eligible saved work"):
                store.service.retry_guide_job(db, "owner", job_id)
    assert calls.count((0, [0, 0, 1, 1])) == 1
    assert calls.count((1, first)) == 1
    assert calls.count((1, second)) == attempts + 1
    assert calls.count("summary") == int(recovers)


def test_guide_retries_invalid_byline_with_original_crop_checkpoint(store, monkeypatch):
    from open_webui.utils.library import byline, guide, layout

    reads, bylines = [], []
    monkeypatch.setattr(layout, "vision_crop", lambda path, page, bounds: {"image": str(page)})
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)

    async def complete(model, system, prompt, images=None):
        if images is None:
            return _paper_response()
        index = json.loads(prompt)["page"] - 1
        reads.append(index)
        return {"text": json.dumps(_guide_page(index)), "usage": {"total_cost": .01}}

    async def resolve(path, index, regions, *, review=None):
        bylines.append(index)
        if index == 0 and bylines.count(0) == 1:
            raise ValueError("invalid_model_result")
        return regions, False

    monkeypatch.setattr(byline, "resolve", resolve)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    task = _guide_task(store)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, task))

    with store.db() as db:
        original = db.get(store.models.LibraryJob, task)
        assert original.error == "recognition_incomplete"
        assert original.result["errors"] == {"0": "invalid_model_result"}
        assert "automatic_retry_id" not in original.result
        assert original.result["parse_version"] != original.options["_parse_version"]
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page_step").count() == 2
        retry, created = store.service.retry_guide_job(db, "owner", task)
        assert created and retry.options["page_indices"] == [0]
        assert retry.options["_guide_step_parse_version"] == original.options["_parse_version"]
        retry_id = retry.id
        db.commit()

    asyncio.run(jobs.run_job(None, user, retry_id))
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert retry.status == "completed", retry.error
        assert retry.result["pipeline"]["recognition"]["status"] == "ready"
        assert retry.result["pages_cost"] == 0
        assert retry.result["reused_pages"] == 1
    assert sorted(reads) == [0, 1]
    assert sorted(bylines) == [0, 0, 1, 1]


def test_guide_retries_the_same_compact_summary(store, monkeypatch, guide_clock):
    from open_webui.utils.library import guide

    sections, pages = [], []

    async def read_page(path, page, **kwargs):
        pages.append(page["page_index"])
        return _guide_page(page["page_index"])

    async def complete(model, system, source):
        sections.append(next((name for name, instruction in guide.PAPER_SECTION_INSTRUCTIONS.items()
                              if instruction in system), "paper"))
        if len(sections) == 1:
            raise TimeoutError
        return _paper_response()

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    initial = _guide_task(store)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, initial))
    with store.db() as db:
        original = db.get(store.models.LibraryJob, initial)
        retry_id = original.result["automatic_retry_id"]
        assert original.result["paper_output_policy"] == guide.SINGLE_PAPER_OUTPUT_POLICY
    guide_clock.now += 5
    asyncio.run(jobs.run_job(None, user, retry_id))
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert retry.status == "completed", retry.error
        assert retry.result["pages_cost"] == 0
    assert sorted(pages) == [0, 1]
    assert sections == ["paper", "paper"]


def test_guide_retry_claim_is_exclusive_and_expired_work_requeues_with_a_limit(store, guide_clock):
    from concurrent.futures import ThreadPoolExecutor
    from open_webui.utils.library import dispatcher

    identity = _guide_task(store, pages=1)
    running = store.service.claim_job(identity, "owner")
    assert store.service.finish_job(identity, "owner", running["lease_token"], "failed",
        {"stage": "pages", "total": 1, "done": [], "errors": {"0": "guide_page_timeout"}},
        error="guide_page_timeout", retry_guide=True)
    with store.db() as db:
        retry_id = db.get(store.models.LibraryJob, identity).result["automatic_retry_id"]
    guide_clock.now += 5
    with ThreadPoolExecutor(2) as workers:
        claims = list(workers.map(lambda _: store.service.claim_job(retry_id, "owner", lease_seconds=1), range(2)))
    assert sum(claim is not None for claim in claims) == 1
    claim = next(claim for claim in claims if claim is not None)
    guide_clock.now += 2
    assert not store.service.finish_job(retry_id, "owner", claim["lease_token"], "failed",
        {"stage": "pages", "total": 1, "done": [], "errors": {"0": "guide_page_timeout"}},
        error="guide_page_timeout", retry_guide=True)
    assert dispatcher.pending_jobs(include_retry_at=True) == ([], guide_clock.now + 5)
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert (retry.status, retry.error) == ("queued", None)
        assert retry.result["automatic_retry_attempt"] == 2
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 2
    for attempt in range(2, store.service.GUIDE_RETRY_LIMIT + 1):
        guide_clock.now += store.service.GUIDE_RETRY_DELAY
        assert dispatcher.pending_jobs() == [{"id": retry_id, "user_id": "owner"}]
        claim = store.service.claim_job(retry_id, "owner", lease_seconds=1)
        assert claim["result"]["automatic_retry_attempt"] == attempt
        guide_clock.now += 2
        assert dispatcher.pending_jobs() == []
    with store.db() as db:
        retry = db.get(store.models.LibraryJob, retry_id)
        assert (retry.status, retry.error) == ("failed", "interrupted")
        resumed, created = store.service.retry_guide_job(db, "owner", retry_id)
        assert created and resumed.id == retry_id and resumed.status == "queued"
        duplicate, created = store.service.retry_guide_job(db, "owner", retry_id)
        assert not created and duplicate.id == retry_id
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 2


@pytest.mark.parametrize("stopped_status", ["cancelled", "paused"])
def test_stopped_guide_cannot_enqueue_timeout_retry(store, stopped_status):
    identity = _guide_task(store)
    running = store.service.claim_job(identity, "owner")
    with store.db() as db:
        original = db.get(store.models.LibraryJob, identity)
        original.status, original.lease_token, original.lease_until = stopped_status, None, 0
        db.commit()
    assert not store.service.finish_job(identity, "owner", running["lease_token"], "failed",
                                        error="guide_page_timeout", retry_guide=True)
    store.service.interrupt_guide_job(identity, "owner", running["lease_token"])
    with store.db() as db:
        assert db.get(store.models.LibraryJob, identity).status == stopped_status
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 1


def _paper_response():
    from open_webui.utils.library import guide
    source = guide._anchor_regions(_guide_page(0)['regions'], 0)[0]['region_id']
    return {'text': json.dumps({'title': 'Public synthetic paper', 'year': '2018', 'summary': SUMMARY,
        'guide': [{'title': title, 'content': f'{title}：Methods and data (第 1 页)'} for title in guide.GUIDE_TITLES],
        'graph': {'entities': [{'name': name, 'type': kind, 'source_ids': [source]}
                              for name, kind in [('Method Alpha', 'method'), ('Dataset Beta', 'dataset')]],
            'relations': [{'source': 'Method Alpha', 'target': 'Dataset Beta', 'predicate': 'uses',
                'evidence': [{'source_id': source, 'quote': 'Method Alpha uses Dataset Beta.'}]}]}}),
        'usage': {'total_cost': .02, 'total_tokens': 20}}


@pytest.mark.parametrize("stage", ["before_pages", "pages", "paper"])
def test_provider_quota_failure_waits_for_manual_resume_and_reuses_paid_pages(store, monkeypatch, stage):
    from fastapi import HTTPException
    from open_webui.utils.library import graph_client, guide

    identity = _guide_task(store, options={"mode": "serial"})
    user = SimpleNamespace(id="owner")
    calls = []
    provider_recovered = False

    async def read_page(_path, page, **_kwargs):
        index = page["page_index"]
        calls.append(index)
        if not provider_recovered and ((stage == "before_pages" and index == 0) or (stage == "pages" and index == 1)):
            raise HTTPException(402, "library_provider_http_error")
        return _guide_page(index)

    async def complete(*_args, **_kwargs):
        calls.append("paper")
        if not provider_recovered and stage == "paper":
            raise HTTPException(402, "library_provider_http_error")
        return _paper_response()

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(graph_client, "configured", lambda: False)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    asyncio.run(jobs.run_job(None, user, identity))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, identity)
        assert (task.status, task.error) == ("failed", "library_provider_insufficient_quota")
        assert not (task.result or {}).get("automatic_retry_id")
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 1
        with pytest.raises(HTTPException):
            store.service.retry_guide_job(db, "owner", identity, automatic=True)
        retry, created = store.service.retry_guide_job(db, "owner", identity)
        assert created and retry.id == identity and retry.options["_guide_resume"]
        duplicate, created = store.service.retry_guide_job(db, "owner", identity)
        assert not created and duplicate.id == identity
        db.commit()

    provider_recovered = True
    asyncio.run(jobs.run_job(None, user, identity))
    assert calls == ({"before_pages": [0, 0, 1, "paper"], "pages": [0, 1, 1, "paper"],
                      "paper": [0, 1, "paper", "paper"]}[stage])
    with store.db() as db:
        task = db.get(store.models.LibraryJob, identity)
        assert task.status == "completed", task.error
        assert task.result["pages_cost"] == .02 and task.result["paper_cost"] == .02
        assert task.result["cost"] == .04
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").count() == 2
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 1


@pytest.mark.parametrize("stage", ["pages", "paper"])
def test_guide_shutdown_resumes_original_with_saved_work_and_usage(store, monkeypatch, guide_clock, stage):
    from open_webui.utils.library import dispatcher, graph_client, guide

    identity = _guide_task(store, options={"mode": "serial"})
    user = SimpleNamespace(id="owner")
    calls = []
    shutting_down = True

    async def exercise():
        nonlocal shutting_down
        started = asyncio.Event()

        async def pause():
            started.set()
            await asyncio.Future()

        async def read_page(path, page, **kwargs):
            index = page["page_index"]
            calls.append(index)
            if shutting_down and stage == "pages" and index == 1:
                await pause()
            return _guide_page(index)

        async def complete(model, system, prompt):
            calls.append("paper")
            if shutting_down and stage == "paper":
                await pause()
            return _paper_response()

        monkeypatch.setattr(guide, "read_page", read_page)
        monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
        monkeypatch.setattr(graph_client, "configured", lambda: False)
        monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
        worker = dispatcher.LibraryDispatcher(None)
        worker.active[identity] = ("other", asyncio.create_task(jobs.run_job(None, user, identity)))
        await asyncio.wait_for(started.wait(), timeout=5)
        await worker.stop()
        with store.db() as db:
            task = db.get(store.models.LibraryJob, identity)
            assert task.status == "queued" and task.result["stage"] == stage
            assert task.result["automatic_retry_attempt"] == 1
            assert task.result["done"] == ([0] if stage == "pages" else [0, 1])
        guide_clock.now += store.service.GUIDE_RETRY_DELAY
        shutting_down = False
        await jobs.run_job(None, user, identity)

    asyncio.run(exercise())
    assert calls == ([0, 1, 1, "paper"] if stage == "pages" else [0, 1, "paper", "paper"])
    with store.db() as db:
        task = db.get(store.models.LibraryJob, identity)
        paper = db.get(store.models.LibraryPaper, "paper")
        assert task.status == "completed", task.error
        assert task.result["pages_cost"] == .02 and task.result["paper_cost"] == .02
        assert paper.metadata_json["guide"]["cost"] == .04
        assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 1
        assert db.query(store.models.LibraryJob).filter_by(kind="embed").count() == 1


def test_guide_normalizes_explicit_page_lists_without_another_completion(store, monkeypatch):
    from open_webui.utils.library import guide

    receipt = _paper_response()
    paper = json.loads(receipt["text"])
    citations = ["（第 1 页、第 2 页）", "（第 1、2 页）", "(第1、2页)", "（第 1 页；第 2 页）",
                 "(pp. 1–2, p. 2)", "(第 1 页) [1, 2] （第 1 页、图 2）"]
    for section, citation in zip(paper["guide"], citations):
        section["content"] = f"{section['title']} {citation}"
    receipt["text"] = json.dumps(paper)
    calls = []

    async def read_page(path, page, **kwargs):
        return _guide_page(page["page_index"])

    async def complete(model, system, prompt, **kwargs):
        calls.append(system)
        return receipt

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    task_id = _guide_task(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == "completed", task.error
        assert task.result["paper_cost"] == .02 and task.result["pipeline"]["metadata"]["status"] == "ready"
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_repair").count() == 0
        actual = db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]["sections"]
        assert actual == db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").one().data["guide"]
        expected = ["(第 1 页) (第 2 页)"] * 4 + ["(pp. 1–2) (p. 2)", citations[-1]]
        assert [section["content"] for section in actual] == [f"{title} {citation}" for title, citation in zip(guide.GUIDE_TITLES, expected)]
    assert len(calls) == 1


@pytest.mark.parametrize("outcome", ["ready", "invalid", "timeout", "concurrent_edit"])
def test_cached_guide_repairs_once_and_preserves_paid_outputs(store, monkeypatch, outcome):
    from open_webui.utils.library import guide

    receipt = _paper_response()
    paper = json.loads(receipt["text"])
    draft = [section.copy() for section in paper["guide"][:-1]]
    draft[0]["content"] = "方法Alpha使用数据集Beta。"
    draft[1]["content"] = "已有研究 (第 17 页)"
    draft[2]["content"] = "研究过程 （第 1、2 页）"
    normalized = [section.copy() for section in draft]
    normalized[2]["content"] = "研究过程 (第 1 页) (第 2 页)"
    repaired_sections = [*paper["guide"][:2], normalized[2], *paper["guide"][3:]]
    edited = [{**draft[0], "content": "人工导读 (第 1 页)"}, *paper["guide"][1:]]
    calls, reads = [], []

    async def read_page(path, page, **kwargs):
        reads.append(page["page_index"])
        return _guide_page(page["page_index"])

    async def complete(model, system, prompt, **kwargs):
        if 'Complete the existing reading guide' not in system:
            calls.append("paper")
            return receipt
        calls.append("repair")
        payload, source = prompt.split("\n\n", 1)
        assert json.loads(payload) == {
            "guide": normalized, "missing_sections": [guide.GUIDE_TITLES[-1]], "invalid_section_pages": [
                {"section": guide.GUIDE_TITLES[0], "reason": "missing_page_citation"},
                {"section": guide.GUIDE_TITLES[1], "reason": "invalid_page_range", "citation": "(第 17 页)"},
            ],
        }
        assert "[Page 1]" in source and "[Page 2]" in source and "Method Alpha uses Dataset Beta." in source
        with store.db() as db:
            marker = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_repair").one()
            assert marker.data["status"] == "attempted"
            cached = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").one()
            assert cached.data["guide"] == draft
            if outcome == "concurrent_edit":
                cached.data = {**cached.data, "guide": edited}
                db.commit()
        if outcome == "timeout":
            raise TimeoutError()
        proposed = [paper["guide"][0], paper["guide"][1], paper["guide"][-1],
                    {**paper["guide"][2], "content": "不采用这一段的改写 (第 2 页)"}]
        if outcome == "invalid":
            proposed[0] = {**proposed[0], "content": "仍然缺页码"}
        return {"text": json.dumps({"guide": proposed, "title": "Do not use", "graph": {}}),
                "usage": {"total_cost": .03, "prompt_tokens": 12, "completion_tokens": 8}}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, _guide_task(store)))
    with store.db() as db:
        cached = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").one()
        cached.data = {**cached.data, "guide": draft}
        saved_bib, saved_graph = cached.data["bib"], cached.data["graph"]
        library_paper = db.get(store.models.LibraryPaper, "paper")
        library_paper.metadata_json = {**library_paper.metadata_json, "bib": {**library_paper.metadata_json["bib"],
                                       "title": "Manual title", "edited": ["title"], "source": "manual"}}
        graph = db.query(store.models.LibraryArtifact).filter_by(kind="graph").one()
        graph.data = {**graph.data, "manually_edited": True}
        graph_id, manual_graph = graph.id, graph.data
        db.commit()

    repaired = outcome in {"ready", "concurrent_edit"}
    expected = edited if outcome == "concurrent_edit" else repaired_sections if repaired else normalized
    for cost in (0 if outcome == "timeout" else .03, 0):
        task_id = _guide_task(store)
        asyncio.run(jobs.run_job(None, user, task_id))
        with store.db() as db:
            task = db.get(store.models.LibraryJob, task_id)
            assert task.status == "completed", task.error
            assert task.result["reused_pages"] == 2 and task.result["paper_cost"] == cost and task.result["cost"] == cost
            assert task.result["pipeline"]["metadata"]["status"] == ("ready" if repaired else "partial")
            library_paper = db.get(store.models.LibraryPaper, "paper")
            assert library_paper.metadata_json["guide"]["sections"] == expected
            assert library_paper.metadata_json["bib"]["title"] == "Manual title"
            assert db.get(store.models.LibraryArtifact, graph_id).data == manual_graph
            cached = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").one()
            assert cached.data == {"bib": saved_bib, "graph": saved_graph, "guide": expected}
            repair = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_repair").one().data
            assert repair["status"] == ("ready" if repaired else "failed")
            if not repaired:
                assert repair["error"] == ("guide_repair_timeout" if outcome == "timeout" else "invalid_guide_repair")
    assert sorted(reads) == [0, 1] and calls == ["paper", "repair"]


@pytest.mark.parametrize("outcome", ["correct", "mismatch", "unquoted", "over_quote", "cached", "cache_only",
                                     "interrupted", "truncated", "manual", "source_only", "resume_receipt"])
def test_guide_citation_repair_is_quoted_and_not_billed_twice(store, monkeypatch, outcome, guide_clock):
    from open_webui.utils.library import citation_style, guide, guide_citation_repair, layout

    expected_source = "Additional data substantiate this conclusion [7]."
    second_source = "Another confirmed sentence cites a study [8]."
    body = [
        {"kind": "paragraph", "text": expected_source, "translation": "其他数据支持该结论。"},
        {"kind": "paragraph", "text": second_source, "translation": "另一句缺少引文。"},
        {"kind": "paragraph", "text": "Last source citation is uncertain [2].", "translation": "论文引文错误 [3]。"},
    ]
    if outcome == "source_only":
        body[0]["translation"], body[1]["translation"] = "其他数据支持该结论 [7]。", "另见文献 [8]。"
    paid = []

    def provider(*args, **kwargs):
        repair = "max_output_tokens" in kwargs
        if repair:
            assert kwargs["max_output_tokens"] == guide_citation_repair.MAX_OUTPUT_TOKENS
            assert kwargs["reasoning_effort"] == "off"

        async def complete(model, system, prompt, images=None):
            if repair:
                source = json.loads(prompt)["paragraph"]
                paid.append(source)
                usage = {"total_cost": .013, "prompt_tokens": 10, "completion_tokens": 10}
                with store.db() as db:
                    repair_data = db.query(store.models.LibraryArtifact).filter_by(kind="guide_citation_repair").one().data
                    assert repair_data["status"] == "attempted" and repair_data["source"] == source
                if outcome == "interrupted":
                    raise jobs.JobStopped()
                if outcome == "truncated":
                    raise model_gateway.OutputTruncated(usage)
                translated = ("其他数据支持该结论 [7]。" if outcome in {"correct", "resume_receipt"} else
                              "另见文献 [8]。" if outcome == "manual" else "其他数据支持该结论 [9]。")
                return {"text": json.dumps({"translation": translated}), "provider_response_id": "repair-once", "usage": usage}
            if images:
                return {"text": json.dumps({"regions": body})}
            return _paper_response()

        return complete

    def calibrate(path, page, regions):
        return [{**r, "region_id": r.get("region_id", f"r{i}"), "bbox_source": "text_layer",
                 "source_lines": [{"text": r["text"].replace("citation is uncertain [2]", "citation [4] is uncertain [5]")}]}
                for i, r in enumerate(regions)]

    monkeypatch.setattr(guide_citation_repair, "quote", lambda model: .02)
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    monkeypatch.setattr(citation_style, "printed_citation_lines", lambda *_: ())
    monkeypatch.setattr(layout, "vision_crop", lambda *_: {"image": "page"})
    monkeypatch.setattr(guide, "calibrate_page_regions", calibrate)
    monkeypatch.setattr(jobs, "openwebui_complete", provider)
    if outcome == "resume_receipt":
        save = jobs._save_artifact

        def interrupt_page(*args, **kwargs):
            if args[3] == "guide_page":
                monkeypatch.setattr(jobs, "_save_artifact", save)
                raise jobs.JobStopped()
            return save(*args, **kwargs)

        monkeypatch.setattr(jobs, "_save_artifact", interrupt_page)
    budget = .01 if outcome == "over_quote" else .02
    options = {} if outcome in {"unquoted", "cached", "cache_only"} else {"citation_repair_budget": budget}
    user = SimpleNamespace(id="owner")
    first = _guide_task(store, pages=1, options=options)
    if outcome == "manual":
        with store.db() as db:
            db.get(store.models.LibraryBlock, "b0").text = expected_source
            db.add(store.models.LibraryArtifact(id="manual-repair-test", user_id="owner", paper_id="paper", document_id="doc",
                kind="translation", cache_key="manual-repair-test", model_id="vision", source_version="hash:v1", created_at=1,
                data={"block_id": "b0", "page_index": 0, "target_language": "zh-CN", "manually_edited": True,
                      "source": expected_source, "translation": "我的修订 [7]。"}))
            db.commit()
    asyncio.run(jobs.run_job(None, user, first))
    attempted = outcome in {"correct", "mismatch", "interrupted", "truncated", "manual", "resume_receipt"}
    interrupted = outcome in {"interrupted", "resume_receipt"}
    with store.db() as db:
        task = db.get(store.models.LibraryJob, first)
        assert task.status == ("running" if interrupted else "completed"), task.error
        assert task.result["pages_cost"] == (.013 if attempted and outcome != "interrupted" else 0)
        page = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").one_or_none()
        repair = db.query(store.models.LibraryArtifact).filter_by(kind="guide_citation_repair").one_or_none()
        if attempted:
            assert repair.data["status"] == {"correct": "ready", "manual": "ready", "interrupted": "attempted",
                                             "resume_receipt": "ready"}.get(outcome, "failed")
            assert repair.data["job_id"] == first
            if interrupted:
                assert page is None
                task.lease_until = 0
            if outcome == "truncated":
                assert repair.data["error"] == "model_output_truncated"
                assert repair.data["receipt"]["usage"]["total_cost"] == .013
            elif outcome != "interrupted":
                assert repair.data["receipt"]["provider_response_id"] == "repair-once"
            if outcome == "mismatch":
                assert repair.data["error"] == "translation_citations_changed"
            # Re-enter after a worker saved the repair receipt and lost the page publication.
            if page is not None:
                db.delete(page)
            db.commit()
        else:
            assert repair is None
        if not interrupted:
            assert task.result["pipeline"]["translations"]["missing_block_ids"]

    if interrupted:
        with store.db() as db:
            assert store.service.recover_interrupted_jobs(db, "owner", paper_id="paper") == 1
            db.commit()
        guide_clock.now += store.service.GUIDE_RETRY_DELAY
        second = first
    elif outcome == "cache_only":
        with store.db() as db:
            second = store.service.enqueue_job(db, "owner", "paper", "guide", "vision", {"citation_repair_budget": .02},
                                               guide_cache_only=True).id
            db.commit()
    else:
        second = _guide_task(store, pages=1, options={"citation_repair_budget": .02})
    asyncio.run(jobs.run_job(None, user, second))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, second)
        assert task.status == "completed", task.error
        assert task.result["pages_cost"] == (.013 if outcome == "resume_receipt" else 0)
        if interrupted:
            assert db.query(store.models.LibraryJob).filter_by(kind="guide").count() == 1
        page = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").one().data
        issues = {issue["region_id"]: issue["status"] for issue in page["quality"]["citation_issues"]}
        expected_issues = {"r2": "source_unconfirmed"}
        if outcome not in {"manual", "source_only"}:
            expected_issues["r1"] = "translation_mismatch"
        first_translated = outcome in {"correct", "resume_receipt", "source_only"}
        if not first_translated:
            expected_issues["r0"] = "translation_mismatch"
        assert issues == expected_issues
        assert page["regions"][0]["translation"] == ("其他数据支持该结论 [7]。" if first_translated else "")
        if outcome == "manual":
            manual = db.query(store.models.LibraryArtifact).filter_by(kind="translation", source_version=(
                f"hash:{db.get(store.models.LibraryDocument, 'doc').parse_version}")).all()
            assert any(row.data.get("manually_edited") and row.data["translation"] == "我的修订 [7]。" for row in manual)
    assert paid == ([second_source if outcome == "manual" else expected_source] if attempted else [])


def test_guide_saves_native_citations_and_material_geometry_before_reader_access(store, monkeypatch):
    import pymupdf

    from open_webui.utils.library import references, storage
    from open_webui.utils.library.geometry import FIGURE_CROP_VERSION

    task_id = _guide_task(store, pages=1)
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        path = storage.get_document_path(document)
        document.meta = {"pages": [{"page_index": 0, "width": 595, "height": 842, "structure_regions": [
            {"kind": "figure", "bbox": [.08, .2, .48, .4]},
        ]}]}
        db.commit()
    path.parent.mkdir(parents=True)
    caption = "Fig. 1. The simulation agrees with findings from earlier work (18)."
    source_without_citation = "We then replicated the observed result."
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.draw_rect(pymupdf.Rect(48, 169, 286, 336), fill=(0, 0, 1))
        page.insert_text((49, 357), caption)
        page.insert_text((49, 410), "Earlier studies have verified the result (4, 5).")
        page.insert_text((49, 450), "Additional data substantiate this conclusion (7).")
        page.insert_text((49, 500), source_without_citation)
        page.insert_text((49, 677), "References")
        page.insert_text((49, 700), "1. A. Example, Experiments and observations (2010).")
        page.insert_text((49, 717), "2. B. Example, Testing the same question (2014).")
        pdf.save(path)

    calls = []
    async def complete(model, system, prompt, images=None):
        calls.append(bool(images))
        if not images:
            return _paper_response()
        return {"text": json.dumps({"regions": [
            {"kind": "figure", "label": "Fig. 1", "bbox": [78, 200, 481, 400]},
            {"kind": "caption", "label": "Fig. 1", "bbox": [78, 400, 620, 440],
             "text": caption.replace("(18)", "(28)"), "translation": "图 1。模拟结果支持既有研究（28）。"},
            {"kind": "paragraph", "bbox": [78, 470, 500, 510],
             "text": "Earlier studies have verified the result (4, 5).", "translation": "既有研究证实该结果（4、5）。"},
            {"kind": "paragraph", "bbox": [78, 520, 500, 560],
             "text": "Additional data substantiate this conclusion (7).", "translation": "其他数据支持该结论。"},
            {"kind": "paragraph", "bbox": [78, 580, 500, 610],
             "text": source_without_citation, "translation": "随后我们复现了结果（9）。"},
            {"kind": "formula", "label": "(1)", "text": r"x = y \tag{1}"},
        ]})}
    async def no_network(items):
        return items

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(references, "with_abstracts", no_network)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        assert job.status == "completed", job.error
        stored = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").one().data
        wrong = {region["region_id"] for region in stored["regions"]
                 if region["text"].endswith("(7).") or region["text"] == source_without_citation}
        assert len(wrong) == 2
        issues = stored["quality"]["citation_issues"]
        assert {issue["region_id"]: issue["status"] for issue in issues} == dict.fromkeys(wrong, "translation_mismatch")
        materials = db.query(store.models.LibraryArtifact).filter_by(kind="materials").one().data
        figure, equation = materials["items"]
        assert figure["bbox"] == [.08, .2, .48, .4]
        assert figure["crop_repair"] == FIGURE_CROP_VERSION and figure["geometry_status"] == "verified"
        assert figure["caption"] == caption and figure["caption_translation"].endswith("（18）。")
        assert equation["geometry_status"] == "page_only" and not equation["crop_available"]
        assert materials["unlocated"] == [equation["region_id"]]
        cited = db.query(store.models.LibraryArtifact).filter_by(kind="references").one().data
        assert [item["number"] for item in cited["items"]] == [1, 2]
        translations = db.query(store.models.LibraryArtifact).filter_by(kind="translation").all()
        assert {item.data["translation"] for item in translations} == {
            "图 1。模拟结果支持既有研究（18）。", "既有研究证实该结果（4、5）。", r"x = y \tag{1}"}
        state = db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]
        assert state["pipeline"]["materials"]["status"] == "partial"
        assert state["pipeline"]["translations"]["citation_issues"] == 2
        block = db.query(store.models.LibraryBlock).filter_by(text=source_without_citation).one()
        version = state["source_version"]
        key = jobs.cache_key("guide-translation", block.id, block.text, "vision", "zh-CN")
        db.add(store.models.LibraryArtifact(id="unchecked-translation", user_id="owner", paper_id="paper",
            document_id="doc", kind="translation", cache_key=key, model_id="vision", source_version=version, created_at=1,
            data={"block_id": block.id, "source": block.text, "translation": "随后我们复现了结果（9）。",
                  "target_language": "zh-CN"}))
        db.commit()
    assert calls.count(True) == 1

    # A new explicit guide can reuse the checked page without re-reading its figure.
    from open_webui.utils.library import geometry

    def no_reanalysis(*args, **kwargs):
        pytest.fail("Guide reanalyzed a source page with saved crop geometry")

    monkeypatch.setattr(geometry, "_source_candidates", no_reanalysis)
    reuse_id = _guide_task(store, pages=1)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), reuse_id))
    with store.db() as db:
        reused = db.get(store.models.LibraryJob, reuse_id)
        assert reused.status == "completed", reused.error
        assert reused.result["reused_pages"] == 1
        stored = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").one().data
        assert stored["quality"]["citation_issues"] == issues
        old = db.get(store.models.LibraryArtifact, "unchecked-translation")
        assert old.data["translation_stale"] is True
        repaired = db.query(store.models.LibraryBlock).filter_by(text=source_without_citation).one()
        source = db.get(store.models.LibraryDocument, "doc")
        db.add(store.models.LibraryArtifact(id="verified-translation", user_id="owner", paper_id="paper",
            document_id="doc", kind="translation", cache_key="verified-native-translation", model_id="vision",
            source_version=f"{source.sha256}:{source.parse_version}", created_at=2,
            data={"block_id": repaired.id, "source": repaired.text, "source_block_text": repaired.text,
                  "translation": "随后我们复现了结果。", "target_language": "zh-CN", "native_repair": True}))
        db.commit()
    repaired_id = _guide_task(store, pages=1)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), repaired_id))
    with store.db() as db:
        repaired = db.get(store.models.LibraryJob, repaired_id)
        assert repaired.status == "completed", repaired.error
        assert repaired.result["reused_pages"] == 1
        stage = db.get(store.models.LibraryPaper, "paper").metadata_json["guide"]["pipeline"]["translations"]
        assert stage["citation_issues"] == 1
        assert stage["missing_pages"] == [0]
    assert calls.count(True) == 1


@pytest.mark.parametrize("crop_layout", ["single", "legacy-split", "recursive-split"])
def test_cached_guide_recovers_verified_raised_citations_without_reading_the_pages_again(store, monkeypatch, crop_layout):
    import pymupdf

    from open_webui.utils.library import guide, storage
    from open_webui.utils.library.layout import page_crops

    task_id = _guide_task(store, pages=1)
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        path = storage.get_document_path(document)
        info = {**document.meta["pages"][0], "structure_regions": []}
        document.meta = {"pages": [info]}
        db.commit()
    path.parent.mkdir(parents=True)
    statements = [
        ("Earlier experiments measured the same oscillation", "4-6", "4-5", "较早的实验测得相同的振荡⁴–⁵。"),
        ("Independent field measurements confirmed the result", "7", "7", "实地测量证实了这一结果⁸。"),
    ]
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=info["width"], height=info["height"])
        for index, (sentence, printed, _, _) in enumerate(statements):
            y = 100 + index * 40
            x = 50 + pymupdf.get_text_length(sentence, fontsize=11)
            page.insert_text((50, y), sentence)
            page.insert_text((x, y - 4), printed, fontsize=6)
            page.insert_text((x + pymupdf.get_text_length(printed, fontsize=6), y), ".")
        pdf.save(path)
    mark = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹–")
    raw = [{"kind": "paragraph", "text": sentence + recognized.translate(mark) + ".", "translation": translated,
            "bbox": [.08, (.112 + index * .05), .52, (.133 + index * .05)], "bbox_source": "model"}
           for index, (sentence, _, recognized, translated) in enumerate(statements)]
    aligned = guide.calibrate_page_regions(path, info, raw)
    assert all(region.get("bbox_source") == "text_layer" for region in aligned)
    old = [{**region, "translation": ""} for region in aligned]
    key = guide.page_key("hash", "vision", "zh-CN", {}, 0)
    bounds = page_crops(info)[0]
    root = jobs.cache_key("crop", bounds)
    receipts = {root: {"regions": raw}}
    if crop_layout != "single":
        top, bottom = [0, 0, 1, .53], [0, .47, 1, 1]
        receipts = {jobs.cache_key("crop", bottom): {"regions": []}}
        if crop_layout == "legacy-split":
            receipts["split"] = {"bounds": [top, bottom]}
            receipts[jobs.cache_key("crop", top)] = {"regions": raw}
        else:
            upper, lower = [0, 0, 1, .2809], [0, .2491, 1, .53]
            receipts[root] = {"bounds": [top, bottom]}
            receipts[jobs.cache_key("crop", top)] = {"bounds": [upper, lower]}
            receipts[jobs.cache_key("crop", upper)] = {"regions": raw}
            receipts[jobs.cache_key("crop", lower)] = {"regions": []}
    with store.db() as db:
        identity = dict(user_id="owner", paper_id="paper", document_id="doc", source_version="hash:v1",
                        model_id="vision", created_at=1)
        issues = [{"region_id": region["region_id"], "status": "source_unconfirmed"} for region in old]
        db.add(store.models.LibraryArtifact(id="cached-page", kind="guide_page", cache_key=key, **identity,
            data={"regions": old, "quality": {"citation_issues": issues}, "recognition_key": "unchanged"}))
        for index, (step, data) in enumerate(receipts.items()):
            crop = jobs.cache_key(key, "v1", "recognition_step", step)
            db.add(store.models.LibraryArtifact(id=f"cached-crop-{index}", kind="guide_page_step", cache_key=crop,
                **identity, data=data))
        db.commit()

    async def complete(model, system, prompt, images=None):
        assert not images, "saved page crops should not be requested again"
        return _paper_response()

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        assert job.status == "completed", job.error
        assert job.result["reused_pages"] == 1
        page = db.get(store.models.LibraryArtifact, "cached-page").data
        assert page["recognition_key"] == "unchanged"
        assert page["quality"]["citation_issues"] == [{"region_id": old[1]["region_id"], "status": "translation_mismatch"}]
        assert all("citation_draft" not in region for region in page["regions"])
        saved = db.query(store.models.LibraryArtifact).filter_by(kind="translation").one()
        assert saved.data["source"].endswith("⁴–⁶.")
        assert saved.data["translation"] == "较早的实验测得相同的振荡⁴–⁶。"


@pytest.mark.parametrize("cached", [False, True], ids=["fresh", "cached"])
@pytest.mark.parametrize("citation", ["¹³⁴,¹³⁵", "[99]", ""], ids=["verified", "wrong", "missing"])
def test_guide_recovers_only_drafts_verified_against_printed_citations(store, monkeypatch, cached, citation):
    import pymupdf

    from open_webui.utils.library import guide, guide_citation_repair, layout, storage

    verified = citation == "¹³⁴,¹³⁵"
    options = {"citation_repair_budget": .02} if verified else {}
    task_id = _guide_task(store, pages=1, options=options)
    printed = "Independent long-term experiments [34,35] support the established interpretation."
    recognized = printed.replace("[34,35]", "¹³⁴,¹³⁵")
    draft = f"独立的长期实验{citation}支持既定解释。"
    with store.db() as db:
        doc = db.get(store.models.LibraryDocument, "doc")
        path = storage.get_document_path(doc)
        info = {**doc.meta["pages"][0], "structure_regions": []}
        doc.meta = {"pages": [info]}
        db.commit()
    path.parent.mkdir(parents=True)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=info["width"], height=info["height"])
        page.insert_text((50, 100), printed)
        page.insert_text((50, 160), "Other reports repeated the same observation [36].")
        pdf.save(path)

    raw = {"kind": "paragraph", "text": recognized, "translation": draft, "bbox": [.08, .11, .79, .14]}
    region, = guide.calibrate_page_regions(path, info, [raw])
    key = guide.page_key("hash", "vision", "zh-CN", {}, 0)
    original_issue = {"region_id": region["region_id"], "status": "source_unconfirmed"}
    if cached:
        crop = jobs.cache_key("crop", layout.page_crops(info)[0])
        step = jobs.cache_key(key, "v1", "recognition_step", crop)
        identity = dict(user_id="owner", paper_id="paper", document_id="doc", source_version="hash:v1",
                        model_id="vision", created_at=1)
        with store.db() as db:
            db.add(store.models.LibraryArtifact(id="cached-page", kind="guide_page", cache_key=key, **identity,
                data={"regions": [{**region, "translation": ""}], "quality": {"citation_issues": [original_issue]},
                      "recognition_key": "paid-recognition"}))
            db.add(store.models.LibraryArtifact(id="cached-crop", kind="guide_page_step", cache_key=step, **identity,
                data={"regions": [raw]}))
            db.commit()

    page_reads = []

    async def complete(model, system, prompt, images=None):
        if images:
            page_reads.append(images)
            return {"text": json.dumps({"regions": [raw]})}
        return _paper_response()

    def provider(*args, **kwargs):
        assert "max_output_tokens" not in kwargs, "locally verified drafts should not use the repair model"
        return complete

    monkeypatch.setattr(layout, "vision_crop", lambda *_: {"image": "page"})
    monkeypatch.setattr(guide_citation_repair, "quote", lambda model: .02)
    monkeypatch.setattr(jobs, "openwebui_complete", provider)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task_id))
    assert len(page_reads) == (0 if cached else 1)
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        assert job.status == "completed", job.error
        assert job.result["reused_pages"] == int(cached)
        assert job.result["pages_cost"] == 0
        result = db.query(store.models.LibraryArtifact).filter_by(kind="guide_page").one().data
        expected_source = printed if cached or verified else recognized
        expected_translation = draft.replace(citation, "[34,35]") if verified else ""
        assert result["regions"][0]["text"] == expected_source
        assert result["regions"][0]["translation"] == expected_translation
        issue = {"region_id": result["regions"][0]["region_id"],
                 "status": "translation_mismatch" if cached else "source_unconfirmed"}
        assert result["quality"]["citation_issues"] == ([] if verified else [issue])
        doc = db.get(store.models.LibraryDocument, "doc")
        assert doc.parse_version != "v1"
        assert db.query(store.models.LibraryBlock).filter_by(parse_version=doc.parse_version).one().text == expected_source
        translations = db.query(store.models.LibraryArtifact).filter_by(kind="translation").all()
        assert [row.data["translation"] for row in translations] == ([expected_translation] if verified else [])
        assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_citation_repair").count() == 0
        assert db.query(store.models.LibraryJob).filter_by(kind="embed").one().options["parent_job_id"] == task_id


@pytest.mark.parametrize('has_unparsed_bibliography', [False, True], ids=['no-bibliography', 'unparsed-bibliography'])
def test_full_guide_then_local_embedding_publishes_one_current_source_pipeline(
    store, monkeypatch, has_unparsed_bibliography
):
    import pymupdf

    from open_webui.utils.library import guide, semantic, storage

    reads, model_calls, embed_calls = [], [], []
    async def read_page(path, page, **kwargs):
        reads.append(page['page_index'])
        return _guide_page(page['page_index'])
    async def complete(*args, **kwargs):
        model_calls.append('paper')
        return _paper_response()
    def vectors(route, body, **kwargs):
        if route == 'rerank':
            return {'model_id': semantic.RERANK_MODEL, 'revision': semantic.RERANK_REVISION,
                    'scores': [.9] * len(body['texts'])}
        embed_calls.extend(body['texts'])
        return {'model_id': semantic.EMBED_MODEL, 'revision': semantic.EMBED_REVISION,
                'dimension': semantic.DIMENSION, 'vectors': [[1.] + [0.] * (semantic.DIMENSION - 1) for _ in body['texts']]}
    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(guide, 'calibrate_page_regions', lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    monkeypatch.setattr(semantic, '_request', vectors)
    task_id = _guide_task(store)
    with store.db() as db:
        path = storage.get_document_path(db.get(store.models.LibraryDocument, 'doc'))
    path.parent.mkdir(parents=True)
    with pymupdf.open() as pdf:
        for index in range(2):
            page = pdf.new_page(width=612, height=792)
            page.insert_text((61, 96), _guide_page(index)['regions'][0]['text'])
        if has_unparsed_bibliography:
            page.insert_text((61, 160), 'References')
            page.insert_text((61, 180), 'Bibliography data available separately.')
        pdf.save(path)

    references_status = 'partial' if has_unparsed_bibliography else 'ready'
    coverage_source = 'unverified' if has_unparsed_bibliography else 'none'
    before_index = 'partial' if has_unparsed_bibliography else 'pending'
    after_index = 'partial' if has_unparsed_bibliography else 'ready'
    user = SimpleNamespace(id='owner')
    asyncio.run(jobs.run_job(None, user, task_id))
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, 'doc')
        version = f'hash:{document.parse_version}'
        state = db.get(store.models.LibraryPaper, 'paper').metadata_json['guide']
        assert state['source_version'] == version and state['status'] == before_index and not state['complete']
        assert state['pipeline']['recognition']['done_pages'] == [0, 1]
        assert all(state['pipeline'][name]['status'] == 'ready' for name in ['recognition', 'metadata', 'materials', 'translations', 'graph'])
        assert state['pipeline']['graph']['relations'] == 1
        bibliography = state['pipeline']['references']
        assert bibliography['source_version'] == version and bibliography['items'] == 0
        assert bibliography['status'] == references_status and bibliography['coverage_source'] == coverage_source
        embed_id = state['embedding_job_id']
        assert db.get(store.models.LibraryJob, embed_id).options['_parse_version'] == document.parse_version
        graph = db.query(store.models.LibraryArtifact).filter_by(kind='graph', source_version=version).one().data
        current_ids = {row.id for row in db.query(store.models.LibraryBlock).filter_by(parse_version=document.parse_version)}
        assert graph['complete'] and graph['source_version'] == version
        assert all(proof['block_id'] in current_ids for edge in graph['relations'] for proof in edge['evidence'])
    asyncio.run(jobs.run_job(None, user, embed_id))
    with store.db() as db:
        state = db.get(store.models.LibraryPaper, 'paper').metadata_json['guide']
        assert state['status'] == after_index and state['complete'] is (not has_unparsed_bibliography)
        assert state['pipeline']['references'] == bibliography
        assert state['pipeline']['embedding']['status'] == 'ready'
        assert state['pipeline']['embedding']['indexed_blocks'] == state['pipeline']['embedding']['total_blocks'] == 2
        result = db.get(store.models.LibraryJob, task_id).result
        assert result['status'] == after_index and result['complete'] is (not has_unparsed_bibliography)
        assert result['pipeline'] == state['pipeline']
        assert semantic.readiness(db, 'owner', paper_ids=['paper'])['status'] == 'ready'
        found = store.service.search(db, 'owner', 'Method Alpha', paper_ids=['paper'])
        assert found['status'] == 'ready' and found['semantic_index']['retrieval'] == 'used'
        assert found['semantic_index']['source_version'] == version
        # Both blocks seed the graph, so it adds no new block or second vote here.
        assert {'lexical', 'vector', 'rerank'} <= set(found['items'][0]['routes'])
        assert found['retrieval']['graph_entities'] == 2
        assert found['items'][0]['parse_version'] == document.parse_version
        # Simulate reuse of a full record produced for a different library copy.
        cached = db.query(store.models.LibraryArtifact).filter_by(kind='guide_paper').one()
        cached.user_id, cached.paper_id, cached.document_id = 'other-owner', 'other-paper', 'other-doc'
        db.commit()
    # An explicit repeat reuses both paid page and paper caches and all exact vectors.
    repeat = _guide_task(store)
    asyncio.run(jobs.run_job(None, user, repeat))
    with store.db() as db:
        rerun = db.get(store.models.LibraryJob, repeat)
        assert rerun.result['reused_pages'] == 2 and rerun.result['cost'] == 0
        record = db.query(store.models.LibraryArtifact).filter_by(kind='guide_paper', paper_id='paper').one()
        assert record.document_id == 'doc' and record.source_version == version and record.cache_key == rerun.result['paper_key']
        repeat_embed = rerun.result['embedding_job_id']
    asyncio.run(jobs.run_job(None, user, repeat_embed))
    with store.db() as db:
        rerun = db.get(store.models.LibraryJob, repeat).result
        assert rerun['status'] == after_index and rerun['pipeline']['references'] == bibliography
    assert sorted(reads) == [0, 1] and model_calls == ['paper'] and len(embed_calls) == 3


@pytest.mark.parametrize('mismatch', [None, 'pdf', 'parse', 'translation_source', 'missing_page'])
def test_graph_retry_keeps_source_boundaries_with_partial_translations(monkeypatch, mismatch):
    from open_webui.utils.library import graph_client, service

    monkeypatch.setattr(graph_client, 'configured', lambda: True)
    document = SimpleNamespace(sha256='same-pdf', parse_version='current', page_count=8)
    job = SimpleNamespace(kind='guide', status='failed', model_id='vision', error='graph_output_truncated',
        options={'_source_revision': 'same-pdf'},
        result={'stage': 'graph', 'source_version': 'same-pdf:current', 'total_pages': 8,
                'done': list(range(8)), 'failed_pages': [], 'graph_batches_done': 4, 'graph_batches_total': 5,
                'pipeline': {'translations': {'status': 'partial', 'translated_blocks': 59, 'total_blocks': 61,
                                             'source_version': 'same-pdf:current'}}})
    if mismatch == 'pdf':
        document.sha256 = 'new-pdf'
    elif mismatch == 'parse':
        document.parse_version = 'changed'
    elif mismatch == 'translation_source':
        job.result['pipeline']['translations']['source_version'] = 'same-pdf:old'
    elif mismatch == 'missing_page':
        job.result['done'].pop()
    assert service.guide_graph_retry_available(job, document) is (mismatch is None)


@pytest.mark.parametrize("failure,retry_case", [
    (None, None), ("summary", None), ("graph", None), ("graph", "missing_body"),
    ("graph", "missing_section"), ("graph", "unrepaired_guide"), ("graph", "disabled"),
    ("graph", "invalid_model_result"), ("graph", "truncated_partial"), ("graph", "truncated_partial_missing_body"),
    ("graph", "changed_vocabulary"), ("graph", "legacy_changed_vocabulary"),
    ("graph", "legacy_outside_stage"), ("graph", "legacy_ambiguous_body"),
])
def test_full_guide_overlaps_paid_summary_with_resumable_local_graph(store, monkeypatch, failure, retry_case):
    from open_webui.utils.library import graph_client, guide

    monkeypatch.setattr(graph_client, "configured", lambda: True)
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)
    started = asyncio.Event()
    release_graph = asyncio.Event()
    cleaned = asyncio.Event()
    calls, graph_calls, page_calls = [], [], []
    partial_translation = (retry_case or '').startswith('truncated_partial')
    graph_error = ("graph_output_truncated" if partial_translation else "invalid_model_result"
                   if retry_case == "invalid_model_result" else "graph_process_unavailable")
    identity = _guide_task(store, pages=1)
    segmented = retry_case == "missing_section"
    if segmented:
        with store.db() as db:
            original = db.get(store.models.LibraryJob, identity)
            original.options = {**original.options, "_guide_segmented": True}
            db.commit()
    receipt = _paper_response()
    draft = json.loads(receipt["text"])
    graph = draft["graph"]
    if retry_case == "unrepaired_guide":
        draft["guide"].pop()
        receipt["text"] = json.dumps(draft)

    async def read_page(path, page, **kwargs):
        page_calls.append(page["page_index"])
        value = _guide_page(page["page_index"])
        if partial_translation:
            value['regions'].append({'kind': 'paragraph', 'text': 'This original passage has no translation yet.',
                                     'translation': '', 'bbox': [.1, .3, .8, .4]})
        return value

    async def complete(*args, **kwargs):
        calls.append("summary")
        await started.wait()
        with store.db() as db:
            job = db.get(store.models.LibraryJob, identity)
            assert job.result["stage"] == "paper"
            assert len(job.result["done"]) == job.result["total"] == 1
            assert (job.result["graph_batches_done"], job.result["graph_batches_total"]) == (1, 2)
            assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_local_graph_batch").count() == 1
        if failure == "summary" and len(calls) == 1:
            raise ValueError("summary_test_failure")
        return receipt

    async def extract(pages, *, read_cache, report_progress, **kwargs):
        graph_calls.append("graph")
        await report_progress("plan", 0, 2, artifact=None)
        if failure == "graph" and len(graph_calls) == 2:
            with store.db() as db:
                job = db.query(store.models.LibraryJob).filter_by(kind="guide", status="running").one()
                assert job.result["graph_batches_done"] == 1
        cached = await read_cache("batch-test-key")
        if cached is None:
            await report_progress("plan", 1, 2, artifact=("batch-test-key", graph))
        else:
            assert cached == graph
            await report_progress("plan", 1, 2, artifact=None)
        started.set()
        try:
            if len(graph_calls) == 1:
                if failure == "graph":
                    raise ValueError(graph_error)
                await release_graph.wait()
            await report_progress("plan", 2, 2, artifact=None)
            return cached or graph
        finally:
            cleaned.set()

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(graph_client, "from_pages", extract)
    user = SimpleNamespace(id="owner")

    async def exercise():
        async with asyncio.timeout(10):
            task = asyncio.create_task(jobs.run_job(None, user, identity))
            if failure is None:
                await started.wait()
                while True:
                    with store.db() as db:
                        job = db.get(store.models.LibraryJob, identity)
                        if job.result["stage"] == "graph":
                            assert job.result["paper_cost"] == .02
                            assert job.result["usage"]["total_tokens"] == 20
                            assert (job.result["graph_batches_done"], job.result["graph_batches_total"]) == (1, 2)
                            break
                    await asyncio.sleep(.01)
                release_graph.set()
            await task
            assert cleaned.is_set()

            with store.db() as db:
                job = db.get(store.models.LibraryJob, identity)
                assert job.error == {"graph": graph_error, "summary": "summary_test_failure"}.get(failure)
                assert job.status == ("failed" if failure else "completed")
                assert job.result["paper_cost"] == (0 if failure == "summary" else .04 if segmented else .02)
                assert (job.result["graph_batches_done"], job.result["graph_batches_total"]) == (1 if failure else 2, 2)
                assert db.query(store.models.LibraryArtifact).filter_by(kind="graph").count() == (0 if failure else 1)
                if partial_translation:
                    translations = job.result['pipeline']['translations']
                    assert translations['status'] == 'partial'
                    assert (translations['translated_blocks'], translations['total_blocks']) == (1, 2)
            if failure is None:
                finished = identity
            else:
                if failure == "graph":
                    with store.db() as db:
                        if retry_case == 'changed_vocabulary' or (retry_case or '').startswith('legacy_'):
                            from open_webui.utils.library import groups
                            monkeypatch.setattr(groups, 'guide_vocabulary', lambda *args, **kwargs: ['New topic'])
                        if (retry_case or '').startswith('legacy_'):
                            original = db.get(store.models.LibraryJob, identity)
                            original.result = {k: v for k, v in original.result.items() if k != 'paper_key'}
                            body = db.query(store.models.LibraryArtifact).filter_by(kind='guide_paper_section').one()
                            if retry_case == 'legacy_outside_stage':
                                body.created_at = original.result['timing']['paper'] - 1
                            elif retry_case == 'legacy_ambiguous_body':
                                db.add(store.models.LibraryArtifact(id='ambiguous-body', user_id=body.user_id,
                                    paper_id=body.paper_id, document_id=body.document_id, model_id=body.model_id,
                                    kind=body.kind, cache_key='another-body', source_version=body.source_version,
                                    created_at=body.created_at, data=body.data))
                            db.commit()
                        if retry_case == "invalid_model_result":
                            original = db.get(store.models.LibraryJob, identity)
                            document = db.get(store.models.LibraryDocument, "doc")
                            for stage in ("pages", "references", "saving_pages", "paper"):
                                same_error = SimpleNamespace(kind=original.kind, status=original.status,
                                    model_id=original.model_id, error=original.error, options=original.options,
                                    result={**original.result, "stage": stage})
                                assert not store.service.guide_graph_retry_available(same_error, document)
                        retry, created = store.service.retry_guide_job(db, "owner", identity)
                        assert created and retry.options["_guide_cache_only"] and retry.options["_guide_graph_only"]
                        assert bool(retry.options.get("_guide_segmented")) is segmented
                        assert retry.result["stage"] == "graph"
                        assert (retry.result["graph_batches_done"], retry.result["graph_batches_total"]) == (1, 2)
                        finished = retry.id
                        if retry_case in {"missing_body", "missing_section", "truncated_partial_missing_body"}:
                            summary = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_section").first()
                            db.delete(summary)
                        db.commit()
                    if retry_case == "disabled":
                        monkeypatch.setattr(graph_client, "configured", lambda: False)
                else:
                    finished = _guide_task(store, pages=1)
                await jobs.run_job(None, user, finished)
            with store.db() as db:
                job = db.get(store.models.LibraryJob, finished)
                expected_error = {"missing_body": "guide_summary_cache_incomplete",
                                  "missing_section": "guide_summary_cache_incomplete",
                                  "truncated_partial_missing_body": "guide_summary_cache_incomplete",
                                  "legacy_outside_stage": "guide_summary_cache_incomplete",
                                  "legacy_ambiguous_body": "guide_summary_cache_incomplete",
                                  "disabled": "graph_process_unavailable"}.get(retry_case)
                if expected_error:
                    assert job.status == "failed" and job.error == expected_error
                    assert (job.result["graph_batches_done"], job.result["graph_batches_total"]) == (1, 2)
                    assert job.result["paper_cost"] == 0
                    assert len(calls) == (2 if segmented else 1) and len(graph_calls) == 1 and page_calls == [0]
                    return
                assert job.status == "completed", job.error
                assert job.result["graph_extraction_seconds"] >= 0
                assert job.result["graph_wait_seconds"] >= 0
                assert (job.result["graph_batches_done"], job.result["graph_batches_total"]) == (2, 2)
                assert job.result["paper_cost"] == (0 if failure == "graph" else .02)
                assert job.result["pipeline"]["graph"]["relations"] == 1
                assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_local_graph_batch").count() == 1
                if partial_translation:
                    translations = job.result['pipeline']['translations']
                    assert translations['status'] == 'partial'
                    assert (translations['translated_blocks'], translations['total_blocks']) == (1, 2)
                    assert not job.result['complete']
                if retry_case == "unrepaired_guide":
                    assert job.result["pipeline"]["metadata"]["status"] == "partial"
                    assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper_repair").count() == 0
            assert len(calls) == (2 if failure == "summary" else 1)
            assert len(graph_calls) == (2 if failure else 1)
            assert page_calls == [0]

    asyncio.run(exercise())


@pytest.mark.parametrize("cached_graph_kind", ["local", "manual", "other_model"])
def test_full_guide_cache_reviews_only_old_automatic_local_graphs(store, monkeypatch, cached_graph_kind):
    from open_webui.utils.library import graph_client, guide

    monkeypatch.setenv("LIBRARY_GRAPH_URL", "http://unused")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-token")
    monkeypatch.setattr(guide, "calibrate_page_regions", lambda path, page, regions: regions)

    async def read_page(path, page, **kwargs):
        return _guide_page(page["page_index"])

    async def complete(*args, **kwargs):
        return _paper_response()

    async def extract_old_graph(*args, **kwargs):
        response = json.loads(_paper_response()["text"])
        return {**response["graph"], "relations": []}

    monkeypatch.setattr(guide, "read_page", read_page)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(graph_client, "from_pages", extract_old_graph)
    user = SimpleNamespace(id="owner")
    asyncio.run(jobs.run_job(None, user, _guide_task(store)))
    with store.db() as db:
        saved = db.query(store.models.LibraryArtifact).filter_by(kind="guide_paper").one()
        graph_artifact = db.query(store.models.LibraryArtifact).filter_by(kind="graph").one()
        assert saved.data["graph"]["relations"] == []
        if cached_graph_kind == "other_model":
            saved.data = {**saved.data, "graph_model": "other-model"}
        if cached_graph_kind == "manual":
            graph_artifact.data = {**graph_artifact.data, "manually_edited": True, "entities": [],
                                   "status": "partial", "complete": False}
        saved_id, graph_id, before = saved.id, graph_artifact.id, saved.data
        db.commit()

    async def unexpected(*args, **kwargs):
        pytest.fail("a full cache hit must skip paid work and batch extraction")

    reviews = []

    async def generate(client, scope, system, prompt, *, request_id):
        reviews.append(request_id)
        candidate, = json.loads(prompt)["candidates"]
        option, = candidate["options"]
        return {"relations": [{**option, "sentence_id": candidate["id"]}]}

    monkeypatch.setattr(guide, "read_page", unexpected)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: unexpected)
    monkeypatch.setattr(graph_client, "from_pages", unexpected)
    monkeypatch.setattr(graph_client, "generate", generate)
    retry = _guide_task(store)
    asyncio.run(jobs.run_job(None, user, retry))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, retry)
        assert task.status == "completed" and task.result["cost"] == 0 and task.result["reused_pages"] == 2
        saved = db.get(store.models.LibraryArtifact, saved_id)
        graph = db.query(store.models.LibraryArtifact).filter_by(kind="graph").one()
        assert {key: value for key, value in saved.data.items() if key != "graph"} == {
            key: value for key, value in before.items() if key != "graph"}
        if cached_graph_kind == "local":
            assert saved.data["graph"]["relations"][0]["predicate"] == "uses"
            assert graph.data["relations"][0]["predicate"] == "uses"
            assert task.result["pipeline"]["graph"]["relations"] == 1
            assert db.query(store.models.LibraryArtifact).filter_by(kind="guide_local_graph_batch").count() == 1
        else:
            assert saved.data == before and graph.data["relations"] == []
        if cached_graph_kind == "manual":
            assert graph.id == graph_id and graph.data["manually_edited"]
            assert task.result["pipeline"]["graph"]["entities"] == 0
            assert task.result["pipeline"]["graph"]["status"] == "partial"
    if cached_graph_kind == "local":
        asyncio.run(jobs.run_job(None, user, _guide_task(store)))
    assert reviews == ([retry] if cached_graph_kind == "local" else [])


def test_failed_page_never_synthesizes_a_full_record_and_retry_reuses_successful_pages(store, monkeypatch):
    from open_webui.utils.library import guide

    reads, paper_calls = [], []
    async def read_page(path, page, **kwargs):
        index = page['page_index']
        reads.append(index)
        if index == 1 and reads.count(1) == 1:
            raise ValueError('recognition_page_unreadable')
        return _guide_page(index)
    async def complete(*args, **kwargs):
        paper_calls.append('paper')
        return _paper_response()
    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(guide, 'calibrate_page_regions', lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    task_id = _guide_task(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == 'failed' and task.error == 'recognition_incomplete'
        assert task.result['status'] == 'partial' and task.result['failed_pages'] == [1]
        assert db.get(store.models.LibraryDocument, 'doc').status == 'partial'
        state = db.get(store.models.LibraryPaper, 'paper').metadata_json['guide']
        assert state['missing_pages'] == [1] and state['pipeline']['graph']['status'] == 'partial'
        assert db.query(store.models.LibraryArtifact).filter_by(kind='guide_page').count() == 1
        assert db.query(store.models.LibraryArtifact).filter_by(kind='guide_paper').count() == 0
        assert db.query(store.models.LibraryArtifact).filter_by(kind='graph').count() == 0
    assert not paper_calls
    retry = _guide_task(store, options={'page_indices': [1]})
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), retry))
    assert reads.count(0) == 1 and reads.count(1) == 2 and paper_calls == ['paper']
    with store.db() as db:
        completed = db.get(store.models.LibraryJob, retry).result
        assert completed['reused_pages'] == 1 and completed['recognition_complete'] is True
        assert completed['pipeline']['metadata']['status'] == completed['pipeline']['graph']['status'] == 'ready'


@pytest.mark.parametrize('fail_first', [False, True])
def test_explicit_source_correction_replaces_only_selected_page_and_stays_latest(store, monkeypatch, fail_first):
    from copy import deepcopy
    from open_webui.utils.library import guide

    reads, paper_calls = [], []
    correcting, failing = False, fail_first
    bounds = [0, 0, 1, 1]

    async def read_page(path, page, *, load_step, save_step, **kwargs):
        index = page['page_index']
        reads.append(index)
        value = _guide_page(index)
        if correcting:
            assert index == 1
            assert await load_step('split') is None
            assert await load_step(jobs.cache_key('crop', bounds)) is None
            value['regions'][0]['text'] += ' Corrected formula x_1 and x_N.'
            value['regions'][0]['translation'] += ' 修正公式x_1与x_N。'
            await save_step('split', {'bounds': [bounds]})
            await save_step(jobs.cache_key('crop', bounds), {'regions': value['regions']})
            if failing:
                raise ValueError('recognition_page_unreadable')
        return value

    async def complete(*args, **kwargs):
        paper_calls.append('paper')
        return _paper_response()

    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(guide, 'calibrate_page_regions', lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    user = SimpleNamespace(id='owner')
    asyncio.run(jobs.run_job(None, user, _guide_task(store)))
    key = guide.page_key('hash', 'vision', 'zh-CN', {}, 1)
    with store.db() as db:
        original = db.query(store.models.LibraryArtifact).filter_by(kind='guide_page', cache_key=key).one()
        saved_id, previous = original.id, deepcopy(original.data)
        db.add(store.models.LibraryArtifact(id='other-library-stale', user_id='other', paper_id='other-paper',
            document_id='other-document', kind='guide_page', cache_key=key, model_id='vision',
            source_version='hash:v1', data=previous, created_at=original.created_at + 10))
        document = db.get(store.models.LibraryDocument, 'doc')
        before_document = (document.parse_version, deepcopy(document.meta), document.status)
        before_guide = deepcopy(db.get(store.models.LibraryPaper, 'paper').metadata_json['guide'])
        for step, data in [('split', {'bounds': [bounds]}),
                           (jobs.cache_key('crop', bounds), {'regions': previous['regions']})]:
            db.add(store.models.LibraryArtifact(id=f'old-step-{step}', user_id='owner', paper_id='paper',
                document_id='doc', kind='guide_page_step',
                cache_key=jobs.cache_key(key, document.parse_version, 'recognition_step', step), model_id='vision',
                source_version=f'hash:{document.parse_version}', data=data, created_at=1))
        db.commit()

    def enqueue(options):
        with store.db() as db:
            task = store.service.enqueue_job(db, 'owner', 'paper', 'guide', 'vision', options)
            db.commit()
            return task.id

    correcting = True
    if fail_first:
        failed_id = enqueue({'rerecognize_source': True, 'page_indices': [1]})
        asyncio.run(jobs.run_job(None, user, failed_id))
        with store.db() as db:
            task = db.get(store.models.LibraryJob, failed_id)
            assert task.status == 'failed' and task.error == 'recognition_incomplete'
            assert db.get(store.models.LibraryArtifact, saved_id).data == previous
            document = db.get(store.models.LibraryDocument, 'doc')
            assert (document.parse_version, document.meta, document.status) == before_document
            assert db.get(store.models.LibraryPaper, 'paper').metadata_json['guide'] == before_guide
        assert guide.find_shared(key)['regions'] == previous['regions']
        assert paper_calls == ['paper']
        failing = False

    corrected_id = enqueue({'rerecognize_source': True, 'page_indices': [1]})
    asyncio.run(jobs.run_job(None, user, corrected_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, corrected_id)
        assert task.status == 'completed', task.error
        assert task.result['reused_pages'] == 1 and task.result['pages_cost'] == .01
        saved = db.get(store.models.LibraryArtifact, saved_id)
        stale = db.get(store.models.LibraryArtifact, 'other-library-stale')
        assert saved.data['job_id'] == corrected_id and saved.created_at > stale.created_at
        assert saved.data['recognition_key'] != previous['recognition_key']
        assert saved.source_version == f'hash:{before_document[0]}'
        assert 'Corrected formula' in saved.data['regions'][0]['text']
        assert stale.data == previous
        document = db.get(store.models.LibraryDocument, 'doc')
        blocks = db.query(store.models.LibraryBlock).filter_by(document_id='doc', parse_version=document.parse_version).all()
        assert 'Corrected formula' in next(block.text for block in blocks if block.page_index == 1)
    assert guide.find_shared(key)['job_id'] == corrected_id
    assert sorted(reads[:2]) == [0, 1]
    assert reads[2:] == [*([1] if fail_first else []), 1]
    assert paper_calls == ['paper', 'paper']

    completed_reads = reads.copy()
    for options in ({}, {'page_indices': [1]}):
        followup = enqueue(options)
        asyncio.run(jobs.run_job(None, user, followup))
        with store.db() as db:
            task = db.get(store.models.LibraryJob, followup)
            assert task.status == 'completed' and task.result['reused_pages'] == 2 and task.result['cost'] == 0
        assert guide.find_shared(key)['job_id'] == corrected_id
    assert reads == completed_reads
    assert paper_calls == ['paper', 'paper']


def test_source_correction_requires_explicit_page_selection(store, monkeypatch):
    from open_webui.utils.library import guide

    async def unexpected(*args, **kwargs):
        pytest.fail('source correction must name the pages before any paid work')

    monkeypatch.setattr(guide, 'read_page', unexpected)
    task_id = _guide_task(store, options={'rerecognize_source': True})
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == 'failed' and task.error == 'invalid_page_selection'
        assert db.query(store.models.LibraryArtifact).count() == 0


def test_failed_paper_call_retains_reader_text_and_free_index_continuation(store, monkeypatch):
    from open_webui.utils.library import guide

    reads = []
    async def read_page(path, page, **kwargs):
        reads.append(page['page_index'])
        return _guide_page(page['page_index'])
    async def complete(*args, **kwargs):
        raise ValueError('paper_result_invalid')
    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    task_id = _guide_task(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == 'failed' and task.error == 'paper_result_invalid'
        state = db.get(store.models.LibraryPaper, 'paper').metadata_json['guide']
        assert state['status'] == 'failed' and state['pipeline']['recognition']['status'] == 'ready'
        assert state['pipeline']['metadata']['status'] == state['pipeline']['graph']['status'] == 'failed'
        assert db.get(store.models.LibraryJob, state['embedding_job_id']).status == 'queued'
        current = db.get(store.models.LibraryDocument, 'doc').parse_version
        assert db.query(store.models.LibraryBlock).filter_by(parse_version=current).count() == 2
        assert db.query(store.models.LibraryArtifact).filter_by(kind='translation', source_version=f'hash:{current}').count() == 2
        assert db.query(store.models.LibraryArtifact).filter_by(kind='guide_page').count() == 2
    assert sorted(reads) == [0, 1]


def test_guide_cache_only_retry_never_starts_paid_page_recognition(store, monkeypatch):
    from open_webui.utils.library import guide

    calls = []

    def gateway(*args, timeout_seconds=180, **kwargs):
        async def complete(*args, **kwargs):
            calls.append(timeout_seconds)
            return _paper_response()
        return complete

    async def forbidden(*args, **kwargs):
        pytest.fail('cache-only synthesis must reuse all page recognition')

    monkeypatch.setattr(guide, 'read_page', forbidden)
    monkeypatch.setattr(guide, 'calibrate_page_regions', lambda path, page, regions: regions)
    monkeypatch.setattr(jobs, 'openwebui_complete', gateway)
    for count in (1, 2):
        with store.db() as db:
            document = db.get(store.models.LibraryDocument, 'doc')
            document.page_count = 2
            document.meta = {'pages': [{'page_index': index, 'width': 612, 'height': 792} for index in range(2)]}
            index = count - 1
            db.add(store.models.LibraryArtifact(id=f'cached-{index}', user_id='owner', paper_id='paper',
                document_id=document.id, kind='guide_page',
                cache_key=guide.page_key(document.sha256, 'vision', 'zh-CN', {}, index),
                model_id='vision', source_version=f'{document.sha256}:{document.parse_version}',
                data=_guide_page(index), created_at=1))
            task = store.service.enqueue_job(db, 'owner', 'paper', 'guide', 'vision', guide_cache_only=True)
            db.commit()
            task_id = task.id
        asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
        with store.db() as db:
            task = db.get(store.models.LibraryJob, task_id)
            if count == 1:
                assert task.status == 'failed' and task.error == 'guide_page_cache_incomplete'
                assert not calls
            else:
                assert task.status == 'completed'
                assert task.result['reused_pages'] == 2 and task.result['pages_cost'] == 0
                assert task.result['usage']['model_calls'] == 1 and calls == [600]


@pytest.mark.parametrize('selection', [[], [True], [-1], [2], 'all'])
def test_invalid_guide_page_selection_cannot_start_paid_reads(store, monkeypatch, selection):
    from open_webui.utils.library import guide
    async def forbidden(*args, **kwargs):
        raise AssertionError('invalid selection must not call any model')
    monkeypatch.setattr(guide, 'read_page', forbidden)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: forbidden)
    task_id = _guide_task(store, options={'page_indices': selection})
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        task = db.get(store.models.LibraryJob, task_id)
        assert task.status == 'failed' and task.error == 'invalid_page_selection'


def test_partial_embedding_batches_are_reused_and_wrong_dimensions_are_recomputed(store, monkeypatch):
    from open_webui.utils.library import semantic
    import httpx

    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    with store.db() as db:
        for index in range(2, 35):
            db.add(store.models.LibraryBlock(id=f'b{index}', user_id='owner', document_id='doc',
                page_index=0, block_index=index, text=f'Paragraph {index}', kind='paragraph', bbox=[0, 0, 1, 1], meta={}, parse_version='v1'))
        db.add(store.models.LibraryEmbedding(id='corrupt-dimension', user_id='owner', document_id='doc',
            block_id='b0', source_version='hash:v1', model_id=semantic.EMBED_MODEL,
            model_revision=semantic.EMBED_REVISION, dimension=1, vector=[1.], created_at=1))
        db.commit()
    requests = []
    def vectors(route, body, **kwargs):
        requests.append(body['texts'])
        if len(requests) == 2:
            raise httpx.ConnectError('local worker interrupted')
        return {'model_id': semantic.EMBED_MODEL, 'revision': semantic.EMBED_REVISION,
                'dimension': semantic.DIMENSION, 'vectors': [[1.] + [0.] * (semantic.DIMENSION - 1) for _ in body['texts']]}
    monkeypatch.setattr(semantic, '_request', vectors)
    first = asyncio.run(semantic.index_document('owner', 'paper'))
    assert first['status'] == 'partial' and first['indexed_blocks'] == 32 and first['total_blocks'] == 35
    second = asyncio.run(semantic.index_document('owner', 'paper'))
    assert second['status'] == 'ready' and second['indexed_blocks'] == second['total_blocks'] == 35
    assert [len(batch) for batch in requests] == [32, 3, 3]
    with store.db() as db:
        assert db.query(store.models.LibraryEmbedding).filter_by(dimension=semantic.DIMENSION).count() == 35
        assert semantic.readiness(db, 'owner', paper_ids=['paper'])['source_version'] == 'hash:v1'
    missing = asyncio.run(semantic.index_document('owner', 'paper', block_ids=['not-a-current-block']))
    assert missing['status'] == 'partial' and missing['error'] == 'source_block_not_found'


@pytest.mark.parametrize(('metadata', 'task_group', 'revoked_at', 'scope'), [
    ({}, 'explicit', None, 'group:explicit'),
    ({'supplement_of': {'share_id': 'share'}}, None, None, 'group:published'),
    ({'supplement_of': {'share_id': 'share'}, 'supplement_copy': {'paper_id': 'source'}},
        'published', None, 'user:owner'),
    ({'supplement_of': {'share_id': 'share'}}, 'published', 1, 'user:owner'),
])
def test_embedding_job_reads_its_source_once_and_publishes_coverage(store, monkeypatch, metadata, task_group,
                                                                    revoked_at, scope):
    from sqlalchemy import event
    from open_webui.utils.library import semantic

    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    requests = []

    def vectors(route, body, *, scope, **kwargs):
        requests.append((route, body['texts'], scope))
        return {'model_id': semantic.EMBED_MODEL, 'revision': semantic.EMBED_REVISION,
                'dimension': semantic.DIMENSION, 'vectors': [[1.] + [0.] * (semantic.DIMENSION - 1) for _ in body['texts']]}

    monkeypatch.setattr(semantic, '_request', vectors)
    with store.db() as db:
        paper = db.get(store.models.LibraryPaper, 'paper')
        paper.metadata_json = metadata
        db.add(store.models.LibraryGroupShare(id='share', group_id='published', user_id='owner', paper_id=paper.id,
            document_id=paper.document_id, sha256='hash', title='Paper', created_at=1, updated_at=1, revoked_at=revoked_at))
        task_id = store.service.enqueue_job(db, 'owner', paper.id, 'embed', guide_group_id=task_group).id
        db.commit()
        engine = db.get_bind()

    reads = []

    def record(_connection, _cursor, sql, *_args):
        if 'library_block.text AS library_block_text' in sql:
            reads.append(sql)

    event.listen(engine, 'before_cursor_execute', record)
    try:
        asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    finally:
        event.remove(engine, 'before_cursor_execute', record)
    assert len(reads) == 1
    assert requests == [('embed', ['Paragraph 0', 'Paragraph 1'], scope)]
    with store.db() as db:
        assert db.get(store.models.LibraryJob, task_id).status == 'completed'
        assert db.get(store.models.LibraryDocument, 'doc').meta['embedding_coverage']


@pytest.mark.parametrize(('field', 'code'), [('sha256', 'document_revision_changed'), ('parse_version', 'document_parser_changed')])
def test_embedding_job_rejects_a_different_revision_before_gpu_request(store, monkeypatch, field, code):
    from open_webui.utils.library import semantic

    def forbidden(*_args, **_kwargs):
        raise AssertionError('An embedding request must use the queued source revision')

    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    monkeypatch.setattr(semantic, '_request', forbidden)
    with store.db() as db:
        task_id = store.service.enqueue_job(db, 'owner', 'paper', 'embed').id
        setattr(db.get(store.models.LibraryDocument, 'doc'), field, 'new-version')
        db.commit()
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        # A recognized text superseded the waiting embedding; the new text queues its own.
        assert (job.status, job.error) == ('cancelled' if code == 'document_parser_changed' else 'failed', code)
        assert db.query(store.models.LibraryEmbedding).count() == 0


def test_embedding_job_records_the_worker_failure_code(store, monkeypatch):
    from open_webui.utils.library import semantic

    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    monkeypatch.setattr(semantic, '_request', lambda *_args, **_kwargs: {
        'model_id': 'another-model', 'revision': semantic.EMBED_REVISION, 'dimension': semantic.DIMENSION, 'vectors': []})
    with store.db() as db:
        task_id = store.service.enqueue_job(db, 'owner', 'paper', 'embed').id
        db.commit()
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task_id)
        assert (job.status, job.error) == ('failed', 'embedding_model_mismatch')


def test_recognized_text_closes_queued_embeddings_of_the_replaced_version(store):
    with store.db() as db:
        stale = store.service.enqueue_job(db, 'owner', 'paper', 'embed', idempotency_key='parse-embed:parse').id
        task = store.service.record_dict(store.service.enqueue_job(db, 'owner', 'paper', 'guide', 'model', {}))
        document = store.service.record_dict(db.get(store.models.LibraryDocument, 'doc'))
        blocks = [store.service.record_dict(row) for row in db.query(store.models.LibraryBlock)]
        db.commit()
    recognized = {'parse_version': 'vision', 'recognized_page_indices': [0], 'pages': [],
                  'blocks': [{**block, 'text': block['text'] + ' (recognized)'} for block in blocks]}
    with store.db() as db:
        fresh = jobs._save_recognition(task, document, blocks, recognized)(db, SimpleNamespace())
        db.commit()
    with store.db() as db:
        old, new = db.get(store.models.LibraryJob, stale), db.get(store.models.LibraryJob, fresh)
        assert (old.status, old.error) == ('cancelled', 'document_parser_changed')
        assert new.status == 'queued'
        assert new.options['_parse_version'] == db.get(store.models.LibraryDocument, 'doc').parse_version != 'v1'


def test_guide_without_paper_graph_never_claims_a_complete_pipeline(store, monkeypatch):
    from open_webui.utils.library import guide, semantic
    async def read_page(path, page, **kwargs):
        return _guide_page(page['page_index'])
    async def complete(*args, **kwargs):
        return {'text': json.dumps({'title': 'Paper', 'summary': SUMMARY, 'guide': []}), 'usage': {}}
    def vectors(route, body, **kwargs):
        return {'model_id': semantic.EMBED_MODEL, 'revision': semantic.EMBED_REVISION,
                'dimension': semantic.DIMENSION, 'vectors': [[1.] + [0.] * (semantic.DIMENSION - 1) for _ in body['texts']]}
    monkeypatch.setattr(guide, 'read_page', read_page)
    monkeypatch.setattr(jobs, 'openwebui_complete', lambda *args, **kwargs: complete)
    monkeypatch.setattr(semantic, 'get_db', store.db)
    monkeypatch.setattr(semantic, 'configured', lambda: True)
    monkeypatch.setattr(semantic, '_request', vectors)
    task_id = _guide_task(store)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), task_id))
    with store.db() as db:
        embed_id = db.get(store.models.LibraryJob, task_id).result['embedding_job_id']
        graph = db.query(store.models.LibraryArtifact).filter_by(kind='graph').one().data
        assert graph['complete'] is False and graph['status'] == 'partial'
    asyncio.run(jobs.run_job(None, SimpleNamespace(id='owner'), embed_id))
    with store.db() as db:
        state = db.get(store.models.LibraryPaper, 'paper').metadata_json['guide']
        assert state['pipeline']['embedding']['status'] == 'ready'
        assert state['pipeline']['graph']['status'] == 'partial'
        assert state['status'] == 'partial' and not state['complete']


@pytest.mark.parametrize("columns,expected", [(False, 2), (True, 4)])
def test_explicit_page_repair_uses_larger_glyphs_and_resumes_paid_crops(tmp_path, monkeypatch, columns, expected):
    import pymupdf
    from open_webui.utils.library import guide, layout

    path = tmp_path / 'small-formulas.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=612, height=792)
        for x, y in ((50, 100), (350, 100), (50, 500), (350, 500)):
            page.insert_text((x, y), 'Small source x with exponent', fontsize=8)
        pdf.save(path)
    page = {'page_index': 0, 'width': 612, 'height': 792}
    original_crop = layout.vision_crop
    rendered, requests, saved = [], [], {}

    def crop(path, index, bounds, **options):
        result = original_crop(path, index, bounds, **options)
        rendered.append((tuple(bounds), result['width'] / (612 * (bounds[2] - bounds[0]))))
        return result

    async def load_step(key):
        return saved.get(key)

    async def save_step(key, value):
        saved[key] = value

    async def complete(*_args, images):
        bounds = rendered[-1][0]
        requests.append(bounds)
        if len(requests) == 2:
            raise ConnectionError('interrupted')
        return {'text': json.dumps({'regions': [{'kind': 'paragraph', 'bbox': [100,100,900,800],
            'text': f'Paragraph for crop {bounds}', 'translation': f'裁片 {bounds} 的译文'}]})}

    monkeypatch.setattr(layout, 'vision_crop', crop)
    monkeypatch.setattr(guide, 'calibrate_page_regions', lambda path, page, regions: regions)
    options = dict(model_id='vision', system='s', complete=complete, columns=columns,
                   load_step=load_step, save_step=save_step, rerecognize_source=True)
    with pytest.raises(ConnectionError):
        asyncio.run(guide.read_page(path, page, **options))
    assert len(saved['split']['bounds']) == expected
    result = asyncio.run(guide.read_page(path, page, **options))
    assert len(result['regions']) == expected
    assert len(requests) == expected + 1 and requests.count(requests[0]) == 1
    assert all(scale > 3 for _, scale in rendered)
    asyncio.run(guide.read_page(path, page, **options))
    assert len(requests) == expected + 1
