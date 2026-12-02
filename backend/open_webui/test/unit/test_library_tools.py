"""Personal Library retrieval uses the existing run capability and citation format."""
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from open_webui.utils.library import tools


def test_definition_keeps_credentials_out_of_model_schema():
    definition = tools.library_tool_definition({"token": "private", "runId": "run-a"})
    assert definition["executor"]["toolId"] == "builtin:library_search"
    assert "private" not in str(definition["parameters"])
    assert definition["name"] == "library_search"
    prompt = definition["description"]
    assert "omit paper_ids to search it" in prompt
    assert "Cite a user-selected passage with its supplied page link" in prompt
    assert "do not invent a citation_id" in prompt
    assert "state what is missing instead of guessing" in prompt
    definitions = tools.library_tool_definitions({})
    for item in definitions:
        schema = item["parameters"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert "title" not in schema  # hand-written schemas, no pydantic noise
    graph = definitions[-1]
    assert graph["parameters"]["properties"]["view"]["enum"] == ["citations", "timeline", "knowledge", "themes"]
    assert graph["parameters"]["properties"]["limit"]["maximum"] == 30


def test_search_preserves_saved_paper_scope_and_adds_citable_reader_links(monkeypatch):
    from open_webui.internal import db
    from open_webui.utils.library import groups, service

    session_db = Mock()
    monkeypatch.setattr(db, "get_db", lambda: nullcontext(session_db))
    monkeypatch.setattr(groups, "processed_supplements_for_search", lambda *_: {"supplement": ("paper", "attachment", None)})
    owned = Mock()
    search = Mock(return_value={"status": "ready", "results": [
        {"source_id": "library:paper-a:block-a", "paper_id": "paper-a", "page": 4, "text": "Evidence"},
    ]})
    monkeypatch.setattr(service, "require_paper", owned)
    monkeypatch.setattr(service, "search", search)
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
        context_state={"library": {"paper_ids": ["paper-a"]}}), {"query": "Evidence"}))
    owned.assert_called_once_with(session_db, "user-a", "paper-a")
    search.assert_called_once_with(session_db, "user-a", "Evidence", paper_ids=["paper-a", "supplement"], limit=8,
                                   supplement_ids={"supplement": ("paper", "attachment", None)})
    assert result["results"] == [{"citation_id": "library:paper-a:block-a", "paper_id": "paper-a", "title": "",
                                  "page": 4, "viewer_url": "/library/papers/paper-a?page=4", "text": "Evidence",
                                  "score": 0, "score_kind": "fused", "routes": []}]
    assert result["scope"] == "conversation" and "items" not in result


def test_search_results_are_compact_and_normalize_scores_links_and_materials(monkeypatch):
    from open_webui.internal import db
    from open_webui.utils.library import service

    monkeypatch.setattr(db, "get_db", lambda: nullcontext("db"))
    hit = {"source_id": "library:paper-a:block-a", "block_id": "block-a", "document_id": "doc", "paper_id": "paper-a",
           "title": "Shape", "page_index": 2, "page": 3, "bbox": [0, 0, 1, 1], "parse_version": "v1",
           "kind": "table", "region_id": "page-3-region-abc", "label": "TABLE II", "material_region_ids": [],
           "text": "| a | b |", "score": 0.42, "rerank_score": 0.912345, "routes": ["lexical", "rerank"]}
    article = {"source_id": "library:paper-a:article:link:0", "paper_id": "paper-a", "title": "Shape · Post",
               "page_index": -1, "page": 0, "text": "Write-up", "score": 1.0, "routes": ["article"],
               "source": "article", "url": "https://mp.weixin.qq.com/s/x"}
    monkeypatch.setattr(service, "search", Mock(return_value={"status": "ready", "results": [hit, article],
        "items": [hit, article], "semantic_index": {"status": "ready", "indexed_blocks": 9, "total_blocks": 9,
                                                    "model_id": "BAAI/bge-m3", "retrieval": "used"}}))
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(context_state={}),
                                                      {"query": "表格", "paper_ids": []}))
    assert result["scope"] == "library" and result["semantic_index"] == {
        "status": "ready", "indexed_blocks": 9, "total_blocks": 9}
    table, post = result["results"]
    assert table == {"citation_id": "library:paper-a:block-a", "paper_id": "paper-a", "title": "Shape", "page": 3,
                     "viewer_url": "/library/papers/paper-a?page=3", "kind": "table", "label": "TABLE II",
                     "material_region_ids": ["page-3-region-abc"], "text": "| a | b |", "score": 0.912,
                     "score_kind": "rerank", "routes": ["lexical", "rerank"]}
    assert post["viewer_url"] == "/library/papers/paper-a" and "page" not in post
    assert post["url"] == "https://mp.weixin.qq.com/s/x"
    assert post["score"] == 1.0 and post["score_kind"] == "keyword"


def test_reading_scope_cannot_expand_through_model_arguments():
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
            context_state={"library": {"paper_ids": ["paper-a"]}}),
            {"query": "Evidence", "paper_ids": ["paper-b"]}))
    assert failure.value.status_code == 403


def test_empty_scope_does_not_search_all_owned_papers():
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
        context_state={"library": {"paper_ids": []}}), {"query": "Evidence"}))
    assert result["status"] == "no_results"
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
        context_state={"library": {"paper_ids": []}}), {"query": "Evidence", "paper_ids": []}))
    assert result["status"] == "no_results"
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_paper("user-a", SimpleNamespace(
            context_state={"library": {"paper_ids": []}}), {"paper_id": "paper-a"}))
    assert failure.value.status_code == 403


def test_explicit_empty_or_repeated_ids_use_the_default_scope():
    assert tools._scoped_paper_ids(SimpleNamespace(context_state={}), []) is None
    assert tools._scoped_paper_ids(SimpleNamespace(context_state={"library": {"paper_ids": ["a", "b"]}}), []) == ["a", "b"]
    assert tools._scoped_paper_ids(SimpleNamespace(context_state={}), ["a", "a"]) == ["a"]
    with pytest.raises(HTTPException) as failure:
        tools._scoped_paper(SimpleNamespace(context_state={"library": {"paper_ids": ["a", "b"]}}), None, write=False)
    assert failure.value.status_code == 422 and "a, b" in failure.value.detail


def test_initial_scope_uses_saved_paper_link_and_preserves_workspace(monkeypatch):
    from open_webui.models.agents import Agents
    from open_webui.utils.library import service

    scope = Mock(return_value={"paper_ids": ["paper-a"]})
    monkeypatch.setattr(service, "paper_scope_for_chat", scope)
    session = SimpleNamespace(id="session-a", context_state={"workspace_root": "/workspace"},
                              context_source_seq=2, context_version=3)
    saved = object()
    update = Mock(return_value=saved)
    monkeypatch.setattr(Agents, "update_context", update)
    assert tools.initialize_library_session_context("user-a", "chat-a", session) is saved
    scope.assert_called_once_with("user-a", "chat-a")
    update.assert_called_once_with("session-a", state={"workspace_root": "/workspace",
        "library": {"paper_ids": ["paper-a"]}}, source_seq=2, expected_version=3)


def test_unlinked_chat_keeps_existing_context(monkeypatch):
    from open_webui.models.agents import Agents
    from open_webui.utils.library import service

    monkeypatch.setattr(service, "paper_scope_for_chat", lambda *_: {"paper_ids": []})
    update = Mock()
    monkeypatch.setattr(Agents, "update_context", update)
    session = SimpleNamespace(context_state={"workspace_root": "/workspace"})
    assert tools.initialize_library_session_context("user-a", "chat-a", session) is session
    update.assert_not_called()


@pytest.mark.parametrize("writing_project", [None, "project-a"])
def test_library_schema_is_installed_only_for_enabled_native_runs(monkeypatch, writing_project):
    from open_webui.utils import harness_runtime

    monkeypatch.setattr(harness_runtime, "internal_runtime_token", lambda: "fixture-secret")
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    monkeypatch.setattr("open_webui.utils.library.writing_tools.writing_scope_for_chat", lambda *_: writing_project)
    executor.run = SimpleNamespace(id="run-a", chat_id="chat-a")
    executor.user = SimpleNamespace(id="user-a")
    executor.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(enable_library=True)))
    executor.metadata = {"dsh_native": True}
    executor.form_data = {"tools": [{"name": "library_search", "parameters": {"type": "object"}}]}
    definitions = asyncio.run(executor._session_tool_definitions())
    expected = ["library_search", "library_paper", "library_update_paper", "library_graph"]
    if writing_project:
        expected = ["writing_files", "writing_read", "writing_edit"]
    assert [item["name"] for item in definitions] == expected
    assert [item["executor"]["toolId"] for item in definitions] == [f"builtin:{name}" for name in expected]
    assert executor.server_tool_names == set(expected)
    assert executor.caller_tool_names == set()
    executor.request.app.state.enable_library = False
    assert asyncio.run(executor._session_tool_definitions()) == []
    executor.request.app.state.enable_library = True
    executor.metadata = {}
    assert asyncio.run(executor._session_tool_definitions()) == []


@pytest.fixture()
def library_db(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from open_webui.internal import db as internal
    from open_webui.models import library as models
    from open_webui.utils.library import service

    engine = create_engine(f"sqlite:///{tmp_path / 'tools.sqlite'}", connect_args={"check_same_thread": False})
    for table in (models.LibraryDocument, models.LibraryPaper, models.LibraryArtifact, models.LibraryNote,
                  models.LibraryBlock, models.LibraryEmbedding, models.LibraryJob):
        table.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def get_db():
        with sessions() as session:
            yield session
    monkeypatch.setattr(internal, "get_db", get_db)
    monkeypatch.setattr(service, "get_db", get_db)
    monkeypatch.setattr(service, "refresh_search", lambda paper: None)
    with get_db() as db:
        for owner, paper_id in (("user-a", "paper-a"), ("user-b", "paper-b")):
            db.add(models.LibraryDocument(id=f"doc-{paper_id}", user_id=owner, sha256="hash", storage_key="objects/" + "0" * 32 + ".pdf",
                                         filename="p.pdf", size=1, page_count=1, parse_version="v1", status="ready",
                                         meta={}, created_at=1))
            db.add(models.LibraryPaper(id=paper_id, user_id=owner, document_id=f"doc-{paper_id}", title="Shape estimation",
                tags=["robots"], favorite=False, read_progress={}, created_at=1, updated_at=1, metadata_json={
                    "bib": {"title": "Shape estimation", "venue": "IEEE Transactions on Robotics", "year": 2026,
                            "item_type": "journal_article", "month": "September",
                            "authors": [{"name": "Guoqing Zhang"}, {"name": "Long Wang", "corresponding": True}],
                            "summary": "Stevens 理工学院……", "edited": ["venue"]},
                    "guide": {"sections": [{"title": "研究问题", "content": "如何估计形状。"}]}}))
        db.add(models.LibraryArtifact(id="materials", user_id="user-a", paper_id="paper-a", document_id="doc-paper-a",
            kind="materials", cache_key="guide-materials", model_id="m", source_version="hash:v1", created_at=1,
            data={"items": [{"kind": "figure", "label": "Fig. 1", "page_index": 2, "caption": "Prototype"}]}))
        db.commit()
    yield SimpleNamespace(db=get_db, models=models)
    engine.dispose()


def reading(paper_ids):
    return SimpleNamespace(context_state={"library": {"paper_ids": paper_ids}})


def test_paper_tool_reads_the_record_summary_guide_and_materials_of_the_paper_being_read(library_db):
    result = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {}))
    assert result["record"]["venue"] == "IEEE Transactions on Robotics"
    assert result["record"]["item_type"] == "journalArticle" and result["record"]["month"] == 9
    assert result["record"]["authors"][1] == {"name": "Long Wang", "corresponding": True}
    assert result["summary"].startswith("Stevens")
    assert result["guide"] == [{"title": "研究问题", "content": "如何估计形状。"}]
    material = result["materials"][0]
    assert {key: material[key] for key in ("label", "kind", "page", "caption", "caption_translation")} == {
        "label": "Fig. 1", "kind": "figure", "page": 3, "caption": "Prototype", "caption_translation": ""}
    assert material["crop_url"] == "/api/v1/library/papers/paper-a/materials/0/image"
    assert material["viewer_url"] == "/library/papers/paper-a?page=3"
    assert "references" not in result and result["edited_fields"] == ["venue"]


def test_paper_tools_never_read_or_write_another_users_paper(library_db):
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {"paper_id": "paper-b"}))
    assert failure.value.status_code == 403
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_paper("user-a", reading(None), {"paper_id": "paper-b"}))
    assert failure.value.status_code == 404
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_update_paper("user-a", reading(None), {"paper_id": "paper-a",
                                                                                  "add_tags": ["x"]}))
    assert failure.value.status_code == 403


@pytest.mark.parametrize("selection", [{"material_index": 0}, {"page": 1}])
def test_paper_tool_reads_pixels_from_reader_crops_and_pdf_pages(library_db, tmp_path, monkeypatch, selection):
    import base64
    import io
    import pymupdf
    from PIL import Image
    from open_webui.utils.library import service, storage

    path = tmp_path / "paper.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        page.draw_rect((40, 40, 160, 160), color=(1, 0, 0), fill=(1, 0, 0))
        pdf.save(path)
    monkeypatch.setattr(storage, "get_document_path", lambda document: path)
    monkeypatch.setattr(service, "get_document_path", lambda document: path)
    with library_db.db() as db:
        material = db.get(library_db.models.LibraryArtifact, "materials")
        material.data = {"manually_edited": True, "items": [{"kind": "figure", "label": "Fig. 1",
            "page_index": 0, "caption": "Red square", "bbox": [0.2, 0.2, 0.8, 0.8]}]}
        db.commit()
    session = reading(["paper-a"])
    result = asyncio.run(tools.execute_library_paper("user-a", session, selection))
    images = asyncio.run(tools.read_image_data(SimpleNamespace(id="user-a"), session, result))
    assert len(images) == 1 and images[0]["media_type"] == "image/png"
    with Image.open(io.BytesIO(base64.b64decode(images[0]["data"]))) as image:
        assert image.getpixel((image.width // 2, image.height // 2))[:3] == (255, 0, 0)
    assert "image_data" not in result
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.read_image_data(SimpleNamespace(id="user-b"), session, result))
    assert failure.value.status_code == 404
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.read_image_data(SimpleNamespace(id="user-a"), reading(["paper-b"]), result))
    assert failure.value.status_code == 403
    with library_db.db() as db:
        db.get(library_db.models.LibraryDocument, "doc-paper-a").parse_version = "v2"
        db.commit()
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.read_image_data(SimpleNamespace(id="user-a"), session, result))
    assert failure.value.status_code == 409


def test_unconfirmed_material_keeps_source_link_without_claiming_a_precise_crop(library_db):
    with library_db.db() as db:
        row = db.get(library_db.models.LibraryArtifact, "materials")
        row.data = {"items": [{**row.data["items"][0], "crop_available": False, "bbox_source": "page"}]}
        db.commit()
    material = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {}))["materials"][0]
    assert material["crop_available"] is False and "crop_url" not in material
    assert material["viewer_url"] == "/library/papers/paper-a?page=3"


def test_paper_tool_shares_current_printed_references_and_materials_with_reader(library_db):
    with library_db.db() as db:
        for kind, version, title in (("materials", "hash:old", "Obsolete figure"),
                                      ("references", "hash:old", "Obsolete citation"),
                                      ("printed_references", "hash:v1", "Current citation")):
            key = f"{kind}-{version}"
            db.add(library_db.models.LibraryArtifact(id=key, paper_id="paper-a", document_id="doc-paper-a",
                user_id="user-a", kind=kind, cache_key=key, source_version=version,
                data={"items": [{"label": title, "title": title}]}, created_at=9))
        db.commit()
    result = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {"sections": ["materials", "references"]}))
    assert [item["label"] for item in result["materials"]] == ["Fig. 1"]
    assert [item["title"] for item in result["references"]] == ["Current citation"]


def test_paper_tool_reports_only_current_graph_and_pipeline(library_db, monkeypatch):
    from open_webui.utils.library import semantic
    monkeypatch.setattr(semantic, "readiness", lambda *args, **kwargs: {
        "status": "ready", "indexed_blocks": 4, "total_blocks": 4})
    with library_db.db() as db:
        paper = db.get(library_db.models.LibraryPaper, "paper-a")
        paper.metadata_json = {**paper.metadata_json, "guide": {"source_version": "hash:v1", "pipeline": {
            "recognition": {"source_version": "hash:v1", "status": "ready"},
            "graph": {"source_version": "hash:old", "status": "ready"}}}}
        db.add(library_db.models.LibraryBlock(id="proof", user_id="user-a", document_id="doc-paper-a",
            page_index=0, block_index=0, text="Shape estimation", kind="paragraph", meta={}, parse_version="v1"))
        for version in ("hash:v1", "hash:old"):
            db.add(library_db.models.LibraryArtifact(id="graph-" + version, user_id="user-a", paper_id="paper-a",
                document_id="doc-paper-a", kind="graph", cache_key="graph-" + version, model_id="m",
                source_version=version, created_at=2 if version.endswith("old") else 1,
                data={"source_version": version, "entities": [{"id": "entity", "label": "Shape", "block_ids": ["proof"]},
                    {"id": "other", "label": "estimation", "block_ids": ["proof"]}], "relations": [{"source": "entity",
                    "target": "other", "predicate": "is", "evidence": [{"block_id": "proof", "quote": "Shape estimation"}]}]}))
        db.commit()
    result = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {"sections": ["graph", "index"]}))
    assert result["graph"]["source_version"] == "hash:v1"
    assert result["graph"]["entities"] == [{"name": "Shape", "type": "concept"}, {"name": "estimation", "type": "concept"}]
    assert result["graph"]["relations"] == [{"source": "Shape", "relation": "is", "target": "estimation", "evidence": [{
        "citation_id": "library:paper-a:proof", "title": "Shape estimation", "page": 1,
        "viewer_url": "/library/papers/paper-a?page=1", "quote": "Shape estimation"}]}]
    assert set(result["index"]["pipeline"]) == {"recognition"}
    assert result["index"]["semantic_index"]["indexed_blocks"] == 4


def test_update_tool_changes_requested_fields_keeps_hand_edits_and_saves_a_note(library_db):
    with library_db.db() as db:
        paper = db.get(library_db.models.LibraryPaper, "paper-a")
        paper.metadata_json = {**paper.metadata_json, "bib": {**paper.metadata_json["bib"],
            "categories": ["模型生成标签", "保留标签"]}}
        db.commit()
    before = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {"sections": ["record"]}))
    assert before["tags"] == ["robots", "模型生成标签", "保留标签"]
    result = asyncio.run(tools.execute_library_update_paper("user-a", reading(["paper-a"]), {
        "fields": {"venue": "TRO", "volume": "42", "authors": [{"name": "Guoqing Zhang", "co_first": True},
                                                               {"name": "Long Wang", "corresponding": True}]},
        "add_tags": ["continuum"], "remove_tags": ["robots", "模型生成标签"], "note": {"title": "要点", "content": "**多模型融合**"}}))
    assert result["kept_user_edits"] == ["venue"]
    assert set(result["changed"]) == {"volume", "authors", "tags"} and result["tags"] == ["保留标签", "continuum"]
    with library_db.db() as db:
        paper = db.get(library_db.models.LibraryPaper, "paper-a")
        bib = paper.metadata_json["bib"]
        assert bib["venue"] == "IEEE Transactions on Robotics" and bib["volume"] == "42"
        assert bib["authors"][0]["co_first"] is True and {"volume", "categories"} <= set(bib["edited"])
        assert bib["categories"] == []
        note = db.query(library_db.models.LibraryNote).one()
        assert (note.user_id, note.paper_id, note.content) == ("user-a", "paper-a", "**多模型融合**")
    replaced = asyncio.run(tools.execute_library_update_paper("user-a", reading(["paper-a"]), {
        "fields": {"venue": "TRO"}, "replace_edited": True}))
    assert replaced["changed"] == ["venue"]
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_update_paper("user-a", reading(["paper-a"]), {"fields": {"edited": []}}))
    assert failure.value.status_code == 422


def graph_analysis(monkeypatch, *, nodes=(), edges=(), ready=True):
    from open_webui.internal import db
    from open_webui.utils.library import graph_analysis as analysis

    monkeypatch.setattr(db, "get_db", lambda: nullcontext("db"))
    papers = [{"id": pid, "title": f"Paper {pid}", "url": f"/library/papers/{pid}", "year": 2020 + index,
               "venue": "", "authors": [{"id": "x", "name": "A. Author"}], "related": [], "graph_ready": ready}
              for index, pid in enumerate(("a", "b", "c"))]
    paper_nodes = [{"id": f"paper:{p['id']}", "name": p["title"], "kind": "paper"} for p in papers]
    monkeypatch.setattr(analysis, "analyze", lambda *args, **kwargs: {
        "papers": papers, "nodes": [*paper_nodes, *nodes], "edges": list(edges), "summary": {"truncated": False}})


def proof(page, quote):
    return {"source_id": f"library:a:block-{page}", "title": "Paper a", "page": page, "page_index": page - 1,
            "viewer_url": f"/library/papers/a?page={page}", "text": "x" * 5000, "bbox": [0, 0, 1, 1], "quote": quote}


def test_knowledge_view_without_a_graph_tells_the_model_to_run_the_guide(monkeypatch):
    graph_analysis(monkeypatch, ready=False)
    result = asyncio.run(tools.execute_library_graph("user-a", SimpleNamespace(context_state={}), {"view": "knowledge"}))
    assert result["status"] == "not_indexed" and "AI guide" in result["message"] and result["items"] == []
    result = asyncio.run(tools.execute_library_graph("user-a", SimpleNamespace(context_state={}), {"view": "citations"}))
    assert result["status"] == "no_results" and "DOI" in result["message"]


def test_knowledge_view_names_entities_dedupes_and_bounds_evidence(monkeypatch):
    nodes = [{"id": "e1", "name": "Koopman operator", "kind": "knowledge", "entity_type": "method"},
             {"id": "e2", "name": "DMD", "kind": "knowledge", "entity_type": "method"},
             {"id": "e3", "name": "koopman  Operator", "kind": "knowledge", "entity_type": "method"},
             {"id": "e4", "name": "dmd", "kind": "knowledge", "entity_type": "method"}]
    edges = [{"id": "edge:0", "source": "e1", "target": "e2", "kind": "knowledge", "label": "extends",
              "paper_ids": ["a"], "evidence": [proof(2, "Koopman operator extends DMD " + "y" * 400)]},
             {"id": "edge:1", "source": "e3", "target": "e4", "kind": "knowledge", "label": "Extends",
              "paper_ids": ["b"], "evidence": [proof(5, "DMD is extended by the koopman operator"), proof(6, "q" * 20)]}]
    graph_analysis(monkeypatch, nodes=nodes, edges=edges)
    result = asyncio.run(tools.execute_library_graph("user-a", SimpleNamespace(context_state={}), {"view": "knowledge"}))
    assert result["status"] == "ready"
    assert result["entities"] == [{"name": "Koopman operator", "type": "method"}, {"name": "DMD", "type": "method"}]
    [relation] = result["items"]
    assert (relation["source"], relation["relation"], relation["target"]) == ("Koopman operator", "extends", "DMD")
    assert [item["page"] for item in relation["evidence"]] == [2, 5]
    assert set(relation["evidence"][0]) == {"citation_id", "title", "page", "viewer_url", "quote"}
    assert len(relation["evidence"][0]["quote"]) == 300


def test_citation_view_returns_titles_links_and_citing_papers(monkeypatch):
    edges = [{"id": "edge:0", "source": "paper:a", "target": "paper:b", "kind": "citation", "paper_ids": ["a"],
              "evidence": [], "sources": [{"paper_id": "a", "title": "Paper a", "doi": "10.1/x", "origin": "references",
                                           "viewer_url": "/library/papers/a?page=9", "page": 9}]},
             {"id": "edge:1", "source": "paper:b", "target": "paper:c", "kind": "co_citation", "paper_ids": ["a"],
              "evidence": [], "weight": 1}]
    graph_analysis(monkeypatch, edges=edges)
    result = asyncio.run(tools.execute_library_graph("user-a", SimpleNamespace(context_state={}), {}))
    citation, together = result["items"]
    assert citation == {"kind": "citation",
                        "citing": {"paper_id": "a", "title": "Paper a", "viewer_url": "/library/papers/a"},
                        "cited": {"paper_id": "b", "title": "Paper b", "viewer_url": "/library/papers/b"},
                        "evidence": [{"title": "Paper a", "page": 9, "viewer_url": "/library/papers/a?page=9"}]}
    assert together["count"] == 1 and [p["paper_id"] for p in together["papers"]] == ["b", "c"]
    assert together["cited_together_by"] == [{"paper_id": "a", "title": "Paper a", "viewer_url": "/library/papers/a"}]
    timeline = asyncio.run(tools.execute_library_graph("user-a", SimpleNamespace(context_state={}),
                                                       {"view": "timeline", "limit": 2}))
    assert [item["year"] for item in timeline["items"]] == [2020, 2021] and timeline["truncated"] is True
    assert timeline["items"][0]["authors"] == ["A. Author"]


def test_themes_view_returns_core_entities_and_paper_summaries_filtered_by_query(monkeypatch):
    nodes = [{"id": f"e{i}", "name": name, "kind": "knowledge", "entity_type": "method", "paper_ids": papers,
              **({"aliases": ["LSTM"]} if i == 0 else {})}
             for i, (name, papers) in enumerate((("Long short-term memory", ["a", "b"]), ("GRU", ["b"]),
                                                 ("Simulated annealing", ["c"]), ("Tabu search", ["c"])))]
    graph_analysis(monkeypatch, nodes=nodes)
    from open_webui.utils.library import graph_analysis as analysis
    analyzed = analysis.analyze

    def with_communities(*args, **kwargs):
        return {**analyzed(*args, **kwargs), "communities": [
            {"id": 0, "label": "Long short-term memory", "size": 2, "entities": ["e0", "e1"], "paper_ids": ["a", "b"]},
            {"id": 1, "label": "Simulated annealing", "size": 2, "entities": ["e2", "e3"], "paper_ids": ["c"]}]}
    monkeypatch.setattr(analysis, "analyze", with_communities)
    monkeypatch.setattr(tools, "paper_summaries", lambda db, user_id, ids: {"b": "Recurrent sequence models " + "s" * 400})
    session = SimpleNamespace(context_state={})
    result = asyncio.run(tools.execute_library_graph("user-a", session, {"view": "themes"}))
    assert result["status"] == "ready" and [item["theme"] for item in result["items"]] == [
        "Long short-term memory", "Simulated annealing"]
    first = result["items"][0]
    assert first["entities"][0] == {"name": "Long short-term memory", "type": "method", "aliases": ["LSTM"]}
    assert [paper["paper_id"] for paper in first["papers"]] == ["b", "a"] and first["paper_count"] == 2
    assert first["papers"][0]["summary"].startswith("Recurrent") and "summary" not in first["papers"][1]
    for query, themes in (("lstm", ["Long short-term memory"]), ("recurrent", ["Long short-term memory"]),
                          ("tabu", ["Simulated annealing"]), ("absent", [])):
        found = asyncio.run(tools.execute_library_graph("user-a", session, {"view": "themes", "query": query}))
        assert [item["theme"] for item in found["items"]] == themes
        assert found["status"] == ("ready" if themes else "no_results")
    graph_analysis(monkeypatch, ready=False)
    assert asyncio.run(tools.execute_library_graph("user-a", session, {"view": "themes"}))["status"] == "not_indexed"


def test_paper_summaries_read_saved_summary_or_guide_lead_for_the_owner(library_db):
    with library_db.db() as db:
        paper = db.get(library_db.models.LibraryPaper, "paper-a")
        assert tools.paper_summaries(db, "user-a", ["paper-a", "paper-b"]) == {"paper-a": "Stevens 理工学院……"}
        paper.metadata_json = {"guide": {"sections": [{"title": "一句话结论", "content": " 提出  形状估计。 "}]}}
        db.commit()
        assert tools.paper_summaries(db, "user-a", ["paper-a"]) == {"paper-a": "提出 形状估计。"}
        assert tools.paper_summaries(db, "user-a", []) == {}
        paper.metadata_json = {"bib": {"summary": "x" * 1000}}
        db.commit()
        assert len(tools.paper_summaries(db, "user-a", ["paper-a"])["paper-a"]) == tools.THEME_SUMMARY


def test_update_tool_saves_web_found_abstracts_only_for_references_without_one(library_db):
    with library_db.db() as db:
        db.add(library_db.models.LibraryArtifact(id="refs", user_id="user-a", paper_id="paper-a", document_id="doc-paper-a",
            kind="references", cache_key="guide-references", model_id="m", source_version="hash:v1", created_at=1,
            data={"items": [{"label": "1", "title": "Known", "abstract": "Already here " * 5, "abstract_source": "crossref"},
                            {"label": "2", "title": "Missing", "abstract_retry_at": 99}]}))
        db.commit()
    record = asyncio.run(tools.execute_library_paper("user-a", reading(["paper-a"]), {"sections": ["references"]}))
    assert [(item["index"], item.get("missing_abstract", False)) for item in record["references"]] == [(0, False), (1, True)]
    abstract = "We estimate the shape of continuum robots from sparse strain readings in real time. " * 2
    result = asyncio.run(tools.execute_library_update_paper("user-a", reading(["paper-a"]), {"reference_abstracts": [
        {"index": 0, "abstract": abstract, "source_url": "https://example.org/known"},
        {"index": 1, "abstract": abstract, "source_url": "https://example.org/missing", "doi": "10.1000/Missing"}]}))
    assert result["reference_abstracts"] == [{"index": 0, "saved": False, "reason": "already has an abstract"},
                                             {"index": 1, "saved": True}]
    with library_db.db() as db:
        items = db.get(library_db.models.LibraryArtifact, "refs").data["items"]
    assert items[0]["abstract_source"] == "crossref"
    assert {key: items[1].get(key) for key in ("abstract_source", "abstract_url", "doi")} == {
        "abstract_source": "web", "abstract_url": "https://example.org/missing", "doi": "10.1000/missing"}
    assert items[1]["abstract"].startswith("We estimate") and "abstract_retry_at" not in items[1]
