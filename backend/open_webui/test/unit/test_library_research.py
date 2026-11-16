"""Synthetic PDFs exercise the saved report pipeline; only model output is mocked."""

import json
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from starlette.requests import Request

from test_library_api import setup, upload
from open_webui.models import library as models
from open_webui.utils.library import graph_index, jobs, research, service, storage


def synthetic_pdf(text):
    import pymupdf
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_textbox((40, 40, 550, 740), text, fontsize=12)
        return doc.tobytes()


def task_request(setup):
    return Request({"type": "http", "method": "POST", "path": "/library/research",
                    "headers": [], "app": setup.app})


@pytest.mark.asyncio
async def test_saved_cross_paper_report_has_grounded_sources_graph_and_one_paid_call(setup, monkeypatch):
    from open_webui.routers import dsh_web

    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {"research-model": {"id": "research-model"}})
    paid = []

    def gateway(request, user, *, job_id, purpose):
        assert user.id == "alice" and purpose == "research"
        async def complete(model_id, system, prompt):
            data = json.loads(prompt)
            paid.append((job_id, model_id, data))
            evidence = data["evidence"]
            first = evidence[0]
            second = next(item for item in evidence if item["paper_id"] != first["paper_id"])
            assert first["paper_id"] == "P1" and second["paper_id"] == "P2"
            assert all("block_id" not in item for item in evidence)
            def proof(item):
                return ["Q1" if item is first else "Q2"]
            return {"text": json.dumps({"title": "Synthetic comparison",
                "quotes": {"Q1": [first["source_id"], first["text"][:120]],
                           "Q2": [second["source_id"], second["text"][:120]],
                           "Q3": [first["source_id"], "Alpha uses DatasetA"]},
                "summary": {"content": "The studies report different accuracy.", "evidence": proof(first) + proof(second)},
                "sections": [{"title": "Results", "claims": [
                    {"text": "Alpha uses DatasetA.", "evidence": proof(first)},
                    {"text": "Invented unsupported result.", "evidence": ["Q999"]},
                ]}],
                "comparisons": [
                    {"dimension": "Results", "paper_id": first["paper_id"], "content": "Accuracy is 81 percent.", "evidence": proof(first)},
                    {"dimension": "Results", "paper_id": second["paper_id"], "content": "Accuracy is 84 percent.", "evidence": proof(second)},
                ], "gaps": ["No independent replication is reported."], "next_questions": ["Test whether the gain generalizes."],
                "bibliography": [{"paper_id": first["paper_id"], "title": "Alpha Study", "authors": ["Invented Person"],
                                  "year": 2024, "evidence": proof(first)},
                                 {"paper_id": second["paper_id"], "title": None, "authors": [], "year": 1999, "evidence": proof(second)}],
                "graphs": [{"paper_id": first["paper_id"], "entities": [
                    {"name": "Alpha", "type": "method", "source_ids": [first["source_id"]]},
                    {"name": "DatasetA", "type": "dataset", "source_ids": [first["source_id"]]},
                ], "relations": [{"source": "Alpha", "target": "DatasetA", "predicate": "uses",
                    "evidence": ["Q3"]}]}],
            }), "model_id": model_id, "usage": {"total_tokens": 200}}
        return complete
    monkeypatch.setattr(jobs, "openwebui_complete", gateway)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        papers = []
        for text in ("Alpha Study 2024\nAlpha uses DatasetA. Accuracy is 81 percent. Small sample is a limitation.",
                     "Beta Study 2025\nBeta uses DatasetA. Accuracy is 84 percent. No external replication is reported."):
            paper = await upload(client, synthetic_pdf(text), f"study-{len(papers)}.pdf")
            await jobs.run_job(task_request(setup), setup.user, paper["job"]["id"])
            papers.append(paper)
        # Reuse an existing indexed relation without asking the synthesis model
        # to repeat its full source text or opaque graph IDs in the prompt.
        with setup.db() as db:
            document = db.get(models.LibraryDocument, papers[1]["document_id"])
            row = db.query(models.LibraryBlock).filter_by(document_id=document.id).first()
            block = {**service.block_dict(row, paper_id=papers[1]["id"]), "user_id": "alice",
                     "document_id": document.id, "parse_version": document.parse_version}
            graph = graph_index.validate_graph({"entities": [
                {"name": "Beta", "type": "method", "block_ids": [row.id]},
                {"name": "DatasetA", "type": "dataset", "block_ids": [row.id]},
            ], "relations": [{"source": "Beta", "target": "DatasetA", "predicate": "uses",
                "evidence": [{"block_id": row.id, "quote": "Beta uses DatasetA"}]}]},
                [block], user_id="alice", document_id=document.id, parse_version=document.parse_version)
            db.add(models.LibraryArtifact(id=str(uuid.uuid4()), user_id="alice", paper_id=papers[1]["id"],
                document_id=document.id, kind="graph", cache_key="existing-graph", model_id="research-model",
                source_version=f"{document.sha256}:{document.parse_version}", data=graph, created_at=int(time.time())))
            db.commit()
        form = {"paper_ids": [p["id"] for p in papers], "kind": "compare", "model_id": "research-model"}
        response = await client.post("/library/research", json=form)
        assert response.status_code == 200, response.text
        job = response.json()
        await jobs.run_job(task_request(setup), setup.user, job["id"])
        saved = (await client.get(f"/library/research/{job['id']}")).json()
        assert saved["status"] == "completed", saved
        report = saved["result"]
        assert len(paid) == 1 and paid[0][0] == job["id"]
        assert len(report["comparisons"]) == 10 and len(report["coverage"]) == 2
        assert sum(item["status"] == "supported" for item in report["comparisons"]) == 2
        assert report["citation_validation"]["rejected_statements"] == 1
        assert "Invented unsupported" not in str(report["sections"])
        assert report["bibliography"][0]["authors"] == []
        assert [item["year"] for item in report["timeline"]] == [2024]
        assert len(report["graph"]["relations"]) == 2
        proofs = [edge["evidence"][0] for edge in report["graph"]["relations"]]
        assert all(proof["page"] == 1 for proof in proofs)
        assert {proof["quote"] for proof in proofs} == {"Alpha uses DatasetA", "Beta uses DatasetA"}
        for item in report["citations"]:
            response = await client.get(f"/library/papers/{item['paper_id']}/evidence/{item['block_id']}")
            assert response.status_code == 200 and item["text"] in response.json()["text"]
        assert (await client.get("/library/research")).json()["items"][0]["id"] == job["id"]
        # A deliberate repeated request reuses the saved artifact; re-opening
        # reports never calls the provider or rebuilds the graph.
        again = (await client.post("/library/research", json=form)).json()
        await jobs.run_job(task_request(setup), setup.user, again["id"])
        assert len(paid) == 1
        assert (await client.get(f"/library/research/{again['id']}")).json()["result"]["cached"] is True
        setup.user.id = "bob"
        assert (await client.get(f"/library/research/{job['id']}")).status_code == 404
        assert (await client.get("/library/research")).json() == {"items": []}
        setup.user.id = "alice"
        await client.delete(f"/library/papers/{papers[1]['id']}")
        assert (await client.get(f"/library/research/{job['id']}")).status_code == 404
        assert (await client.get("/library/research")).json() == {"items": []}


@pytest.mark.asyncio
async def test_research_rechecks_secondary_revision_before_any_paid_call(setup, monkeypatch):
    from open_webui.routers import dsh_web
    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {"model": {"id": "model"}})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        papers = []
        for text in ("First synthetic study with source evidence.", "Second synthetic study with other evidence."):
            paper = await upload(client, synthetic_pdf(text))
            await jobs.run_job(task_request(setup), setup.user, paper["job"]["id"])
            papers.append(paper)
        job = (await client.post("/library/research", json={"paper_ids": [p["id"] for p in papers], "model_id": "model"})).json()
        with setup.db() as db:
            db.get(models.LibraryDocument, papers[1]["document_id"]).parse_version = "changed"
            db.commit()
        def gateway(*args, **kwargs):
            async def never(*args, **kwargs):
                raise AssertionError("Paid provider must not run on changed sources")
            return never
        monkeypatch.setattr(jobs, "openwebui_complete", gateway)
        await jobs.run_job(task_request(setup), setup.user, job["id"])
        saved = (await client.get(f"/library/research/{job['id']}")).json()
        assert saved["status"] == "failed" and saved["error"] == "research_sources_changed"


@pytest.mark.asyncio
async def test_opted_in_scan_recognition_preserves_text_and_prepares_search_without_repaying(setup, monkeypatch):
    from test_library_vision import mixed_pdf

    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    path = setup.tmp_path / "mixed.pdf"
    mixed_pdf(path)
    calls = []
    def gateway(request, user, *, job_id, purpose):
        assert user.id == "alice" and purpose == "recognize"
        async def complete(model_id, system, prompt, *, images):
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
