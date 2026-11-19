import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import agent_files, dsh_web


NATIVE = "/home/user/workspace/.wangh/chats/original"
FOLDER = "/home/user/workspace/.folders/folder"


def context(folder_id=None, state=None):
    return dsh_web.DshChatContext("chat", SimpleNamespace(folder_id=folder_id),
        SimpleNamespace(id="session", user_id="owner", chat_id="chat", harness_session_id="native",
            context_state={"workspace_root": NATIVE, **(state or {})}))


@pytest.mark.asyncio
async def test_unbound_prepare_does_not_query_members_or_touch_files(monkeypatch):
    scope = AsyncMock(side_effect=AssertionError("unbound chats have no folder inventory"))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", scope)
    original = context()
    assert await dsh_web._prepare_execution_workspace(SimpleNamespace(), SimpleNamespace(id="owner"), original) == NATIVE
    assert original.workspace_root == NATIVE
    scope.assert_not_awaited()


@pytest.mark.asyncio
async def test_prepared_binding_skips_directory_rescan_and_preserves_native_identity(monkeypatch):
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=shared_scope()))
    original = context("folder", {"workspace_folder_id": "folder", "workspace_imported_root": FOLDER})
    assert await dsh_web._prepare_execution_workspace(SimpleNamespace(), SimpleNamespace(id="owner"), original) == FOLDER
    terminal = await dsh_web._terminal_execution_context(SimpleNamespace(id="owner"), original)
    assert terminal.workspace_root == FOLDER
    assert terminal.harness_session_id == original.harness_session_id == "native"
    assert terminal.session.context_state["workspace_root"] == original.workspace_root == NATIVE


@pytest.mark.asyncio
async def test_folder_prepare_uses_shared_root_without_import_marker(monkeypatch):
    scope = agent_files.WorkspaceScope("owner", None, None, FOLDER, "folder", history_roots=(NATIVE,))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    imported = AsyncMock(return_value={"supported": True, "root": FOLDER, "imports": []})
    marked = Mock(side_effect=AssertionError("new bindings must not be recorded as copied imports"))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    assert await dsh_web._prepare_execution_workspace(request, owner, original) == FOLDER
    imported.assert_awaited_once_with(request, owner, scope)
    marked.assert_not_called()
    assert original.session.context_state == {"workspace_root": NATIVE}


@pytest.mark.asyncio
async def test_move_out_allocates_private_execution_without_copying_shared_folder(monkeypatch):
    original = context(None, {"workspace_root": FOLDER, "workspace_folder_selected": True})
    make_root = AsyncMock()
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", make_root)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(side_effect=AssertionError("moved out")))
    owner = SimpleNamespace(id="owner")
    execution = await dsh_web._prepare_execution_workspace(SimpleNamespace(), owner, original)
    assert execution.startswith("/home/user/workspace/.wangh/chats/")
    assert execution != FOLDER
    assert original.workspace_root == FOLDER
    assert (await dsh_web._terminal_execution_context(owner, original)).workspace_root == execution
    make_root.assert_awaited_once()


def shared_scope(root=FOLDER):
    # The chat ran in its private NATIVE root before joining the folder.
    return agent_files.WorkspaceScope("owner", None, None, root, "folder", history_roots=(NATIVE,))


@pytest.mark.asyncio
@pytest.mark.parametrize("folder", [False, True])
@pytest.mark.parametrize("parent", ["", "/.folder-files/docs"])
async def test_folder_upload_resolves_selected_directory_before_adding_new_subdirectories(monkeypatch, folder, parent):
    owner = SimpleNamespace(id="owner")
    original = context("folder" if folder else None)
    selected = shared_scope() if folder else None
    if not folder and parent:
        parent = "/docs"
    query = {"directory": NATIVE + parent, "relative_path": "papers/nested/synthetic.pdf"}
    request = Request({"type": "http", "method": "POST", "path": "/workspace/upload",
        "headers": [], "query_string": urlencode(query).encode()})
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=original))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=selected))
    expected_root = FOLDER if folder else NATIVE
    expected_directory = "docs/papers/nested" if parent else "papers/nested"
    upload = AsyncMock(return_value={"path": expected_directory + "/synthetic.pdf", "size": 12})
    monkeypatch.setattr(dsh_web, "upload_to_workspace", upload)
    register = Mock(return_value=True)
    monkeypatch.setattr(dsh_web.Folders, "register_workspace_directories", register)

    result = await dsh_web._upload_dsh_workspace_file(request, owner, original)

    assert upload.await_args.args[2] == expected_directory
    assert register.call_args.args[1:3] == (expected_root, [expected_directory])
    assert upload.await_args.args[3].root == expected_root
    assert result["path"] == (".folder-files/" if folder else "") + expected_directory + "/synthetic.pdf"
    if folder:
        assert result["absolute_path"] == FOLDER + "/" + expected_directory + "/synthetic.pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize("relative", ["../elsewhere/file.pdf", "/outside/file.pdf", "p/../../file.pdf", "p//file.pdf", ".wangh/private/file.pdf"])
async def test_folder_upload_rejects_invalid_relative_paths_before_streaming(monkeypatch, relative):
    original = context("folder")
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=original))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=shared_scope()))
    upload = AsyncMock()
    monkeypatch.setattr(dsh_web, "upload_to_workspace", upload)
    request = Request({"type": "http", "method": "POST", "path": "/workspace/upload", "headers": [],
        "query_string": urlencode({"directory": NATIVE, "relative_path": relative}).encode()})
    with pytest.raises(HTTPException) as failure:
        await dsh_web._upload_dsh_workspace_file(request, SimpleNamespace(id="owner"), original)
    assert failure.value.status_code == 400
    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_moved_branch_lists_selected_folder_and_preserves_history_links(monkeypatch):
    private = "/home/user/workspace/.wangh/chats/branch"
    original = context("folder", {"workspace_private_root": private,
        "workspace_folder_selected": True, "workspace_folder_id": "folder"})
    scope = agent_files.WorkspaceScope("owner", None, None, FOLDER, "folder",
        history_roots=(NATIVE, private),
        moves=((private + "/notes.md", FOLDER + "/notes (2).md", FOLDER),))
    owner = SimpleNamespace(id="owner")
    listing = AsyncMock(return_value={"entries": [
        {"name": "notes (2).md", "path": "notes (2).md", "type": "file", "size": 12},
        {"name": "docs", "path": "docs", "type": "directory"},
    ]})
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=FOLDER))
    monkeypatch.setattr(dsh_web, "list_workspace_directory", listing)
    monkeypatch.setattr(agent_files, "resolve_imported_workspace_path",
        AsyncMock(side_effect=AssertionError("current folder needs no legacy import lookup")))
    monkeypatch.setattr(dsh_web, "_proxy_executor_host_rpc",
        AsyncMock(side_effect=AssertionError("must not list the vacated branch directory")))
    request = SimpleNamespace()
    response = await dsh_web._proxy_workspace_resource(request, owner, original, {
        "rpcId": "files", "method": "workspaceFiles.list", "payload": {"path": NATIVE},
    })
    result = json.loads(response.body)["result"]
    assert result["ok"] is True
    assert [entry["name"] for entry in result["value"]["entries"]] == ["notes (2).md", "docs"]
    listing.assert_awaited_once_with(request, owner, ".", scope)
    directory = dsh_web._folder_resource_path(original, owner, scope,
        NATIVE + "/" + result["value"]["entries"][1]["path"], list_root=True)
    assert directory.path == FOLDER + "/docs"
    history = dsh_web._folder_resource_path(original, owner, scope, NATIVE + "/notes.md")
    assert history.path == FOLDER + "/notes (2).md"
    frame = {"payload": {"args": {"path": NATIVE}}}
    watched = await dsh_web._scope_workspace_watch_frame(owner, original, frame)
    assert watched["payload"]["args"]["path"] == NATIVE + "/.folder-files"


def test_private_import_receipts_are_not_exposed_as_browsable_directories():
    original = context()
    entries, _ = dsh_web._workspace_directory_entries(original, NATIVE, [
        {"name": ".wangh", "type": "directory"},
        {"name": ".wangh-runtime", "type": "directory"},
        {"name": "docs", "type": "directory"},
        {"name": ".gitignore", "type": "file"},
    ])
    assert [entry["name"] for entry in entries] == ["docs", ".gitignore"]


@pytest.mark.asyncio
@pytest.mark.parametrize("materialized", [False, True])
async def test_persisted_draft_remote_refreshes_folder_metadata_without_changing_native_history(monkeypatch, materialized):
    draft_id = "draft-" + "b" * 32
    owner = SimpleNamespace(id="owner")
    second = "/home/user/workspace/.folders/second"
    retained = dsh_web.DshChatContext(draft_id, {"folder_id": "first"},
        SimpleNamespace(id="session", user_id=owner.id, chat_id=None, harness_session_id="native",
            context_state={"workspace_root": FOLDER, "workspace_folder_id": "first"}))
    current = SimpleNamespace(id="session", user_id=owner.id, chat_id=draft_id if materialized else None,
        harness_session_id="native", context_state={"workspace_root": FOLDER,
            "workspace_folder_selected": True, "workspace_imported_root": second,
            **({"workspace_folder_id": "second"} if not materialized else {})})
    lookup = Mock(return_value=None if materialized else current)
    location = Mock(return_value="second")
    monkeypatch.setattr(dsh_web, "_draft_contexts", {})
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lookup)
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_chat", Mock(return_value=current))
    monkeypatch.setattr(dsh_web.Chats, "get_chat_folder_id", location)
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", AsyncMock())
    monkeypatch.setattr(agent_files, "_workspace_roots_ready", set())
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=
        agent_files.WorkspaceScope(owner.id, None, None, second, "second")))
    assert await dsh_web._prepare_execution_workspace(SimpleNamespace(), owner, retained) == second
    assert (await dsh_web._terminal_execution_context(owner, retained)).workspace_root == second
    assert all(call.args == (draft_id, owner.id) for call in lookup.call_args_list)
    assert location.call_count == (2 if materialized else 0)
    current.context_state.pop("workspace_folder_id", None)
    current.context_state.pop("workspace_imported_root", None)
    location.return_value = None
    root = AsyncMock()
    monkeypatch.setattr(agent_files, "_ensure_workspace_root", root)
    private = await dsh_web._prepare_execution_workspace(SimpleNamespace(), owner, retained)
    assert private == dsh_web.conversation_workspace_path(None, owner.id, draft_id)
    assert (await dsh_web._terminal_execution_context(owner, retained)).workspace_root == private
    root.assert_awaited_once()
    assert retained.workspace_root == FOLDER and retained.harness_session_id == "native"
    assert retained.session.context_state == {"workspace_root": FOLDER, "workspace_folder_id": "first"}


@pytest.mark.asyncio
async def test_first_actual_file_prepares_once_and_reuses_marker_on_retained_context(monkeypatch):
    scope = shared_scope()
    imported = AsyncMock(return_value={"supported": True, "root": FOLDER})
    marked = Mock(side_effect=AssertionError("workspace root creation is not an import receipt"))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    for name in ["first.md", "second.md", "third.md"]:
        resource = await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/" + name)
        assert resource.path == FOLDER + "/" + name
    assert imported.await_count == 3
    marked.assert_not_called()
    assert original.workspace_root == NATIVE and original.harness_session_id == "native"


@pytest.mark.asyncio
async def test_current_folder_root_change_invalidates_retained_preparation_marker(monkeypatch):
    next_root = "/home/user/workspace/.folders/new-root"
    scope = shared_scope(next_root)
    imported = AsyncMock(return_value={"supported": True, "root": next_root})
    marked = Mock(side_effect=AssertionError("new workspace binding must not create an import receipt"))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder", {"workspace_folder_id": "folder", "workspace_imported_root": FOLDER})
    resource = await dsh_web._resolved_folder_resource_path(SimpleNamespace(), original,
        SimpleNamespace(id="owner"), scope, next_root + "/file.md")
    assert resource.path == next_root + "/file.md"
    assert original.session.context_state["workspace_imported_root"] == FOLDER
    imported.assert_awaited_once()
    assert (await dsh_web._terminal_execution_context(SimpleNamespace(id="owner"), original)).workspace_root == next_root
    assert original.workspace_root == NATIVE


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/etc/passwd", NATIVE + "/.wangh-runtime/cache", "/home/user/workspace/.folders/other/file.md"])
async def test_unauthorized_actual_file_path_does_not_prepare(monkeypatch, path):
    prepare = AsyncMock(side_effect=AssertionError("unauthorized reads cannot import files"))
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepare)
    assert await dsh_web._resolved_folder_resource_path(SimpleNamespace(), context("folder"),
        SimpleNamespace(id="owner"), shared_scope(), path) is None
    prepare.assert_not_called()


@pytest.mark.asyncio
async def test_folder_root_failure_is_reported_and_next_read_can_retry(monkeypatch):
    scope = shared_scope()
    prepare = AsyncMock(side_effect=[HTTPException(507, "Folder storage is full"),
        {"supported": True, "root": FOLDER, "imports": []}])
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", prepare)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    with pytest.raises(HTTPException) as failure:
        await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/file.md")
    assert failure.value.status_code == 507
    assert original.session.context_state == {"workspace_root": NATIVE}
    resource = await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/file.md")
    assert resource.path == FOLDER + "/file.md"
    assert prepare.await_count == 2
    assert "workspace_imported_root" not in original.session.context_state
