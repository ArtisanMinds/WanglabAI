"""Exercise the real MCP SDK transport against the existing owned-paper executor."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from open_webui.routers.library_mcp import router
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library.mcp import create_manager
from test_library_tools import library_db  # noqa: F401


def client():
    @asynccontextmanager
    async def lifespan(app):
        app.state.library_mcp = create_manager()
        async with app.state.library_mcp.run():
            yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)

    def user(request: Request):
        return SimpleNamespace(id=request.headers.get("authorization", "Bearer user-a").split()[-1])

    app.dependency_overrides[get_verified_user] = user
    return TestClient(app)


HEADERS = {"Authorization": "Bearer user-a", "Accept": "application/json, text/event-stream"}


def rpc(http, method, params=None, path="/mcp", headers=None):
    return http.post(path, headers=headers or HEADERS,
                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_sdk_initialization_and_tool_discovery_use_native_schemas():
    with client() as http:
        initialized = rpc(http, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                            "clientInfo": {"name": "library-test", "version": "1"}})
        assert initialized.status_code == 200
        assert initialized.json()["result"]["serverInfo"]["name"] == "WanglabAI Library"
        from open_webui.utils.library.guide import skill

        assert initialized.json()["result"]["instructions"] == skill()["question-answering"]
        listed = rpc(http, "tools/list").json()["result"]["tools"]
        assert [item["name"] for item in listed] == ["library_search", "library_paper", "library_update_paper", "library_graph"]
        assert listed[-1]["annotations"]["readOnlyHint"] is True
        assert all("executor" not in item and "token" not in str(item) for item in listed)
        assert listed[0]["annotations"]["readOnlyHint"] is True


def test_stateless_requests_keep_their_own_user_and_paper_scope(library_db):
    with client() as http:
        result = rpc(http, "tools/call", {"name": "library_paper", "arguments": {"sections": ["record"]}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert not result["isError"]
        assert result["structuredContent"]["paper_id"] == "paper-a"
        assert result["structuredContent"]["source_version"] == "hash:v1"
        assert rpc(http, "tools/list", path="/mcp?paper_id=paper-a",
                   headers={**HEADERS, "Authorization": "Bearer user-b"}).status_code == 404
        other = rpc(http, "tools/call", {"name": "library_paper", "arguments": {"paper_id": "paper-b"}},
                    path="/mcp?paper_id=paper-a").json()["result"]
        assert other["isError"]
        graph = rpc(http, "tools/call", {"name": "library_graph", "arguments": {"view": "timeline"}},
                    path="/mcp?paper_id=paper-a").json()["result"]
        assert not graph["isError"]
        assert [item["paper_id"] for item in graph["structuredContent"]["items"]] == ["paper-a"]
        assert graph["structuredContent"]["items"][0]["viewer_url"] == "http://testserver/library/papers/paper-a"
        denied = rpc(http, "tools/call", {"name": "library_graph", "arguments": {"paper_ids": ["paper-b"]}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert denied["isError"]
        # A following unscoped request must not inherit a previous request's writable paper.
        write = rpc(http, "tools/call", {"name": "library_update_paper", "arguments": {
            "paper_id": "paper-a", "fields": {"title": "Wrong paper"}}}).json()["result"]
        assert write["isError"]


def test_sdk_paper_repairs_figures_before_opening_the_reader(library_db, monkeypatch, tmp_path):
    import pymupdf

    from open_webui.utils.library import geometry, service, storage
    from open_webui.utils.library.model_gateway import cache_key

    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    left, right = [.05, .12, .47, .32], [.53, .12, .95, .32]
    left_caption, right_caption = [.05, .34, .47, .37], [.53, .34, .95, .37]
    caption = "Fig. 2. With the rotors aligned"
    item = {"index": 0, "region_id": "saved-figure", "label": "Fig. 2", "kind": "figure", "page_index": 0,
            "bbox": [0, 0, 1, 1], "bbox_source": "page", "geometry_status": "page_only", "crop_available": False,
            "caption": caption, "caption_page_index": 0, "caption_bbox": left_caption}
    with library_db.db() as db:
        document = db.get(library_db.models.LibraryDocument, "doc-paper-a")
        path = storage.get_document_path(document)
        path.parent.mkdir(parents=True)
        document.meta = {"pages": [{"page_index": 0, "structure_regions": [
            *({"kind": "figure", "bbox": box} for box in (left, right)),
            *({"kind": "caption", "label": "figure_caption", "bbox": box} for box in (left_caption, right_caption)),
        ]}]}
        row = db.get(library_db.models.LibraryArtifact, "materials")
        row.data = {"items": [item]}
        stale_key = "material_crops:" + cache_key(row.id, "figure-crops-v2", [item])
        db.add(library_db.models.LibraryArtifact(
            id="old-half-crop", user_id="user-a", paper_id="paper-a", document_id=document.id,
            kind="material_crops", cache_key=stale_key, source_version="hash:v1", created_at=1,
            data={"items": {"0": {"bbox": left, "crop_repair": "figure-crops-v2", "crop_available": True}}},
        ))
        db.commit()

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        page.draw_rect(pymupdf.Rect(22, 62, 184, 158), fill=(1, 0, 0))
        page.draw_rect(pymupdf.Rect(214, 62, 378, 158), fill=(0, 0, 1))
        page.insert_text((20, 182), caption)
        page.insert_text((212, 182), "across the gap, both sides rotate.")
        pdf.save(path)

    with client() as http:
        result = rpc(http, "tools/call", {"name": "library_paper", "arguments": {"sections": ["materials"]}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert not result["isError"]
        figure = result["structuredContent"]["materials"][0]
        assert figure["crop_available"] is True
        assert figure["crop_url"] == "http://testserver/api/v1/library/papers/paper-a/materials/0/image"

    def fail(*args, **kwargs):
        raise AssertionError("The reader should reuse the repaired crop")

    monkeypatch.setattr(geometry, "_source_candidates", fail)
    items, _ = service.read_material_items("paper-a", "user-a")
    assert items[0]["bbox"] == [left[0], left[1], right[2], right[3]]
    assert items[0]["crop_repair"] == geometry.FIGURE_CROP_VERSION
    with library_db.db() as db:
        assert db.get(library_db.models.LibraryArtifact, "materials").data == {"items": [item]}


def test_saved_next_page_caption_reuses_current_blocks_and_persists_overlay(library_db, monkeypatch):
    from open_webui.utils.library import guide, service

    monkeypatch.setattr(service, "settings_dict", lambda *_: {"target_language": "zh-CN"})
    figure = {"region_id": "page-1-region-111111111111", "kind": "figure", "bbox": [.1, .1, .9, .8],
              "bbox_source": "structure"}
    pointer = {"region_id": "page-1-region-222222222222", "kind": "caption", "bbox": [.7, .82, .95, .86]}
    caption = {"region_id": "page-2-region-333333333333", "kind": "caption", "label": "Fig. 1",
               "bbox": [.1, .1, .9, .2]}
    item = {**figure, "index": 0, "page_index": 0, "label": "", "text": "", "crop_repair": "figure-crops-v6",
            "caption": "(caption on next page)", "caption_page_index": 0, "caption_bbox": pointer["bbox"],
            "caption_region_id": pointer["region_id"]}
    with library_db.db() as db:
        document = db.get(library_db.models.LibraryDocument, "doc-paper-a")
        document.meta = {"pages": [{"page_index": 0, "regions": [figure, pointer]},
                                   {"page_index": 1, "regions": [caption]}]}
        db.get(library_db.models.LibraryArtifact, "materials").data = {"items": [item]}
        for page, region, text in ((0, pointer, item["caption"]), (1, caption, "Fig. 1. Scientific results.")):
            db.add(library_db.models.LibraryBlock(id=f"caption-{page}", user_id="user-a", document_id=document.id,
                page_index=page, block_index=0, text=text, kind="caption", bbox=region["bbox"], meta=region,
                parse_version="v1"))
        for identity, version, edited, text in (("original", "hash:v1", False, "旧译文"),
                ("edited", "hash:v1", True, "图 1. 科学结果。"), ("stale", "hash:old", True, "错误旧版本")):
            db.add(library_db.models.LibraryArtifact(id=identity, user_id="user-a", paper_id="paper-a",
                document_id=document.id, kind="translation", cache_key=identity, source_version=version,
                created_at=2, data={"block_id": "caption-1", "source_block_text": "Fig. 1. Scientific results.",
                    "translation": text, "manually_edited": edited, "target_language": "zh-CN"}))
        db.commit()

    items, _ = service.read_material_items("paper-a", "user-a", 0)
    assert len(items) == 1
    assert items[0]["region_id"] == figure["region_id"] and items[0]["bbox"] == figure["bbox"]
    assert items[0]["label"] == "Fig. 1" and items[0]["caption"] == "Fig. 1. Scientific results."
    assert items[0]["caption_translation"] == "图 1. 科学结果。"
    assert items[0]["caption_page_index"] == 1 and items[0]["caption_region_id"] == caption["region_id"]
    with library_db.db() as db:
        assert db.get(library_db.models.LibraryArtifact, "materials").data == {"items": [item]}
        assert db.query(library_db.models.LibraryArtifact).filter_by(kind="material_crops").count() == 1

    def fail(*args, **kwargs):
        raise AssertionError("A repeated read must reuse the saved caption repair")

    monkeypatch.setattr(service, "settings_dict", fail)
    monkeypatch.setattr(guide, "materials", fail)
    assert service.read_material_items("paper-a", "user-a")[0] == items


@pytest.mark.parametrize("case", ["cached", "missing", "other_region", "other_source", "manual", "located"])
def test_material_read_restores_graphical_abstract_from_paid_page(library_db, monkeypatch, tmp_path, case):
    import pymupdf
    from open_webui.utils.library import guide, jobs, service, storage

    def forbidden(*args, **kwargs):
        raise AssertionError("Reading a crop must not synthesize or depend on the whole-paper cache")

    monkeypatch.setattr(guide, "read_page", forbidden)
    monkeypatch.setattr(guide, "paper_key", forbidden)
    monkeypatch.setattr(jobs, "openwebui_complete", forbidden)
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    figure_id = "page-1-region-a38677bcd79d"
    box, thumbnail = [.2, .2, .7, .4], [.8, .82, .95, .88]
    item = {"index": 0, "region_id": figure_id, "kind": "figure", "page_index": 0, "label": "",
            "bbox": [0, 0, 1, 1], "bbox_source": "page", "crop_available": False,
            "crop_repair": "figure-crops-v6"}
    if case == "located":
        item.update(bbox=box, bbox_source="structure", crop_available=True)
    with library_db.db() as db:
        paper = db.get(library_db.models.LibraryPaper, "paper-a")
        paper.metadata_json = {**paper.metadata_json, "guide": {"job_id": "original-guide", "paper_key": "old-vocabulary"}}
        document = db.get(library_db.models.LibraryDocument, "doc-paper-a")
        document.meta = {"pages": [{"page_index": 0, "regions": [item], "structure_regions": [
            {"kind": "figure", "bbox": source, "confidence": .85} for source in (box, thumbnail)]}]}
        path = storage.get_document_path(document)
        path.parent.mkdir(parents=True)
        db.get(library_db.models.LibraryArtifact, "materials").data = {
            "items": [item], **({"manually_edited": True} if case == "manual" else {})}
        db.add(library_db.models.LibraryJob(id="original-guide", user_id="user-a", paper_id="paper-a",
            kind="guide", model_id="m", status="completed", created_at=1, updated_at=1,
            options={"target_language": "zh-CN", "glossary": {}, "_guide_cache_effort": "high",
                     "_source_revision": "other" if case == "other_source" else document.sha256}))
        if case != "missing":
            db.add(library_db.models.LibraryArtifact(id="paid-page", user_id="user-a", paper_id="paper-a",
                document_id=document.id, kind="guide_page", model_id="m", source_version="hash:old-parse",
                cache_key=guide.page_key(document.sha256, "m", "zh-CN", {}, 0, reasoning_effort="high"),
                created_at=1, data={"status": "ready", "regions": [{**item, "model_bbox": [.18, .18, .75, .37],
                    "region_id": "different-region" if case == "other_region" else figure_id}]}))
        db.commit()
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=500)
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        image.clear_with(80)
        page.insert_image((80, 100, 280, 200), pixmap=image)
        page.insert_image((320, 410, 380, 440), pixmap=image)
        pdf.save(path)
    restored, = service.read_material_items("paper-a", "user-a")[0]
    assert restored["region_id"] == figure_id
    assert restored["bbox"] == (box if case in {"cached", "located"} else [0, 0, 1, 1])
    assert restored["crop_available"] == (case in {"cached", "located"})
    if case == "manual":
        assert restored == item
    with library_db.db() as db:
        assert db.get(library_db.models.LibraryArtifact, "materials").data["items"] == [item]
        receipt = db.get(library_db.models.LibraryArtifact, "paid-page")
        if receipt:
            db.delete(receipt)
            db.commit()
    assert service.read_material_items("paper-a", "user-a")[0] == [restored]


def test_sdk_search_invokes_shared_hybrid_executor(library_db, monkeypatch):
    from open_webui.utils.library import service
    called = []

    def search(db, user_id, query, *, paper_ids, limit, keyword_filter=None):
        called.append((user_id, query, paper_ids, limit, keyword_filter))
        return {"status": "ready", "results": [{"paper_id": "paper-a", "page": 2,
            "source_id": "library:paper-a:block-1", "routes": ["vector", "graph", "lexical"]}]}

    monkeypatch.setattr(service, "search", search)
    with client() as http:
        result = rpc(http, "tools/call", {"name": "library_search", "arguments": {"query": "shape"}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert called == [("user-a", "shape", ["paper-a"], 8, None)]
        evidence = result["structuredContent"]["results"][0]
        assert evidence["viewer_url"] == "http://testserver/library/papers/paper-a?page=2"
        assert evidence["routes"] == ["vector", "graph", "lexical"]
        typed = {"type": "task", "term": "Shape estimation"}
        args = {"name": "library_search", "arguments": {"query": "shape", "keyword_filter": typed}}
        assert not rpc(http, "tools/call", args, path="/mcp?paper_id=paper-a").json()["result"]["isError"]
        assert called[-1] == ("user-a", "shape", ["paper-a"], 8, typed)
        args["arguments"]["paper_ids"] = ["paper-b"]
        assert rpc(http, "tools/call", args, path="/mcp?paper_id=paper-a").json()["result"]["isError"]
        assert len(called) == 2


def test_cookie_only_request_does_not_open_mcp_and_invalid_arguments_do_not_execute():
    with client() as http:
        assert http.post("/mcp", json={}).status_code == 401
        result = rpc(http, "tools/call", {"name": "library_search", "arguments": {"limit": 999}}).json()["result"]
        assert result["isError"]
