"""Synthetic scans verify recognition preparation and durable partial results."""

import json

import httpx
import pytest
from starlette.requests import Request

from test_library_api import setup, upload
from open_webui.models import library as models
from open_webui.utils.library import jobs


def task_request(setup):
    return Request({"type": "http", "method": "POST", "path": "/library/jobs",
                    "headers": [], "app": setup.app})


@pytest.mark.asyncio
async def test_opted_in_scan_recognition_preserves_text_and_prepares_search_without_repaying(setup, monkeypatch):
    from test_library_vision import mixed_pdf

    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    path = setup.tmp_path / "mixed.pdf"
    mixed_pdf(path)
    calls = []
    def gateway(request, user, *, job_id, purpose, **kwargs):
        assert user.id == "alice" and purpose == "recognize"
        async def complete(model_id, system, prompt, *, images, **kwargs):
            calls.append(json.loads(prompt)["page"])
            assert images[0].startswith("data:image/png;base64,")
            return {"text": json.dumps({"regions": [{"kind": "paragraph", "bbox": [70, 100, 800, 150],
                "text": "SCAN-6842: 18 of 20"}], "unreadable": False}), "model_id": model_id}
        return complete
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        await client.put("/library/settings", json={"recognition_model_id": "vision-model", "auto_recognize": True})
        paper = await upload(client, path.read_bytes())
        await jobs.run_job(task_request(setup), setup.user, paper["job"]["id"])
        with setup.db() as db:
            recognized = db.query(models.LibraryJob).filter_by(kind="recognize", paper_id=paper["id"]).one()
            recognition_id = recognized.id
            assert recognized.options["page_indices"] == [1]
            assert db.get(models.LibraryDocument, paper["document_id"]).status == "partial"
            assert db.query(models.LibraryJob).filter_by(kind="embed").count() == 0
        await jobs.run_job(task_request(setup), setup.user, recognition_id)
        with setup.db() as db:
            job = db.get(models.LibraryJob, recognition_id)
            assert job.status == "completed", job.error
            doc = db.get(models.LibraryDocument, paper["document_id"])
            assert doc.status == "ready" and doc.meta["needs_ocr_pages"] == []
            blocks = db.query(models.LibraryBlock).filter_by(document_id=doc.id, parse_version=doc.parse_version).all()
            assert any("Left one" in block.text and block.page_index == 0 for block in blocks)
            assert any("SCAN-6842" in block.text and block.page_index == 1 for block in blocks)
            assert db.query(models.LibraryJob).filter_by(kind="embed", status="queued").count() == 1
        again = (await client.post(f"/library/papers/{paper['id']}/jobs", json={"kind": "recognize", "model_id": "vision-model",
                                                  "options": {"page_indices": [1]}})).json()
        await jobs.run_job(task_request(setup), setup.user, again["id"])
        assert calls == [2]


@pytest.mark.asyncio
async def test_default_recognition_reclassifies_legacy_pages_and_reports_total_failure(setup, monkeypatch):
    from test_library_vision import mixed_pdf

    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    path = setup.tmp_path / "old-mixed.pdf"
    mixed_pdf(path)
    calls = []
    def gateway(*args, **kwargs):
        async def complete(model, system, prompt, *, images):
            calls.append(json.loads(prompt)["page"])
            return {"text": '{"regions":[],"unreadable":true}'}
        return complete
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client, path.read_bytes())
        await jobs.run_job(task_request(setup), setup.user, paper["job"]["id"])
        with setup.db() as db:
            doc = db.get(models.LibraryDocument, paper["document_id"])
            original_version = doc.parse_version
            doc.meta = {**doc.meta, "pages": [{key: value for key, value in page.items() if key != "extraction"}
                                               for page in doc.meta["pages"]]}
            db.commit()
        requested = (await client.post(f"/library/papers/{paper['id']}/jobs", json={"kind": "recognize",
                                                           "model_id": "vision-model"})).json()
        await jobs.run_job(task_request(setup), setup.user, requested["id"])
        saved = (await client.get(f"/library/jobs/{requested['id']}")).json()
        assert calls == [2] and saved["status"] == "failed" and saved["error"] == "recognition_incomplete"
        assert saved["result"]["failed_pages"] == [1]
        with setup.db() as db:
            doc = db.get(models.LibraryDocument, paper["document_id"])
            assert doc.parse_version == original_version
            assert doc.meta["failed_pages"] == [1]
            assert db.query(models.LibraryBlock).filter_by(document_id=doc.id, parse_version=original_version).count() > 0
