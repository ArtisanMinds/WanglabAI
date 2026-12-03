import asyncio
import json
from types import SimpleNamespace

import pymupdf
import pytest

from open_webui.test.unit.test_library_jobs import store
from open_webui.utils.library import citation_style, groups, guide, jobs, storage


def _paper_with_native_lines(store, tmp_path):
    filename = storage.get_document_path(SimpleNamespace(storage_key="objects/" + "a" * 32 + ".pdf"))
    filename.parent.mkdir(parents=True, exist_ok=True)
    printed = "The first result [3] confirms the hypothesis, and the independent result [9] confirms the second claim."
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=720, height=720)
        page.insert_text((40, 96), printed)
        line = page.get_text("dict")["blocks"][0]["lines"][0]
        bbox = [value / 720 for value in line["bbox"]]
        pdf.save(filename)
    with store.db() as db:
        block = db.get(store.models.LibraryBlock, "b0")
        block.text = printed.replace("[3]", "[8]")
        block.bbox = bbox
        block.meta = {"region_id": "r0", "bbox_source": "text_layer", "source_lines": [{"text": printed, "bbox": bbox}]}
        db.commit()
    return printed


def _enqueue_recovery(store, *, blocks, guide_cache_effort=None):
    with store.db() as db:
        job = store.service.enqueue_job(db, "owner", "paper", "translate", "text", {
            "block_ids": blocks, "target_language": "zh-CN", "rerecognize_source": True,
        }, guide_cache_effort=guide_cache_effort)
        db.commit()
        return job.id


@pytest.mark.parametrize("valid_draft", [True, False])
@pytest.mark.parametrize("corrected_page", [False, True])
@pytest.mark.parametrize("native_source_available", [True, False])
def test_local_retry_reuses_verified_guide_draft_across_parse_versions(store, tmp_path, monkeypatch, valid_draft, corrected_page,
                                                                   native_source_available):
    from open_webui.utils.library.model_gateway import cache_key

    filename = storage.get_document_path(SimpleNamespace(storage_key="objects/" + "a" * 32 + ".pdf"))
    filename.parent.mkdir(parents=True, exist_ok=True)
    source = "In 2007, Clarke et al.⁶ demonstrated endoscopic implantation."
    draft = "2007年，Clarke等" + ("⁶" if valid_draft else "⁵") + "证明了内镜植入的可行性。"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=720, height=720)
        page.insert_htmlbox(pymupdf.Rect(40, 70, 680, 130), source.replace("⁶", "<sup>6</sup>"))
        line = page.get_text("dict")["blocks"][0]["lines"][0]
        bbox = [value / 720 for value in line["bbox"]]
        plain = "".join(span["text"] for span in line["spans"])
        pdf.save(filename)
    region = {"region_id": "page-1-region-0123456789ab", "page_index": 0, "kind": "paragraph", "bbox_source": "text_layer",
              "bbox": bbox, "text": source, "translation": "",
              "source_lines": [{"text": plain, "bbox": bbox}]}
    page_key = guide.page_key("hash", "text", "zh-CN", {}, 0, reasoning_effort="low")
    bounds = [0, 0, 1, 1]
    correction = ("source-correction-job",) if corrected_page else ()
    with store.db() as db:
        document = db.get(store.models.LibraryDocument, "doc")
        document.meta = {"pages": [{"page_index": 0, "width": 720, "height": 720}]}
        block = db.get(store.models.LibraryBlock, "b0")
        block.text, block.bbox = source, bbox
        block.meta = {"region_id": "page-1-region-0123456789ab", "bbox_source": "text_layer", "source_lines": region["source_lines"]}
        for identity, kind, key, data in [
            ("paid-page", "guide_page", page_key, {"regions": [region], "status": "ready",
                **({"job_id": correction[0]} if correction else {}),
                "quality": {"citation_issues": [{"region_id": "page-1-region-0123456789ab", "status": "translation_mismatch"}]}}),
            ("split", "guide_page_step", cache_key(page_key, "old-parse", "recognition_step", "split", *correction), {"bounds": [bounds]}),
            ("paid-crop", "guide_page_step", cache_key(page_key, "old-parse", "recognition_step", cache_key("crop", bounds), *correction),
                {"regions": [{**region, "translation": draft}]}),
        ]:
            db.add(store.models.LibraryArtifact(id=identity, user_id="owner", paper_id="paper", document_id="doc",
                kind=kind, cache_key=key, model_id="text", source_version="hash:old-parse", data=data, created_at=1))
        db.commit()
    calls, refreshed = [], []
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("superscript",))
    if not native_source_available:
        monkeypatch.setattr(citation_style, "verified_pdf_source", lambda *_: None)

    async def complete(model, system, prompt):
        from open_webui.utils.library.translation_recovery import _PLACEHOLDER
        calls.append(prompt)
        [citation] = _PLACEHOLDER.findall(json.loads(prompt)["paragraph"])
        return {"text": json.dumps({"translation": f"2007年，Clarke等{citation}证明了内镜植入的可行性。"})}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *_args, **_kwargs: complete)
    monkeypatch.setattr(groups, "refresh_shared_guide_evidence", lambda db, paper, doc, job, artifact: refreshed.append(artifact.id))
    job_id = _enqueue_recovery(store, blocks=["b0"], guide_cache_effort="low")
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), job_id))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, job_id)
        if not native_source_available and not valid_draft:
            assert job.status == "failed"
            assert job.result["failed_blocks"][0]["error"] == "translation_source_unconfirmed"
            assert not calls and not refreshed
            return
        assert job.status == "completed", (job.error, job.result)
        saved = db.query(store.models.LibraryArtifact).filter_by(kind="translation").one()
        assert saved.data["translation"] == "2007年，Clarke等⁶证明了内镜植入的可行性。"
        assert saved.data["source_block_text"] == source
        assert refreshed == [saved.id]
        assert len(calls) == (0 if valid_draft else 1)
        assert db.get(store.models.LibraryArtifact, "paid-crop").data["regions"][0]["translation"] == draft


def test_recovery_keeps_checked_draft_when_printed_citations_correct_its_source(store, tmp_path, monkeypatch):
    printed = _paper_with_native_lines(store, tmp_path)
    with store.db() as db:
        block = db.get(store.models.LibraryBlock, "b0")
        original = block.text
        region = {**block.meta, "kind": block.kind, "text": original,
                  "translation": "第一项结果[8]与独立结果[9]。"}
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    monkeypatch.setattr(citation_style, "verified_pdf_source", lambda *_: None)
    monkeypatch.setattr(guide, "find_shared", lambda *args, **kwargs: {"regions": [region]})
    async def unexpected(*args, **kwargs):
        pytest.fail("the original printed citations and paid draft already establish this translation")
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: unexpected)
    task = _enqueue_recovery(store, blocks=["b0"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, task).status == "completed"
        saved = db.query(store.models.LibraryArtifact).filter_by(kind="translation").one().data
        assert saved["source"] == printed and saved["source_block_text"] == original
        assert saved["translation"] == "第一项结果[3]与独立结果[9]。"


def test_translation_job_recovers_pdf_text_and_reuses_durable_receipt(store, tmp_path, monkeypatch):
    printed = _paper_with_native_lines(store, tmp_path)
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    calls, refreshed = [], []

    async def complete(model, system, prompt):
        original = json.loads(prompt)["paragraph"]
        assert "[8]" not in original and "[3]" not in original
        from open_webui.utils.library.translation_recovery import _PLACEHOLDER

        first, second = _PLACEHOLDER.findall(original)
        calls.append(prompt)
        return {"text": json.dumps({"translation": f"第一项结果{first}证实了假设，独立结果{second}支持了第二项结论。"}),
                "provider_response_id": "provider-receipt"}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(groups, "refresh_shared_guide_evidence", lambda db, paper, doc, job, artifact: refreshed.append(artifact.id))
    first = _enqueue_recovery(store, blocks=["b0", "b1"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), first))
    second = _enqueue_recovery(store, blocks=["b0"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), second))
    with store.db() as db:
        original = db.get(store.models.LibraryJob, first)
        retry = db.get(store.models.LibraryJob, second)
        saved = db.query(store.models.LibraryArtifact).filter_by(kind="translation").one()
        durable = db.query(store.models.LibraryArtifact).filter_by(kind="translation_recovery").filter(
            store.models.LibraryArtifact.data["status"].as_string() == "ready").one()
        assert original.status == "failed" and original.result["completed"] == 1
        assert original.result["failed_blocks"] == [{"block_id": "b1", "page_index": 0, "error": "translation_source_unconfirmed"}]
        assert retry.status == "completed"
        assert len(calls) == 1 and refreshed == [saved.id, saved.id]
        assert saved.data["source"] == printed and saved.data["source_block_text"] == printed.replace("[3]", "[8]")
        assert saved.data["translation"] == "第一项结果[3]证实了假设，独立结果[9]支持了第二项结论。"
        assert saved.data["native_repair"] and durable.data["status"] == "ready"
        assert saved.data["receipt"]["provider_response_id"] == "provider-receipt"
        assert db.get(store.models.LibraryBlock, "b0").text == saved.data["source_block_text"]


def test_explicit_retry_can_retranslate_added_citations(store, tmp_path, monkeypatch):
    _paper_with_native_lines(store, tmp_path)
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    calls = []

    async def complete(model, system, prompt):
        from open_webui.utils.library.translation_recovery import _PLACEHOLDER

        first, second = _PLACEHOLDER.findall(json.loads(prompt)["paragraph"])
        calls.append(prompt)
        added = "额外引用[99]。" if len(calls) == 1 else ""
        return {"text": json.dumps({"translation": f"第一项结果{first}，独立结果{second}。{added}"})}

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    task = _enqueue_recovery(store, blocks=["b0"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task)
        assert job.status == "failed" and job.result["failed_blocks"][0]["error"] == "translation_citations_changed"
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").count() == 0
        attempt = db.query(store.models.LibraryArtifact).filter_by(kind="translation_recovery").one()
        assert "第一项结果" in json.loads(attempt.data["receipt"]["text"])["translation"]
        assert attempt.data["status"] == "attempted"
    retry = _enqueue_recovery(store, blocks=["b0"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), retry))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, retry).status == "completed"
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").count() == 1
    assert len(calls) == 2


def test_translation_recovery_resumes_paid_output_before_validation(store, tmp_path, monkeypatch):
    from open_webui.utils.library import translation_recovery

    _paper_with_native_lines(store, tmp_path)
    monkeypatch.setattr(citation_style, "citation_styles", lambda *_: ("bracketed",))
    calls = []

    async def complete(model, system, prompt):
        first, second = translation_recovery._PLACEHOLDER.findall(json.loads(prompt)["paragraph"])
        calls.append(prompt)
        return {"text": json.dumps({"translation": f"第一项结果{first}，独立结果{second}。"})}

    original = translation_recovery._translate

    async def interrupted(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("interrupted after paid receipt")

    monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
    monkeypatch.setattr(translation_recovery, "_translate", interrupted)
    task = _enqueue_recovery(store, blocks=["b0"])
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    with store.db() as db:
        job = db.get(store.models.LibraryJob, task)
        assert job.status == "failed"
        job.status = "queued"
        db.commit()
    monkeypatch.setattr(translation_recovery, "_translate", original)
    asyncio.run(jobs.run_job(None, SimpleNamespace(id="owner"), task))
    with store.db() as db:
        assert db.get(store.models.LibraryJob, task).status == "completed"
        assert db.query(store.models.LibraryArtifact).filter_by(kind="translation").one().data["translation"] == "第一项结果[3]，独立结果[9]。"
    assert len(calls) == 1


def test_recovery_keeps_citations_with_claims_after_clause_reordering():
    from open_webui.utils.library import translation_recovery

    source = "Biological systems [including humans (3)] survive by self-propulsion (4) and food capture (5, 6)."
    block = {"id": "cilia", "page_index": 0, "kind": "paragraph", "text": source}

    async def complete(model, system, prompt):
        humans, movement, food = translation_recovery._PLACEHOLDER.findall(json.loads(prompt)["paragraph"])
        return {"text": json.dumps({"translation": f"通过自推进{movement}及捕获食物{food}，生物系统[包括人类{humans}]得以生存。"})}

    result = asyncio.run(translation_recovery._translate(block, source, ("parenthesized",), model_id="text",
        language="zh-CN", glossary={}, instructions="", complete=complete))
    assert result["translation"] == "通过自推进(4)及捕获食物(5, 6)，生物系统[包括人类(3)]得以生存。"


@pytest.mark.parametrize(("source", "translation"), [
    ("Errors reach 5 mm in many cases (6).", "在许多情况下误差达到 5 mm {number}。"),
    ("This was adopted in the 1960s (20).", "该技术在 20 世纪 60 年代被采用{number}。"),
    ("The forces are described by the following equations (55, 56).", "力由以下方程描述{number}。"),
    ("Substituting Eq. (9) gives the result.", "代入式{number}得到结果。"),
])
def test_recovery_preserves_ambiguous_numbers_even_when_translation_moves_them(source, translation):
    from open_webui.utils.library import translation_recovery

    block = {"id": "numbered", "page_index": 0, "kind": "paragraph", "text": source}

    async def complete(model, system, prompt):
        [number] = translation_recovery._PLACEHOLDER.findall(json.loads(prompt)["paragraph"])
        return {"text": json.dumps({"translation": translation.format(number=number)})}

    result = asyncio.run(translation_recovery._translate(block, source, ("parenthesized",), model_id="text",
        language="zh-CN", glossary={}, instructions="", complete=complete))
    number = citation_style._MARKER.search(source)[0]
    assert result["translation"] == translation.format(number=number)
