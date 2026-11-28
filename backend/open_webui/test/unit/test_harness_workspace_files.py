import asyncio
import os
import inspect
import json
import zipfile
from types import SimpleNamespace
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from open_webui.routers import agent_files
from open_webui.models.agents import AgentSession, AgentWorkspace
from open_webui.models.chats import Chat
from open_webui.models.folders import Folder
from open_webui.models.projects import Project
from open_webui.routers.terminals import ALLOWED_WORKSPACE_PATHS
from open_webui.utils import agent_workspace, harness_runtime


@pytest.fixture(autouse=True)
def isolated_upload_metadata(monkeypatch):
    # Route tests mock persistence; test_workspace_upload_metadata exercises the database.
    monkeypatch.setattr(agent_files, "_record_workspace_upload", MagicMock())
    monkeypatch.setattr(agent_files, "_workspace_upload_lifecycle", MagicMock())
    monkeypatch.setattr(agent_files, "workspace_writing_bytes", lambda _user_id: 0)


def _request(method="DELETE", body=None):
    async def receive():
        return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b"", "more_body": False}
    return Request(
        {
            "type": "http",
            "method": method,
            "path": "/api/v1/wanglab/agents/workspace/delete",
            "query_string": b"",
            "headers": [],
        }, receive=receive,
    )


@pytest.mark.asyncio
async def test_workspace_save_updates_only_owned_existing_text(monkeypatch):
    scope = agent_files.WorkspaceScope("owner", None, None, "/home/user/workspace/.folders/owned")
    calls = []
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)

    async def proxy(request, user, endpoint):
        assert user.id == "owner"
        calls.append(endpoint)
        if endpoint == "files/download":
            assert dict(request.query_params) == {
                "path": f"{scope.root}/notes/readme.md", "root": scope.root,
                "max_bytes": str(agent_files.MAX_WORKSPACE_EDIT_BYTES),
            }
            assert request.method == "GET"
            return Response(b"\xef\xbb\xbf---\r\ntitle: original\r\n---\r\n")
        body = await request.json()
        assert body == {"path": f"{scope.root}/notes/readme.md", "content": "\ufeff# edited\r\n\r\n"}
        return Response(json.dumps({"path": body["path"]}), media_type="application/json")

    monkeypatch.setattr(agent_files, "_proxy", proxy)
    result = await agent_files.write_workspace_file(
        _request("POST", {"folder_id": "owned", "path": "notes/readme.md", "content": "\ufeff# edited\r\n\r\n"}),
        user=SimpleNamespace(id="owner"),
    )
    assert result["path"] == "notes/readme.md"
    assert result["size"] == len("\ufeff# edited\r\n\r\n".encode())
    assert calls == ["files/download", "files/write"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,original,expected", [
    (404, b"missing", 404), (403, b"symlink or denied", 403),
    (200, b"binary\x00content", 415), (200, b"\xff\xfe", 415),
])
async def test_workspace_save_refuses_missing_unreadable_binary_files(monkeypatch, status, original, expected):
    scope = agent_files.WorkspaceScope("owner", None, None, "/home/user/workspace/.folders/owned")
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    proxy = AsyncMock(return_value=Response(original, status_code=status))
    monkeypatch.setattr(agent_files, "_proxy", proxy)
    with pytest.raises(HTTPException) as error:
        await agent_files.write_workspace_file(_request("POST", {
            "folder_id": "owned", "path": "notes.md", "content": "draft",
        }), user=SimpleNamespace(id="owner"))
    assert error.value.status_code == expected
    assert proxy.call_count == 1
    assert proxy.call_args.args[2] == "files/download"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["../other/file.md", "/etc/passwd", ".wangh/private.md"])
async def test_workspace_save_rejects_escape_private_and_legacy_paths(monkeypatch, path):
    scope = agent_files.WorkspaceScope("owner", None, None, "/home/user/workspace/.folders/owned")
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    proxy = AsyncMock()
    monkeypatch.setattr(agent_files, "_proxy", proxy)
    with pytest.raises(HTTPException):
        await agent_files.write_workspace_file(_request("POST", {
            "folder_id": "owned", "path": path, "content": "draft",
        }), user=SimpleNamespace(id="owner"))
    proxy.assert_not_called()


@pytest.mark.asyncio
async def test_workspace_save_limit_closes_stream_and_preserves_file(monkeypatch):
    scope = agent_files.WorkspaceScope("owner", None, None, "/home/user/workspace/.folders/owned")
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(agent_files, "MAX_WORKSPACE_EDIT_BYTES", 4)
    closed = AsyncMock()

    async def chunks():
        yield b"1234"
        yield b"5"

    proxy = AsyncMock(return_value=StreamingResponse(chunks(), background=BackgroundTask(closed)))
    monkeypatch.setattr(agent_files, "_proxy", proxy)
    with pytest.raises(HTTPException) as error:
        await agent_files.write_workspace_file(_request("POST", {
            "folder_id": "owned", "path": "notes.md", "content": "ok",
        }), user=SimpleNamespace(id="owner"))
    assert error.value.status_code == 413
    assert proxy.call_count == 1
    closed.assert_awaited_once()
    proxy.reset_mock()
    with pytest.raises(HTTPException) as error:
        await agent_files.write_workspace_file(_request("POST", {
            "folder_id": "owned", "path": "notes.md", "content": "12345",
        }), user=SimpleNamespace(id="owner"))
    assert error.value.status_code == 413
    proxy.assert_not_called()


@pytest.fixture
def source_lookup(monkeypatch):
    from open_webui.routers import chats

    scope = agent_files.WorkspaceScope("owner", None, None, f"{agent_workspace.AGENT_WORKSPACE_ROOT}/.folders/owned")
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    related = {"id": "healthy", "title": "Source chat", "created_at": 1, "updated_at": 2}
    monkeypatch.setattr(agent_files, "_source_chats", lambda _user, _scope, _path, _file_id, matches: (
        [related] if "healthy" in matches else []
    ))
    monkeypatch.setattr(chats.Chats, "get_harness_search_sessions", lambda *_args, **_kwargs: [
        {"chat_id": chat_id, "session_id": chat_id, "context_state": {"workspace_root": scope.root}}
        for chat_id in ("healthy", "broken")
    ])
    monkeypatch.setattr(chats, "select_harness_worker", lambda session_id, **_: f"http://{session_id}")
    monkeypatch.setattr(chats, "harness_worker_headers", lambda: {})
    return related


@pytest.mark.asyncio
@pytest.mark.parametrize("healthy_matches", [True, False])
async def test_source_lookup_timeout_returns_visible_partial_results(source_lookup, monkeypatch, healthy_matches):
    from open_webui.routers import dsh_web

    async def rpc(target, _method, payload, **_):
        assert payload["query"] == "report.txt"
        if target.base_url == "http://broken/agent":
            raise TimeoutError()
        return {"items": [{"sessionId": "healthy", "snippet": "report.txt"}] if healthy_matches else []}

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    response = Response()
    result = await agent_files.workspace_source_chats(
        _request("GET"), response, path="report.txt", user=SimpleNamespace(id="owner"),
    )
    assert result == ([source_lookup] if healthy_matches else [])
    assert response.headers["X-Search-Partial"] == "true"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_source_lookup_database_links_skip_native_search(source_lookup, monkeypatch):
    from open_webui.routers import dsh_web

    monkeypatch.setattr(agent_files, "_source_chats", lambda *_args: [source_lookup])
    rpc = AsyncMock()
    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    response = Response()
    assert await agent_files.workspace_source_chats(
        _request("GET"), response, path="report.txt", user=SimpleNamespace(id="owner"),
    ) == [source_lookup]
    assert response.headers["X-Search-Partial"] == "false"
    rpc.assert_not_called()


@pytest.mark.asyncio
async def test_folder_root_source_lookup_accepts_root_path(source_lookup, monkeypatch):
    scope = agent_files.WorkspaceScope(
        "owner", None, None, f"{agent_workspace.AGENT_WORKSPACE_ROOT}/.folders/owned", folder_id="owned"
    )
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(agent_files, "_source_chats", lambda _user, _scope, path, _file_id, _matches: (
        [{"id": "folder-chat", "title": "Folder chat", "created_at": 1, "updated_at": 2}]
        if path == "." else []
    ))
    response = Response()
    result = await agent_files.workspace_source_chats(
        _request("GET"), response, path=".", user=SimpleNamespace(id="owner"),
    )
    assert [chat["id"] for chat in result] == ["folder-chat"]
    assert response.headers["X-Search-Partial"] == "false"


@pytest.mark.asyncio
async def test_workspace_folder_archive_downloads_tree_and_omits_private_paths(monkeypatch, tmp_path):
    private_root = f"{agent_workspace.AGENT_WORKSPACE_ROOT}/.wangh/chats/private-chat"
    scope = agent_files.WorkspaceScope(
        "owner", None, None, f"{agent_workspace.AGENT_WORKSPACE_ROOT}/.folders/owned", folder_id="owned",
    )
    monkeypatch.setattr(agent_files, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_files, "WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE", 0)

    async def listing(_request, _user, path, _scope):
        values = {
            ".": [
                {"path": "notes.txt", "name": "notes.txt", "type": "workspace_file", "modified": 1},
                {"path": "nested", "name": "nested", "type": "directory", "modified": 2},
                {"path": ".wangh", "name": ".wangh", "type": "directory"},
            ],
            "nested": [
                {"path": "nested/result.txt", "name": "result.txt", "type": "workspace_file", "modified": 3},
            ],
        }
        return {"entries": values[path]}

    monkeypatch.setattr(agent_files, "list_workspace_directory", listing)
    downloaded = []

    async def proxy(request, _user, endpoint):
        if endpoint == "files/import/resolve":
            return Response(json.dumps({"path": request.query_params["path"]}).encode())
        assert endpoint == "files/download"
        assert not any(key in request.headers for key in ("range", "if-range", "if-none-match"))
        path = request.query_params["path"]
        downloaded.append(path)
        return Response({
            f"{scope.root}/notes.txt": b"notes",
            f"{scope.root}/nested/result.txt": b"result",
        }[path])

    monkeypatch.setattr(agent_files, "_proxy", proxy)
    result = await agent_files._download_workspace_archive(
        _request("GET"), SimpleNamespace(id="owner"), scope, ".", archive_name="Research",
    )
    # A folder archive contains only the folder's own files; a chat's private
    # directory is never read or added under a virtual "Conversation files" node.
    assert downloaded == [f"{scope.root}/notes.txt", f"{scope.root}/nested/result.txt"]
    assert not any(path.startswith(private_root) for path in downloaded)
    with zipfile.ZipFile(result.path) as archive:
        assert set(archive.namelist()) == {
            "Research/", "Research/notes.txt", "Research/nested/", "Research/nested/result.txt",
        }
        assert archive.read("Research/notes.txt") == b"notes"
        assert archive.read("Research/nested/result.txt") == b"result"
        assert not any(".wangh" in name or "Conversation files" in name for name in archive.namelist())
    os.unlink(result.path)


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", [True, False])
async def test_source_lookup_disconnect_or_request_cancellation_stops_all_workers(source_lookup, monkeypatch, disconnect):
    from open_webui.routers import dsh_web

    started = set()
    cancelled = set()
    ready = asyncio.Event()

    async def rpc(target, *_args, **_kwargs):
        started.add(target.base_url)
        if len(started) == 2:
            ready.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.add(target.base_url)

    monkeypatch.setattr(dsh_web, "_target_rpc", rpc)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=disconnect))
    task = asyncio.create_task(agent_files.workspace_source_chats(
        request, Response(), path="report.txt", user=SimpleNamespace(id="owner"),
    ))
    await asyncio.wait_for(ready.wait(), 1)
    if disconnect:
        with pytest.raises(HTTPException) as error:
            await asyncio.wait_for(task, 1)
        assert error.value.status_code == 499
    else:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert cancelled == started


@pytest.mark.asyncio
async def test_folder_creation_refuses_the_conversation_files_collection(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("A collection is not a folder creation target")

    monkeypatch.setattr(agent_files, "_workspace_scope", forbidden)
    with pytest.raises(HTTPException) as error:
        await agent_files.create_workspace_directory(
            _request("POST", {"path": "unexpected", "project_id": None}),
            user=SimpleNamespace(id="owner"),
        )
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_consuming_proxied_json_runs_upstream_cleanup():
    released = False

    def release():
        nonlocal released
        released = True

    async def body():
        yield b'{"status":"ok"}'

    response = StreamingResponse(body(), background=BackgroundTask(release))

    assert await agent_files._response_body(response) == b'{"status":"ok"}'
    assert released is True
    assert response.background is None


@pytest.mark.asyncio
async def test_general_workspace_reports_actual_usage_without_project_quota(monkeypatch):
    request = _request("GET")
    user = type("User", (), {"id": "user-1"})()

    async def proxy_json(proxied, owner, path):
        assert path == "workspace/storage"
        assert proxied.query_params["root"] == agent_workspace.general_workspace_path(user.id)
        return {"used_bytes": 42, "quota_bytes": 0, "quota_used_bytes": 0, "quota_scope": "general"}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    result = await agent_files.get_workspace_quota(request, project_id=None, user=user)

    assert result["used_bytes"] == 42
    assert result["quota_bytes"] == 0
    assert result["metered"] is False
    assert result["quota_scope"] == "general"


@pytest.mark.asyncio
async def test_directory_and_quota_share_one_authorized_scope_and_load_concurrently(monkeypatch):
    user = SimpleNamespace(id="user-a")
    scope = agent_files.WorkspaceScope("user-a", None, None, "/home/user/workspace/.folders/owned")
    authorized = []
    listing_started = asyncio.Event()
    storage_started = asyncio.Event()

    def authorize(owner, project_id, *, chat_id, folder_id):
        authorized.append((owner.id, project_id, chat_id, folder_id))
        return scope

    async def proxy_json(request, owner, path):
        assert owner is user
        if path == "files/list":
            assert request.query_params["directory"] == f"{scope.root}/reports"
            listing_started.set()
            await asyncio.wait_for(storage_started.wait(), 1)
            return {"entries": [{"name": "report.pdf", "type": "file", "size": 42}]}, 200
        assert path == "workspace/storage"
        assert request.query_params["root"] == scope.root
        storage_started.set()
        await asyncio.wait_for(listing_started.wait(), 1)
        return {"quota_bytes": 1000, "quota_used_bytes": 42, "trash": []}, 200

    monkeypatch.setattr(agent_files, "_workspace_scope", authorize)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files, "_stored_file_sources", lambda *_args: {})
    result = await agent_files.list_workspace_files(
        _request("GET"), path="reports", project_id=None, folder_id="owned", user=user,
        include_storage=True,
    )
    assert authorized == [("user-a", None, None, "owned")]
    assert result["entries"][0]["path"] == "reports/report.pdf"
    assert result["storage"]["available_bytes"] == 958


@pytest.mark.asyncio
async def test_download_only_reads_the_authorized_file(monkeypatch):
    user = SimpleNamespace(id="user-a")
    scope = agent_files._workspace_scope(user, None)

    async def proxy(request, owner, path):
        assert owner is user
        assert request.method == "GET"
        assert path == "files/download"
        assert request.query_params["path"] == f"{scope.root}/report.pdf"
        assert request.query_params["root"] == scope.root
        return Response(b"original-file")

    async def unexpected_write(*args, **kwargs):
        pytest.fail("Downloading a file must not create directories")

    monkeypatch.setattr(agent_files, "_proxy", proxy)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", unexpected_write)
    response = await agent_files.download_workspace_file(
        _request("GET"), path="report.pdf", project_id=None, user=user, trash_id=None,
    )
    assert response.body == b"original-file"
    assert response.headers["content-disposition"] == "attachment; filename*=UTF-8''report.pdf"


@pytest.mark.asyncio
async def test_file_library_lists_files_without_creating_chat_directories(monkeypatch):
    user = SimpleNamespace(id="user-a")
    general = agent_workspace.general_workspace_path(user.id)
    chats_root = f"{agent_workspace.AGENT_WORKSPACE_ROOT}/{agent_workspace.AGENT_CONVERSATION_WORKSPACE_DIRECTORY}"
    root = f"{chats_root}/owned"
    calls = []

    def sources(user_id):
        assert user_id == user.id
        return [{"file_id": "upload-a", "name": "image.png"}], {
            general: None, root: "chat-a", f"{chats_root}/absent": "chat-without-files",
        }

    async def proxy_json(request, owner, terminal_path):
        assert owner is user
        listings = {
            chats_root: [{"name": "owned", "type": "directory"}, {"name": "unrelated", "type": "directory"}],
            general: [{"name": "notes.txt", "type": "file", "size": 10}],
            root: [{"name": ".wangh", "type": "directory"}, {"name": ".wangh-runtime", "type": "directory"}, {"name": "report.pdf", "type": "file", "size": 20}],
        }
        if terminal_path == "files/list/batch":
            assert request.method == "POST"
            paths = (await request.json())["directories"]
            assert paths == [general, root]
            calls.extend(paths)
            return {"directories": {path: {"entries": listings[path]} for path in paths}}, 200
        assert request.method == "GET" and terminal_path == "files/list"
        directory = request.query_params["directory"]
        calls.append(directory)
        return {"entries": listings[directory]}, 200

    monkeypatch.setattr(agent_files, "_personal_file_sources", sources)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    result = await agent_files.list_personal_files(_request("GET"), user=user)
    assert {entry["name"] for entry in result["entries"]} == {"image.png", "notes.txt", "report.pdf"}
    assert next(entry for entry in result["entries"] if entry["name"] == "report.pdf")["chat_id"] == "chat-a"
    assert set(calls) == {general, root, chats_root}


@pytest.mark.asyncio
async def test_all_workspace_trash_lists_owned_sources_and_preserves_mutation_scope(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'trash.db'}")
    for model in (Chat, AgentWorkspace, AgentSession, Folder, Project):
        model.__table__.create(engine)

    @contextmanager
    def database(_db=None):
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(agent_files, "get_db", database)
    monkeypatch.setattr("open_webui.models.folders.get_db_context", database)
    monkeypatch.setattr("open_webui.models.projects.get_db_context", database)
    with database() as db:
        db.add_all([
            Folder(id="work", name="Work", user_id="owner", created_at=0, updated_at=0),
            Folder(id="nested", name="Nested", parent_id="work", user_id="owner", created_at=0, updated_at=0),
            Folder(id="foreign", name="Foreign", user_id="other", created_at=0, updated_at=0),
            Project(id=7, name="Legacy", slug="legacy", user_id="owner", created_at=0, updated_at=0),
            Project(id=8, name="Foreign", slug="foreign", user_id="other", created_at=0, updated_at=0),
            Chat(id="default-chat", user_id="owner"),
            Chat(id="filed-chat", user_id="owner", folder_id="work"),
            Chat(id="foreign-chat", user_id="other", folder_id="work"),
        ])
        db.commit()

    user = SimpleNamespace(id="owner")
    workspace = agent_workspace.AGENT_WORKSPACE_ROOT
    work = f"{workspace}/.folders/work"
    chat = lambda owner, chat_id: agent_workspace.conversation_workspace_path(None, owner, chat_id)
    general = agent_workspace.general_workspace_path(user.id)
    legacy = agent_workspace.project_workspace_path(7)
    rows = {
        "general": f"{general}/same.md",
        "parent": f"{work}/same.md",
        "nested": f"{work}/Nested/same.md",
        "removed-child-folder": f"{work}/Nested",
        "legacy": f"{legacy}/same.md",
        "chat": f"{chat('owner', 'default-chat')}/same.md",
        "filed": f"{chat('owner', 'filed-chat')}/same.md",
        "other-folder": f"{workspace}/.folders/foreign/same.md",
        "other-project": f"{agent_workspace.project_workspace_path(8)}/same.md",
        "other-chat": f"{chat('other', 'foreign-chat')}/same.md",
    }
    rows.update({f"many-{number}": f"{work}/Nested/{number}.md" for number in range(120)})
    calls = []

    async def proxy(request, owner, endpoint):
        assert owner is user
        if endpoint == "workspace/storage":
            root = request.query_params["root"]
            calls.append(root)
            return {"trash": [
                {"trash_id": trash_id, "path": path.removeprefix(f"{root}/")}
                for trash_id, path in rows.items() if path.startswith(f"{root}/")
            ]}, 200
        body = await request.json()
        root = body["workspace_root"]
        targets = body.get("trash_ids") or [body["trash_id"]]
        if any(not rows[target].startswith(f"{root}/") for target in targets):
            raise HTTPException(403)
        if endpoint == "files/trash/restore":
            return {"path": rows.pop(targets[0])}, 200
        assert endpoint == "files/trash/purge"
        for target in targets:
            rows.pop(target)
        return {"purged": len(targets)}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    result = await agent_files.list_personal_files(_request("GET"), trash=True, all_workspaces=True, user=user)
    entries = {entry["trash_id"]: entry for entry in result["entries"]}
    assert len(result["entries"]) == len(entries) == 127
    assert not any(entry.startswith("other-") for entry in entries)
    assert entries["nested"] == {"trash_id": "nested", "path": "same.md", "folder_id": "nested", "workspace_name": "Nested"}
    assert entries["removed-child-folder"]["folder_id"] == "work"
    assert entries["legacy"]["project_id"] == 7
    assert entries["chat"]["chat_id"] == "default-chat"
    assert entries["filed"]["source_chat_id"] == "filed-chat"
    assert entries["filed"]["folder_id"] == "work"
    assert entries["many-119"]["path"] == "119.md"
    assert len(set(calls)) == len(calls) == 4

    async def download(request, owner, endpoint):
        assert endpoint in ALLOWED_WORKSPACE_PATHS
        assert endpoint == "files/trash/download" and owner is user
        assert request.query_params["workspace_root"] == chat("owner", "filed-chat")
        assert request.query_params["trash_id"] == "a" * 32
        return Response(b"retained original")

    monkeypatch.setattr(agent_files, "_proxy", download)
    response = await agent_files.download_workspace_file(
        _request("GET"), path="same.md", project_id=None, folder_id="work",
        trash_id="a" * 32, source_chat_id="filed-chat", user=user,
    )
    assert response.body == b"retained original"
    restored = await agent_files.restore_workspace_entry(
        _request("POST", {"trash_id": "nested"}), project_id=None, folder_id="nested", user=user,
    )
    assert restored["path"] == "same.md"
    with pytest.raises(HTTPException) as denied:
        await agent_files.purge_deleted_workspace_entries(
            _request("POST", {"trash_ids": ["other-folder"]}), project_id=None, folder_id="nested", user=user,
        )
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as foreign_folder:
        await agent_files.purge_deleted_workspace_entries(
            _request("POST", {"trash_ids": ["other-folder"]}), project_id=None, folder_id="foreign", user=user,
        )
    assert foreign_folder.value.status_code == 404
    await agent_files.purge_deleted_workspace_entries(
        _request("POST", {"trash_ids": ["filed"], "source_chat_id": "filed-chat"}), project_id=None, folder_id="work", user=user,
    )
    assert "filed" not in rows
    assert {"parent", "other-folder", "other-project", "other-chat"} <= rows.keys()


@pytest.mark.asyncio
async def test_overview_skips_absent_history_and_counts_nested_roots_once(monkeypatch):
    user = SimpleNamespace(id="owner")
    general = agent_workspace.general_workspace_path(user.id)
    chat = agent_workspace.conversation_workspace_path(None, user.id, "present")
    absent = agent_workspace.conversation_workspace_path(None, user.id, "absent")
    folder = f"{agent_workspace.AGENT_WORKSPACE_ROOT}/.folders/work"
    monkeypatch.setattr(agent_files, "_overview_sources", lambda _: (
        [{"key": "folder:work", "root": folder, "name": "Work"}], [general, chat, absent], {"stored_bytes": 17},
    ))

    async def present(*_args):
        return {chat}

    async def proxy(request, _user, path):
        assert path == "workspace/storage/batch"
        assert (await request.json())["roots"] == [general, chat, folder]
        return {"scopes": {
            general: {"used_bytes": 10, "deleted_bytes": 0},
            chat: {"used_bytes": 20, "deleted_bytes": 5},
            folder: {"used_bytes": 30, "deleted_bytes": 0},
        }, "quota_used_bytes": 30, "quota_bytes": 100, "available_bytes": 70}, 200

    monkeypatch.setattr(agent_files, "_existing_chat_roots", present)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    monkeypatch.setattr(agent_files, "workspace_writing_bytes", lambda _: 11)
    result = await agent_files.workspace_overview(_request("GET"), user)
    assert result["personal_bytes"] == 47
    assert result["personal_deleted_bytes"] == 5
    assert result["workspaces"] == [{"key": "folder:work", "name": "Work", "used_bytes": 30, "deleted_bytes": 0}]
    assert result["quota_used_bytes"] == 41
    assert result["available_bytes"] == 59


@pytest.mark.asyncio
async def test_absent_library_directory_is_empty_but_access_errors_surface(monkeypatch):
    user = SimpleNamespace(id="user-a")
    scope = agent_files._workspace_scope(user, None)
    status = 404

    async def proxy_json(*args):
        raise HTTPException(status_code=status, detail="Unavailable")

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    assert (await agent_files._list(_request("GET"), user, ".", scope))["entries"] == []
    status = 403
    with pytest.raises(HTTPException) as error:
        await agent_files._list(_request("GET"), user, ".", scope)
    assert error.value.status_code == 403


def test_file_only_message_becomes_harness_workspace_input():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "",
                    "files": [
                        {
                            "type": "workspace_file",
                            "path": "uploads/report.pdf",
                            "status": "ready",
                        }
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.text == ""
    assert prompt.files == ("uploads/report.pdf",)
    assert prompt.content() == [
        {"type": "text", "text": "Workspace file: uploads/report.pdf"}
    ]


def test_harness_ignores_legacy_openwebui_file_attachments():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "Use only the Harness workspace",
                    "files": [
                        {
                            "type": "file",
                            "id": "legacy-openwebui-file",
                            "url": "legacy-openwebui-file",
                        }
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.text == "Use only the Harness workspace"
    assert prompt.files == ()


def test_harness_preserves_only_relative_workspace_paths():
    prompt = harness_runtime.extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "Read these files",
                    "files": [
                        {"type": "workspace_file", "path": "notes/plan.txt"},
                        {
                            "type": "workspace_file",
                            "path": "/home/user/workspace/secret",
                        },
                        {"type": "workspace_file", "path": "notes/../secret"},
                    ],
                }
            ]
        },
        {},
    )

    assert prompt.files == ("notes/plan.txt",)


def test_file_only_legacy_attachment_is_not_harness_input():
    with pytest.raises(harness_runtime.HarnessRuntimeError):
        harness_runtime.extract_harness_prompt(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": "",
                        "files": [{"type": "file", "id": "legacy-openwebui-file"}],
                    }
                ]
            },
            {},
        )


def test_workspace_api_maps_terminal_paths_to_browser_paths():
    scope = agent_files.WorkspaceScope(
        "user-a", 7, None, agent_workspace.project_workspace_path(7)
    )
    assert scope.relative_path(scope.root) == "."
    assert (
        scope.relative_path(f"{scope.root}/reports/result.txt") == "reports/result.txt"
    )

    entry = agent_files._entry(
        ".", {"name": "uploads", "type": "directory", "modified": 123}
    )
    assert entry == {
        "type": "directory",
        "path": "uploads",
        "name": "uploads",
        "size": None,
        "content_type": None,
        "status": "ready",
        "modified": 123,
    }

    nested = agent_files._entry(
        "uploads", {"name": "report.pdf", "type": "file", "size": 42}
    )
    assert nested["path"] == "uploads/report.pdf"
    assert nested["type"] == "workspace_file"
    assert nested["size"] == 42


def test_project_terminal_paths_and_ledger_namespaces_are_isolated():
    first = agent_files.WorkspaceScope(
        "user-a", 101, None, agent_workspace.project_workspace_path(101)
    )
    second = agent_files.WorkspaceScope(
        "user-a", 202, None, agent_workspace.project_workspace_path(202)
    )
    assert first.root != second.root
    assert first.terminal_path("src/main.py") == (
        "/home/user/workspace/.projects/101/src/main.py"
    )
    assert second.terminal_path("src/main.py") == (
        "/home/user/workspace/.projects/202/src/main.py"
    )
    assert first.storage_id == f"{agent_files.workspace_key('user-a')}:project:101"
    assert second.storage_id == f"{agent_files.workspace_key('user-a')}:project:202"


def test_general_terminal_paths_are_user_isolated():
    first = agent_files.WorkspaceScope(
        "user-a", None, None, agent_workspace.general_workspace_path("user-a")
    )
    second = agent_files.WorkspaceScope(
        "user-b", None, None, agent_workspace.general_workspace_path("user-b")
    )
    assert first.root != second.root
    assert first.terminal_path("src/main.py") == f"{first.root}/src/main.py"
    assert (
        first.relative_path(f"{first.root}/reports/result.txt") == "reports/result.txt"
    )
    assert (
        second.relative_path(f"{second.root}/reports/result.txt")
        == "reports/result.txt"
    )


def test_storage_resolves_owned_sidebar_directories_and_project_subfolders(monkeypatch):
    user = SimpleNamespace(id="user-a")
    folders = [
        SimpleNamespace(id="folder-a", name="Notes", parent_id=None, meta={}),
        SimpleNamespace(id="folder-b", name="Source", parent_id=None, meta={
            "workspace_project_id": 7,
            "workspace_root": "/home/user/workspace/.projects/7/src",
        }),
    ]
    monkeypatch.setattr(agent_files.Folders, "get_folders_by_user_id", lambda owner: folders if owner == user.id else [])
    monkeypatch.setattr(agent_files.Projects, "get_project_by_id", lambda project_id, owner: SimpleNamespace(id=project_id))
    @contextmanager
    def empty_membership():
        query = MagicMock()
        query.outerjoin.return_value = query
        query.filter.return_value = query
        query.order_by.return_value = query
        query.all.return_value = []
        yield SimpleNamespace(query=lambda *_args: query)
    monkeypatch.setattr(agent_files, "get_db", empty_membership)
    scope = agent_files._workspace_scope(user, None, folder_id="folder-a")
    assert scope.root == "/home/user/workspace/.folders/folder-a"
    assert scope.metered is True
    nested = agent_files._workspace_scope(user, None, folder_id="folder-b")
    assert nested.terminal_path("main.py") == "/home/user/workspace/.projects/7/src/main.py"
    assert nested.ledger_path("main.py") == "src/main.py"
    with pytest.raises(HTTPException) as denied:
        agent_files._workspace_scope(SimpleNamespace(id="user-b"), None, folder_id="folder-a")
    assert denied.value.status_code == 404
    with pytest.raises(HTTPException) as ambiguous:
        agent_files._workspace_scope(user, 7, folder_id="folder-a")
    assert ambiguous.value.status_code == 400


@pytest.mark.asyncio
async def test_general_upload_is_not_recorded_in_storage_ledger(monkeypatch):
    user = SimpleNamespace(id="user-a")
    root = agent_workspace.general_workspace_path("user-a")

    async def ensure_workspace_root(*_args):
        return None

    async def proxy_json(_request, _user, terminal_path):
        assert terminal_path == "files/upload"
        return {"path": f"{root}/notes.txt", "size": 12}, 201

    def should_not_record(**_kwargs):
        raise AssertionError("general workspace must not use StorageLedger")

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files.StorageLedger, "record_file", should_not_record)

    result = await agent_files.upload_workspace_file(
        _request("POST"), directory=".", project_id=None, user=user
    )

    assert result["path"] == "notes.txt"
    assert result["metered"] is False


@pytest.mark.asyncio
async def test_scoped_upload_routes_to_the_bound_dsh_session(monkeypatch):
    user = SimpleNamespace(id="user-a")
    root = agent_workspace.conversation_workspace_path(None, user.id, "chat-a")
    scope = agent_files.WorkspaceScope(user.id, None, None, root)
    calls = []

    async def ensure_workspace_root(request, _user, _scope, *, session_id=None):
        calls.append(("ensure", session_id, request.headers.get("x-session-id")))

    async def proxy_json(proxied, _user, terminal_path):
        calls.append((terminal_path, proxied.headers.get("x-session-id")))
        return {"path": f"{root}/notes.txt", "size": 12}, 201

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)

    result = await agent_files.upload_to_workspace(
        _request("POST"),
        user,
        ".",
        scope,
        session_id="dsh-a",
    )

    assert result["path"] == "notes.txt"
    assert calls == [("ensure", "dsh-a", None), ("files/upload", "dsh-a")]


@pytest.mark.asyncio
async def test_folder_upload_keeps_relative_directory_inside_the_bound_workspace(monkeypatch):
    user = SimpleNamespace(id="user-a")
    root = agent_workspace.conversation_workspace_path(None, user.id, "chat-a")
    scope = agent_files.WorkspaceScope(user.id, None, None, root)
    calls = []

    async def proxy_json(proxied, _user, terminal_path):
        calls.append(proxied.query_params.get("directory"))
        return {"path": f"{root}/papers/2027/ICRA.pdf", "size": 12}, 201

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files.Folders, "register_workspace_directories", lambda *_args: True)
    result = await agent_files.upload_workspace_file(
        _request("POST"), directory=".", relative_path="papers/2027/ICRA.pdf",
        project_id=None, user=user, chat_id="chat-a",
    )

    assert calls == [f"{root}/papers/2027"]
    assert result["path"] == "papers/2027/ICRA.pdf"


@pytest.mark.asyncio
async def test_folder_upload_rejects_traversal_before_forwarding(monkeypatch):
    upload = AsyncMock()
    monkeypatch.setattr(agent_files, "upload_to_workspace", upload)
    scope = agent_files.WorkspaceScope("user-a", None, None, "/home/user/workspace/.wangh/chats/chat-a")
    monkeypatch.setattr(agent_files, "_workspace_scope", lambda *_args, **_kwargs: scope)
    with pytest.raises(HTTPException) as error:
        await agent_files.upload_workspace_file(
            _request("POST"), directory=".", relative_path="../outside/file.pdf",
            project_id=None, user=SimpleNamespace(id="user-a"), chat_id="chat-a",
        )
    assert error.value.status_code == 400
    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_general_root_is_created_with_one_terminal_call(monkeypatch):
    user = SimpleNamespace(id="user-a")
    calls = []
    agent_files._workspace_roots_ready.clear()

    async def proxy_json(proxied, _user, terminal_path):
        body = await proxied.body() if proxied.method == "POST" else b""
        calls.append(
            (
                proxied.method,
                terminal_path,
                proxied.query_params.get("directory"),
                body,
            )
        )
        return {}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    scope = agent_files._workspace_scope(user, None)
    await agent_files._ensure_workspace_root(_request("GET"), user, scope)

    root = agent_workspace.general_workspace_path("user-a")
    assert calls == [
        ("POST", "files/mkdir", None, json.dumps({"path": root}).encode("utf-8")),
    ]


@pytest.mark.asyncio
async def test_project_access_is_owner_scoped_before_terminal(monkeypatch):
    calls = []

    def lookup(project_id, user_id):
        calls.append(("project", project_id, user_id))
        return None

    async def terminal_should_not_be_touched(*_args):
        calls.append(("terminal",))
        raise AssertionError("a foreign project must be rejected before Terminal")

    monkeypatch.setattr(agent_files.Projects, "get_project_by_id", lookup)
    monkeypatch.setattr(agent_files, "_proxy_json", terminal_should_not_be_touched)

    with pytest.raises(HTTPException) as error:
        await agent_files.list_workspace_files(
            _request("GET"),
            path=".",
            project_id=101,
            user=SimpleNamespace(id="user-b"),
        )

    assert error.value.status_code == 404
    assert calls == [("project", 101, "user-b")]


@pytest.mark.asyncio
async def test_project_upload_defaults_to_private_attachments_directory(monkeypatch):
    user = SimpleNamespace(id="user-a")
    project = SimpleNamespace(quota_bytes=512)
    calls = []
    ledger_record = {}

    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, user_id: (
            project if project_id == 7 and user_id == user.id else None
        ),
    )

    async def ensure_workspace_root(_request, _user, scope):
        calls.append(("ensure", scope.project_id))

    async def proxy_json(proxied, _user, terminal_path):
        calls.append(("proxy", terminal_path, proxied.query_params.get("directory")))
        return {
            "path": "/home/user/workspace/.projects/7/.attachments/report.pdf",
            "size": 12,
        }, 201

    def record_file(**kwargs):
        ledger_record.update(kwargs)
        return object()

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files.StorageLedger, "record_file", record_file)

    default_directory = (
        inspect.signature(agent_files.upload_workspace_file)
        .parameters["directory"]
        .default.default
    )
    assert default_directory == agent_files.DEFAULT_UPLOAD_DIRECTORY == ".attachments"

    result = await agent_files.upload_workspace_file(
        _request("POST"),
        directory=default_directory,
        project_id=7,
        user=user,
    )

    assert calls == [
        (
            "ensure",
            7,
        ),
        (
            "proxy",
            "files/upload",
            "/home/user/workspace/.projects/7/.attachments",
        ),
    ]
    assert result["path"] == ".attachments/report.pdf"
    assert ledger_record["workspace_id"] == (
        f"{agent_files.workspace_key('user-a')}:project:7"
    )
    assert ledger_record["path"] == ".attachments/report.pdf"
    assert "quota_bytes" not in ledger_record


@pytest.mark.asyncio
async def test_project_storage_uses_the_executors_shared_quota_and_actual_bytes(monkeypatch):
    project = SimpleNamespace(quota_bytes=256)
    user = SimpleNamespace(id="user-a")
    observed = []

    monkeypatch.setattr(
        agent_files.Projects, "get_project_by_id", lambda *_args: project
    )

    async def proxy_json(request, owner, path):
        observed.append((owner.id, path, request.query_params["root"]))
        return {"used_bytes": 128, "quota_bytes": 1024, "quota_used_bytes": 800,
                "quota_scope": "projects", "hard_limit": True}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)

    monkeypatch.setattr(agent_files, "workspace_writing_bytes", lambda _: 33)
    result = await agent_files.get_workspace_quota(
        _request("GET"), project_id=7, user=user
    )
    assert result["quota_bytes"] == 1024
    assert result["used_bytes"] == 128
    assert result["quota_used_bytes"] == 833
    assert result["available_bytes"] == 191
    assert result["workspace_id"] == (
        f"{agent_files.workspace_key('user-a')}:project:7"
    )
    assert observed == [(user.id, "workspace/storage", "/home/user/workspace/.projects/7")]


@pytest.mark.asyncio
async def test_soft_delete_moves_to_terminal_trash_before_marking_ledger(monkeypatch):
    calls = []
    ledger = []

    async def proxy_json(request, user, terminal_path):
        calls.append((request.method, terminal_path, await request.json()))
        return {
            "path": "/home/user/workspace/.projects/7/notes.txt",
            "type": "file",
            "trash_id": calls[-1][2]["trash_id"],
        }, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files, "_agent_terminal_id", lambda *_args: "terminal")

    async def ensure_workspace_root(*_args):
        return None

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, _user_id: (
            SimpleNamespace(quota_bytes=1024) if project_id == 7 else None
        ),
    )
    monkeypatch.setattr(
        agent_files.StorageLedger,
        "mark_deleted",
        lambda **kwargs: ledger.append(kwargs) or object(),
    )
    user = type("User", (), {"id": "user-1"})()

    result = await agent_files.delete_workspace_entry(
        _request(), path="notes.txt", project_id=7, purge=False, user=user
    )

    assert calls[0][0:2] == ("POST", "files/trash")
    assert calls[0][2]["path"] == "/home/user/workspace/.projects/7/notes.txt"
    assert len(calls[0][2]["trash_id"]) == 32
    assert ledger[0]["metadata"]["trash_id"] == calls[0][2]["trash_id"]
    assert result["storage_status"] == "deleted"


@pytest.mark.asyncio
async def test_empty_trash_purges_physical_bytes_before_ledger(monkeypatch):
    order = []

    async def proxy_json(request, _user, terminal_path):
        order.append(("physical", terminal_path, await request.json()))
        return {"purged": 2}, 200

    def purge_deleted(**_kwargs):
        order.append(("ledger",))
        return 3

    monkeypatch.setattr(agent_files, "_proxy_json", proxy_json)
    monkeypatch.setattr(agent_files, "_agent_terminal_id", lambda *_args: "terminal")

    async def ensure_workspace_root(*_args):
        return None

    monkeypatch.setattr(agent_files, "_ensure_workspace_root", ensure_workspace_root)
    monkeypatch.setattr(
        agent_files.Projects,
        "get_project_by_id",
        lambda project_id, _user_id: (
            SimpleNamespace(quota_bytes=1024) if project_id == 7 else None
        ),
    )
    monkeypatch.setattr(agent_files.StorageLedger, "purge_deleted", purge_deleted)
    user = type("User", (), {"id": "user-1"})()

    result = await agent_files.purge_deleted_workspace_entries(
        _request("POST"), project_id=7, user=user
    )

    assert order == [
        ("physical", "files/trash/purge", {"workspace_root": "/home/user/workspace/.projects/7"}),
        ("ledger",),
    ]
    assert result == {"status": True, "purged": 3, "physical_entries": 2}


@pytest.mark.asyncio
async def test_selected_trash_deletion_keeps_ids_and_owner_scope(monkeypatch):
    user = SimpleNamespace(id="owner")
    calls = []

    async def proxy(request, owner, path):
        assert owner is user
        calls.append((path, await request.json()))
        return {"purged": 1}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    result = await agent_files.purge_deleted_workspace_entries(
        _request("POST", {"trash_ids": ["a" * 32]}), project_id=None, user=user,
    )
    assert result["physical_entries"] == 1
    assert calls == [("files/trash/purge", {
        "workspace_root": agent_workspace.general_workspace_path("owner"), "trash_ids": ["a" * 32],
    })]
    with pytest.raises(HTTPException) as error:
        await agent_files.purge_deleted_workspace_entries(
            _request("POST", {"trash_ids": []}), project_id=None, user=user,
        )
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_directory_listing_survives_optional_storage_failure(monkeypatch):
    scope = agent_files.WorkspaceScope('owner', None, None, '/home/user/workspace/.folders/owned')
    monkeypatch.setattr(agent_files, '_list', AsyncMock(return_value={'entries': [
        {'path': 'notes.md', 'name': 'notes.md', 'type': 'file', 'size': 12},
        {'path': 'reports', 'name': 'reports', 'type': 'directory'},
    ]}))
    monkeypatch.setattr(agent_files, '_stored_file_sources', lambda *_: {})
    monkeypatch.setattr(agent_files, '_storage', AsyncMock(side_effect=HTTPException(500, 'statistics unavailable')))
    result = await agent_files.list_workspace_directory(_request('GET'), SimpleNamespace(id='owner'), '.', scope, include_storage=True)
    assert [entry['name'] for entry in result['entries']] == ['notes.md', 'reports']
    assert result['storage'] is None
    assert result['entries'][0]['size'] == 12


@pytest.mark.asyncio
async def test_optional_listing_statistics_preserve_authorization_errors():
    with pytest.raises(HTTPException) as error:
        await agent_files._listing_storage(AsyncMock(side_effect=HTTPException(403, 'denied'))())
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_personal_files_survive_directory_size_failure(monkeypatch):
    root = agent_workspace.general_workspace_path('owner')
    monkeypatch.setattr(agent_files, '_personal_file_sources', lambda *_: ([], {root: None}))
    monkeypatch.setattr(agent_files, '_existing_chat_roots', AsyncMock(return_value=set()))
    monkeypatch.setattr(agent_files, '_list_many', AsyncMock(side_effect=[{root: {'entries': [
        {'path': 'notes', 'name': 'notes', 'type': 'directory'},
    ]}}, {}]))
    monkeypatch.setattr(agent_files, '_proxy_json', AsyncMock(side_effect=HTTPException(500, 'statistics unavailable')))
    result = await agent_files.list_personal_files(_request('GET'), user=SimpleNamespace(id='owner'))
    assert result['entries'] == [{'path': 'notes', 'name': 'notes', 'type': 'directory', 'size': None, 'chat_id': None}]
