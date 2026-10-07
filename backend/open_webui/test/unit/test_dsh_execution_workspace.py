from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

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
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(side_effect=AssertionError("already prepared")))
    original = context("folder", {"workspace_folder_id": "folder", "workspace_imported_root": FOLDER})
    assert await dsh_web._prepare_execution_workspace(SimpleNamespace(), SimpleNamespace(id="owner"), original) == FOLDER
    terminal = await dsh_web._terminal_execution_context(SimpleNamespace(id="owner"), original)
    assert terminal.workspace_root == FOLDER
    assert terminal.harness_session_id == original.harness_session_id == "native"
    assert terminal.session.context_state["workspace_root"] == original.workspace_root == NATIVE


@pytest.mark.asyncio
@pytest.mark.parametrize("supported", [False, True])
async def test_import_marker_is_saved_only_after_supported_import(monkeypatch, supported):
    scope = agent_files.WorkspaceScope("owner", None, None, FOLDER, "folder", (
        agent_files.WorkspaceFileSource("chat", "Chat", NATIVE),
    ))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    imported = AsyncMock(return_value={"supported": supported, "root": FOLDER})
    marked = Mock(return_value=SimpleNamespace(context_state={"workspace_imported_root": FOLDER}))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    assert await dsh_web._prepare_execution_workspace(request, owner, original) == (FOLDER if supported else NATIVE)
    imported.assert_awaited_once_with(request, owner, scope)
    assert marked.call_count == int(supported)
    assert original.session.context_state == ({"workspace_root": NATIVE, "workspace_folder_id": "folder",
        "workspace_imported_root": FOLDER} if supported else {"workspace_root": NATIVE})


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
    return agent_files.WorkspaceScope("owner", None, None, root, "folder", (
        agent_files.WorkspaceFileSource("chat", "Chat", NATIVE),
    ))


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
    marked = Mock(return_value=SimpleNamespace(context_state={"workspace_imported_root": FOLDER}))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    for name in ["first.md", "second.md", "third.md"]:
        resource = await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/" + name)
        assert resource.path == FOLDER + "/" + name
    assert imported.await_count == marked.call_count == 1
    assert original.workspace_root == NATIVE and original.harness_session_id == "native"


@pytest.mark.asyncio
async def test_current_folder_root_change_invalidates_retained_preparation_marker(monkeypatch):
    next_root = "/home/user/workspace/.folders/new-root"
    scope = shared_scope(next_root)
    imported = AsyncMock(return_value={"supported": True, "root": next_root})
    marked = Mock(return_value=SimpleNamespace(context_state={"workspace_imported_root": next_root}))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder", {"workspace_folder_id": "folder", "workspace_imported_root": FOLDER})
    resource = await dsh_web._resolved_folder_resource_path(SimpleNamespace(), original,
        SimpleNamespace(id="owner"), scope, next_root + "/file.md")
    assert resource.path == next_root + "/file.md"
    assert original.session.context_state["workspace_imported_root"] == next_root
    imported.assert_awaited_once()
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
@pytest.mark.parametrize("failure", ["cancelled", "unsupported", "quota"])
async def test_failed_or_cancelled_lazy_preparation_does_not_cache_success_and_can_retry(monkeypatch, failure):
    import asyncio

    scope = shared_scope()
    first = {"supported": False} if failure == "unsupported" else (
        asyncio.CancelledError() if failure == "cancelled" else HTTPException(413, "quota"))
    imported = AsyncMock(side_effect=[first, {"supported": True, "root": FOLDER}])
    marked = Mock(return_value=SimpleNamespace(context_state={"workspace_imported_root": FOLDER}))
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=scope))
    original = context("folder")
    request, owner = SimpleNamespace(), SimpleNamespace(id="owner")
    with pytest.raises(asyncio.CancelledError if failure == "cancelled" else HTTPException):
        await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/file.md")
    assert original.session.context_state == {"workspace_root": NATIVE}
    marked.assert_not_called()
    resource = await dsh_web._resolved_folder_resource_path(request, original, owner, scope, FOLDER + "/file.md")
    assert resource.path == FOLDER + "/file.md" and imported.await_count == 2
    assert original.session.context_state["workspace_imported_root"] == FOLDER


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["membership", "root", "receipt"])
async def test_changed_scope_or_missing_mark_does_not_cache_a_successful_import(monkeypatch, changed):
    scope = shared_scope()
    imported = AsyncMock(return_value={"supported": True, "root": FOLDER})
    marked = Mock(return_value=None if changed == "membership" else SimpleNamespace(context_state={
        "workspace_imported_root": "/home/user/workspace/.folders/changed" if changed == "receipt" else FOLDER}))
    current = shared_scope("/home/user/workspace/.folders/changed") if changed == "root" else scope
    monkeypatch.setattr(agent_files, "ensure_shared_folder_workspace", imported)
    monkeypatch.setattr(dsh_web.Agents, "mark_workspace_imported", marked)
    current_scope = AsyncMock(return_value=current)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", current_scope)
    original = context("folder")
    with pytest.raises(HTTPException) as conflict:
        await dsh_web._resolved_folder_resource_path(SimpleNamespace(), original,
            SimpleNamespace(id="owner"), scope, FOLDER + "/file.md")
    assert conflict.value.status_code == 409
    assert original.session.context_state == {"workspace_root": NATIVE}
    marked.return_value = SimpleNamespace(context_state={"workspace_imported_root": FOLDER})
    current_scope.return_value = scope
    resource = await dsh_web._resolved_folder_resource_path(SimpleNamespace(), original,
        SimpleNamespace(id="owner"), scope, FOLDER + "/file.md")
    assert resource.path == FOLDER + "/file.md" and imported.await_count == 2
