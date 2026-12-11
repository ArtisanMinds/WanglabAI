from contextlib import contextmanager
from decimal import Decimal
import asyncio
import hashlib
import json
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from open_webui.models import library as models
from open_webui.models.access_grants import AccessGrant
from open_webui.models.library_writing import (
    WritingAnnotation, WritingBlob, WritingBlobChunk, WritingChange, WritingFile, WritingMember, WritingProject, WritingRevision,
    WritingViewer,
)
from open_webui.models.folders import Folder
from open_webui.models.chats import Chat
from open_webui.models.groups import Group, GroupMember
from open_webui.models.users import User
from open_webui.routers import library
from open_webui.utils.library import service, storage, workspace
from open_webui.utils.library import semantic
from open_webui.utils.library import dispatcher

PDF = b"%PDF-1.7\n" + b"0123456789" * 50 + b"\n%%EOF"
TABLES = (models.LibraryDocument, models.LibraryPaper, models.LibraryBlock, models.LibraryArtifact,
          models.LibraryNote, models.LibraryAnnotation, models.LibraryJob, models.LibrarySetting, models.LibraryEmbedding,
          models.LibraryGroupMember, models.LibraryGroupShare, models.LibraryGroupComment, models.LibraryGroupSetting,
          models.LibraryGroupNotification, AccessGrant, WritingProject, WritingMember, WritingBlob, WritingBlobChunk,
          WritingFile, WritingRevision, WritingAnnotation, WritingChange, WritingViewer)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'library.db'}", connect_args={"check_same_thread": False})
    for model in TABLES:
        model.__table__.create(engine)
    for model in (Folder, Chat, Group, GroupMember, User):
        model.__table__.create(engine)

    @contextmanager
    def get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(library, "get_db", get_db)
    monkeypatch.setattr(service, "get_db", get_db)
    monkeypatch.setattr(dispatcher, "get_db", get_db)
    monkeypatch.setattr(workspace, "get_db", get_db)
    monkeypatch.setattr(semantic, "get_db", get_db)
    monkeypatch.delenv("LIBRARY_SEMANTIC_URL", raising=False)
    monkeypatch.delenv("LIBRARY_SEMANTIC_TOKEN", raising=False)
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    scheduled = []
    monkeypatch.setattr(library, "_schedule", lambda _tasks, _request, _user, job: scheduled.append(job))
    user = SimpleNamespace(id="alice", role="user")
    from open_webui.routers import agent_files
    files = {}

    async def prepare(_request, current_user, scope):
        files.setdefault((str(current_user.id), scope.root), {})
        return {"root": scope.root, "supported": True}

    async def listing(_request, current_user, _directory, scope):
        return {"entries": [{"name": name, "path": name} for name in files.get((str(current_user.id), scope.root), {})]}

    async def write(request, current_user, _directory, scope):
        form = await request.form()
        upload = form["file"]
        content = await upload.read()
        files.setdefault((str(current_user.id), scope.root), {})[upload.filename] = content
        return {"path": upload.filename, "size": len(content)}

    def relocate(user_id, source_root, source, target_root, destination):
        from open_webui.models.folders import Folders
        with get_db() as db:
            old, new = source_root + "/" + source, target_root + "/" + destination
            Folders.relocate_workspace_directories(user_id, old, new, db=db)
            workspace.relocate_papers(db, user_id, old, new)
            db.commit()

    async def move(request, current_user):
        payload = await request.json()
        with get_db() as db:
            from open_webui.models.folders import folder_workspace_bindings
            bindings = folder_workspace_bindings(db.query(Folder).filter_by(user_id=str(current_user.id)).all())
            source_root = bindings[payload["folder_id"]].root
            target_root = bindings[payload["destination_scope"]["folder_id"]].root
        source, target = files[(str(current_user.id), source_root)], files.setdefault((str(current_user.id), target_root), {})
        if payload["destination"] in target:
            raise HTTPException(409, "Destination already exists")
        target[payload["destination"]] = source.pop(payload["source"])
        relocate(str(current_user.id), source_root, payload["source"], target_root, payload["destination"])
        return {"source": payload["source"], "destination": payload["destination"]}

    async def proxy(request, current_user, terminal_path):
        assert terminal_path == "files/move"
        payload = await request.json()
        for (owner, root), content in list(files.items()):
            if owner == str(current_user.id) and (root == payload["source"] or root.startswith(payload["source"] + "/")):
                files[(owner, payload["destination"] + root[len(payload["source"]):])] = files.pop((owner, root))
        return payload, 200

    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", prepare)
    monkeypatch.setattr(agent_files, "_list", listing)
    monkeypatch.setattr(agent_files, "upload_to_workspace", write)
    monkeypatch.setattr(agent_files, "move_workspace_entry", move)
    monkeypatch.setattr(agent_files, "move_file_locations", relocate)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    app = FastAPI()
    app.include_router(library.router, prefix="/library")
    app.dependency_overrides[library.get_verified_user] = lambda: user
    yield SimpleNamespace(db=get_db, app=app, user=user, scheduled=scheduled, tmp_path=tmp_path, files=files)
    engine.dispose()


async def upload(client, content=PDF, filename="paper.pdf"):
    response = await client.post("/library/papers", files={"file": (filename, content, "application/pdf")})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_article_type_upload_filters_catalog_search_and_graph_before_pagination(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        papers = []
        for index, article_type in enumerate(("research", "review", "review", None)):
            response = await client.post("/library/papers", params={"article_type": article_type} if article_type else {},
                files={"file": (f"paper-{index}.pdf", PDF + str(index).encode(), "application/pdf")})
            assert response.status_code == 200, response.text
            paper = response.json()
            papers.append(paper)
            bib = paper["metadata"].get("bib") or {}
            assert bib.get("article_type") == article_type
            if article_type:
                assert "article_type" in bib["edited"]
            with setup.db() as db:
                doc = db.get(models.LibraryDocument, paper["document_id"])
                doc.status, doc.parse_version = "ready", "article-type-test"
                db.add(models.LibraryBlock(id=f"type-{index}", document_id=doc.id, user_id="alice", page_index=0,
                    block_index=0, text="Distinct magnetic robot evidence.", kind="paragraph", meta={},
                    parse_version=doc.parse_version))
                db.commit()
        for method in ("get", "post"):
            filters = {"article_type": "review", "page_size": 1, "page": 2, "timeline": True}
            response = (await client.get("/library/papers", params=filters) if method == "get" else
                        await client.post("/library/papers/search", json=filters))
            assert response.status_code == 200, response.text
            catalog = response.json()
            assert catalog["total"] == sum(day["count"] for day in catalog["days"]) == 2
            assert len(catalog["items"]) == 1
            assert catalog["items"][0]["metadata"]["bib"]["article_type"] == "review"
            assert catalog["article_types"] == ["research", "review"]
        wanted = {papers[1]["id"], papers[2]["id"]}
        for explicit in ([], [paper["id"] for paper in papers]):
            result = await client.post("/library/search", json={
                "query": "magnetic robot", "article_type": "review", "paper_ids": explicit})
            assert result.status_code == 200, result.text
            assert result.json()["items"]
            assert {item["paper_id"] for item in result.json()["items"]} <= wanted
        graph = await client.post("/library/graph", json={"article_type": "review", "include_semantic_index": False})
        assert graph.status_code == 200, graph.text
        assert {paper["id"] for paper in graph.json()["papers"]} == wanted
        setup.user.id = "bob"
        assert (await client.get("/library/papers", params={"article_type": "review"})).json()["article_types"] == []
        assert (await client.post("/library/search", json={"query": "magnetic robot", "article_type": "review",
            "paper_ids": [paper["id"] for paper in papers]})).json()["items"] == []


@pytest.mark.asyncio
async def test_reader_blocks_return_source_page_notes_without_private_fields(setup):
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((45, 220), "This is the main body of the paper.", fontsize=12)
        page.insert_text((45, 712), "* Data from a separate calibration.", fontsize=7)
        page.insert_text((45, 814), "Nature | Vol 645 | 11 September 2025 | 375", fontsize=8)
        pdf.new_page()
        content = pdf.tobytes()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client, content)
        with setup.db() as db:
            document = db.query(models.LibraryDocument).one()
            document.status, document.parse_version, document.page_count = "ready", "reader-notes-test", 2
            document.meta = {"pages": [{"page_index": 0, "metadata_regions": [
                {"region_id": "affiliation", "metadata_type": "affiliations", "text": "Example University",
                 "translation": "Private PI translation", "bbox": [0, 0, 1, 1], "bbox_source": "page"},
                {"region_id": "footer", "metadata_type": "header", "text": "Nature | Vol 645 | 375"},
            ]}, {"page_index": 1}]}
            for index, (identity, text, kind, bbox) in enumerate([
                    ("body", "This is the main body of the paper.", "paragraph", [.1, .25, .4, .28]),
                    ("footnote", "* Data from a separate calibration.", "paragraph", [.1, .83, .4, .86]),
                    ("page-number", "Nature | Vol 645 | 11 September 2025 | 375", "paragraph", [.1, .957, .4, .98]),
                    ("second-note", "[1] Another verified note", "footnote", [.1, .88, .4, .90]),
            ]):
                db.add(models.LibraryBlock(id=identity, document_id=document.id, user_id=setup.user.id,
                    page_index=0, block_index=index, text=text, kind=kind, bbox=bbox,
                    meta={}, parse_version=document.parse_version))
            db.commit()

        path = f"/library/papers/{paper['id']}/blocks"
        result = (await client.get(path, params={"page_index": 0, "limit": 1})).json()
        assert result["parse_version"] == "reader-notes-test"
        assert result["total"] == 1
        assert [row["id"] for row in result["items"]] == ["body"]
        assert {row["id"] for row in result["page_notes"]} == {"affiliation", "footnote", "second-note"}
        assert result["page_notes"][0] == {"id": "affiliation", "page_index": 0, "kind": "metadata",
                                           "metadata_type": "affiliations", "text": "Example University"}
        assert (await client.get(path, params={"page_index": 1})).json()["page_notes"] == []
        setup.user.id = "bob"
        assert (await client.get(path, params={"page_index": 0})).status_code == 404


@pytest.mark.asyncio
async def test_guide_job_resolves_default_once_and_preserves_explicit_library_preferences(setup, monkeypatch):
    from open_webui.utils.library import model_gateway

    flash = {"catalogProvider": "deepseek", "catalogModelId": "deepseek-flash"}
    catalog = {"library-flash": flash}
    setup.user.settings = {"wangh": {"reasoning_efforts": {"library-flash": "off"}}}
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_args: catalog)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        uploaded = await upload(client)
        with service.get_db() as db:
            document = db.query(models.LibraryDocument).one()
            document.status, document.parse_version = "ready", "test-parser"
            db.query(models.LibraryJob).update({"status": "completed"})
            db.commit()
        path = f"/library/papers/{uploaded['id']}/jobs"
        request = {"kind": "guide", "idempotency_key": "same-guide"}
        settings = (await client.get("/library/settings")).json()
        assert settings["translation_model_id"] is None
        assert settings["default_guide_model_id"] == "library-flash"
        assert settings["guide_reasoning_options"]["library-flash"]["default"] == "high"
        initial = (await client.post(path, json=request)).json()
        assert initial["model_id"] == "library-flash"
        assert initial["options"]["_reasoning_effort"] == "high"

        await client.put("/library/settings", json={"translation_model_id": "chosen-vision"})
        catalog.clear()
        replay = (await client.post(path, json=request)).json()
        assert replay["id"] == initial["id"]
        assert replay["options"]["_reasoning_effort"] == "high"
        chosen = (await client.post(path, json={"kind": "guide"})).json()
        assert chosen["model_id"] == "chosen-vision"
        assert "_reasoning_effort" not in chosen["options"]


@pytest.mark.asyncio
async def test_guide_effort_persists_for_its_model_and_allows_single_run_overrides(setup, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis, model_gateway

    catalog = {
        "library-flash": {"catalogProvider": "deepseek", "catalogModelId": "deepseek-flash"},
        "gemini": {"catalogProvider": "google", "catalogModelId": "gemini-3-flash-preview"},
        "vision": {},
    }
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_args: catalog)
    monkeypatch.setattr(library_metadata, "get_db", setup.db)
    monkeypatch.setattr(group_analysis, "balance", lambda _user: 10)
    monkeypatch.setattr(library_metadata, "_estimate", lambda *_args, reasoning_effort, **_kwargs:
                        {"available": True, "high": 0.1, "reuse_variant": reasoning_effort})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        uploaded = await upload(client)
        with setup.db() as db:
            document = db.query(models.LibraryDocument).one()
            document.status, document.parse_version = "ready", "test-parser"
            db.query(models.LibraryJob).update({"status": "completed"})
            db.commit()
        settings = "/library/settings"
        path = f"/library/papers/{uploaded['id']}"
        response = await client.put(settings, json={"translation_model_id": "gemini", "guide_reasoning_effort": "medium"})
        assert response.status_code == 200
        assert response.json()["guide_reasoning_options"]["gemini"]["levels"] == ["minimal", "low", "medium", "high"]
        assert response.json()["guide_reasoning_options"]["library-flash"]["default"] == "high"
        assert "vision" not in response.json()["guide_reasoning_options"]
        assert (await client.get(settings)).json()["guide_reasoning_effort"] == "medium"
        for options, expected in (({}, "medium"), ({"reasoning_effort": "low"}, "low"), ({"reasoning_effort": None}, None)):
            job = await client.post(path + "/jobs", json={"kind": "guide", "options": options})
            assert job.status_code == 200
            assert job.json()["options"].get("_reasoning_effort") == expected
            assert job.json()["options"].get("_guide_cache_effort") == expected
            quote = await client.post(path + "/guide/estimate", json={
                "model_id": "gemini", "target_language": "en", **options})
            assert quote.status_code == 200
            assert quote.json()["estimate"]["reuse_variant"] == expected
        invalid = await client.put(settings, json={"translation_model_id": "vision", "guide_reasoning_effort": "medium"})
        assert invalid.status_code == 422
        assert (await client.get(settings)).json()["guide_reasoning_effort"] == "medium"
        changed = await client.put(settings, json={"translation_model_id": "vision"})
        assert changed.json()["guide_reasoning_effort"] is None


@pytest.mark.asyncio
async def test_guide_estimate_reserves_citation_repair_only_for_new_pages(setup, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils import billing_policy, billing_settings, model_prices
    from open_webui.utils.library import group_analysis, guide, model_gateway

    monkeypatch.setattr(library_metadata, "get_db", setup.db)
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_: {"vision": {}})
    monkeypatch.setattr(group_analysis, "balance", lambda _: 10)
    monkeypatch.setattr(model_prices, "published_price", lambda _: {"mode": "tokens", "input": 1, "output": 2})
    monkeypatch.setattr(billing_settings, "load_billing_settings", lambda: (None, 1))
    monkeypatch.setattr(billing_policy, "billing_model_metadata", lambda *args, **kwargs: {})
    monkeypatch.setattr(billing_policy, "model_cost_multiplier", lambda *args, **kwargs: Decimal("1.5"))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        uploaded = await upload(client)
        path = f"/library/papers/{uploaded['id']}/guide/estimate"
        form = {"model_id": "vision", "target_language": "zh-CN", "page_indices": [0]}
        with setup.db() as db:
            document = db.query(models.LibraryDocument).one()
            document.page_count, document.status, document.parse_version = 2, "ready", "test-parser"
            db.commit()

        response = await client.post(path, json=form)
        assert response.status_code == 200
        estimate = response.json()["estimate"]
        assert estimate["available"] and estimate["reusable"] == 0
        assert estimate["total"] == .0195 and estimate["low"] == .0156
        assert estimate["citation_repair_cost"] == .018528 and estimate["high"] == .043878

        with setup.db() as db:
            document = db.query(models.LibraryDocument).one()
            db.add(models.LibraryArtifact(id="cached-guide", user_id="alice", paper_id=uploaded["id"],
                document_id=document.id, kind="guide_page", cache_key=guide.page_key(document.sha256, "vision", "zh-CN", {}, 0),
                model_id="vision", source_version=f"{document.sha256}:{document.parse_version}",
                data={"regions": [], "recognition_key": "cached-page"}, created_at=1))
            db.commit()

        response = await client.post(path, json=form)
        assert response.status_code == 200
        estimate = response.json()["estimate"]
        assert estimate["available"] and estimate["reusable"] == 1 and estimate["high"] == 0
        assert "citation_repair_cost" not in estimate

        with setup.db() as db:
            document = db.query(models.LibraryDocument).one()
            regions = [{"text": "old\x00PDF"}]
            second = guide.page_key(document.sha256, "vision", "zh-CN", {}, 1)
            db.add(models.LibraryArtifact(id="legacy-page", user_id="alice", paper_id=uploaded["id"],
                document_id=document.id, kind="guide_page", cache_key=second, model_id="vision",
                source_version=f"{document.sha256}:{document.parse_version}", data={"regions": regions}, created_at=1))
            from open_webui.utils.library.groups import guide_vocabulary
            paper = db.get(models.LibraryPaper, uploaded["id"])
            record = guide.paper_key(document.sha256, "vision", "zh-CN", ["cached-page", guide.cache_key(regions)],
                                     vocabulary=guide_vocabulary(db, paper))
            db.add(models.LibraryArtifact(id="record", user_id="alice", paper_id=paper.id, document_id=document.id,
                kind="guide_paper", cache_key=record, model_id="vision", source_version="test", data={}, created_at=1))
            db.commit()
        response = await client.post(path, json={**form, "page_indices": [0, 1]})
        assert response.status_code == 200
        assert response.json()["estimate"]["reusable"] == 2
        assert response.json()["estimate"]["total"] == 0


@pytest.mark.asyncio
async def test_guide_job_takes_validated_term_choices_and_resolves_terms_on_the_server(setup, monkeypatch):
    from open_webui.utils.library import model_gateway

    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_args: {"vision": {}})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        uploaded = await upload(client)
        with service.get_db() as db:
            document = db.query(models.LibraryDocument).one()
            document.status, document.parse_version = "ready", "test-parser"
            db.query(models.LibraryJob).update({"status": "completed"})
            db.commit()
        await client.put("/library/settings", json={"glossary": {"gaze": "注视"}, "translation_instructions": "Formal"})
        path = f"/library/papers/{uploaded['id']}/jobs"
        saved = (await client.post(path, json={"kind": "guide", "model_id": "vision", "options": {"target_language": "en"}})).json()
        assert saved["options"]["glossary"] == {"gaze": "注视"} and saved["options"]["target_language"] == "en"
        run = (await client.post(path, json={"kind": "guide", "model_id": "vision", "options": {
            "glossary_tables_off": ["lab:devices"], "personal_glossary": False, "glossary": {"x": "injected"}}})).json()
        assert run["options"]["glossary"] == {} and run["options"]["instructions"] == "Formal"
        assert "glossary_tables_off" not in run["options"] and "personal_glossary" not in run["options"]
        for options in ({"glossary_tables_off": ["no-colon"]}, {"glossary_tables_off": "lab:devices"},
                        {"glossary_tables_off": [1]}, {"personal_glossary": "no"}):
            assert (await client.post(path, json={"kind": "guide", "model_id": "vision", "options": options})).status_code == 422


@pytest.mark.asyncio
async def test_private_upload_deduplicates_and_reads_ranges_without_workspace(setup, monkeypatch):
    from open_webui.routers import dsh_web
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(side_effect=AssertionError("No workspace needed")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        first = await upload(client)
        second = await upload(client)
        assert first["id"] == second["id"] and second["duplicate"]
        assert first["job"]["kind"] == "parse" and first["job"]["model_id"] is None
        assert len(list((setup.tmp_path / "library" / "objects").glob("*.pdf"))) == 1
        listing = (await client.get("/library/papers?query=paper&page_size=1")).json()
        assert listing["total"] == 1 and len(listing["items"]) == 1
        record_path = f"/library/papers/{first['id']}"
        with setup.db() as db:
            doc = db.get(models.LibraryDocument, first["document_id"])
            doc.page_count = 2
            doc.meta = {"pages": [{"page_index": 0, "width": 600, "height": 780, "structure_regions": ["layout"]}]}
            db.commit()
        full_page = (await client.get(record_path)).json()["metadata"]["pages"][0]
        reader_page = (await client.get(record_path, params={"reader": "true"})).json()["metadata"]["pages"][0]
        assert reader_page == {key: value for key, value in full_page.items() if key != "structure_regions"}
        listed = (await client.get("/library/papers")).json()["items"][0]
        assert listed["id"] == first["id"] and "pages" not in listed["metadata"]
        with setup.db() as db:
            paper = db.get(models.LibraryPaper, first["id"])
            paper.metadata_json = {**paper.metadata_json, "guide": {
                "status": "completed", "source_version": listed["source_version"], "sections": [{"title": "Aim"}]}}
            db.get(models.LibraryJob, first["job"]["id"]).status = "completed"
            db.commit()
        listed = (await client.get("/library/papers")).json()["items"][0]
        assert listed["processing"] == "done"
        assert listed["metadata"]["guide"] == {"status": "completed", "source_version": listed["source_version"]}
        progress = {"page": 2, "scale": 1.25}
        saved = await client.patch(record_path, json={"read_progress": progress}, headers={"Prefer": "return=minimal"})
        assert saved.status_code == 204 and not saved.content
        assert (await client.get(record_path, params={"reader": "true"})).json()["read_progress"] == progress
        assert (await client.patch(record_path, json={"read_progress": {"page": 3}}, headers={"Prefer": "return=minimal"})).status_code == 422
        path = f"/library/papers/{first['id']}/content"
        head = await client.head(path)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["accept-ranges"] == "bytes"
        assert head.headers["cache-control"] == "private, no-cache"
        assert head.headers["vary"] == "Cookie, Authorization, X-API-Key"
        etag = head.headers["etag"]
        assert etag == f'"{hashlib.sha256(PDF).hexdigest()}"'
        for method in (client.get, client.head):
            cached = await method(path, headers={"If-None-Match": f'"old", W/{etag}'})
            assert cached.status_code == 304 and cached.content == b""
            assert cached.headers["etag"] == etag
            assert cached.headers["cache-control"] == head.headers["cache-control"]
            assert cached.headers["vary"] == head.headers["vary"]
        full = await client.get(path, headers={"If-None-Match": '"old"'})
        assert full.status_code == 200 and full.content == PDF
        partial = await client.get(path, headers={"Range": "bytes=0-9", "If-Range": etag})
        assert partial.status_code == 206 and partial.content == PDF[:10]
        assert partial.headers["content-range"] == f"bytes 0-9/{len(PDF)}"
        assert partial.headers["etag"] == etag
        stale_range = await client.get(path, headers={"Range": "bytes=0-9", "If-Range": '"old"'})
        assert stale_range.status_code == 200 and stale_range.content == PDF
        setup.user.id, setup.user.role = "bob", "admin"
        assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 404
        assert (await client.get("/library/papers")).json()["items"] == []
        other = await upload(client)
        assert other["document_id"] != first["document_id"]
        setup.user.id = "alice"
        monkeypatch.setattr(storage, "get_document_path", lambda _document: setup.tmp_path / "missing.pdf")
        assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 404


@pytest.mark.asyncio
async def test_confirmed_upload_reuses_document_and_safe_processing_across_shelves(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        first = await upload(client)
        original = f"/library/papers/{first['id']}"
        await client.post(f"{original}/notes", json={"content": "Original notes"})
        folder = (await client.post("/library/folders", json={"name": "Reading", "parent_id": first["folder_id"]})).json()
        path = "/library/papers"
        pdf = {"file": ("renamed.pdf", PDF, "application/pdf")}
        params = {"folder_id": folder["id"], "duplicate_policy": "confirm"}
        rejected = await client.post(path, params=params, files=pdf)
        assert rejected.status_code == 409 and rejected.json() == {"detail": {"code": "library_duplicate", "own": True, "groups": []}}
        assert (await client.get(path)).json()["total"] == 1
        assert len(list((setup.tmp_path / "library" / "objects").glob("*.pdf"))) == 1
        with setup.db() as db:
            document = db.get(models.LibraryDocument, first["document_id"])
            document.status, document.parse_version = "ready", "v1"
            version = f"{document.sha256}:v1"
            source = db.get(models.LibraryPaper, first["id"])
            source.metadata_json = {**source.metadata_json, "library_chat_id": "original-chat",
                "bib": {"title": "Original title"}, "guide": {"source_version": version, "sections": [],
                "job_id": "old-job", "pipeline": {"embedding": {"status": "ready", "job_id": "embed"}}}}
            for kind, data, current in [
                ("translation", {"translation": "Saved text", "receipt": {"cost": 5}}, True),
                ("references", {"items": []}, False),
                ("pdf_export", {"path": "/private/rendered.pdf"}, True),
            ]:
                db.add(models.LibraryArtifact(id=kind, user_id="alice", paper_id=source.id, document_id=document.id,
                    kind=kind, cache_key=kind, source_version=version if current else f"{document.sha256}:old",
                    data=data, created_at=1))
            db.commit()
        params["duplicate_policy"] = "add"
        continued = await client.post(path, params=params, files=pdf)
        assert continued.status_code == 200, continued.text
        added = continued.json()
        assert added["id"] != first["id"] and added["document_id"] == first["document_id"]
        assert added["folder_id"] == folder["id"] and added["job"] is None
        assert added["metadata"]["bib"]["title"] == "Original title"
        assert added["metadata"]["guide"]["pipeline"] == {"embedding": {"status": "ready"}}
        assert not {"library_chat_id", "job_id"} & added["metadata"].keys()
        copy = f"/library/papers/{added['id']}"
        assert (await client.get(f"{copy}/notes")).json()["items"] == []
        assert (await client.get(f"{original}/notes")).json()["items"][0]["content"] == "Original notes"
        assert (await client.post(path, params=params, files=pdf)).json()["id"] == added["id"]
        assert (await client.post(path, params={"duplicate_policy": "add"}, files=pdf)).json()["id"] == first["id"]
        with setup.db() as db:
            artifacts = db.query(models.LibraryArtifact).filter_by(paper_id=added["id"]).all()
            assert [(row.kind, row.data) for row in artifacts] == [("translation", {"translation": "Saved text"})]
            assert db.get(models.LibraryPaper, first["id"]).metadata_json["guide"]["job_id"] == "old-job"
        assert len(setup.scheduled) == 1
        setup.user.id = "bob"
        other = await client.post(path, params={"duplicate_policy": "confirm"}, files=pdf)
        assert other.status_code == 200 and other.json()["document_id"] != first["document_id"]


@pytest.mark.asyncio
async def test_owned_attachment_import_confirms_existing_pdf(setup, monkeypatch):
    from open_webui.storage.provider import Storage

    retained = setup.tmp_path / "attachment.pdf"
    retained.write_bytes(PDF)
    attachment = SimpleNamespace(id="pdf-attachment", filename=retained.name, path=str(retained))
    monkeypatch.setattr(library.Files, "get_file_by_id_and_user_id", lambda file_id, user_id:
        attachment if file_id == attachment.id and user_id == "alice" else None)
    monkeypatch.setattr(Storage, "get_file", lambda path: path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        first = await upload(client)
        endpoint = "/library/papers/import-file"
        request = {"file_id": attachment.id, "duplicate_policy": "confirm"}
        duplicate = await client.post(endpoint, json=request)
        assert duplicate.status_code == 409 and duplicate.json() == {"detail": {"code": "library_duplicate", "own": True, "groups": []}}
        request["duplicate_policy"] = "add"
        continued = await client.post(endpoint, json=request)
        assert continued.status_code == 200 and continued.json()["id"] == first["id"]
        assert retained.read_bytes() == PDF
        setup.user.id = "bob"
        denied = await client.post(endpoint, json=request)
        assert denied.status_code == 404 and denied.json() == {"detail": "File not found"}


@pytest.mark.asyncio
async def test_bad_pdf_rejected_without_durable_records(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        response = await client.post("/library/papers", files={"file": ("fake.pdf", b"not a PDF")})
        assert response.status_code == 415
        response = await client.post("/library/papers", files={"file": ("script.py", PDF)})
        assert response.status_code == 415
        assert (await client.get("/library/papers")).json()["total"] == 0
        assert not list((setup.tmp_path / "library" / "objects").glob("*.pdf"))


def test_bounded_storage_removes_failed_partial_copy(setup):
    with pytest.raises(HTTPException) as error:
        storage.store_pdf(BytesIO(PDF), "report.pdf", max_bytes=10)
    assert error.value.status_code == 413
    assert not list((setup.tmp_path / "library" / "objects").glob("*.pdf"))
    with pytest.raises(ValueError):
        storage.document_path("../../other.pdf")


@pytest.mark.asyncio
async def test_notes_keep_latest_revision_and_annotations_keep_original_anchor(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        base = f"/library/papers/{paper['id']}"
        note = (await client.post(base + "/notes", json={"content": "initial"})).json()
        response = await client.patch(f"/library/notes/{note['id']}", json={"content": "latest", "revision": 1})
        assert response.json()["revision"] == 2
        stale = await client.patch(f"/library/notes/{note['id']}", json={"content": "lost", "revision": 1})
        assert stale.status_code == 409
        assert (await client.get(base + "/notes")).json()["items"][0]["content"] == "latest"
        annotation = (await client.post(base + "/annotations", json={"page_index": 0,
            "anchor": {"quote": "Quoted text", "source_revision": "untrusted", "rects": []}})).json()
        assert annotation["anchor"]["source_revision"] != "untrusted"
        setup.user.id = "bob"
        assert (await client.patch(f"/library/notes/{note['id']}", json={"content": "other", "revision": 2})).status_code == 404
        assert (await client.get(base + "/annotations")).status_code == 404
        setup.user.id = "alice"
        assert (await client.delete(base)).json()["deleted"]
        assert (await client.get(base + "/content")).status_code == 404
        with setup.db() as db:
            assert db.get(models.LibraryNote, note["id"]) is None
            assert db.get(models.LibraryJob, paper["job"]["id"]).status == "cancelled"


@pytest.mark.asyncio
async def test_jobs_idempotency_owner_payer_and_lease_fencing(setup, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        base = f"/library/papers/{paper['id']}"
        assert (await client.post(base + "/jobs", json={"kind": "translate"})).status_code == 422
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.status, document.parse_version, document.page_count = "ready", "parser-v1", 2
            db.get(models.LibraryJob, paper["job"]["id"]).status = "completed"
            db.commit()
        form = {"kind": "translate", "model_id": "allowed-model", "idempotency_key": "click-1", "options": {"target_language": "zh-CN"}}
        first = (await client.post(base + "/jobs", json=form)).json()
        again = (await client.post(base + "/jobs", json=form)).json()
        assert again["id"] == first["id"] and first["user_id"] == "alice"
        assert (await client.post(base + "/jobs", json={**form, "model_id": "other"})).status_code == 409
        claim = service.claim_job(first["id"], "alice")
        assert claim["lease_token"] and service.claim_job(first["id"], "alice") is None
        assert not service.finish_job(first["id"], "alice", "stale", "completed")
        assert service.checkpoint_job(first["id"], "alice", claim["lease_token"],
                                      lambda db, job: setattr(job, "result", {"completed_blocks": 1}))
        assert (await client.post(f"/library/jobs/{first['id']}/cancel")).json()["status"] == "cancelled"
        assert not service.finish_job(first["id"], "alice", claim["lease_token"], "completed")
        assert not service.heartbeat_job(first["id"], "alice", claim["lease_token"])
        second = (await client.post(base + "/jobs", json={**form, "idempotency_key": "click-2"})).json()
        service.claim_job(second["id"], "alice", lease_seconds=10)
        monkeypatch.setattr(service.time, "time", lambda: second["created_at"] + 20)
        recovered = (await client.get(f"/library/jobs/{second['id']}")).json()
        assert recovered["status"] == "failed" and recovered["error"] == "interrupted"


def _failed_guide(db, paper, *, stage, error, cached=(), requested=None, payer=None, group=None):
    from open_webui.utils.library import guide

    document = db.get(models.LibraryDocument, paper["document_id"])
    document.status, document.parse_version, document.page_count = "ready", "native-v1", 4
    options = {"target_language": "zh-CN", "glossary": {"control": "controller"},
               "instructions": "Use established terms", "mode": "serial"}
    if requested is not None:
        options["page_indices"] = requested
    job = service.enqueue_job(db, "alice", paper["id"], "guide", "original-model", options,
                              reasoning_effort="high", guide_cache_effort="high", payer_id=payer, guide_group_id=group)
    document.parse_version = "recognized-v1"
    job.status, job.error = "failed", error
    job.result = {"stage": stage, "total": 4, "done": [0, 1, 2, 3] if stage == "paper" else [0],
                  "parse_version": document.parse_version}
    for index in cached:
        key = guide.page_key(document.sha256, job.model_id, options["target_language"], options["glossary"], index,
                             options["instructions"], reasoning_effort="high")
        db.add(models.LibraryArtifact(id=f"page-cache-{index}", paper_id=paper["id"], document_id=document.id,
            user_id="alice", kind="guide_page", cache_key=key, model_id=job.model_id, created_at=job.updated_at,
            source_version=f"{document.sha256}:native-v1", data={"status": "ready", "regions": [{"text": "Text"}]}))
    return job


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["library_task_failed", "task_failed", "guide_summary_timeout", "model_output_truncated", "invalid_model_result"])
async def test_guide_summary_retry_keeps_saved_request_and_is_idempotent(setup, error):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            original = _failed_guide(db, paper, stage="paper", error=error, cached=[0, 1, 2, 3], requested=[2])
            original.result = {**original.result, "paper_output_policy": "compact-30000-v1"}
            db.commit()
        endpoint = f"/library/jobs/{original.id}/retry"
        first, repeated = await asyncio.gather(client.post(endpoint), client.post(endpoint))
        assert first.status_code == repeated.status_code == 200, (first.text, repeated.text)
        retry = first.json()
        assert retry["id"] == repeated.json()["id"] != original.id
        assert retry["model_id"] == original.model_id
        assert retry["options"] == {**original.options, "_parse_version": "recognized-v1", "_guide_cache_only": True,
                                    **({"_guide_segmented": True} if error in {"model_output_truncated", "invalid_model_result", "guide_summary_timeout"} else {}),
                                    **({"_guide_timeout_retries": ["paper"]} if error == "guide_summary_timeout" else {})}
        assert [job["id"] for job in setup.scheduled if job["kind"] == "guide"] == [retry["id"]]
        with setup.db() as db:
            assert db.get(models.LibraryJob, original.id).status == "failed"
            child = db.get(models.LibraryJob, retry["id"])
            child.status = "completed"
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.parse_version = "completed-v2"
            db.commit()
        assert (await client.post(endpoint)).json()["id"] == retry["id"]
        other_owner = setup.user.id
        setup.user.id = "bob"
        assert (await client.post(endpoint)).status_code == 404
        setup.user.id = other_owner


@pytest.mark.asyncio
async def test_graph_retry_is_exposed_only_for_complete_saved_work_at_current_source(setup, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import graph_client, group_analysis

    monkeypatch.setattr(graph_client, "configured", lambda: True)
    monkeypatch.setattr(library_metadata, "get_db", setup.db)
    monkeypatch.setattr(library_metadata, "_estimate", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(group_analysis, "balance", lambda _user: 10)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            job = _failed_guide(db, paper, stage="graph", error="local_graph_queue_timeout", cached=range(4))
            document = db.get(models.LibraryDocument, paper["document_id"])
            source_version = f"{document.sha256}:{document.parse_version}"
            saved = {**job.result, "done": [0, 1, 2, 3], "source_version": source_version,
                     "pipeline": {"translations": {"status": "ready", "source_version": source_version}},
                     "graph_batches_done": 1, "graph_batches_total": 3}
            job.result = saved
            db.commit()
        base = f"/library/papers/{paper['id']}"

        async def availability():
            guide_status = await client.get(base + "/guide")
            jobs = await client.get(base + "/jobs")
            assert guide_status.status_code == jobs.status_code == 200, (guide_status.text, jobs.text)
            guide_job = guide_status.json()["job"]
            listed = next(item for item in jobs.json()["items"] if item["id"] == job.id)
            return guide_job.get("retry_graph"), listed.get("retry_graph")

        assert await availability() == (True, True)
        for changes in ({"source_version": "previous"}, {"done": [0]},
                        {"pipeline": {"translations": {"status": "partial", "source_version": "previous"}}}):
            with setup.db() as db:
                db.get(models.LibraryJob, job.id).result = {**saved, **changes}
                db.commit()
            assert await availability() == (None, None)
        with setup.db() as db:
            db.get(models.LibraryJob, job.id).result = {
                **saved, "pipeline": {"translations": {"status": "partial", "source_version": source_version}}}
            db.commit()
        assert await availability() == (True, True)
        reply = await client.post(f"/library/jobs/{job.id}/retry")
        assert reply.status_code == 200, reply.text
        retry = reply.json()
        assert retry["options"]["_guide_cache_only"] and retry["options"]["_guide_graph_only"]
        assert retry["result"]["stage"] == "graph" and retry["result"]["graph_batches_done"] == 1


@pytest.mark.asyncio
async def test_interrupted_guide_retries_only_requested_original_job(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            inactive = _failed_guide(db, paper, stage="pages", error="interrupted")
            original = _failed_guide(db, paper, stage="paper", error="interrupted", cached=[0, 1, 2, 3])
            original.result = {**original.result, "pages_cost": .12}
            db.commit()
        endpoint = f"/library/jobs/{original.id}/retry"
        first, repeated = await asyncio.gather(client.post(endpoint), client.post(endpoint))
        assert first.status_code == repeated.status_code == 200, (first.text, repeated.text)
        resumed = first.json()
        assert resumed["id"] == repeated.json()["id"] == original.id
        assert resumed["status"] == "queued" and resumed["error"] is None
        assert resumed["options"] == {**original.options, "_guide_resume": True}
        assert resumed["result"] == original.result
        assert [job["id"] for job in setup.scheduled if job["kind"] == "guide"] == [original.id]
        assert (await client.post(f"/library/jobs/{inactive.id}/retry")).status_code == 409
        with setup.db() as db:
            assert db.get(models.LibraryJob, inactive.id).status == "failed"
            assert db.query(models.LibraryJob).filter_by(kind="guide").count() == 2


@pytest.mark.asyncio
async def test_guide_summary_retry_rejects_missing_cache_and_invalid_task_state(setup):
    from open_webui.utils.library import guide

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            original = _failed_guide(db, paper, stage="paper", error="library_task_failed", cached=[0, 1, 2])
            db.commit()
        endpoint = f"/library/jobs/{original.id}/retry"
        response = await client.post(endpoint)
        assert response.status_code == 409 and "saved guide pages" in response.json()["detail"]
        for error in ("model_output_truncated", "invalid_model_result"):
            with setup.db() as db:
                job = db.get(models.LibraryJob, original.id)
                job.error = error
                job.result = {**job.result, "paper_output_policy": guide.PAPER_OUTPUT_POLICY}
                db.commit()
            response = await client.post(endpoint)
            assert response.status_code == 409 and "saved guide pages" in response.json()["detail"]
        for status, kind in (("paused", "guide"), ("running", "guide"), ("failed", "translate")):
            with setup.db() as db:
                job = db.get(models.LibraryJob, original.id)
                job.status, job.kind = status, kind
                db.commit()
            assert (await client.post(endpoint)).status_code == 409
        assert all(job["kind"] == "parse" for job in setup.scheduled)


@pytest.mark.asyncio
@pytest.mark.parametrize("page_error", ["guide_translation_missing", "model_output_truncated", "model_content_filtered"])
async def test_legacy_guide_retry_with_missing_translation_preserves_cached_pages(setup, page_error):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            original = _failed_guide(db, paper, stage=None, error="recognition_incomplete", cached=[0, 1, 3])
            original.result = {"total_pages": 4, "missing_pages": [2], "failed_pages": [2],
                               "errors": {"2": page_error}, "pages": 3, "parse_version": "recognized-v1"}
            original_id = original.id
            db.commit()
        if page_error != "guide_translation_missing":
            with setup.db() as db:
                with pytest.raises(HTTPException, match="no eligible saved work"):
                    service.retry_guide_job(db, "alice", original_id, automatic=True)
        response = await client.post(f"/library/jobs/{original_id}/retry")
        assert response.status_code == 200, response.text
        retry = response.json()
        assert retry["model_id"] == "original-model"
        assert retry["options"]["page_indices"] == [2]
        assert retry["options"]["_guide_step_parse_version"] == "native-v1"
        if page_error == "guide_translation_missing":
            assert retry["result"]["done"] == [0, 1, 3]
            assert retry["result"]["automatic_retry_attempt"] == 1
        else:
            assert retry["lease_until"] == 0
            assert "_guide_auto_retry_attempt" not in retry["options"]
        assert (await client.post(f"/library/jobs/{original_id}/retry")).json()["id"] == retry["id"]


@pytest.mark.asyncio
async def test_guide_page_retry_checks_original_request_and_group_payer(setup):
    from open_webui.test.unit.test_library_groups import seed
    from open_webui.utils.library import groups

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            seed(db)
            group = db.get(Group, "lab")
            group.data = {"library": {"enabled": True, "main_manager_id": "root"}}
            original = _failed_guide(db, paper, stage=None, error="recognition_incomplete", cached=[1],
                                     requested=[0, 1, 2], payer="root", group="lab")
            original.status = "completed"
            original.result = {**original.result, "status": "partial", "errors": {
                "0": "guide_page_timeout", "1": "guide_page_timeout", "2": "guide_page_timeout", "3": "guide_page_timeout"}}
            share, _ = groups.share_paper(db, "alice", "lab", paper["id"], note="", include_translations=False,
                                         include_annotations=False)
            db.commit()
        endpoint = f"/library/jobs/{original.id}/retry"
        with setup.db() as db:
            group = db.get(Group, "lab")
            group.data = {"library": {"enabled": True}}
            db.commit()
        assert (await client.post(endpoint)).status_code == 403
        with setup.db() as db:
            group = db.get(Group, "lab")
            group.data = {"library": {"enabled": True, "main_manager_id": "root"}}
            persisted_share = db.get(models.LibraryGroupShare, share.id)
            persisted_share.revoked_at = 1
            db.commit()
        assert (await client.post(endpoint)).status_code == 404
        with setup.db() as db:
            persisted_share = db.get(models.LibraryGroupShare, share.id)
            persisted_share.revoked_at = None
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.parse_version = "unrelated-parser"
            db.commit()
        assert (await client.post(endpoint)).status_code == 409
        with setup.db() as db:
            db.get(models.LibraryDocument, paper["document_id"]).parse_version = "recognized-v1"
            db.commit()
        response = await client.post(endpoint)
        assert response.status_code == 200, response.text
        retry = response.json()
        assert retry["options"] == {**original.options, "page_indices": [2], "_parse_version": "recognized-v1",
                                    "_guide_step_parse_version": "native-v1",
                                    "_guide_timeout_retries": ["pages"]}


@pytest.mark.asyncio
async def test_search_filters_owner_active_revision_and_deleted_paper(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.status, document.parse_version = "ready", "current"
            for id, owner, version, content in [("valid", "alice", "current", "Graph retrieval uses evidence"),
                    ("stale", "alice", "old", "Graph retrieval obsolete"),
                    ("foreign", "bob", "current", "Graph retrieval private")]:
                db.add(models.LibraryBlock(id=id, document_id=document.id, user_id=owner,
                    page_index=0, block_index=len(id), text=content, kind="text", meta={}, parse_version=version))
            db.commit()
        response = (await client.post("/library/search", json={"query": "graph retrieval"})).json()
        assert [item["block_id"] for item in response["items"]] == ["valid"]
        assert response["items"][0]["source_id"] == f"library:{paper['id']}:valid"
        await client.delete(f"/library/papers/{paper['id']}")
        assert (await client.post("/library/search", json={"query": "graph retrieval"})).json()["items"] == []


@pytest.mark.asyncio
async def test_import_workspace_uses_existing_scope_and_retains_independent_copy(setup, monkeypatch):
    from open_webui.routers import dsh_web
    context = SimpleNamespace(workspace_root="/workspace", chat_id="chat")
    resolve = AsyncMock(return_value=context)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    resource = SimpleNamespace(path="/workspace/research/paper.pdf", view_path="research/paper.pdf",
                               scope=SimpleNamespace(root="/workspace"))
    resource_resolver = AsyncMock(return_value=resource)
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", resource_resolver)

    async def chunks(_):
        yield PDF[:10]
        yield PDF[10:]

    released = []
    download = AsyncMock(return_value=SimpleNamespace(status=200,
        content=SimpleNamespace(iter_chunked=chunks), release=lambda: released.append(True)))
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", download)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        response = await client.post("/library/papers/import-workspace", json={"chat_id": "chat", "path": "research/paper.pdf"})
        assert response.status_code == 200, response.text
        assert response.json()["metadata"]["source"]["path"] == "research/paper.pdf"
        assert released == [True] and resolve.await_count == 1
        assert download.call_args.kwargs["workspace_root"] == "/workspace"
        first = response.json()
        shelf = (await client.post("/library/folders", json={"name": "Workspace source", "parent_id": first["folder_id"]})).json()
        resource.scope.root = shelf["workspace_root"]
        resource.path = f"{shelf['workspace_root']}/paper.pdf"
        request = {"chat_id": "chat", "path": "paper.pdf", "duplicate_policy": "confirm"}
        duplicate = await client.post("/library/papers/import-workspace", json=request)
        assert duplicate.status_code == 409 and duplicate.json() == {"detail": {"code": "library_duplicate", "own": True, "groups": []}}
        request["duplicate_policy"] = "add"
        copied = await client.post("/library/papers/import-workspace", json=request)
        assert copied.status_code == 200, copied.text
        new = copied.json()
        assert new["id"] != first["id"] and new["document_id"] == first["document_id"]
        assert new["folder_id"] == shelf["id"] and new["metadata"]["workspace"]["path"] == "paper.pdf"
        original = (await client.get(f"/library/papers/{first['id']}")).json()
        assert original["metadata"]["workspace"] == first["metadata"]["workspace"]
        assert new["job"]["id"] == first["job"]["id"]
        assert (await client.post("/library/papers/import-workspace", json=request)).json()["id"] == new["id"]
        resource_resolver.return_value = None
        denied = await client.post("/library/papers/import-workspace", json={"chat_id": "chat", "path": "../../secret.pdf"})
        assert denied.status_code == 403 and download.await_count == 4
        assert (await client.get(f"/library/papers/{response.json()['id']}/content")).content == PDF


def test_import_from_library_tree_binds_existing_file_without_second_copy(setup):
    stored = storage.store_pdf(BytesIO(PDF), "existing.pdf")
    with setup.db() as db:
        paper, document, _ = service.create_paper(db, "alice", stored)
        folder = workspace.ensure_library_folder(db, "alice")
        location = folder.meta["workspace_root"] + "/existing.pdf"
        paper_id, folder_id = paper.id, folder.id
        db.commit()
    workspace.bind_existing_pdf("alice", paper_id, location)
    with setup.db() as db:
        paper = service.require_paper(db, "alice", paper_id)
        assert paper.folder_id == folder_id
        assert paper.metadata_json["workspace"]["path"] == "existing.pdf"
    assert setup.files == {}


def test_migration_matches_models_and_is_additive(tmp_path):
    migrations = []
    for name in ("c5e6f7a8b9d0_add_personal_library.py", "d7e8f9a0b1c2_add_library_research_groups.py",
                 "e8f9a0b1c2d3_add_library_search_text_and_mentions.py",
                 "f9a0b1c2d3e4_split_library_share_publication.py", "73af104ce120_library_writing.py",
                 "9ca46d85ab30_library_writing_history.py", "6fb30472e195_library_writing_annotations.py",
                 "aba47a33ed21_library_writing_timeline.py", "0223913862db_library_writing_tags_viewers.py",
                 "71f86e4d2c35_library_group_output_archive.py", "a3b4c5d6e7f8_library_embedding_float32.py"):
        spec = spec_from_file_location(name[:-3], Path(__file__).parents[2] / "migrations/versions" / name)
        migrations.append(module_from_spec(spec))
        spec.loader.exec_module(migrations[-1])
    assert [m.down_revision for m in migrations[1:]] == [m.revision for m in migrations[:-1]]
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    with engine.begin() as connection:
        AccessGrant.__table__.create(connection)
        connection.exec_driver_sql("CREATE TABLE preserved (value TEXT)")
        connection.exec_driver_sql("INSERT INTO preserved VALUES ('unchanged')")
        baseline_tables = inspect(connection).get_table_names()
        with Operations.context(MigrationContext.configure(connection)):
            for migration in migrations[:6] * 2 + migrations[6:]:
                migration.upgrade()
            inspector = inspect(connection)
            for model in TABLES:
                columns = {column["name"] for column in inspector.get_columns(model.__tablename__)}
                assert columns == {column.name for column in model.__table__.columns}
            for migration in reversed(migrations):
                migration.downgrade()
        assert connection.exec_driver_sql("SELECT value FROM preserved").scalar() == "unchanged"
        assert inspect(connection).get_table_names() == baseline_tables
    engine.dispose()


def test_share_publication_moves_out_of_list_data_and_back(tmp_path):
    import json

    migrations = []
    for name in ("d7e8f9a0b1c2_add_library_research_groups.py", "f9a0b1c2d3e4_split_library_share_publication.py"):
        spec = spec_from_file_location(name[:-3], Path(__file__).parents[2] / "migrations/versions" / name)
        migrations.append(module_from_spec(spec))
        spec.loader.exec_module(migrations[-1])
    first, split = migrations
    data = {"tags": ["Ours"], "published_complete": True, "published_parse": {"parse_version": "v1"},
            "published_artifacts": [{"kind": "graph", "data": {}}]}
    engine = create_engine(f"sqlite:///{tmp_path / 'split.db'}")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        first.upgrade()
        connection.exec_driver_sql(
            "INSERT INTO library_group_share (id, group_id, user_id, paper_id, document_id, sha256, title, note, data,"
            " created_at, updated_at) VALUES ('s', 'g', 'u', 'p', 'd', 'h', 't', '', ?, 1, 1)", (json.dumps(data),))
        split.upgrade()
        split.upgrade()
        moved, published = connection.exec_driver_sql("SELECT data, published FROM library_group_share").one()
        assert json.loads(moved) == {"tags": ["Ours"], "published_complete": True}
        assert json.loads(published) == {key: data[key] for key in ("published_artifacts", "published_parse")}
        split.downgrade()
        assert json.loads(connection.exec_driver_sql("SELECT data FROM library_group_share").scalar()) == data
    engine.dispose()


@pytest.mark.asyncio
async def test_dispatcher_resumes_queued_fairly_and_never_retries_uncertain_paid_work(setup, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        alice = await upload(client)
        setup.user.id = "bob"
        bob = await upload(client)
    with setup.db() as db:
        extra = service.enqueue_job(db, "alice", alice["id"], "parse")
        db.commit()
        extra_id = extra.id
    queue = dispatcher.pending_jobs(3)
    assert {job["user_id"] for job in queue} == {"alice", "bob"}
    assert len(queue) == 2
    claim = service.claim_job(alice["job"]["id"], "alice", lease_seconds=10)
    assert claim and service.claim_job(extra_id, "alice") is None
    assert [job["user_id"] for job in dispatcher.pending_jobs(3)] == ["bob"]
    monkeypatch.setattr(dispatcher.time, "time", lambda: claim["updated_at"] + 20)
    resumed = dispatcher.pending_jobs(3)
    assert {job["id"] for job in resumed} == {extra_id, bob["job"]["id"]}
    with setup.db() as db:
        failed = db.get(models.LibraryJob, claim["id"])
        assert failed.status == "failed" and failed.error == "interrupted"
    setup.app.state.enable_library = False
    assert await dispatcher.start_library_dispatcher(setup.app) is None


@pytest.mark.asyncio
async def test_artifacts_filter_current_page_translation_and_pdf_export_ranges(setup):
    from open_webui.utils.library.model_gateway import cache_key, TRANSLATION_VERSION
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        await client.put("/library/settings", json={"translation_model_id": "chosen", "target_language": "zh-CN", "glossary": {}})
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.parse_version = "current"
            version = f"{document.sha256}:current"
            for id, model, lang, page, source in [
                ("chosen", "chosen", "zh-CN", 0, version),
                ("other-model", "old", "zh-CN", 0, version),
                ("other-language", "chosen", "en", 0, version),
                ("other-page", "chosen", "zh-CN", 1, version),
                ("old-parser", "chosen", "zh-CN", 0, "old"),
            ]:
                db.add(models.LibraryArtifact(id=id, paper_id=paper["id"], document_id=document.id, user_id="alice",
                    kind="translation", cache_key=id, model_id=model, source_version=source, created_at=1,
                    data={"page_index": page, "target_language": lang, "glossary_hash": cache_key({}), "version": TRANSLATION_VERSION}))
            key = "artifacts/" + "a" * 32 + "-dual.pdf"
            output = storage.artifact_path(key)
            output.parent.mkdir(parents=True)
            output.write_bytes(PDF)
            db.add(models.LibraryArtifact(id="export", paper_id=paper["id"], document_id=document.id, user_id="alice",
                kind="pdf_export", cache_key="export", model_id=None, source_version=version, created_at=1,
                data={"dual_key": key, "target_language": "zh-CN"}))
            for export_id, language, stale in [("english", "en", False), ("stale", "zh-CN", True)]:
                db.add(models.LibraryArtifact(id=export_id, paper_id=paper["id"], document_id=document.id, user_id="alice",
                    kind="pdf_export", cache_key=export_id, model_id="old", source_version=version, created_at=2,
                    data={"dual_key": key, "target_language": language, "translation_stale": stale}))
            db.commit()
        base = f"/library/papers/{paper['id']}/artifacts"
        result = (await client.get(base + "?kind=translation&page_index=0&current_translation=true")).json()
        assert result["total"] == 1 and result["items"][0]["id"] == "chosen"
        result = (await client.get(base + "?kind=translation&page_index=0&limit=1&offset=1")).json()
        assert result["total"] == 3 and len(result["items"]) == 1
        result = (await client.get(base + "?kind=pdf_export&reading=true")).json()
        assert [item["id"] for item in result["items"]] == ["export"]
        output = await client.get(base + "/export/pdf?mode=dual", headers={"Range": "bytes=0-9"})
        assert output.status_code == 206 and output.content == PDF[:10]
        assert (await client.get(base + "/export/pdf?mode=mono")).status_code == 404
        setup.user.id = "bob"
        assert (await client.get(base + "/export/pdf?mode=dual")).status_code == 404


@pytest.mark.asyncio
async def test_dispatcher_executes_saved_queue_as_original_owner_and_stops(setup, monkeypatch):
    from open_webui.utils.library import jobs

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
    completed = asyncio.Event()
    calls = []

    async def run(request, user, job_id):
        claim = service.claim_job(job_id, user.id)
        if not claim:
            return
        calls.append((user.id, request.app, job_id))
        service.finish_job(job_id, user.id, claim["lease_token"], "completed", {"count": 1})
        completed.set()

    monkeypatch.setattr(jobs, "run_job", run)
    monkeypatch.setattr(dispatcher.Users, "get_user_by_id", lambda user_id: SimpleNamespace(id=user_id, role="user"))
    setup.app.state.enable_library = True
    worker = await dispatcher.start_library_dispatcher(setup.app)
    await asyncio.wait_for(completed.wait(), timeout=2)
    await dispatcher.stop_library_dispatcher(setup.app)
    assert worker.task is None and worker.active == {}
    assert calls == [("alice", setup.app, paper["job"]["id"])]
    assert dispatcher.pending_jobs() == []


@pytest.mark.asyncio
async def test_paper_conversation_uses_owned_draft_and_preserves_first_prompt_binding(setup, monkeypatch):
    from urllib.parse import urlencode
    from starlette.requests import Request
    from open_webui.internal import db as internal_db
    from open_webui.models.agents import AgentSession, Agents
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.chats import Chat, ChatForm, Chats, ChatFile
    from open_webui.models.files import File
    from open_webui.models.cleanup import CleanupJob
    from open_webui.routers import dsh_web
    from open_webui.utils.library.tools import initialize_library_session_context

    with setup.db() as db:
        for table in (Chat, AgentSession, ChatMessage, ChatFile, File, CleanupJob):
            table.__table__.create(db.get_bind(), checkfirst=True)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {"chat-model": {"id": "chat-model"}})
    monkeypatch.setattr(dsh_web, "ENABLE_LIBRARY", True)
    monkeypatch.setattr("open_webui.utils.library.writing_tools.get_db", setup.db)
    monkeypatch.setattr(internal_db, "get_db", setup.db)
    monkeypatch.setattr("open_webui.models.chats.get_db", setup.db)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        base = f"/library/papers/{paper['id']}"
        with setup.db() as db:
            assert db.query(Chat).count() == 0
        first = (await client.post(base + "/conversation", json={"model_id": "chat-model"})).json()
        from open_webui.models import storage as model_storage
        writer = Mock(wraps=model_storage._begin_sqlite_write)
        monkeypatch.setattr(model_storage, "_begin_sqlite_write", writer)
        with setup.db() as pending_writer:
            pending_writer.connection().exec_driver_sql("BEGIN IMMEDIATE")
            again = (await client.post(base + "/conversation", json={})).json()
        writer.assert_not_called()
        assert first == again and first["model_id"] == "chat-model"
        assert service.conversation_heading("alice", first["chat_id"]) == paper["title"]
        assert service.conversation_heading("bob", first["chat_id"]) is None
        assert dsh_web._is_dsh_draft_id(first["chat_id"])
        assert first["folder_id"] == paper["folder_id"]
        assert service.paper_scope_for_chat("alice", first["chat_id"]) == {"paper_ids": [paper["id"]]}
        assert service.paper_scope_for_chat("bob", first["chat_id"]) == {"paper_ids": []}
        assert (await client.post(base + "/conversation", json={"model_id": "unknown"})).status_code == 404
        assert (await client.patch(base, json={"metadata": {"library_chat_id": "arbitrary"}})).status_code == 422
        updated = (await client.patch(base, json={"metadata": {"year": 2026}})).json()
        assert updated["metadata"]["library_chat_id"] == first["chat_id"]
        with setup.db() as db:
            assert db.query(Chat).count() == 0
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": [],
                           "query_string": urlencode({"model": first["model_id"], "folderId": first["folder_id"]}).encode(),
                           "app": setup.app})
        context = dsh_web._resolve_chat_context(setup.user, first["chat_id"], request)
        with setup.db() as db:
            folders = workspace.list_folders(db, "alice")
            expected_root = next(row["workspace_root"] for row in folders["items"] if row["id"] == first["folder_id"])
        assert context.workspace_root == expected_root
        assert context.harness_session_id != first["chat_id"]
        # Emulate the existing run admission's durable session creation, then
        # use the real shared draft materializer and Library scope binding.
        Agents.get_or_create_session(user_id="alice", chat_id=None,
            workspace_id=None,
            harness_session_id=context.harness_session_id, model_id="chat-model", protocol="openai",
            agent_preset="minimal", workspace_root=context.workspace_root)
        persisted = await dsh_web._materialize_dsh_draft(context, setup.user, "chat-model")
        bound = initialize_library_session_context("alice", first["chat_id"], persisted.session)
        assert bound.context_state["library"] == {"paper_ids": [paper["id"]]}
        restored = dsh_web._resolve_chat_context(setup.user, first["chat_id"], request)
        assert restored.harness_session_id == context.harness_session_id
        assert restored.workspace_root == expected_root
        assert restored.session.chat_id == first["chat_id"]
        assert (await client.post(base + "/conversation", json={})).json() == first
        with setup.db() as db:
            assert db.query(Chat).count() == 1
            row = db.get(Chat, first["chat_id"])
            assert row.user_id == "alice" and row.folder_id == paper["folder_id"] and row.project_id is None
            assert row.chat["wangh_surface"] == "dsh" and row.chat["messages"] == []
            assert row.meta["library"] == {"paper_id": paper["id"]}
            # Caller-controlled rollback includes Chat creation even with global
            # DATABASE_ENABLE_SESSION_SHARING disabled.
            created = Chats.insert_new_chat("alice", ChatForm(chat={"title": "rolled-back"}), db=db, commit=False)
            rolled_back_id = created.id
            db.rollback()
        with setup.db() as db:
            assert db.get(Chat, rolled_back_id) is None
        assert dsh_web._session_agent_mode(context) == "minimal"
        assert (await client.get(base + "/conversations")).json()["items"][0]["id"] == first["chat_id"]
        second = (await client.post(base + "/conversation", json={"new": True})).json()
        assert second["chat_id"] != first["chat_id"] and second["folder_id"] == paper["folder_id"]
        assert (await client.post(base + "/conversation", json={"new": True})).json() == second
        assert service.paper_scope_for_chat("alice", first["chat_id"]) == {"paper_ids": [paper["id"]]}
        assert service.paper_scope_for_chat("alice", second["chat_id"]) == {"paper_ids": [paper["id"]]}
        setup.user.id = "bob"
        assert (await client.post(base + "/conversation", json={})).status_code == 404
        assert (await client.get(base + "/conversations")).status_code == 404
        setup.user.id = "alice"
        with setup.db() as db:
            assert Chats.delete_chat_by_id_and_user_id(first["chat_id"], "alice", db=db)
        fresh = (await client.post(base + "/conversation", json={})).json()
        assert fresh["chat_id"] != first["chat_id"] and dsh_web._is_dsh_draft_id(fresh["chat_id"])
        assert (await client.post(base + "/conversation", json={})).json() == fresh
        assert service.paper_scope_for_chat("alice", fresh["chat_id"]) == {"paper_ids": [paper["id"]]}
        await client.delete(base)
        assert service.paper_scope_for_chat("alice", first["chat_id"]) == {"paper_ids": []}


@pytest.mark.asyncio
async def test_library_replaces_only_old_unadmitted_preview_associations(setup, monkeypatch):
    from open_webui.models.agents import AgentRun, AgentSession
    from open_webui.models.chats import ChatForm, Chats
    from open_webui.routers import dsh_web

    with setup.db() as db:
        for table in (AgentSession, AgentRun):
            table.__table__.create(db.get_bind(), checkfirst=True)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {"chat-model": {"id": "chat-model"}})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            old = Chats.insert_new_chat("alice", ChatForm(chat={"title": "preview", "wangh_surface": "dsh"}), db=db, commit=False)
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {"library_chat_id": old.id, "library_chat_model_id": "chat-model"}
            db.commit()
        base = f"/library/papers/{paper['id']}/conversation"
        fresh = (await client.post(base, json={})).json()
        assert dsh_web._is_dsh_draft_id(fresh["chat_id"]) and fresh["chat_id"] != old.id
        with setup.db() as db:
            assert db.get(Chat, old.id) is not None
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {"library_chat_id": old.id, "library_chat_model_id": "chat-model"}
            db.add(AgentRun(id="existing-run", session_id="session", user_id="alice", chat_id=old.id,
                            harness_session_id=old.id, message_id="message", model_id="chat-model", protocol="openai",
                            task_id="task", request_payload="", created_at=1, updated_at=1))
            db.commit()
        restored = (await client.post(base, json={})).json()
        assert restored["chat_id"] == old.id


@pytest.mark.asyncio
async def test_offline_upload_parse_translate_render_and_pdf_range_as_requester(setup, monkeypatch):
    import json
    import pymupdf
    import sys
    from starlette.requests import Request
    from open_webui.utils.library import jobs

    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    calls = []

    async def completion(request, payload, user, **kwargs):
        calls.append({"user_id": user.id, "job": payload["metadata"]["library_job_id"],
                      "prefix": request.state.credit_idempotency_prefix})
        return {"id": f"fake-receipt-{len(calls)}", "choices": [{"message": {
            "content": json.dumps({"translation": "Short translated evidence [1]."})}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28}}

    monkeypatch.setitem(sys.modules, "open_webui.routers.openai", SimpleNamespace(generate_chat_completion=completion))
    setup.app.state.MODELS = {"text-model": {"id": "text-model"}}
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=700)
        page.insert_textbox(pymupdf.Rect(40, 70, 460, 150),
            "The research evidence describes a useful method with source citation [1].", fontsize=12)
        content = pdf.tobytes()
    request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [],
                       "app": setup.app, "state": {"chat_id": "must-not-be-payer"}})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client, content=content)
        base = f"/library/papers/{paper['id']}"
        await jobs.run_job(request, setup.user, paper["job"]["id"])
        parsed = (await client.get(base)).json()
        assert parsed["status"] == "ready" and parsed["page_count"] == 1
        blocks = (await client.get(base + "/blocks")).json()["items"]
        assert blocks and calls == []
        await client.put("/library/settings", json={"translation_model_id": "text-model", "target_language": "en", "glossary": {}})
        translation = (await client.post(base + "/jobs", json={"kind": "translate", "model_id": "text-model",
            "idempotency_key": "translate-offline", "options": {"target_language": "en", "glossary": {}}})).json()
        await jobs.run_job(request, setup.user, translation["id"])
        completed = (await client.get(f"/library/jobs/{translation['id']}")).json()
        assert completed["status"] == "completed", completed
        artifacts = (await client.get(base + "/artifacts?kind=translation&current_translation=true")).json()["items"]
        assert len(artifacts) == len(blocks)
        assert all(call["user_id"] == "alice" and call["prefix"] == f"library:alice:{translation['id']}" for call in calls)
        assert artifacts[0]["data"]["receipt"]["usage"]["total_tokens"] == 28
        charged_calls = len(calls)
        await client.put("/library/settings", json={"glossary": {"source": "updated term"}})
        assert (await client.get(base + "/artifacts?kind=translation&current_translation=true")).json()["items"] == []
        readable = (await client.get(base + "/artifacts?kind=translation&reading=true")).json()["items"]
        assert {row["id"] for row in readable} == {row["id"] for row in artifacts}
        assert (await client.get(base + "/content")).content == content
        render = (await client.post(base + "/jobs", json={"kind": "render",
            "options": {"translation_artifact_ids": [row["id"] for row in readable]}})).json()
        await jobs.run_job(request, setup.user, render["id"])
        completed = (await client.get(f"/library/jobs/{render['id']}")).json()
        assert completed["status"] == "completed", completed
        exports = (await client.get(base + "/artifacts?kind=pdf_export&reading=true")).json()["items"]
        assert exports and len(calls) == charged_calls
        path = base + f"/artifacts/{exports[0]['id']}/pdf?mode=dual"
        partial = await client.get(path, headers={"Range": "bytes=0-7"})
        assert partial.status_code == 206 and partial.content.startswith(b"%PDF-")
        rendered = await client.get(path)
        with pymupdf.open(stream=rendered.content, filetype="pdf") as pdf:
            assert len(pdf) == 2
            assert "research evidence" in pdf[0].get_text()
            assert "translated evidence" in pdf[1].get_text()
        edit_path = base + f"/artifacts/{artifacts[0]['id']}"
        correction = "Manually corrected research evidence [1]."
        edited = await client.patch(edit_path, json={"translation": correction, "revision": 1})
        assert edited.status_code == 200, edited.text
        assert edited.json()["data"]["revision"] == 2
        assert edited.json()["data"]["manually_edited"] is True
        assert edited.json()["data"]["source"] == artifacts[0]["data"]["source"]
        stale = await client.patch(edit_path, json={"translation": "Lost edit", "revision": 1})
        assert stale.status_code == 409
        assert (await client.patch(edit_path, json={"translation": " ", "revision": 2})).status_code == 422
        assert (await client.get(path)).status_code == 404
        assert (await client.get(base + "/artifacts?kind=pdf_export")).json()["items"] == []
        fresh = (await client.get(base + "/artifacts?kind=translation")).json()["items"]
        assert next(row for row in fresh if row["id"] == artifacts[0]["id"])["data"]["translation"] == correction
        # Repeating saved source/configuration reuses translations without calls.
        await client.put("/library/settings", json={"glossary": {}})
        retry = (await client.post(base + "/jobs", json={"kind": "translate", "model_id": "text-model",
            "options": {"target_language": "en", "glossary": {}}})).json()
        await jobs.run_job(request, setup.user, retry["id"])
        assert len(calls) == charged_calls
        fresh = (await client.get(base + "/artifacts?kind=translation")).json()["items"]
        assert next(row for row in fresh if row["id"] == artifacts[0]["id"])["data"]["translation"] == correction
        rerender = (await client.post(base + "/jobs", json={"kind": "render",
            "options": {"translation_artifact_ids": [row["id"] for row in artifacts]}})).json()
        await jobs.run_job(request, setup.user, rerender["id"])
        completed = (await client.get(f"/library/jobs/{rerender['id']}")).json()
        assert completed["status"] == "completed", completed
        new_exports = (await client.get(base + "/artifacts?kind=pdf_export")).json()["items"]
        assert len(new_exports) == 1 and new_exports[0]["id"] != exports[0]["id"]
        new_path = base + f"/artifacts/{new_exports[0]['id']}/pdf?mode=dual"
        with pymupdf.open(stream=(await client.get(new_path)).content, filetype="pdf") as pdf:
            assert "Manually corrected" in pdf[1].get_text()
        assert len(calls) == charged_calls
        assert (await client.patch(f"/library/papers/missing/artifacts/{artifacts[0]['id']}",
            json={"translation": "Wrong paper", "revision": 2})).status_code == 404
        setup.user.id, setup.user.role = "bob", "admin"
        assert (await client.get(new_path)).status_code == 404
        assert (await client.patch(edit_path, json={"translation": "Wrong owner", "revision": 2})).status_code == 404
        setup.user.id = "alice"
        with setup.db() as db:
            db.get(models.LibraryDocument, paper["document_id"]).parse_version = "future-version"
            db.commit()
        assert (await client.patch(edit_path, json={"translation": "Obsolete source", "revision": 2})).status_code == 404


@pytest.mark.asyncio
async def test_disabled_library_never_opens_missing_schema(monkeypatch):
    def forbidden_db():
        pytest.fail("Disabled Library must not access its database tables")

    monkeypatch.setattr(dispatcher, "get_db", forbidden_db)
    app = SimpleNamespace(state=SimpleNamespace(enable_library=False))
    assert await dispatcher.start_library_dispatcher(app) is None
    await dispatcher.stop_library_dispatcher(app)
    assert not hasattr(app.state, "library_dispatcher")


@pytest.mark.asyncio
async def test_dispatcher_cancels_jobs_for_disabled_owner_before_model_call(setup, monkeypatch):
    from open_webui.utils.library import jobs
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
    model_job = AsyncMock(side_effect=AssertionError("Unavailable owner must never invoke a model"))
    monkeypatch.setattr(jobs, "run_job", model_job)
    monkeypatch.setattr(dispatcher.Users, "get_user_by_id", lambda owner: SimpleNamespace(id=owner, role="pending"))
    worker = dispatcher.LibraryDispatcher(setup.app)
    await worker._execute({"id": paper["job"]["id"], "user_id": "alice"})
    with setup.db() as db:
        job = db.get(models.LibraryJob, paper["job"]["id"])
        assert job.status == "cancelled" and job.error == "owner_unavailable"
    model_job.assert_not_awaited()


def test_saved_glossary_and_export_payload_match_worker_supported_limits():
    glossary = {f"term-{index}": "x" * 500 for index in range(300)}
    assert library.SettingsUpdate(glossary=glossary).glossary == glossary
    with pytest.raises(ValueError):
        library.SettingsUpdate(glossary={**glossary, "one-too-many": "text"})
    with pytest.raises(ValueError):
        library.SettingsUpdate(glossary={"term": "x" * 501})
    # A full long PDF export can reference the worker-supported20,000 blocks.
    ids = [f"00000000-0000-0000-0000-{index:012d}" for index in range(20_000)]
    form = library.JobCreate(kind="render", options={"translation_artifact_ids": ids})
    assert len(form.options["translation_artifact_ids"]) == 20_000


@pytest.mark.asyncio
async def test_reader_reuses_chinese_original_without_rewriting_old_guide_or_manual_translation(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.status, document.parse_version = "ready", "chinese-v1"
            version = f"{document.sha256}:chinese-v1"
            saved = db.get(models.LibraryPaper, paper["id"])
            saved.metadata_json = {"bib": {"language": "zh"}, "guide": {"source_version": version,
                "target_language": "zh-CN", "pipeline": {"recognition": {"status": "ready"},
                    "translations": {"status": "partial", "citation_issues": 1}}}}
            db.add(models.LibraryBlock(id="chinese", document_id=document.id, user_id="alice", page_index=0,
                block_index=0, kind="paragraph", text="磁吸附爬壁机器人研究进展。", parse_version="chinese-v1"))
            db.add(models.LibraryArtifact(id="manual-chinese", document_id=document.id, user_id="alice", paper_id=paper["id"],
                kind="translation", cache_key="manual-chinese", source_version=version, created_at=1,
                data={"block_id": "chinese", "source": "磁吸附爬壁机器人研究进展。", "translation": "人工保留的内容。",
                      "target_language": "zh-CN", "manually_edited": True}))
            db.commit()
        response = await client.get(f"/library/papers/{paper['id']}", params={"reader": "true"})
        assert response.status_code == 200, response.text
        stage = response.json()["metadata"]["guide"]["pipeline"]["translations"]
        assert stage["not_required"] and stage["status"] == "ready" and stage["total_blocks"] == 0
        with setup.db() as db:
            saved = db.get(models.LibraryPaper, paper["id"])
            assert saved.metadata_json["guide"]["pipeline"]["translations"]["status"] == "partial"
            assert db.get(models.LibraryArtifact, "manual-chinese").data["translation"] == "人工保留的内容。"


@pytest.mark.asyncio
async def test_reader_and_progress_match_verified_citation_corrections_and_current_translations(setup, monkeypatch):
    import pymupdf
    from open_webui.internal import db as internal
    from open_webui.utils.library import groups, jobs, model_gateway

    monkeypatch.setattr(internal, "get_db", setup.db)
    printed = "The model agrees with earlier work (18)."
    ocr = printed.replace("(18)", "(28)")
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 50), printed)
        page.insert_text((50, 80), "Further studies support this conclusion (21).")
        content = pdf.tobytes()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client, content=content)
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.status, document.parse_version, document.page_count = "ready", "current", 1
            db.get(models.LibraryJob, paper["job"]["id"]).status = "completed"
            version = f"{document.sha256}:current"
            labels = ("legacy", "corrected", "new", "old", "blank", "wrong-language", "manual", "stale")
            for index, label in enumerate(labels):
                text = ocr if label in {"legacy", "corrected", "new", "old"} else f"Original passage for {label}."
                meta = {"source_lines": [{"text": printed}]} if text == ocr else {}
                db.add(models.LibraryBlock(id=label, document_id=document.id, user_id="alice", page_index=0,
                    block_index=index, kind="paragraph", text=text, meta=meta, parse_version="current"))
                if label == "new":
                    continue
                data = {"block_id": label, "page_index": 0, "source": text, "translation": f"译文 {label}",
                        "target_language": "zh-CN", "model_id": "text-model", "glossary_hash": model_gateway.cache_key({}),
                        "version": model_gateway.TRANSLATION_VERSION, "revision": 1}
                if label in {"legacy", "corrected"}:
                    data.update(source=printed)
                if label == "corrected":
                    data.update(source_block_text=ocr)
                if label == "old":
                    data.update(source=printed.replace("(18)", "(97)"), manually_edited=True)
                if label == "blank":
                    data.update(translation="\n\u2009\t\u3000")
                if label == "wrong-language":
                    data.update(target_language="en")
                if label == "manual":
                    data.update(manually_edited=True)
                if label == "stale":
                    data.update(translation_stale=True)
                block = {"id": label, "parse_version": "current", "text": data["source"]}
                key = model_gateway.translation_key(block, user_id="alice", revision=document.sha256,
                    model_id="text-model", target_language="zh-CN", glossary={})
                db.add(models.LibraryArtifact(id=f"translation-{label}", document_id=document.id, user_id="alice",
                    paper_id=paper["id"], kind="translation", cache_key=key, source_version=version,
                    model_id="text-model", data=data, created_at=1))
            db.commit()
            saved = db.get(models.LibraryPaper, paper["id"])
            stage = service.guide_translation_stage(db, saved, document, "zh-CN", covered=True)
            assert stage["translated_blocks"] == 3 and stage["total_blocks"] == 8
            assert set(stage["missing_block_ids"]) == {"new", "old", "blank", "wrong-language", "stale"}
            published = {item["data"]["block_id"]: item["data"] for item in groups._publication_artifacts(
                db, saved, document, include_translations=True)}
            assert set(published) == {"legacy", "corrected", "wrong-language", "manual"}
            assert published["legacy"]["source_block_text"] == ocr
        base = f"/library/papers/{paper['id']}"
        path = base + "/artifacts?kind=translation&reading=true"
        def ids(value):
            return [row["data"]["block_id"] for row in value["items"]]

        result = (await client.get(path)).json()
        assert result["total"] == 3
        assert ids(result)[0] == "manual" and set(ids(result)) == {"legacy", "corrected", "manual"}
        result = (await client.get("/library/papers")).json()
        summary = next(item["translation"] for item in result["items"] if item["id"] == paper["id"])
        assert (summary["completed"], summary["total"]) == (3, 8)

        result = await client.patch(base + "/artifacts/translation-legacy",
                                    json={"translation": "人工更正（18）。", "revision": 1})
        assert result.status_code == 200
        def forbidden(*args, **kwargs):
            raise AssertionError("An already saved corrected translation must not call the model")

        monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: forbidden)
        with setup.db() as db:
            job = service.enqueue_job(db, "alice", paper["id"], "translate", "text-model",
                                      {"block_ids": ["legacy", "corrected"], "target_language": "zh-CN"})
            job_id = job.id
            db.commit()
        await jobs.run_job(None, setup.user, job_id)
        with setup.db() as db:
            assert db.get(models.LibraryJob, job_id).status == "completed"
            edited = db.get(models.LibraryArtifact, "translation-legacy").data
            assert edited["source"] == printed and edited["source_block_text"] == ocr
            assert edited["translation"] == "人工更正（18）。" and edited["revision"] == 2
        assert ids((await client.get(path)).json())[0] == "legacy"

        calls = []
        async def complete(_model, _system, payload):
            source = json.loads(payload)["paragraph"]
            calls.append(source)
            return {"text": json.dumps({"translation": "与早期研究一致（18）。" if source == printed else "已有正文。"})}

        monkeypatch.setattr(jobs, "openwebui_complete", lambda *args, **kwargs: complete)
        with setup.db() as db:
            job = service.enqueue_job(db, "alice", paper["id"], "translate", "text-model",
                                      {"block_ids": ["new", "blank"], "target_language": "zh-CN"})
            job_id = job.id
            db.commit()
        await jobs.run_job(None, setup.user, job_id)
        assert calls == [printed, "Original passage for blank."]
        with setup.db() as db:
            assert db.get(models.LibraryJob, job_id).status == "completed"
            fresh = db.query(models.LibraryArtifact).filter(
                models.LibraryArtifact.data["block_id"].as_string() == "new").one().data
            assert fresh["source"] == printed and fresh["source_block_text"] == ocr
            assert db.get(models.LibraryArtifact, "translation-blank").data["revision"] == 2
        result = (await client.get(path)).json()
        assert result["total"] == 5 and set(ids(result)) == {"legacy", "corrected", "manual", "new", "blank"}


@pytest.mark.asyncio
async def test_chinese_search_reuses_verified_saved_translation_and_returns_original_evidence(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
        with setup.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.status, document.parse_version = "ready", "current"
            version = f"{document.sha256}:current"
            for index, label in enumerate(("valid", "foreign", "stale", "changed-source", "wrong-model", "absent")):
                source = f"Evidence from original English paragraph {label}."
                db.add(models.LibraryBlock(id=label, document_id=document.id, user_id="alice",
                    page_index=0, block_index=index, text=source, kind="text", meta={}, parse_version="current"))
                if label != "absent":
                    db.add(models.LibraryArtifact(id=f"translation-{label}", paper_id=paper["id"],
                        document_id=document.id, user_id="bob" if label == "foreign" else "alice",
                        kind="translation", cache_key=label, model_id="text-model",
                        source_version="obsolete-revision:old" if label == "stale" else version, created_at=1,
                        data={"block_id": label, "model_id": "unverified" if label == "wrong-model" else "text-model",
                              "source": "Not the actual source" if label == "changed-source" else source,
                              "translation": "图检索能够查找原始证据。"}))
            db.commit()
        response = (await client.post("/library/search", json={"query": "图检索"})).json()
        assert response["status"] == "ready"
        assert [item["block_id"] for item in response["items"]] == ["valid"]
        hit = response["items"][0]
        assert hit["text"] == "Evidence from original English paragraph valid."
        assert hit["source_id"] == f"library:{paper['id']}:valid" and hit["page"] == 1
        assert hit["routes"] == ["translation"]
        assert (await client.post("/library/search", json={"query": "量子计算"})).json()["items"] == []
        assert (await client.post("/library/search", json={"query": "图检索", "paper_ids": ["not-owned"]})).json()["items"] == []
        setup.user.id = "bob"
        assert (await client.post("/library/search", json={"query": "图检索"})).json()["items"] == []


@pytest.mark.asyncio
async def test_translation_and_graph_retrieval_share_the_2000_candidate_budget(setup, monkeypatch):
    from open_webui.utils.library import search as search_module
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
    with setup.db() as db:
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.status, document.parse_version = "ready", "current"
        version = f"{document.sha256}:current"
        ids = [f"block-{index:04d}" for index in range(2100)]
        for index, id in enumerate(ids):
            text = f"Original retrieval evidence {index}."
            db.add(models.LibraryBlock(id=id, document_id=document.id, user_id="alice",
                page_index=0, block_index=index, text=text, kind="text", meta={}, parse_version="current"))
            if index >= 1700:
                db.add(models.LibraryArtifact(id=f"t-{id}", paper_id=paper["id"], document_id=document.id,
                    user_id="alice", kind="translation", cache_key=id, model_id="text-model",
                    source_version=version, created_at=1, data={"block_id": id, "model_id": "text-model",
                        "source": text, "translation": "图检索的原文证据。"}))
        db.add(models.LibraryArtifact(id="graph", paper_id=paper["id"], document_id=document.id,
            user_id="alice", kind="graph", cache_key="graph", model_id="text-model", source_version=version,
            created_at=1, data={"parse_version": "current", "entities": [{"id": "entity", "label": "retrieval",
                "type": "method", "block_ids": ids}], "relations": []}))
        db.commit()
    counts = []

    def bounded(query, blocks, graphs, **kwargs):
        counts.append(len(blocks))
        assert len(blocks) == len({block["id"] for block in blocks}) == 2000
        assert any(block.get("search_translations") for block in blocks)
        assert all(block["user_id"] == "alice" for block in blocks)
        return {"status": "ready", "results": []}

    monkeypatch.setattr(search_module, "search_library", bounded)
    with setup.db() as db:
        service.search(db, "alice", "retrieval 图检索")
    assert counts == [2000]


@pytest.mark.asyncio
async def test_native_library_tree_moves_preserve_paper_notes_and_original(setup):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        folders = (await client.get("/library/folders")).json()
        root = folders["items"][0]
        assert root["id"] == workspace.library_folder_id("alice") and root["is_default"]
        assert (await client.get("/library/folders")).json() == folders
        assert ("alice", root["workspace_root"]) in setup.files
        first = (await client.post("/library/folders", json={"name": "Methods"})).json()
        nested = (await client.post("/library/folders", json={"name": "Graphs", "parent_id": first["id"]})).json()
        assert nested["workspace_root"] == root["workspace_root"] + "/Methods/Graphs"
        response = await client.post(f"/library/papers?folder_id={nested['id']}", files={"file": ("paper.pdf", PDF)})
        paper = response.json()
        assert response.status_code == 200 and paper["folder_id"] == nested["id"]
        assert setup.files[("alice", nested["workspace_root"])]["paper.pdf"] == PDF
        base = f"/library/papers/{paper['id']}"
        note = (await client.post(base + "/notes", json={"content": "Keep my reading notes"})).json()
        progress = {"page": 1, "scale": "page-width", "left": 0, "top": 428.5}
        saved = await client.patch(base, json={"read_progress": progress})
        assert saved.json()["read_progress"] == progress
        assert (await client.patch(base, json={"read_progress": {"scale": -1}})).status_code == 422
        assert (await client.patch(f"/library/folders/{first['id']}", json={"parent_id": nested["id"]})).status_code == 422
        renamed = await client.patch(f"/library/folders/{first['id']}", json={"name": "Evidence"})
        assert renamed.status_code == 200, renamed.text
        after = (await client.get(base)).json()
        assert after["id"] == paper["id"] and after["metadata"]["workspace"]["root"].endswith("/Evidence/Graphs")
        assert after["read_progress"] == progress
        moved = await client.patch(base, json={"folder_id": root["id"]})
        assert moved.status_code == 200 and moved.json()["folder_id"] == root["id"]
        assert (await client.get(base + "/content")).content == PDF
        assert (await client.get(base + "/notes")).json()["items"][0]["id"] == note["id"]
        assert (await client.get(f"/library/papers?folder_id={nested['id']}")).json()["total"] == 0
        assert (await client.delete(f"/library/folders/{nested['id']}")).json()["deleted"]
        setup.user.id = "bob"
        assert (await client.patch(base, json={"folder_id": root["id"]})).status_code == 404
        assert (await client.post("/library/folders", json={"name": "Other", "parent_id": root["id"]})).status_code == 404


@pytest.mark.asyncio
async def test_personal_library_toggle_preserves_tree_and_settings(setup, monkeypatch):
    async def apply(*_args, **_kwargs):
        return True

    monkeypatch.setattr(library, "_apply_folder_quota", apply)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        enabled = await client.put("/library/settings", json={"enabled": True})
        root_id = enabled.json()["folder_id"]
        assert enabled.status_code == 200 and enabled.json()["enabled"]
        paper = await upload(client)
        await client.put("/library/settings", json={"translation_model_id": "preferred", "target_language": "en"})
        hidden = (await client.put("/library/settings", json={"enabled": False})).json()
        assert not hidden["enabled"] and hidden["translation_model_id"] == "preferred"
        assert hidden["target_language"] == "en"
        assert (await client.get("/library/folders")).json()["items"] == []
        assert (await client.get(f"/library/papers/{paper['id']}/content")).content == PDF
        with setup.db() as db:
            assert workspace.is_library_folder(db.get(Folder, root_id))
            assert not workspace.library_enabled("alice", db)
        shown = (await client.put("/library/settings", json={"enabled": True})).json()
        assert shown["folder_id"] == root_id and shown["target_language"] == "en"
        assert len((await client.get("/library/folders")).json()["items"]) == 1
        cleared = (await client.put("/library/settings", json={"translation_model_id": None})).json()
        assert cleared["translation_model_id"] is None and cleared["target_language"] == "en"


@pytest.mark.asyncio
async def test_hiding_the_library_folder_keeps_it_and_leaves_the_quota(setup, monkeypatch):
    from open_webui.routers import library as library_router

    calls = []

    async def apply(_request, _user, *, counted, current=None):
        calls.append(counted)
        return True

    monkeypatch.setattr(library_router, "_apply_folder_quota", apply)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        assert (await client.put("/library/settings", json={"enabled": True})).json()["folder_visible"]
        paper = await upload(client)
        hidden = (await client.put("/library/settings", json={"folder_visible": False})).json()
        # The Library stays in the sidebar; only its folder leaves the folder list and the quota.
        assert hidden["enabled"] and not hidden["folder_visible"]
        assert (await client.get(f"/library/papers/{paper['id']}/content")).content == PDF
        shown = (await client.put("/library/settings", json={"folder_visible": True})).json()
        assert shown["folder_visible"]
    assert calls == [False, True]
    with setup.db() as db:
        # Before the folder had its own switch, hiding the Library hid its folder too.
        db.get(models.LibrarySetting, "alice").data = {"enabled": False}
        db.commit()
        assert not service.folder_visible("alice", db)


@pytest.mark.asyncio
async def test_semantic_retrieval_filters_revision_owner_and_keeps_original_evidence(setup, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
    with setup.db() as db:
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.status, document.parse_version = "ready", "v1"
        db.add_all([models.LibraryBlock(id=identity, document_id=document.id, user_id="alice",
            page_index=index, block_index=index, text=text, kind="text", meta={}, parse_version="v1")
            for index, (identity, text) in enumerate([
                ("target", "The regulator restricts promoter activity."),
                ("other", "Weather patterns changed during spring.")])])
        db.commit()
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://isolated-worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-only")
    calls = []

    def invoke(path, body, **_):
        calls.append((path, body))
        if path == "embed":
            vectors = [[1.0, 0.0] + [0.0] * 1022 if "Weather" not in text
                       else [0.0, 1.0] + [0.0] * 1022 for text in body["texts"]]
            return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                    "dimension": 1024, "vectors": vectors}
        return {"model_id": semantic.RERANK_MODEL, "revision": semantic.RERANK_REVISION,
                "scores": [0.99 if "regulator" in text else 0.01 for text in body["texts"]]}

    monkeypatch.setattr(semantic, "_request", invoke)
    result = await semantic.index_document("alice", paper["id"], block_ids=["target"])
    assert result["status"] == "ready" and result["blocks"] == 1
    assert calls[0][1]["texts"] == ["The regulator restricts promoter activity."]
    await semantic.index_document("alice", paper["id"], block_ids=["target"])
    assert len(calls) == 1
    with setup.db() as db:
        result = service.search(db, "alice", "转录调控", paper_ids=[paper["id"]])
        assert result["items"][0]["block_id"] == "target"
        assert result["items"][0]["text"] == "The regulator restricts promoter activity."
        assert result["items"][0]["routes"] == ["vector", "rerank"]
        assert result["items"][0]["source_id"] == f"library:{paper['id']}:target"
        assert result["semantic_index"]["status"] == "partial"
        assert result["semantic_index"]["indexed_blocks"] == 1 and result["semantic_index"]["total_blocks"] == 2
        assert result["semantic_index"]["retrieval"] == "used"
        assert service.search(db, "bob", "转录调控")["items"] == []
        assert service.search(db, "alice", "转录调控", paper_ids=["foreign"])["items"] == []
        saved = db.query(models.LibraryEmbedding).one()
        saved.model_revision = "obsolete"
        db.commit()
        assert service.search(db, "alice", "转录调控")["items"] == []
        saved.model_revision = semantic.EMBED_REVISION
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.parse_version = "v2"
        db.commit()
        assert service.search(db, "alice", "转录调控")["items"] == []
        document.parse_version = "v1"
        db.get(models.LibraryPaper, paper["id"]).deleted_at = 1
        db.commit()
        assert service.search(db, "alice", "转录调控")["items"] == []


@pytest.mark.asyncio
async def test_semantic_worker_failure_falls_back_and_cancelled_job_cannot_save(setup, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client)
    with setup.db() as db:
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.status, document.parse_version = "ready", "v1"
        db.add(models.LibraryBlock(id="proof", document_id=document.id, user_id="alice", page_index=0,
            block_index=0, text="Graph evidence remains available.", kind="text", meta={}, parse_version="v1"))
        db.commit()
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://isolated-worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-only")
    monkeypatch.setattr(semantic, "_request", lambda *_args, **_kwargs: {
        "model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
        "dimension": 1024, "vectors": [[1.0] + [0.0] * 1023]})
    claim = service.claim_job(paper["job"]["id"], "alice")
    with setup.db() as db:
        service.cancel_job(db, "alice", paper["job"]["id"])
        db.commit()
    result = await semantic.index_document("alice", paper["id"], job_id=paper["job"]["id"], lease_token=claim["lease_token"])
    assert result["status"] == "cancelled"
    with setup.db() as db:
        assert db.query(models.LibraryEmbedding).count() == 0
    await semantic.index_document("alice", paper["id"])

    def unavailable(*_args, **_kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(semantic, "_request", unavailable)
    with setup.db() as db:
        result = service.search(db, "alice", "Graph evidence")
        assert result["items"][0]["block_id"] == "proof" and result["items"][0]["routes"] == ["lexical"]
        assert result["semantic_index"]["retrieval"] == "unavailable"


@pytest.mark.asyncio
async def test_parse_queues_free_embedding_without_entering_paid_gateway(setup, monkeypatch):
    import pymupdf
    from open_webui.utils.library import jobs
    from open_webui.utils.local_agent_dispatch import _local_request

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 72), "Scientific evidence supports careful interpretation.")
        content = pdf.tobytes()
    monkeypatch.setattr("open_webui.internal.db.get_db", setup.db)
    monkeypatch.setattr(jobs, "openwebui_complete", lambda *_args, **_kwargs: pytest.fail("Embedding must not use paid models"))
    monkeypatch.setenv("LIBRARY_SEMANTIC_URL", "http://isolated-worker")
    monkeypatch.setenv("LIBRARY_SEMANTIC_TOKEN", "test-only")
    calls = []

    def local_embed(path, body, **_):
        calls.append(path)
        return {"model_id": semantic.EMBED_MODEL, "revision": semantic.EMBED_REVISION,
                "dimension": 1024, "vectors": [[1.0] + [0.0] * 1023 for _ in body["texts"]]}

    monkeypatch.setattr(semantic, "_request", local_embed)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=setup.app), base_url="http://library") as client:
        paper = await upload(client, content)
    request = _local_request(setup.app, "library-free")
    await jobs.run_job(request, setup.user, paper["job"]["id"])
    with setup.db() as db:
        parse = db.get(models.LibraryJob, paper["job"]["id"])
        embedded = db.query(models.LibraryJob).filter_by(kind="embed").one()
        assert parse.status == "completed" and embedded.status == "queued" and embedded.model_id is None
        assert semantic.readiness(db, "alice")["status"] == "pending"
        catalog_search = service.search(db, "alice", "Scientific", paper_ids=[])
        assert catalog_search["semantic_index"]["status"] == "pending"
        assert catalog_search["semantic_index"]["total_blocks"] > 0
        embed_id = embedded.id
    assert dispatcher.pending_jobs(3) == [{"id": embed_id, "user_id": "alice"}]
    assert calls == []
    await jobs.run_job(request, setup.user, embed_id)
    with setup.db() as db:
        assert db.get(models.LibraryJob, embed_id).status == "completed"
        assert semantic.readiness(db, "alice")["status"] == "ready"
        retry = service.enqueue_job(db, "alice", paper["id"], "embed")
        db.query(models.LibraryEmbedding).delete()
        db.commit()
        retry_id = retry.id
    monkeypatch.delenv("LIBRARY_SEMANTIC_URL")
    await jobs.run_job(request, setup.user, retry_id)
    with setup.db() as db:
        assert db.get(models.LibraryJob, retry_id).status == "failed"
        assert db.get(models.LibraryJob, retry_id).error == "semantic_unavailable"
        assert db.get(models.LibraryJob, paper["job"]["id"]).status == "completed"
        assert db.get(models.LibraryDocument, paper["document_id"]).status == "ready"
    assert calls == ["embed"]
