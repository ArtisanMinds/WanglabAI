import json
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from open_webui.models import folders as folder_models
from open_webui.models.users import User
from open_webui.models.agents import AgentSession
from open_webui.models.folders import Folder
from open_webui.models.files import File
from open_webui.models.storage import StorageLedgerEntry, StorageObject
from open_webui.models import storage as storage_models
from open_webui.routers import agent_files, dsh_web


def request(body=None, *, directory=None, path="/workspace"):
    async def receive():
        return {"type": "http.request", "body": json.dumps(body or {}).encode(), "more_body": False}
    return Request({"type": "http", "method": "POST", "path": path,
        "headers": [], "query_string": ("directory=" + directory).encode() if directory else b""}, receive)


@pytest.fixture
def upload_database(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for model in (User, AgentSession, File, Folder, StorageObject, StorageLedgerEntry):
        model.__table__.create(engine)

    @contextmanager
    def database():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(agent_files, "workspace_writing_bytes", lambda _user: 0)
    monkeypatch.setattr(agent_files, "get_db", database)
    monkeypatch.setattr(folder_models, "get_db", database)
    monkeypatch.setattr(folder_models, "get_db_context", lambda db=None: nullcontext(db) if db is not None else database())
    queries = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, sql, *_a: queries.append(sql))
    yield SimpleNamespace(db=database, queries=queries)
    engine.dispose()


def scope(kind="private", user="owner"):
    root = (agent_files.conversation_workspace_path(None, user, "chat") if kind == "private"
        else "/home/user/workspace/.folders/shared")
    return agent_files.WorkspaceScope(user, None, None, root, "shared" if kind == "shared" else None)


def context(selected):
    return dsh_web.DshChatContext("chat", SimpleNamespace(user_id=selected.user_id),
        SimpleNamespace(user_id=selected.user_id, harness_session_id="native", context_state={"workspace_root": selected.root}))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["private", "shared"])
@pytest.mark.parametrize("create", [False, True])
async def test_tree_upload_persists_timestamp_and_listing_keeps_generated_modification_time(upload_database, monkeypatch, kind, create):
    selected = scope(kind)
    current = context(selected)
    owner = SimpleNamespace(id=selected.user_id)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files.time, "time", lambda: 123)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=selected if kind == "shared" else None))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=selected.root))
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=current))

    monkeypatch.setattr(agent_files, "_create_empty_workspace_file", AsyncMock(return_value={"path": selected.root + "/notes.md", "size": 0}))

    async def proxy(_request, _user, endpoint):
        if endpoint == "files/upload":
            return {"path": selected.root + "/notes.md", "size": 12}, 201
        assert endpoint == "files/list"
        return {"entries": [{"name": "notes.md", "type": "file", "modified": 200},
            {"name": "generated.tex", "type": "file", "modified": 300}]}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(dsh_web, "_proxy_executor_host_rpc", AsyncMock(return_value=dsh_web._rpc_ok("list", {
        "entries": [{"name": "notes.md", "kind": "file", "modified": 200},
            {"name": "generated.tex", "kind": "file", "modified": 300}], "truncated": False})))

    uploaded = await dsh_web._upload_dsh_workspace_file(request(path="/workspace/create" if create else "/workspace/upload"), owner, current)
    assert uploaded["uploaded_at"] == 123
    response = await dsh_web._proxy_workspace_resource(request(), owner, current,
        {"rpcId": "list", "method": "workspaceFiles.list", "payload": {"path": selected.root}})
    entries = {entry["name"]: entry for entry in json.loads(response.body)["result"]["value"]["entries"]}
    assert entries["notes.md"]["uploaded_at"] == 123
    assert entries["notes.md"]["modified"] == 200
    assert "source_file_id" not in entries["notes.md"]
    assert entries["generated.tex"]["modified"] == 300
    assert "uploaded_at" not in entries["generated.tex"]
    with upload_database.db() as db:
        record = db.query(StorageObject).one()
        assert record.is_counted is False and record.counted_size_bytes == 0
        assert db.query(StorageLedgerEntry).count() == 0
        assert db.query(File).count() == 0


def test_upload_metadata_uses_one_query_and_preserves_owned_original_priority(upload_database):
    selected = scope()
    for number in range(20):
        agent_files._record_workspace_upload(selected, f"file-{number}.md", 12, 123)
    agent_files._record_workspace_upload(scope(user="other"), "foreign.md", 12, 456)
    other_root = agent_files.WorkspaceScope("owner", None, None, selected.root + "-other")
    agent_files._record_workspace_upload(other_root, "elsewhere.md", 12, 456)
    with upload_database.db() as db:
        db.add(File(id="original", user_id="owner", filename="file-0.md", created_at=100, updated_at=100,
            meta={"workspace": {"root": selected.root, "path": "file-0.md"}}))
        db.commit()
    upload_database.queries.clear()
    sources = agent_files._stored_file_sources("owner", selected.root)
    assert len(upload_database.queries) == 1
    assert len(sources) == 20
    assert sources["file-0.md"] == {"id": "original", "created_at": 100}
    assert sources["file-1.md"] == {"id": None, "created_at": 123}
    assert agent_files._stored_file_sources("other", selected.root) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["private", "shared"])
async def test_native_rename_trash_and_restore_keep_upload_time(upload_database, monkeypatch, kind):
    selected = scope(kind)
    owner = SimpleNamespace(id="owner")
    current = context(selected)
    agent_files._record_workspace_upload(selected, "notes.md", 12, 123)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=current))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=selected if kind == "shared" else None))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=selected.root))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    terminal = AsyncMock(return_value=(200, b'{}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)

    await dsh_web.change_dsh_chat_workspace_entry(request({"action": "rename", "path": "notes.md", "name": "renamed.md"}), "chat", owner)
    assert agent_files._stored_file_sources("owner", selected.root) == {"renamed.md": {"id": None, "created_at": 123}}
    await dsh_web.change_dsh_chat_workspace_entry(request({"action": "trash", "path": "renamed.md"}), "chat", owner)
    assert agent_files._stored_file_sources("owner", selected.root) == {}
    trash_id = terminal.call_args.kwargs["payload"]["trash_id"]

    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_a, **_k: selected)
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(return_value=({"path": selected.root + "/renamed.md"}, 200)))
    await agent_files.restore_workspace_entry(request({"trash_id": trash_id}), project_id=None, chat_id="chat", user=owner, folder_id=selected.folder_id)
    assert agent_files._stored_file_sources("owner", selected.root) == {"renamed.md": {"id": None, "created_at": 123}}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["private", "shared"])
async def test_file_area_undo_restores_the_trashed_entry_in_its_own_root(upload_database, monkeypatch, kind):
    selected = scope(kind)
    owner = SimpleNamespace(id="owner")
    agent_files._record_workspace_upload(selected, "notes.md", 12, 123)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context(selected)))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=selected if kind == "shared" else None))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=selected.root))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    terminal = AsyncMock(return_value=(200, b'{}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)

    trashed = await dsh_web.change_dsh_chat_workspace_entry(request({"action": "trash", "path": "notes.md"}), "chat", owner)
    assert trashed["trash_id"] == terminal.call_args.kwargs["payload"]["trash_id"]
    assert agent_files._stored_file_sources("owner", selected.root) == {}
    restored = await dsh_web.change_dsh_chat_workspace_entry(
        request({"action": "restore", "path": "notes.md", "trash_id": trashed["trash_id"]}), "chat", owner)
    assert restored == {"action": "restore"}
    assert terminal.call_args.args[2] == "files/trash/restore"
    assert terminal.call_args.kwargs["payload"] == {"trash_id": trashed["trash_id"], "workspace_root": selected.root}
    assert agent_files._stored_file_sources("owner", selected.root) == {"notes.md": {"id": None, "created_at": 123}}
    with pytest.raises(HTTPException) as invalid:
        await dsh_web.change_dsh_chat_workspace_entry(
            request({"action": "restore", "path": "notes.md", "trash_id": "../x"}), "chat", owner)
    assert invalid.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("permanent", [False, True])
async def test_management_delete_and_purge_clear_metadata_after_success(upload_database, monkeypatch, permanent):
    selected = scope("shared")
    agent_files._record_workspace_upload(selected, "docs/notes.md", 12, 123)
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_a, **_k: selected)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(return_value=({"path": selected.root + "/docs", "type": "directory"}, 200)))
    await agent_files.delete_workspace_entry(request(), path="docs", purge=permanent, project_id=None,
        user=SimpleNamespace(id="owner"), chat_id=None, folder_id="shared")
    assert agent_files._stored_file_sources("owner", selected.root) == {}
    if not permanent:
        await agent_files.purge_deleted_workspace_entries(request(), project_id=None, user=SimpleNamespace(id="owner"), chat_id=None, folder_id="shared")
    with upload_database.db() as db:
        assert db.query(StorageObject).one().status == "purged"


def test_moving_directory_preserves_upload_time_and_ownership_between_roots(upload_database):
    selected = scope()
    target = scope("shared")
    agent_files._record_workspace_upload(selected, "docs/notes.md", 12, 123)
    agent_files._record_workspace_upload(selected, "docs-other/notes.md", 12, 456)
    agent_files._record_workspace_upload(scope(user="other"), "docs/notes.md", 12, 789)
    agent_files.move_file_locations("owner", selected.root, "docs", target.root, "moved")
    assert agent_files._stored_file_sources("owner", target.root) == {"moved/notes.md": {"id": None, "created_at": 123}}
    assert agent_files._stored_file_sources("owner", selected.root) == {"docs-other/notes.md": {"id": None, "created_at": 456}}
    with upload_database.db() as db:
        assert db.query(StorageLedgerEntry).count() == 0


@pytest.mark.asyncio
async def test_project_upload_records_its_bytes_once_and_keeps_upload_time_after_edit(upload_database, monkeypatch):
    selected = agent_files.WorkspaceScope("owner", 7, None, "/home/user/workspace/.projects/7")
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(return_value=({"path": selected.root + "/notes.md", "size": 12}, 201)))
    monkeypatch.setattr(storage_models, "get_db_context", lambda: upload_database.db())
    uploaded = await agent_files.upload_to_workspace(request(), SimpleNamespace(id="owner"), ".", selected)
    with upload_database.db() as db:
        assert sum(row.counted_size_bytes for row in db.query(StorageObject)) == 12
        assert sum(row.delta_bytes for row in db.query(StorageLedgerEntry)) == 12
        storage_models.StorageLedger.observe_file(user_id="owner", workspace_id=selected.storage_id,
            path="notes.md", size_bytes=20, metadata={"source": "web.write"}, db=db)
    assert agent_files._stored_file_sources("owner", selected.root) == {
        "notes.md": {"id": None, "created_at": uploaded["uploaded_at"]}}


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["upload", "trash", "purge"])
async def test_failed_executor_mutation_does_not_change_upload_metadata(upload_database, monkeypatch, operation):
    selected = scope()
    agent_files._record_workspace_upload(selected, "notes.md", 12, 123)
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_a, **_k: selected)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(side_effect=HTTPException(503, "offline")))
    with pytest.raises(HTTPException):
        if operation == "upload":
            await agent_files.upload_to_workspace(request(), SimpleNamespace(id="owner"), ".", selected)
        else:
            await agent_files.delete_workspace_entry(request(), path="notes.md", purge=operation == "purge",
                project_id=None, user=SimpleNamespace(id="owner"), chat_id="chat", folder_id=None)
    assert agent_files._stored_file_sources("owner", selected.root) == {"notes.md": {"id": None, "created_at": 123}}


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [False, True])
async def test_conditional_upload_keeps_captured_root_version_and_failure_metadata(upload_database, monkeypatch, conflict):
    selected = scope()
    agent_files._record_workspace_upload(selected, "report.xlsx", 3, 123)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    original = request()
    original.scope["headers"] = [(b"if-match", b'"opened-version"')]

    async def proxy(proxied, user, endpoint):
        assert endpoint == "files/upload"
        assert proxied.headers["if-match"] == '"opened-version"'
        assert parse_qs(proxied.scope["query_string"].decode()) == {
            "directory": [selected.root], "root": [selected.root]}
        if conflict:
            raise HTTPException(412, "File changed")
        return {"path": selected.root + "/report.xlsx", "size": 12, "etag": '"saved-version"'}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    if conflict:
        with pytest.raises(HTTPException) as raised:
            await agent_files.upload_to_workspace(original, SimpleNamespace(id="owner"), ".", selected)
        assert raised.value.status_code == 412
        assert agent_files._stored_file_sources("owner", selected.root) == {"report.xlsx": {"id": None, "created_at": 123}}
    else:
        saved = await agent_files.upload_to_workspace(original, SimpleNamespace(id="owner"), ".", selected)
        assert saved["etag"] == '"saved-version"'


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_status", [200, 404, 503])
async def test_folder_picker_offers_plain_subdirectories_that_are_not_folders_yet(monkeypatch, batch_status):
    parent = SimpleNamespace(id="robot", name="industrial_robot", parent_id=None,
        meta={"workspace_root": "/home/user/workspace/.folders/robot"})
    child = SimpleNamespace(id="child", name="drawings", parent_id="robot", meta={})
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context(scope())))
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda _user: [parent, child])
    monkeypatch.setattr(dsh_web, "folder_workspace_bindings", lambda folders: {
        "robot": SimpleNamespace(root="/home/user/workspace/.folders/robot", project_id=None),
        "child": SimpleNamespace(root="/home/user/workspace/.folders/robot/drawings", project_id=None)})
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    listings = {
        "/home/user/workspace/.folders/robot": [
            {"name": "两页PPT设计", "type": "directory"}, {"name": "drawings", "type": "directory"},
            {"name": ".wangh", "type": "directory"}, {"name": "notes.md", "type": "file"}],
        "/home/user/workspace/.folders/robot/drawings": [],
    }
    def terminal_reply(_t, _m, endpoint, _id, *, query=None, payload=None):
        if endpoint == "files/list/batch":
            assert set(payload["directories"]) == set(listings)
            return batch_status, json.dumps({"directories": {path: {"entries": entries} for path, entries in listings.items()}}).encode()
        return 200, json.dumps({"entries": listings[query["directory"]]}).encode()
    terminal = AsyncMock(side_effect=terminal_reply)
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    monkeypatch.setattr(agent_files, "sync_uploaded_workspace_folders", AsyncMock(return_value={"changed": False}))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda *_a: pytest.fail("Must reuse the loaded catalog"))
    result = await dsh_web.dsh_workspace_subdirectories(request(), "chat", SimpleNamespace(id="owner"))
    assert result["directories"] == [{"parentId": "robot", "name": "两页PPT设计"}]
    assert result["changed"] is False
    assert [folder["id"] for folder in result["folders"]] == ["robot", "child"]
    assert terminal.await_count == (1 if batch_status == 200 else 3)


@pytest.mark.asyncio
async def test_move_into_folder_and_back_preserves_upload_metadata(upload_database, monkeypatch):
    selected = scope()
    owner = SimpleNamespace(id="owner")
    current = context(selected)
    agent_files._record_workspace_upload(selected, "notes.md", 12, 123)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=current))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=object()))
    terminal = AsyncMock(return_value=(200, b'{}'))
    monkeypatch.setattr(dsh_web, "_terminal_http", terminal)
    await dsh_web.change_dsh_chat_workspace_entry(request({"action": "move", "path": "notes.md", "destination": selected.root + "/docs"}), "chat", owner)
    assert terminal.call_args.kwargs["payload"] == {"source": selected.root + "/notes.md", "destination": selected.root + "/docs/notes.md", "workspace_root": selected.root}
    assert agent_files._stored_file_sources("owner", selected.root) == {"docs/notes.md": {"id": None, "created_at": 123}}
    await dsh_web.change_dsh_chat_workspace_entry(request({"action": "move", "path": "docs/notes.md", "destination": selected.root}), "chat", owner)
    assert agent_files._stored_file_sources("owner", selected.root) == {"notes.md": {"id": None, "created_at": 123}}
    with pytest.raises(HTTPException) as error:
        await dsh_web.change_dsh_chat_workspace_entry(request({"action": "move", "path": "docs", "destination": selected.root + "/docs/nested"}), "chat", owner)
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_opening_workspace_does_not_register_disk_directories(upload_database):
    selected = scope()
    agent_files._record_workspace_upload(selected, "papers/figures/chart.png", 12, 123)
    assert await agent_files.sync_uploaded_workspace_folders(request(), SimpleNamespace(id="owner")) == {"changed": False}
    assert agent_files.Folders.get_folders_by_user_id("owner") == []



@pytest.mark.asyncio
async def test_sync_previous_uploads_lists_existing_directories_only(upload_database, monkeypatch):
    root = agent_files.general_workspace_path("owner")
    selected = agent_files.WorkspaceScope("owner", None, None, root)
    agent_files._record_workspace_upload(selected, "papers/figures/chart.svg", 12, 123)
    agent_files._record_workspace_upload(selected, "deleted/file.txt", 12, 123)
    agent_files._record_workspace_upload(selected, ".attachments/private.txt", 12, 123)
    monkeypatch.setattr(agent_files, "_list_many", AsyncMock(return_value={
        root + "/papers": {"entries": [{"name": "figures", "type": "directory"}]}, root: {"entries": []}}))
    result = await agent_files.sync_uploaded_workspace_folders(request(), SimpleNamespace(id="owner"))
    assert result == {"changed": False}
    assert agent_files.Folders.get_folders_by_user_id("owner") == []
    agent_files._list_many.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_folder_catalog_does_not_start_terminal(monkeypatch):
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context(scope())))
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda _user: [])
    monkeypatch.setattr(agent_files, "sync_uploaded_workspace_folders", AsyncMock(return_value={"changed": False}))
    target = AsyncMock()
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", target)
    result = await dsh_web.dsh_workspace_subdirectories(request(), "chat", SimpleNamespace(id="owner"))
    assert result == {"directories": [], "folders": [], "changed": False}
    target.assert_not_awaited()
