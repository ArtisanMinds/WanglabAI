import asyncio
import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, Request, UploadFile

from open_webui.models import library as models
from open_webui.models.groups import Group, GroupMember
from open_webui.routers import library_groups
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.utils.library import groups, service, storage, supplements


def pdf_bytes(text="Group results on workload and attention."):
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=700)
        page.insert_textbox(pymupdf.Rect(40, 70, 460, 150), text, fontsize=12)
        return pdf.tobytes()


@pytest.fixture
def guided(lab, monkeypatch):
    """A guide model in the settings and enough credit; workspace mirroring is not needed."""
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis, workspace

    async def mirrored(*_args):
        return {}

    monkeypatch.setattr(workspace, "publish_pdf", mirrored)
    monkeypatch.setattr(group_analysis, "balance", lambda _user_id: 100.0)
    monkeypatch.setattr(library_metadata, "_estimate", lambda *args, **kwargs: {"available": True, "low": 0.8, "high": 1.3})
    monkeypatch.setattr("open_webui.internal.db.get_db", lab.db)
    with lab.db() as db:
        # The site administrator designated root as the group's main manager (the PI), who pays.
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {**group.data["library"], "main_manager_id": "root"}}
        db.commit()
    return lab


async def fund(lab, http):
    """The group's papers are processed on the manager's account, with the manager's AI guide model."""
    act(lab, "root")
    await http.put("/library/settings", json={"translation_model_id": "vision-model", "target_language": "zh-CN"})
    act(lab, "alice")


async def direct_upload(http, content, name="s41586-paper.pdf", **params):
    return await http.post("/library/groups/lab/upload", params=params, files={"file": (name, content, "application/pdf")})


@pytest.mark.asyncio
@pytest.mark.parametrize("collection", ["shared", "output"])
async def test_article_type_is_shared_editable_and_filters_each_group_collection(guided, collection):
    async with client(guided) as http:
        act(guided, "alice")
        shares = []
        for index, article_type in enumerate(("report", "review", "review", None)):
            params = {"collection": collection, "auto_guide": False}
            if collection == "output":
                params["role"] = "led"
            if article_type:
                params["article_type"] = article_type
            response = await direct_upload(http, pdf_bytes(f"Paper {index} describes magnetic robots."), **params)
            assert response.status_code == 200, response.text
            share = response.json()
            shares.append(share)
            assert share["bib"].get("article_type") == article_type
            with guided.db() as db:
                saved = db.get(models.LibraryGroupShare, share["id"])
                if article_type:
                    assert "article_type" in saved.data["bib_edited"]
                    paper = db.get(models.LibraryPaper, saved.paper_id)
                    assert "article_type" in paper.metadata_json["bib"]["edited"]
        for method in ("get", "post"):
            filters = {"collection": collection, "article_type": "review", "limit": 1, "offset": 1}
            response = (await http.get("/library/groups/lab/shares", params=filters) if method == "get" else
                        await http.post("/library/groups/lab/shares/search", json=filters))
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["total"] == 2 and len(result["items"]) == 1
            assert result["items"][0]["bib"]["article_type"] == "review"
            assert result["article_types"] == ["review", "report"]
        graph = await http.post("/library/graph", json={"group_id": "lab", "collection": collection,
            "article_type": "review", "include_semantic_index": False})
        assert graph.status_code == 200, graph.text
        assert {paper["id"] for paper in graph.json()["papers"]} == {share["id"] for share in shares[1:3]}
        url = f"/library/groups/shares/{shares[0]['id']}"
        act(guided, "bob")
        assert (await http.patch(url, json={"bib": {"article_type": "comment"}})).status_code == 403
        act(guided, "root", "admin")
        changed = await http.patch(url, json={"bib": {"article_type": "comment"}})
        assert changed.status_code == 200, changed.text
        assert changed.json()["bib"]["article_type"] == "comment"
        cleared = await http.patch(url, json={"bib": {"article_type": None}})
        assert cleared.status_code == 200 and "article_type" not in cleared.json()["bib"]
        act(guided, "carol")
        assert (await http.get("/library/groups/lab/shares", params={"article_type": "review"})).status_code == 404


async def run_parse(lab, job):
    from starlette.requests import Request
    from open_webui.utils.library import jobs

    request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": lab.app, "state": {}})
    await jobs.run_job(request, SimpleNamespace(id=job["user_id"], role="user"), job["id"])


@pytest.mark.asyncio
async def test_upload_guide_estimate_uses_payer_model_and_prices_each_pdf(guided, monkeypatch):
    from open_webui.utils.library import guide_citation_repair, model_gateway

    catalog = {"vision-model": {"name": "Vision guide"}, "personal-model": {"name": "Personal guide"}}
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda _request, user: catalog)
    monkeypatch.setattr(guide_citation_repair, "quote", lambda model: .025 if model == "vision-model" else None)
    with guided.db() as db:
        for model_id, pages_cost, paper_cost in (("vision-model", 2.0, 0.5), ("personal-model", 1.0, 0.25)):
            db.add(models.LibraryJob(id=model_id, user_id="root", paper_id="finished-paper", kind="guide",
                status="completed", model_id=model_id, created_at=1, updated_at=1,
                result={"pages": 10, "pages_cost": pages_cost, "paper_cost": paper_cost, "graph_mode": "guide"}))
        db.commit()

    async with client(guided) as http:
        await fund(guided, http)
        await http.put("/library/settings", json={"translation_model_id": "personal-model"})
        endpoint = "/library/papers/upload-estimate"
        quote = (await http.post(endpoint, json={"group_id": "lab", "pages": [4, 6]})).json()
        assert (quote["model_name"], quote["payer_name"]) == ("Vision guide", "Root")
        assert quote["estimate"] == {"pages": 10, "available": True, "total": 3.0, "low": 2.4, "high": 3.95}
        assert quote["citation_repair_cost_per_pdf"] == .025
        personal = (await http.post(endpoint, json={"pages": [4, 6]})).json()
        assert (personal["model_name"], personal["payer_name"]) == ("Personal guide", "Alice")
        assert personal["estimate"] == {"pages": 10, "available": True, "total": 1.5, "low": 1.2, "high": 1.95}
        assert "citation_repair_cost_per_pdf" not in personal
        assert (await http.post(endpoint, json={"pages": [0]})).status_code == 422
        act(guided, "carol")
        assert (await http.post(endpoint, json={"group_id": "lab", "pages": [4]})).status_code == 404

    assert guided.scheduled == []
    with guided.db() as db:
        assert db.query(models.LibraryPaper).count() == 0
        assert db.query(models.LibraryJob).count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("group_upload, quote_kind", [(True, "matched"), (False, "matched"), (True, "different_model"),
                                                       (True, "too_low"), (False, "unquoted")])
async def test_upload_starts_citation_repair_only_with_matching_quote(lab, monkeypatch, group_upload, quote_kind):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis, guide_citation_repair, model_gateway

    monkeypatch.setattr("open_webui.internal.db.get_db", lab.db)
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_: {"vision-model": {}, "personal-model": {}})
    monkeypatch.setattr(guide_citation_repair, "quote", lambda _: .025)
    monkeypatch.setattr(library_metadata, "_guide_cost_estimates", lambda _db, _model, work:
                        [{"available": True, "total": 1, "low": .8, "high": 1.3} for _ in work])
    monkeypatch.setattr(group_analysis, "balance", lambda _: 100)
    with lab.db() as db:
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {**group.data["library"], "main_manager_id": "root"}}
        db.commit()

    async with client(lab) as http:
        await fund(lab, http)
        await http.put("/library/settings", json={"translation_model_id": "personal-model"})
        quote = (await http.post("/library/papers/upload-estimate", json={
            "pages": [1], **({"group_id": "lab"} if group_upload else {})})).json()
        assert quote["estimate"]["high"] == 1.325
        model_id = quote["model_id"]
        assert model_id == ("vision-model" if group_upload else "personal-model")
        params = {"auto_guide": True}
        if quote_kind != "unquoted":
            params.update(citation_repair_model_id="other-model" if quote_kind == "different_model" else model_id,
                          citation_repair_budget=.02 if quote_kind == "too_low" else quote["citation_repair_cost_per_pdf"])
        if group_upload:
            response = await direct_upload(http, pdf_bytes(), **params)
        else:
            response = await http.post("/library/papers", params=params, files={"file": ("paper.pdf", pdf_bytes(), "application/pdf")})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["guide"] == "started"
        with lab.db() as db:
            paper_id = db.get(models.LibraryGroupShare, result["id"]).paper_id if group_upload else result["id"]
            auto_guide = db.get(models.LibraryPaper, paper_id).metadata_json["auto_guide"]
            assert auto_guide.get("citation_repair_budget") == (.025 if quote_kind == "matched" else None)
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]
        await run_parse(lab, parse)
        [job] = guide_jobs(lab, paper_id)
        assert (job.model_id, job.user_id) == (model_id, "root" if group_upload else "alice")
        assert job.options.get("citation_repair_budget") == (.025 if quote_kind == "matched" else None)


@pytest.mark.asyncio
async def test_personal_upload_starts_guide_only_when_selected(guided):
    async with client(guided) as http:
        act(guided, "alice")
        await http.put("/library/settings", json={"translation_model_id": "personal-model"})
        plain = (await http.post("/library/papers", files={
            "file": ("plain.pdf", pdf_bytes("Only parse this paper."), "application/pdf")
        })).json()
        guided_paper = (await http.post("/library/papers?auto_guide=true", files={
            "file": ("guided.pdf", pdf_bytes("Read this paper with the user's model."), "application/pdf")
        })).json()
        assert "guide" not in plain and guided_paper["guide"] == "started"
        for job in list(guided.scheduled):
            await run_parse(guided, job)
        assert guide_jobs(guided, plain["id"]) == []
        [job] = guide_jobs(guided, guided_paper["id"])
        assert (job.user_id, job.model_id) == ("alice", "personal-model")


def guide_jobs(lab, paper_id):
    with lab.db() as db:
        return db.query(models.LibraryJob).filter_by(paper_id=paper_id, kind="guide").all()


@pytest.mark.asyncio
@pytest.mark.parametrize("collection", ["output", "shared"])
async def test_direct_upload_stays_in_the_group_and_starts_the_guide_once(guided, collection, monkeypatch):
    from open_webui.utils.library import model_gateway

    lab = guided
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda _request, user: {
        "vision-model": {"catalogProvider": "deepseek", "catalogModelId": "deepseek-flash"},
    } if user.id == "root" else {})
    async with client(lab) as http:
        await fund(lab, http)
        act(lab, "root")
        response = await http.put("/library/settings", json={"guide_reasoning_effort": "max"})
        assert response.status_code == 200
        act(lab, "alice")
        params = {"collection": collection, "tags": ["Workload"], "note": "Our study"}
        if collection == "output":
            assert (await direct_upload(http, pdf_bytes(), **params)).status_code == 422  # the role is required
            params["role"] = "led"
        response = await direct_upload(http, pdf_bytes(), **params)
        assert response.status_code == 200, response.text
        share = response.json()
        assert share["guide"] == "started" and share["collection"] == collection and share["tags"] == ["Workload"]
        assert not share["in_library"] and share["published"] is None
        if collection == "output":
            assert share["role"] == "led"
        else:
            assert share["sharer_name"] == "Alice"

        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id)
            assert paper.user_id == "root" and paper.metadata_json["group_upload"] == "lab"
            assert paper.metadata_json["auto_guide"]["model_id"] == "vision-model"
            paper_id = paper.id
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]

        # Not on any bookshelf: list, search, tags and folder counts.
        assert (await http.get("/library/papers")).json()["items"] == []
        assert (await http.get("/library/tags")).json()["items"] == []
        assert all(folder["paper_count"] == 0 for folder in (await http.get("/library/folders")).json()["items"])
        # The group lists it for every member.
        act(lab, "bob")
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares")).json()["items"]] == [share["id"]]

        act(lab, "alice")
        await run_parse(lab, parse)
        assert (await http.post("/library/search", json={"query": "workload attention"})).json()["items"] == []
        [guide] = guide_jobs(lab, paper_id)
        assert (guide.model_id, guide.options["target_language"], guide.status) == ("vision-model", "zh-CN", "queued")
        assert guide.options["_reasoning_effort"] == guide.options["_guide_cache_effort"] == "max"
        assert guide.user_id == "root"  # billed to the group's manager
        assert service.start_auto_guides("root", paper.document_id) == []
        assert len(guide_jobs(lab, paper_id)) == 1
        with lab.db() as db:
            assert "auto_guide" not in db.get(models.LibraryPaper, paper_id).metadata_json
            assert not db.get(models.LibraryGroupShare, share["id"]).data["published_complete"]

        # Saving it to my library adds my own entry over the same stored PDF; the group's paper stays.
        saved = (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).json()
        assert saved["id"] != paper_id and not saved["already"]
        assert [item["id"] for item in (await http.get("/library/papers")).json()["items"]] == [saved["id"]]
        with lab.db() as db:
            mine = db.get(models.LibraryDocument, db.get(models.LibraryPaper, saved["id"]).document_id)
            group_copy = db.get(models.LibraryDocument, paper.document_id)
            assert storage.get_document_path(mine).stat().st_ino == storage.get_document_path(group_copy).stat().st_ino


@pytest.mark.asyncio
async def test_member_processing_feed_separates_group_and_personal_queues(guided, monkeypatch):
    from open_webui.utils.library import graph_client

    monkeypatch.setattr(graph_client, "configured", lambda: True)
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        first = (await direct_upload(http, pdf_bytes("First paper"))).json()["id"]
        act(lab, "bob")
        second = (await direct_upload(http, pdf_bytes("Second paper"))).json()["id"]
        feed = "/library/processing?group_id=lab"
        assert set((await http.get(feed)).json()["items"]) == {first, second}
        with lab.db() as db:
            source = db.get(models.LibraryGroupShare, first)
            job = db.query(models.LibraryJob).filter_by(paper_id=source.paper_id, kind="parse").one()
            job.kind, job.status, job.result = "guide", "running", {"done":[0, 1], "stage":"pages", "total":5}
            db.commit()
        for member in ("alice", "bob", "root"):
            act(lab, member)
            jobs = (await http.get(feed)).json()["items"]
            assert jobs[first] == {"kind":"guide", "status":"running", "stage":"pages", "completed":2, "total":5}
            assert jobs[second]["status"] == "queued"
            assert (await http.get("/library/processing")).json()["items"] == {}
        with lab.db() as db:
            source = db.get(models.LibraryGroupShare, first)
            job = db.query(models.LibraryJob).filter_by(paper_id=source.paper_id, kind="guide").one()
            job.result = {**job.result, "stage": "graph", "graph_batches_done": 0, "graph_batches_total": 3}
            db.commit()
        jobs = (await http.get(feed)).json()["items"]
        assert jobs[first] == {"kind": "guide", "status": "running", "stage": "graph", "completed": 2, "total": 5,
                               "graph_batches_done": 0, "graph_batches_total": 3}
        assert "graph_batches_total" not in jobs[second]
        with lab.db() as db:
            source = db.get(models.LibraryGroupShare, first)
            document = db.get(models.LibraryDocument, source.document_id)
            document.page_count, document.parse_version = 1, "recognized-v1"
            version = f"{document.sha256}:{document.parse_version}"
            job = db.query(models.LibraryJob).filter_by(paper_id=source.paper_id, kind="guide").one()
            job.user_id, job.model_id = "root", "vision-model"
            job.status, job.error = "failed", "local_graph_queue_timeout"
            job.result = {**job.result, "done": [0], "total": 1, "source_version": version,
                          "pipeline": {"translations": {"status": "ready", "source_version": version}}}
            db.commit()
        act(lab, "bob")
        failure = (await http.get(feed)).json()["items"][first]
        assert failure["status"] == "failed" and "retry_job" not in failure
        for member in ("alice", "root"):
            act(lab, member)
            failure = (await http.get(feed)).json()["items"][first]
            assert failure["retry_job"]["retry_graph"] is True
        personal = await http.post("/library/papers", files={"file":("personal.pdf", pdf_bytes("Private"), "application/pdf")})
        paper_id = personal.json()["id"]
        personal_feed = (await http.get("/library/processing")).json()
        assert paper_id in personal_feed["items"]
        assert personal_feed["active_tasks"] == len((await http.get("/library/jobs?active=true")).json()["items"])
        assert "active_tasks" not in (await http.get(feed)).json()
        assert set((await http.get(feed)).json()["items"]) == {first, second}
        act(lab, "carol")
        assert (await http.get(feed)).status_code == 404
        assert (await http.get("/library/processing")).json() == {"revision": "0:0", "items": {}, "active_tasks": 0}


@pytest.mark.asyncio
async def test_direct_upload_shows_saved_failures_and_retries_only_unfinished_pages(guided):
    import pymupdf

    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        with pymupdf.open(stream=pdf_bytes(), filetype="pdf") as first, pymupdf.open() as pdf:
            pdf.insert_pdf(first)
            pdf.insert_pdf(first)
            content = pdf.tobytes()
        response = await direct_upload(http, content)
        assert response.status_code == 200, response.text
        share_id = response.json()["id"]
        feed = "/library/processing?group_id=lab"
        assert (await http.get(feed)).json()["items"][share_id]["kind"] == "parse"
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]
        await run_parse(lab, parse)
        with lab.db() as db:
            share = db.get(models.LibraryGroupShare, share_id)
            original = db.query(models.LibraryJob).filter_by(paper_id=share.paper_id, kind="guide").one()
            original.status, original.error = "failed", "recognition_incomplete"
            original.result = {"status": "partial", "pages": 1, "total_pages": 2,
                               "failed_pages": [1], "errors": {"1": "recognition_failed"}}
            original_id = original.id
            db.commit()

        path = f"/library/groups/shares/{share_id}/jobs/{original_id}/retry"
        act(lab, "bob")
        failed = (await http.get(feed)).json()["items"][share_id]
        assert failed == {"kind": "guide", "status": "failed", "stage": None, "completed": 1,
                          "total": 2, "error": "recognition_incomplete", "failed_pages": [1]}
        assert (await http.post(path)).status_code == 404
        for actor in ("root", "alice"):
            act(lab, actor)
            listed = (await http.get("/library/groups/lab/shares")).json()["items"][0]
            assert listed["processing"] == "failed"
            assert listed["processing_job"]["retry_job"]["id"] == original_id

        retried = await http.post(path)
        assert retried.status_code == 200, retried.text
        retried_id = retried.json()["id"]
        assert (await http.post(path)).json()["id"] == retried_id
        assert (await http.get(feed)).json()["items"][share_id]["status"] == "queued"
        with lab.db() as db:
            retry = db.get(models.LibraryJob, retried_id)
            assert retry.user_id == "root"
            assert retry.options["page_indices"] == [1]
            retry.status = "running"
            retry.result = {"stage": "pages", "done": [0], "total": 2,
                            "requested_total": 1, "retry_done": 0, "reused_pages": 1}
            db.commit()
        progress = (await http.get(feed)).json()["items"][share_id]
        assert progress == {"kind": "guide", "status": "running", "stage": "pages", "completed": 1,
                            "total": 2, "requested_total": 1, "retry_done": 0, "reused_pages": 1}
        with lab.db() as db:
            retry = db.get(models.LibraryJob, retried_id)
            retry.status = "completed"
            retry.updated_at += 1
            db.commit()
        assert (await http.get(feed)).json()["items"].get(share_id, {}).get("status") != "failed"


@pytest.mark.asyncio
async def test_direct_upload_skips_the_guide_without_a_model_or_credit(guided, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis

    lab = guided
    async with client(lab) as http:
        act(lab, "alice")
        skipped = (await direct_upload(http, pdf_bytes("First"), collection="output", role="participated")).json()
        assert (skipped["guide"], skipped["guide_reason"]) == ("skipped", "no_model")

        await fund(lab, http)
        monkeypatch.setattr(group_analysis, "balance", lambda _user_id: 1.0)
        monkeypatch.setattr(library_metadata, "_estimate", lambda *args, **kwargs: {"available": True, "low": 4, "high": 5})
        short = (await direct_upload(http, pdf_bytes("Second"), name="second.pdf")).json()
        assert (short["guide"], short["guide_reason"]) == ("skipped", "group_funding_required")
        third = pdf_bytes("Third")
        off = (await direct_upload(http, third, name="third.pdf", auto_guide="false")).json()
        assert "guide" not in off
        with lab.db() as db:
            assert not any("auto_guide" in (paper.metadata_json or {}) for paper in db.query(models.LibraryPaper))
        # The same PDF again in the same collection asks first, and reuses the group's paper.
        again = await direct_upload(http, third, name="third.pdf")
        assert again.status_code == 409 and again.json()["detail"]["code"] == "library_group_duplicate"
        assert (await direct_upload(http, third, name="third.pdf", duplicate_policy="add")).status_code == 200
        with lab.db() as db:
            assert db.query(models.LibraryPaper).filter(models.LibraryPaper.deleted_at.is_(None)).count() == 3
        act(lab, "bob")
        assert (await http.get("/library/notifications")).json()["items"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tags_edited", [False, True])
@pytest.mark.parametrize("archive_as_group", [False, True])
async def test_group_paper_dates_by_its_bibliography_and_publishes_the_finished_guide(guided, tags_edited, archive_as_group):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        now = int(time.time())
        with lab.db() as db:
            db.add(GroupMember(id="temporary-member", group_id="lab", user_id="carol", created_at=now, updated_at=now))
            db.commit()
        if archive_as_group:
            request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": lab.app, "state": {}})
            with BytesIO(pdf_bytes()) as file:
                share = await library_groups.publish_group_upload(request, "lab", BackgroundTasks(),
                    UploadFile(file, filename="upload.pdf"), lab.user, collection="output", role="led",
                    tags_edited=tags_edited, archive_as_group=True)
        else:
            share = (await direct_upload(http, pdf_bytes(), name="upload.pdf", collection="output", role="led",
                                         tags_edited=tags_edited)).json()
        assert share["user_id"] == (None if archive_as_group else "alice")
        assert share["published"] is None and share["shared_day"] is None
        act(lab, "bob")
        assert (await http.get("/library/notifications")).json()["items"] == []
        catalog = (await http.get("/library/groups/lab/shares", params={"collection": "output"})).json()
        assert catalog["total"] == 1 and catalog["day_counts"] == {}
        assert catalog["items"][0]["id"] == share["id"] and catalog["items"][0]["shared_day"] is None
        recent = (await http.get("/library/groups/lab/shares", params={"collection": "output", "days": 7})).json()
        assert recent["total"] == 0
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            assert row.data["published"] is None and row.data["dated_at"] is None and row.title == "upload"
            paper = db.get(models.LibraryPaper, row.paper_id)
            document = db.get(models.LibraryDocument, paper.document_id)
            assert paper.user_id == document.user_id == "root"
            if archive_as_group:
                assert "submitted_by" not in row.data and "published_by" not in row.data
                assert row.data["log"][0]["by"] is None
            # The guide has checkpoints on the group's paper, under the paying manager.
            document.status, document.parse_version, document.page_count = "ready", "v1", 1
            version = f"{document.sha256}:v1"
            paper.metadata_json = {key: value for key, value in paper.metadata_json.items() if key != "auto_guide"}
            db.add(models.LibraryBlock(id="b0", document_id=document.id, user_id="root", page_index=0, block_index=0,
                                       text="Workload", kind="text", meta={}, parse_version="v1"))
            for kind, data in (("guide_paper", {"bib": {"title": "Workload and attention", "year": 2024, "month": 3,
                                                          "categories": ["认知负荷"]},
                                                "guide": [{"title": "Findings", "content": "Attention drops."}]}),
                               ("translation", {"block_id": "b0", "source": "Workload",
                                                "translation": "负荷", "target_language": "zh-CN"})):
                db.add(models.LibraryArtifact(id=kind, paper_id=paper.id, document_id=document.id, user_id="root",
                                              kind=kind, cache_key=kind, model_id="vision-model", source_version=version,
                                              data=data, created_at=int(time.time())))
            db.query(models.LibraryJob).update({"status": "completed"})
            options = {"_guide_group_id": "lab", "_source_revision": document.sha256}
            db.add(models.LibraryJob(id="first-attempt", user_id="root", paper_id=paper.id,
                kind="guide", status="running", options=options, lease_token="first-lease",
                lease_until=now + 300, created_at=now, updated_at=now))
            db.commit()

        assert (await http.get("/library/notifications")).json()["items"] == []
        result = {"source_version": version, "paper_key": "guide_paper"}
        assert service.finish_job("first-attempt", "root", "first-lease", "failed", result, error="interrupted")
        assert (await http.get("/library/groups/lab/shares")).status_code == 200
        assert (await http.get("/library/notifications")).json()["items"] == []
        with lab.db() as db:
            db.add(models.LibraryJob(id="retry", user_id="root", paper_id=paper.id,
                kind="guide", status="running", options=options, lease_token="retry-lease",
                lease_until=now + 300, created_at=now, updated_at=now))
            # A member who left before the guide was published receives no notice.
            groups.remove_members(db, "lab", ["carol"], by_admin="root")
            db.commit()

        assert service.finish_job("retry", "root", "retry-lease", "completed", result)
        assert not service.finish_job("retry", "root", "retry-lease", "completed", result)
        [notice] = (await http.get("/library/notifications")).json()["items"]
        assert (notice["kind"], notice["title"], notice["share_id"], notice["actor_name"]) == (
            "output", "Workload and attention", share["id"], None if archive_as_group else "Alice")
        with lab.db() as db:
            notices = db.query(models.LibraryGroupNotification).filter_by(share_id=share["id"]).all()
            assert {row.user_id for row in notices} == ({"alice", "root", "bob"} if archive_as_group else {"root", "bob"})
            assert {row.actor_id for row in notices} == {None if archive_as_group else "alice"}
        listing = (await http.get("/library/groups/lab/shares")).json()
        [listed] = listing["items"]
        assert listing["sharers"] == ([] if archive_as_group else [{"user_id": "alice", "name": "Alice", "count": 1}])
        assert listed["title"] == "Workload and attention" and listed["shared_day"] == "2024-03-01"
        assert listed["bib"]["year"] == 2024
        assert listed["tags"] == ([] if tags_edited else ["认知负荷"])
        opened = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert opened["metadata"]["guide"]["sections"] == [{"title": "Findings", "content": "Attention drops."}]
        translations = (await http.get(f"/library/papers/{opened['id']}/artifacts", params={"kind": "translation"})).json()
        assert [item["data"]["translation"] for item in translations["items"]] == ["负荷"]
        with lab.db() as db:
            assert groups.output_stats(db, "lab")["years"] == [2024]


@pytest.mark.asyncio
@pytest.mark.parametrize(("sharer_id", "sharer_name"), [(None, "Former researcher"), ("carol", "Carol"), ("bob", "Bob")])
async def test_historical_shares_keep_names_and_dates_without_granting_membership(guided, sharer_id, sharer_name):
    async with client(guided) as http:
        act(guided, "root", "admin")
        request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": guided.app, "state": {}})
        stamp = int(time.time()) - 400 * 86400
        share = await library_groups.publish_group_upload(request, "lab", BackgroundTasks(),
            UploadFile(BytesIO(pdf_bytes()), filename="historical-paper.pdf"), guided.user,
            archive_as_group=True, sharer_id=sharer_id, sharer_name=sharer_name, created_at=stamp, auto_guide=False)
        assert share["user_id"] == sharer_id and share["sharer_name"] == sharer_name
        assert share["created_at"] == stamp and share["collection"] == "shared"
        with guided.db() as db:
            saved = db.get(models.LibraryGroupShare, share["id"])
            assert not saved.data["awaiting_paper_notice"]
            assert not db.query(GroupMember.id).filter_by(group_id="lab", user_id="carol").first()
            assert db.query(models.LibraryPaper).count() == 1
            assert db.query(models.LibraryGroupNotification).count() == 0
            assert service.group_copies(db, "bob", saved.sha256)[0]["sharer_name"] == sharer_name
            assert groups.group_stats(db, "lab", "all")["sharing_members"][0]["name"] == sharer_name
        act(guided, "bob")
        listing = (await http.get("/library/groups/lab/shares", params={"sharer": sharer_id or sharer_name})).json()
        assert [item["id"] for item in listing["items"]] == [share["id"]]
        assert listing["sharers"] == [{"user_id": sharer_id or sharer_name, "name": sharer_name, "count": 1}]
        act(guided, "carol")
        assert (await http.post(f"/library/groups/shares/{share['id']}/library")).status_code == 404
        with guided.db() as db:
            with pytest.raises(HTTPException) as denied:
                groups.share_paper(db, "bob", "lab", "unused", archive_as_group=True,
                    created_at=stamp, sharer_name="Former researcher", note="", include_translations=False, include_annotations=False)
            assert denied.value.status_code == 403


@pytest.mark.asyncio
async def test_maintenance_archive_keeps_paper_and_attachment_attribution_private(guided):
    async with client(guided) as http:
        paper = (await http.post("/library/papers", files={"file": ("source.pdf", pdf_bytes(), "application/pdf")})).json()
        path = f"/library/papers/{paper['id']}/supplements"
        source_file = (await http.post(path, params={"name": "numbers.csv"}, content=b"x,y\n1,2\n")).json()
        assert source_file["added_by"] == "alice"
        options = {"note": "", "include_annotations": False, "include_translations": False, "archive_as_group": True}
        with guided.db() as db:
            with pytest.raises(HTTPException) as wrong_collection:
                groups.share_paper(db, "alice", "lab", paper["id"], **options)
            assert wrong_collection.value.status_code == 422
            with pytest.raises(HTTPException) as outsider:
                groups.share_paper(db, "carol", "lab", paper["id"], collection="output", output={"role": "led"}, **options)
            assert outsider.value.status_code == 404
            archived, _ = groups.share_paper(db, "alice", "lab", paper["id"], collection="output", output={"role": "led"}, **options)
            share_id = archived.id
            assert archived.paper_id == paper["id"] and archived.user_id is None
            assert supplements.items_of(archived)[0]["added_by"] is None
            assert supplements.items_of(db.get(models.LibraryPaper, paper["id"]))[0]["added_by"] == "alice"
            db.commit()
            [copy] = service.group_copies(db, "bob", archived.sha256)
            assert copy["share_id"] == share_id and copy["sharer_name"] is None

        sent = False

        async def receive():
            nonlocal sent
            body = b"group data" if not sent else b""
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": guided.app, "state": {}}, receive)
        added = await library_groups.publish_group_supplement(request, share_id, BackgroundTasks(), guided.user,
                                                               name="group.txt", archive_as_group=True)
        assert added["added_by"] is None and added["added_by_name"] == ""
        base = f"/library/groups/shares/{share_id}"
        regular = (await http.post(base + "/supplements", params={"name": "manual.txt"}, content=b"manual addition")).json()
        assert regular["added_by"] == "alice"
        [created] = (await http.get("/library/groups/lab/log", params={"share_id": share_id, "action": "shared"})).json()["items"]
        assert created["user_id"] is None and created["collection"] == "output"
        log = (await http.get("/library/groups/lab/log", params={"share_id": share_id, "action": "supplement_added"})).json()["items"]
        assert {entry["supplement"]["name"]: entry["user_id"] for entry in log} == {added["name"]: None, regular["name"]: "alice"}
        assert (await http.get(base + "/citation", params={"format": "bibtex"})).status_code == 200
        assert (await http.get(base + f"/supplements/{added['id']}/content")).content == b"group data"


def test_supplement_classes():
    cases = {
        ("Biosafety Certificate.pdf", "pdf"): "archive", ("IRB_approval_2023.pdf", "pdf"): "archive",
        ("Animal protocol.pdf", "pdf"): "archive", ("ethics statement.pdf", "pdf"): "archive",
        ("Informed consent form.pdf", "pdf"): "archive", ("Software license.pdf", "pdf"): "archive",
        ("伦理批件.pdf", "pdf"): "archive", ("知情同意书.pdf", "pdf"): "archive", ("生物安全许可证书.pdf", "pdf"): "archive",
        ("实验动物备案.pdf", "pdf"): "archive", ("技术服务合同.pdf", "pdf"): "archive",
        ("Supplementary Information.pdf", "pdf"): "archive", ("mmc1.pdf", "pdf"): "archive",
        ("Methods appendix (third version).pdf", "pdf"): "archive",
        ("公众号文章.pdf", "pdf"): "index", ("WeChat article.pdf", "pdf"): "index",
        ("微信推送.pdf", "pdf"): "index",
        ("Movie S1.mp4", "video"): "archive", ("Data S1.xlsx", "data"): "archive", ("code.zip", "archive"): "archive",
        ("figure.png", "image"): "archive",
    }
    assert {key: supplements.default_processing(*key) for key in cases} == cases


@pytest.mark.asyncio
@pytest.mark.parametrize(("filename", "options", "display", "category"), [
    ("Research report.pdf", {"category": "wechat"}, "wechat1.pdf", "wechat"),
    ("WeChat report.pdf", {"processing": "index"}, "supplement1.pdf", None),
])
async def test_indexed_supplement_is_searchable_by_a_member_without_a_guide(guided, filename, options, display, category, monkeypatch):
    import pymupdf
    from open_webui.utils.library import semantic

    vector = [1.0] + [0.0] * (semantic.DIMENSION - 1)

    monkeypatch.setattr(semantic, "get_db", guided.db)
    monkeypatch.setattr(semantic, "configured", lambda: True)
    monkeypatch.setattr(semantic, "_request", lambda _route, payload, **_kwargs: {
        "model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
        "dimension": semantic.DIMENSION, "vectors": [vector] * len(payload["texts"]),
    })

    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes("Main work discusses cerebral dynamics."),
                                     auto_guide=False)).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        with pymupdf.open() as pdf:
            for text in ("A supplementary report describes quasistatic calibration.",
                         "The verification repeats quasistatic calibration."):
                pdf.new_page().insert_text((50, 80), text)
            response = await http.post(base, params={"name": filename, **options}, content=pdf.tobytes())
        assert response.status_code == 200, response.text
        item = response.json()
        assert (item["name"], item["category"]) == (display, category)
        assert item["processing"] == "index" and item["state"] == "running" and "guide" not in item
        parse = next(job for job in lab.scheduled if job["kind"] == "parse" and job["options"].get("local_index"))
        await run_parse(lab, parse)
        with lab.db() as db:
            jobs = {job.kind: service.record_dict(job) for job in db.query(models.LibraryJob).filter_by(paper_id=parse["paper_id"])}
            assert set(jobs) == {"parse", "embed"}
            graph = db.query(models.LibraryArtifact).filter_by(paper_id=parse["paper_id"], kind="graph").one()
            assert graph.data["method"] == "local_passages"
            assert any(node["label"] == "quasistatic" and len(node["block_ids"]) == 2 for node in graph.data["entities"])
        act(lab, "bob")
        assert (await http.get(base)).json()["items"][0]["state"] == "running"
        opened = await http.post(f"{base}/{item['id']}/paper")
        assert opened.status_code == 200, opened.text
        await run_parse(lab, jobs["embed"])
        assert (await http.get(base)).json()["items"][0]["state"] == "done"
        main = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        response = await http.post("/library/search", json={"query": "quasistatic calibration", "paper_ids": [main["id"]]})
        assert response.status_code == 200, response.text
        result = response.json()
        assert any(hit["page"] in {1, 2} and display[:-4] in hit["title"] for hit in result["items"])
        assert result["retrieval"]["graph_entities"] > 0
        with lab.db() as db:
            member_doc = db.query(models.LibraryPaper).filter_by(id=result["items"][0]["paper_id"]).one()
            assert member_doc.user_id == "bob"
            assert semantic.readiness(db, "bob", paper_ids=[member_doc.id])["indexed_blocks"] == 2
            assert db.query(models.LibraryArtifact).filter_by(paper_id=member_doc.id, kind="translation").count() == 0


@pytest.mark.asyncio
async def test_group_upload_numbers_neutral_wechat_pdfs_and_renames_without_processing_again(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes(), auto_guide=False)).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        lab.scheduled.clear()
        for number, filename in enumerate(("Report.pdf", "Interview.pdf"), 1):
            response = await http.post(base, params={"name": filename, "category": "wechat", "processing": "translate"},
                                       content=pdf_bytes(f"Article number {number}."))
            assert response.status_code == 200
            item = response.json()
            assert (item["name"], item["category"], item["processing"]) == (f"wechat{number}.pdf", "wechat", "index")
        ordinary = await http.post(base, params={"name": "WeChat draft.pdf", "processing": "archive"},
                                   content=pdf_bytes("Private draft."))
        assert ordinary.status_code == 200
        assert (ordinary.json()["name"], ordinary.json()["category"]) == ("supplement1.pdf", None)
        scheduled = [(job["id"], job["paper_id"]) for job in lab.scheduled if job["kind"] == "parse"]
        assert len(scheduled) == 2
        with lab.db() as db:
            before = db.query(models.LibraryJob).count()

        edit = f"{base}/{item['id']}"
        act(lab, "bob")
        assert (await http.patch(edit, json={"name": "Unapproved.pdf"})).status_code == 403
        act(lab, "alice")
        renamed = await http.patch(edit, json={"name": "Interview transcript.pdf"})
        assert renamed.status_code == 200
        assert (renamed.json()["name"], renamed.json()["category"]) == ("Interview transcript.pdf", "wechat")
        assert (await http.patch(edit, json={"processing": "translate"})).status_code == 422
        act(lab, "root")
        assert (await http.patch(edit, json={"name": "Final interview.pdf"})).status_code == 200
        with lab.db() as db:
            assert db.query(models.LibraryJob).count() == before
        assert [(job["id"], job["paper_id"]) for job in lab.scheduled if job["kind"] == "parse"] == scheduled
        act(lab, "bob")
        assert [entry["name"] for entry in (await http.get(base)).json()["items"]] == [
            "wechat1.pdf", "Final interview.pdf", "supplement1.pdf"
        ]


@pytest.mark.asyncio
async def test_ordinary_attachments_are_archived_even_from_older_clients(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes())).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        lab.scheduled.clear()
        for mode in ({}, {"processing": "translate"}):
            result = await http.post(base, params={"name": "Appendix.pdf", **mode}, content=pdf_bytes("Appendix"))
            assert result.status_code == 200
            item = result.json()
            assert item["processing"] == "archive" and item["paper_id"] is None
            assert "guide" not in item and "summary" not in item
            assert (await http.patch(f"{base}/{item['id']}", json={"processing": "translate"})).status_code == 422
        assert not lab.scheduled


@pytest.mark.asyncio
async def test_personal_supplement_cannot_start_a_guide(guided):
    lab = guided
    async with client(lab) as http:
        act(lab, "alice")
        await http.put("/library/settings", json={"translation_model_id": "vision-model"})
        paper = (await http.post("/library/papers", files={"file": ("mine.pdf", pdf_bytes(), "application/pdf")})).json()
        base = f"/library/papers/{paper['id']}/supplements"
        item = (await http.post(base, params={"name": "伦理批件.pdf"}, content=pdf_bytes("Approval"))).json()
        assert (item["processing"], item["paper_id"]) == ("archive", None)
        assert (await http.patch(f"{base}/{item['id']}", json={"processing": "translate"})).status_code == 422
        # The supplement's paper sits beside its paper, not on the bookshelf.
        assert [entry["id"] for entry in (await http.get("/library/papers")).json()["items"]] == [paper["id"]]
        act(lab, "bob")
        assert (await http.patch(f"{base}/{item['id']}", json={"processing": "archive"})).status_code == 404


@pytest.mark.asyncio
async def test_removing_a_direct_upload_clears_the_groups_hidden_copies(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes())).json()
        item = (await http.post(f"/library/groups/shares/{share['id']}/supplements", params={"name": "SI.pdf", "processing": "index"},
                                content=pdf_bytes("Supplementary methods."))).json()
        kept = (await direct_upload(http, pdf_bytes("Another study on attention."), name="kept.pdf")).json()
        on_shelf = (await http.post(f"/library/groups/shares/{kept['id']}/save", json={})).json()["id"]
        with lab.db() as db:
            hidden = db.get(models.LibraryGroupShare, share["id"]).paper_id
            linked = db.query(models.LibraryPaper).filter(models.LibraryPaper.user_id == "root",
                                                          models.LibraryPaper.title == "supplement1").one().id

        act(lab, "root")
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        assert (await http.delete(f"/library/groups/shares/{kept['id']}")).status_code == 200
        with lab.db() as db:
            assert db.get(models.LibraryPaper, hidden).deleted_at is not None
            assert db.get(models.LibraryPaper, linked).deleted_at is not None
            # A paper the uploader saved to their bookshelf is theirs to keep.
            assert db.get(models.LibraryPaper, on_shelf).deleted_at is None


@pytest.mark.asyncio
async def test_without_a_main_manager_the_uploader_pays(guided):
    lab = guided
    with lab.db() as db:
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {key: value for key, value in group.data["library"].items() if key != "main_manager_id"}}
        db.commit()
    async with client(lab) as http:
        act(lab, "alice")
        share = (await direct_upload(http, pdf_bytes())).json()
        with lab.db() as db:
            assert db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id).user_id == "alice"


@pytest.mark.asyncio
async def test_conversations_about_a_shared_paper_are_paid_by_the_pi(guided, monkeypatch):
    from open_webui.utils.library import funding

    lab = guided
    monkeypatch.setattr(funding, "get_db", lab.db)
    monkeypatch.setattr("open_webui.utils.library.writing_tools.get_db", lab.db)
    monkeypatch.setattr(funding, "ENABLE_LIBRARY", True)
    async with client(lab) as http:
        act(lab, "alice")
        mine = (await http.post("/library/papers", files={"file": ("mine.pdf", pdf_bytes(), "application/pdf")})).json()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": mine["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        with lab.db() as db:
            for paper_id, chat in ((entry["id"], "chat-shared"), (mine["id"], "chat-own")):
                paper = db.get(models.LibraryPaper, paper_id)
                paper.metadata_json = {**paper.metadata_json, "library_chat_id": chat}
            db.commit()
    assert funding.chat_payer("chat-shared", "bob") == "root"
    # Reading in one's own library is paid by oneself; so is the PI's own conversation.
    assert funding.chat_payer("chat-own", "alice") is None
    assert funding.chat_payer("chat-shared", "root") is None
    with lab.db() as db:
        db.get(models.LibraryGroupShare, share["id"]).revoked_at = int(time.time())
        db.commit()
    assert funding.chat_payer("chat-shared", "bob") is None


@pytest.mark.asyncio
async def test_group_papers_keep_their_wechat_article_link(guided):
    lab = guided
    article = "https://mp.weixin.qq.com/s/group-news"
    async with client(lab) as http:
        act(lab, "alice")
        share = (await direct_upload(http, pdf_bytes(), collection="output", role="participated", links=[article])).json()
        assert share["links"] == [{"url": article, "kind": "wechat"}] and share["role"] == "participated"
        assert (await direct_upload(http, pdf_bytes("Other"), name="o.pdf", links=["ftp://x"])).status_code == 422
        act(lab, "root")
        edited = (await http.patch(f"/library/groups/shares/{share['id']}", json={"links": [article, "https://lab.example/news"]})).json()
        assert [item["kind"] for item in edited["links"]] == ["wechat", "web"]


async def lab_tables(lab, http):
    """Two group term tables; returns the second table's id."""
    act(lab, "root", "admin")
    saved = (await http.put("/library/groups/lab/settings", json={"glossaries": [
        {"id": "default", "name": "Methods", "instructions": "Keep abbreviations.", "terms": {"graph": "图谱"}},
        {"name": "Devices", "instructions": "Use model numbers as written.", "terms": {"eye tracker": "眼动仪"}},
    ]})).json()
    return saved["glossaries"][1]["id"]


@pytest.mark.asyncio
async def test_upload_guide_uses_the_uploaders_terms_and_language_not_the_payers(guided):
    lab = guided
    async with client(lab) as http:
        devices = await lab_tables(lab, http)
        await fund(lab, http)
        act(lab, "root")
        await http.put("/library/settings", json={"glossary": {"workload": "PI 负荷"}, "translation_instructions": "PI style"})
        act(lab, "alice")
        await http.put("/library/settings", json={"glossary": {"workload": "负荷"}, "target_language": "en",
                                                  "glossary_tables_off": [f"lab:{devices}"]})
        share = (await direct_upload(http, pdf_bytes())).json()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id)
            options = paper.metadata_json["auto_guide"]
        assert options["glossary"] == {"graph": "图谱", "workload": "负荷"} and options["target_language"] == "en"
        assert "Keep abbreviations" in options["instructions"] and "model numbers" not in options["instructions"]
        assert "PI" not in options["instructions"]
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]
        await run_parse(lab, parse)
        [guide] = guide_jobs(lab, paper.id)
        assert guide.user_id == "root" and guide.model_id == "vision-model"
        assert guide.options["glossary"] == {"graph": "图谱", "workload": "负荷"} and guide.options["target_language"] == "en"

        # Leaving out my own glossary is a saved choice the next upload follows.
        await http.put("/library/settings", json={"personal_glossary": False})
        assert (await http.get("/library/settings")).json()["personal_glossary"] is False
        second = (await direct_upload(http, pdf_bytes("Second"), name="second.pdf")).json()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, second["id"]).paper_id)
            assert paper.metadata_json["auto_guide"]["glossary"] == {"graph": "图谱"}


async def shared_with_guide(lab, http):
    from open_webui.test.unit.test_library_groups import parsed_paper

    act(lab, "alice")
    await http.put("/library/settings", json={"translation_model_id": "vision-model", "glossary": {"workload": "负荷"}})
    paper = await parsed_paper(lab, http, translated=False)
    response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "auto_guide": True})
    assert response.status_code == 200, response.text
    return paper, response.json()


@pytest.mark.asyncio
async def test_member_guide_on_a_shared_paper_is_billed_to_the_pi(guided, monkeypatch):
    from starlette.requests import Request
    from open_webui.models.users import Users
    from open_webui.utils.library import group_analysis, jobs, model_gateway

    lab = guided
    checked = []
    monkeypatch.setattr(group_analysis, "balance", lambda user_id: checked.append(user_id) or (100.0 if user_id == "root" else 0.0))
    async with client(lab) as http:
        paper, share = await shared_with_guide(lab, http)
        assert share["guide"] == "started" and checked == ["root"]
        [guide] = guide_jobs(lab, paper["id"])
        # The job, its results and its terms stay the member's; only the payer is the PI.
        assert guide.user_id == "alice" and guide.options["_payer_id"] == "root"
        assert guide.options["_guide_group_id"] == "lab"
        assert guide.options["glossary"] == {"workload": "负荷"}

        # A client cannot name a payer.
        monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_args: {"vision-model": {}})
        own = (await http.post(f"/library/papers/{paper['id']}/jobs", json={
            "kind": "guide", "model_id": "vision-model", "options": {"_payer_id": "root", "_guide_group_id": "elsewhere"}})).json()
        assert "_payer_id" not in own["options"] and "_guide_group_id" not in own["options"]

        billed = []

        def gateway(_request, payer, **_kwargs):
            billed.append(payer.id)
            raise ValueError("payer_checked")

        monkeypatch.setattr(jobs, "openwebui_complete", gateway)
        monkeypatch.setattr(Users, "get_user_by_id", lambda user_id: SimpleNamespace(id=user_id) if user_id == "root" else None)
        request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": lab.app, "state": {}})
        with lab.db() as db:
            translate = service.enqueue_job(db, "alice", paper["id"], "translate", "vision-model", {}, payer_id="root")
            orphan = service.enqueue_job(db, "alice", paper["id"], "translate", "vision-model", {"block_ids": ["b0"]},
                                         payer_id="gone")
            db.commit()
            translate_id, orphan_id = translate.id, orphan.id
        for job_id in (translate_id, orphan_id):
            await jobs.run_job(request, SimpleNamespace(id="alice", role="user"), job_id)
        assert billed == ["root"]
        with lab.db() as db:
            assert db.get(models.LibraryJob, translate_id).error == "payer_checked"
            # A payer who no longer exists fails the job instead of charging the member.
            assert db.get(models.LibraryJob, orphan_id).error == "group_payer_unavailable"


@pytest.mark.asyncio
async def test_member_pays_for_a_shared_paper_guide_without_a_main_manager(guided, monkeypatch):
    from open_webui.utils.library import group_analysis

    lab = guided
    with lab.db() as db:
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {key: value for key, value in group.data["library"].items()
                                                if key != "main_manager_id"}}
        db.commit()
    checked = []
    monkeypatch.setattr(group_analysis, "balance", lambda user_id: checked.append(user_id) or 100.0)
    async with client(lab) as http:
        paper, share = await shared_with_guide(lab, http)
    assert share["guide"] == "started" and checked == ["alice"]
    [guide] = guide_jobs(lab, paper["id"])
    assert guide.user_id == "alice" and "_payer_id" not in guide.options


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "running", "unfunded", "historical"])
async def test_publishing_a_personal_guide_transfers_only_settled_receipts(guided, monkeypatch, status):
    from decimal import Decimal

    from open_webui.models.credits import (
        LIBRARY_GUIDE_TRANSFER_PREFIX, AddCreditForm, Credit, CreditLog, Credits, SetCreditFormDetail,
    )
    from open_webui.test.unit.test_library_groups import parsed_paper, seed_published_guide
    from open_webui.utils.library import funding
    from open_webui.utils.new_api_billing import NEW_API_QUOTA_PER_UNIT

    def charge(db, job_id, request_id, quota):
        Credits.apply_credit_delta(db, AddCreditForm(user_id="alice", amount=-Decimal(quota) / NEW_API_QUOTA_PER_UNIT,
            detail=SetCreditFormDetail(api_params={"library_job_id": job_id},
                usage={"new_api_billing_source": "new_api", "new_api_quota": quota,
                       "new_api_request_id": request_id})), f"provider:{request_id}")

    def balances(db):
        return {row.user_id: row.credit for row in db.query(Credit)}

    async with client(guided) as http:
        paper = await parsed_paper(guided, http, translated=False)
        with guided.db() as db:
            Credit.__table__.create(db.get_bind())
            CreditLog.__table__.create(db.get_bind())
            now = int(time.time())
            for user_id, balance in (("alice", 10), ("root", 0.5 if status == "unfunded" else 20), ("carol", 20)):
                db.add(Credit(id=user_id, user_id=user_id, credit=balance, updated_at=now, created_at=now))
            db.add(Group(id="other", user_id="carol", name="Other lab", description="",
                data={"library": {"enabled": True, "main_manager_id": "carol"}}, permissions={},
                created_at=now, updated_at=now))
            for user_id in ("alice", "carol"):
                db.add(GroupMember(id=f"other-{user_id}", group_id="other", user_id=user_id,
                                   created_at=now, updated_at=now))
            db.add(models.LibraryGroupMember(id="other-manager", group_id="other", user_id="carol", role="manager",
                                             profile={}, created_at=now, updated_at=now))
            db.flush()
            row = db.get(models.LibraryPaper, paper["id"])
            document = service.require_document(db, row)
            earlier = service.enqueue_job(db, "alice", row.id, "guide", "vision-model")
            earlier.status = "failed"
            guide = service.enqueue_job(db, "alice", row.id, "guide", "vision-model", {},
                                        idempotency_key=f"{service.GUIDE_RETRY_KEY}{earlier.id}")
            guide.status, guide.lease_until, guide.lease_token = (
                "running" if status == "running" else "completed", now + 300, "guide-token")
            if status != "running":
                guide.result = {"source_version": f"{document.sha256}:{document.parse_version}"}
                seed_published_guide(row, document)
                row.metadata_json = {**row.metadata_json, "guide": {**row.metadata_json["guide"],
                    "job_id": guide.id, "cost": 400}}
            charge(db, earlier.id, "earlier", 100000)
            charge(db, guide.id, "this-guide", 200000)
            charge(db, guide.id, "zero-price", 0)
            charge(db, "unrelated", "personal-translation", 50000)
            if status == "historical":
                group = db.get(Group, "lab")
                group.data = {**group.data, "library": {"enabled": True}}
            db.commit()
            guide_id, version = guide.id, f"{document.sha256}:{document.parse_version}"

        response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "auto_guide": True})
        if status == "unfunded":
            assert response.status_code == 402, response.text
            assert response.json()["detail"]["code"] == "group_funding_required"
            assert "No credits were transferred" in response.json()["detail"]["message"]
            with guided.db() as db:
                assert balances(db) == {"alice": Decimal("9.3"), "root": Decimal("0.5"), "carol": Decimal(20)}
                assert db.query(models.LibraryGroupShare).count() == 0
                assert db.query(CreditLog).count() == 4
                db.query(Credit).filter_by(user_id="root").update({Credit.credit: Decimal(20)})
                db.commit()
            response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "auto_guide": True})
        assert response.status_code == 200, response.text
        share_id = response.json()["id"]
        assert response.json()["guide"] == ("started" if status == "running" else "ready")
        with guided.db() as db:
            if status == "historical":
                from fastapi import HTTPException

                assert balances(db)["alice"] == Decimal("9.3")
                group = db.get(Group, "lab")
                group.data = {**group.data, "library": {"enabled": True, "main_manager_id": "root"}}
                db.commit()
                with pytest.raises(HTTPException, match="PI does not match"):
                    funding.reconcile_published_guide(db, share_id, guide_id, "carol")
                assert funding.reconcile_published_guide(db, share_id, guide_id, "root") == (2, Decimal("0.6"))
                assert balances(db)["alice"] == Decimal("9.3")
                assert funding.reconcile_published_guide(db, share_id, guide_id, "root", apply=True) == (2, Decimal("0.6"))
                db.commit()
                db.expire_all()
                assert funding.reconcile_published_guide(db, share_id, guide_id, "root", apply=True) == (0, Decimal(0))
            assert balances(db) == {"alice": Decimal("9.9"), "root": Decimal("19.4"), "carol": Decimal(20)}
            assert db.query(models.LibraryJob).filter_by(paper_id=paper["id"], kind="guide").count() == 2

        if status == "running":
            assert funding.guide_call_payer(guide_id, paper["id"], guided.user).id == "root"
            with guided.db() as db:
                # A model request sent before the share can settle after the share commits.
                charge(db, guide_id, "in-flight", 150000)
                db.commit()

            def apply(db, _job):
                row = db.get(models.LibraryPaper, paper["id"])
                seed_published_guide(row, service.require_document(db, row))
                row.metadata_json = {**row.metadata_json, "guide": {**row.metadata_json["guide"],
                    "job_id": guide_id, "paper_key": "synthesized-guide"}}

            assignment = funding.shared_guide_assignment
            reads = []

            def concurrently_adopted(db, job_id, paper_id):
                reads.append(job_id)
                return assignment(db, job_id, paper_id) if len(reads) > 1 else None

            with monkeypatch.context() as patch:
                patch.setattr(funding, "shared_guide_assignment", concurrently_adopted)
                assert service.finish_job(guide_id, "alice", "guide-token", "completed",
                    {"paper_key": "synthesized-guide", "source_version": version}, apply=apply)
            with guided.db() as db:
                assert balances(db) == {"alice": Decimal("9.9"), "root": Decimal("19.1"), "carol": Decimal(20)}
                assert db.get(models.LibraryGroupShare, share_id).data["settled_guide_job"] == guide_id

        act(guided, "root", "admin")
        assert (await http.delete(f"/library/groups/shares/{share_id}")).status_code == 200
        act(guided, "alice")
        publications = await asyncio.gather(*(http.post(f"/library/groups/{group_id}/shares", json={"paper_id": paper["id"]})
                                               for group_id in ("lab", "other")))
        assert all(item.status_code == 200 for item in publications), [item.text for item in publications]
        with guided.db() as db:
            assert balances(db) == {"alice": Decimal("9.9"),
                                    "root": Decimal("19.1" if status == "running" else "19.4"), "carol": Decimal(20)}
            assert db.query(CreditLog).filter(CreditLog.idempotency_key.startswith(LIBRARY_GUIDE_TRANSFER_PREFIX)).count() == (
                6 if status == "running" else 4)
