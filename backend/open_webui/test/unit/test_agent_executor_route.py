import asyncio
import hashlib
import hmac
import json
import os
import threading
import time
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from open_webui.routers import agent_files, agent_runtime, dsh_web
from open_webui.utils import agent_workspace
from open_webui.utils import dsh_file_attachments
from wangh.runtime import gateway


@pytest.fixture
def execution_scope(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    original = workspace / "original"
    shared = workspace / "folder"
    member = workspace / "member-old-root"
    foreign = workspace / "other-folder"
    for directory in (original, shared, member, foreign):
        directory.mkdir(parents=True)
        (directory / "notes.md").write_text(f"source:{directory.name}")
    run = SimpleNamespace(id="run-1", session_id="session-1", user_id="owner-1",
                          harness_session_id="harness-1", status="running", config={"cwd": str(original)})
    session = SimpleNamespace(chat_id="chat-1", harness_session_id="harness-1")
    user = SimpleNamespace(id="owner-1")
    # The chat ran in ``member`` before it joined this folder.
    folder = agent_files.WorkspaceScope(user.id, None, None, str(shared), "folder-1", history_roots=(str(member),))
    membership = Mock(return_value=folder)
    monkeypatch.setattr(agent_runtime, "AGENT_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setattr(agent_files, "AGENT_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setattr(agent_workspace, "AGENT_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("OPEN_TERMINAL_API_KEY", "scope-fixture-key")
    monkeypatch.setattr(agent_runtime, "verify_internal_runtime_token", lambda value: value == "trusted-runtime")
    monkeypatch.setattr(agent_runtime.Agents, "get_run", lambda _id: run)
    monkeypatch.setattr(agent_runtime.Agents, "get_session", lambda *_args, **_kwargs: session)
    monkeypatch.setattr(agent_runtime.Agents, "has_active_provider_jobs", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(agent_runtime.Users, "get_user_by_id", lambda _id: user)
    monkeypatch.setattr(agent_runtime, "connection_for_run", lambda *_args: {"config": {}})
    direct = AsyncMock(return_value=("http://executor.test", "scope-fixture-key"))
    monkeypatch.setattr(agent_runtime, "ensure_agent_runtime", direct)
    monkeypatch.setattr(agent_files, "shared_folder_workspace_scope", membership)
    validations = []

    async def real_directory(_request, _user, context, target):
        validations.append((target, context.terminal_context_id))
        claims = {"cwd": context.workspace_root, "sandbox_mode": "read-only"}
        path = gateway._executor_fs_operation(claims, {"action": "resolve", "path": target})["targetKey"]
        info = gateway._executor_fs_operation(claims, {"action": "stat", "target": path})["info"]
        if info is None or info["type"] != "directory":
            raise HTTPException(404, detail="Workspace directory not found")
        return path

    monkeypatch.setattr(dsh_web, "_resolve_workspace_directory", real_directory)
    request = SimpleNamespace()

    async def route(target=None, mode="workspace-write"):
        return await agent_runtime.resolve_executor_route(
            request, agent_runtime.ExecutorRouteForm(run_id=run.id, target_path=target, sandbox_mode=mode),
            authorization=None, x_agent_runtime_token="trusted-runtime",
        )

    def claims(value):
        return gateway._executor_claims({"authorization": f"Bearer {value['token']}"})

    return SimpleNamespace(workspace=workspace, original=original, shared=shared, member=member,
                           foreign=foreign, run=run, session=session, user=user, folder=folder,
                           membership=membership, validations=validations, direct=direct,
                           route=route, claims=claims, request=request)


@pytest.mark.parametrize("redis_error", [RedisConnectionError, RedisTimeoutError])
def test_executor_route_recovers_after_an_off_thread_config_read_fails(execution_scope, monkeypatch, redis_error):
    scope = execution_scope
    request_thread = threading.get_ident()
    reads = []

    def connection(request, user, run):
        assert (request, user, run) == (scope.request, scope.user, scope.run)
        assert threading.get_ident() != request_thread
        reads.append(run.id)
        if len(reads) == 1:
            raise redis_error("config unavailable")
        return {"config": {}}

    monkeypatch.setattr(agent_runtime, "connection_for_run", connection)
    with pytest.raises(HTTPException) as result:
        asyncio.run(scope.route())
    assert result.value.status_code == 503
    scope.direct.assert_not_awaited()
    value = asyncio.run(scope.route())
    assert value["url"] == "http://executor.test"
    assert scope.claims(value)["cwd"] == str(scope.original)


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_owned_folder_route_uses_existing_token_for_real_files(execution_scope, mode):
    scope = execution_scope
    root = scope.shared
    path = root / "notes.md"
    value = asyncio.run(scope.route(str(path), mode))
    claims = scope.claims(value)
    assert value["cwd"] == claims["cwd"] == str(root)
    assert claims["sandbox_mode"] == mode
    assert "workspace_roots" not in claims
    assert scope.run.config["cwd"] == str(scope.original)
    assert value["expires_at"] == claims["exp"]
    assert scope.validations == [(str(root), "default")]
    scope.membership.assert_called_once_with(scope.user, scope.session.chat_id)
    resolved = gateway._executor_fs_operation(claims, {"action": "resolve", "path": str(path), "cwd": str(root)})
    assert gateway._executor_fs_operation(claims, {"action": "readText", "target": resolved["targetKey"]})["content"] == f"source:{root.name}"
    mutation = {"action": "editText", "target": resolved["targetKey"],
                "edit": {"oldString": "source", "newString": "shared"}}
    if mode == "read-only":
        with pytest.raises(HTTPException) as error:
            gateway._executor_fs_operation(claims, mutation)
        assert error.value.status_code == 403
        assert path.read_text() == f"source:{root.name}"
    else:
        gateway._executor_fs_operation(claims, mutation)
        assert path.read_text() == f"shared:{root.name}"


def test_history_routes_expose_only_approved_files_read_only(execution_scope):
    scope = execution_scope
    old = scope.member / "notes.md"
    other = scope.member / "other.md"
    other.write_text("unrelated history")
    value = asyncio.run(scope.route(str(old)))
    assert value["cwd"] == str(scope.original)
    assert "file_aliases" not in scope.claims(value)
    with pytest.raises(HTTPException) as denied:
        gateway._executor_fs_operation(scope.claims(value), {"action": "readText", "target": str(old)})
    assert denied.value.status_code == 403

    destination = scope.shared / "notes.md"
    scope.membership.return_value = replace(scope.folder, moves=((str(old), str(destination), str(scope.shared)),))
    value = asyncio.run(scope.route(str(old)))
    claims = scope.claims(value)
    assert value["cwd"] == str(scope.original)
    assert claims["file_aliases"] == {str(old): str(destination)}
    assert gateway._executor_fs_operation(claims, {"action": "resolve", "path": str(old)})["targetKey"] == str(old)
    assert gateway._executor_fs_operation(claims, {"action": "readText", "target": str(old)})["content"] == "source:folder"
    for action, target in (("writeText", old), ("readText", other), ("listDir", old.parent)):
        with pytest.raises(HTTPException) as denied:
            gateway._executor_fs_operation(claims, {"action": action, "target": str(target), "content": "forbidden"})
        assert denied.value.status_code == 403


@pytest.mark.parametrize("missing_folder", [False, True])
def test_unowned_or_unbound_targets_retain_original_authority(execution_scope, missing_folder):
    scope = execution_scope
    if missing_folder:
        scope.membership.return_value = None
    path = (scope.shared if missing_folder else scope.foreign) / "notes.md"
    value = asyncio.run(scope.route(str(path)))
    assert value["cwd"] == str(scope.original)
    assert scope.validations == []
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(scope.claims(value), {"action": "readText", "target": str(path)})
    assert error.value.status_code == 403


def test_workspace_context_does_not_start_or_authorize_executor(execution_scope, monkeypatch):
    scope = execution_scope
    scope.run.config = {"cwd": str(scope.shared), "native_cwd": str(scope.original)}
    scope.session.context_state = {"workspace_root": str(scope.original)}
    policy = AsyncMock(side_effect=AssertionError("context must not initialize Terminal"))
    monkeypatch.setattr(agent_runtime, "ensure_agent_runtime", policy)
    value = asyncio.run(agent_runtime.resolve_executor_route(
        scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, context_only=True),
        authorization=None, x_agent_runtime_token="trusted-runtime",
    ))
    assert value["cwd"] == str(scope.shared)
    assert value["native_cwd"] == str(scope.original)
    assert "url" not in value and "token" not in value
    policy.assert_not_awaited()
    scope.direct.assert_not_awaited()
    assert scope.validations == []


def _unpublished_edit(scope, monkeypatch):
    scope.session.id = scope.run.session_id
    scope.session.user_id = scope.run.user_id
    scope.session.current_run_id = scope.run.id
    scope.run.harness_session_id = "edited-child"
    scope.run.cancel_requested = False
    scope.run.lease_owner = "local:fixture"
    scope.run.lease_generation = 1
    scope.run.lease_expires_at = int(time.time() * 1000) + 60_000
    scope.run.config["harness_session"] = {"mode": "continue", "session_id": "edited-child"}
    payload = {"version": 1, "metadata": {
        "dsh_native": True, "dsh_edit_before_seq": 147,
        "harness_session_id": scope.session.harness_session_id,
    }}
    load = Mock(return_value=payload)
    monkeypatch.setattr(agent_runtime, "load_agent_run_payload", load)
    return payload, load


@pytest.mark.parametrize("context_only", [False, True])
def test_current_edit_child_can_resolve_before_source_history_is_published(execution_scope, monkeypatch, context_only):
    scope = execution_scope
    _payload, load = _unpublished_edit(scope, monkeypatch)
    value = asyncio.run(agent_runtime.resolve_executor_route(
        scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, context_only=context_only),
        authorization=None, x_agent_runtime_token="trusted-runtime",
    ))
    assert value["session_id"] == "edited-child"
    assert scope.session.harness_session_id == "harness-1"
    if not context_only:
        assert scope.claims(value)["session"] == "edited-child"
    load.assert_called_once_with(scope.run.id)


@pytest.mark.parametrize("change", [
    "ordinary", "foreign-source", "invalid-checkpoint", "boolean-checkpoint",
    "not-bound", "wrong-child", "superseded", "foreign-user", "wrong-session",
    "cancelled", "cancel-requested", "expired", "unleased", "no-generation", "missing-session",
])
def test_unpublished_edit_authority_rejects_stale_or_unrelated_bindings(execution_scope, monkeypatch, change):
    scope = execution_scope
    payload, _load = _unpublished_edit(scope, monkeypatch)
    if change == "ordinary": payload["metadata"].pop("dsh_edit_before_seq")
    elif change == "foreign-source": payload["metadata"]["harness_session_id"] = "other-source"
    elif change == "invalid-checkpoint": payload["metadata"]["dsh_edit_before_seq"] = -1
    elif change == "boolean-checkpoint": payload["metadata"]["dsh_edit_before_seq"] = True
    elif change == "not-bound": scope.run.config["harness_session"]["mode"] = "fork"
    elif change == "wrong-child": scope.run.config["harness_session"]["session_id"] = "other-child"
    elif change == "superseded": scope.session.current_run_id = "later-run"
    elif change == "foreign-user": scope.session.user_id = "other-user"
    elif change == "wrong-session": scope.session.id = "other-session"
    elif change == "cancelled": scope.run.status = "cancelled"
    elif change == "cancel-requested": scope.run.cancel_requested = True
    elif change == "expired": scope.run.lease_expires_at = int(time.time() * 1000) - 1
    elif change == "unleased": scope.run.lease_owner = None
    elif change == "no-generation": scope.run.lease_generation = 0
    elif change == "missing-session": monkeypatch.setattr(agent_runtime.Agents, "get_session", lambda *_a, **_k: None)
    with pytest.raises(HTTPException) as error:
        asyncio.run(agent_runtime.resolve_executor_route(
            scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, context_only=True),
            authorization=None, x_agent_runtime_token="trusted-runtime",
        ))
    assert error.value.status_code == 409
    scope.direct.assert_not_awaited()


def test_matching_session_route_keeps_the_payload_out_of_the_hot_path(execution_scope, monkeypatch):
    load = Mock(side_effect=AssertionError("ordinary executor route must not decrypt payload"))
    monkeypatch.setattr(agent_runtime, "load_agent_run_payload", load)
    asyncio.run(execution_scope.route())
    load.assert_not_called()


@pytest.mark.parametrize("extra", [{"persistent_terminal": True}, {"target_path": "/outside"}])
def test_workspace_context_cannot_request_capabilities(execution_scope, extra):
    scope = execution_scope
    with pytest.raises(HTTPException) as error:
        asyncio.run(agent_runtime.resolve_executor_route(
            scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, context_only=True, **extra),
            authorization=None, x_agent_runtime_token="trusted-runtime",
        ))
    assert error.value.status_code == 400
    scope.direct.assert_not_awaited()


def test_target_hint_cannot_supply_roots_or_replace_internal_authentication(execution_scope):
    scope = execution_scope
    for field in ("workspace_roots", "cwd", "user_id", "folder_id"):
        with pytest.raises(ValidationError):
            agent_runtime.ExecutorRouteForm(run_id=scope.run.id, **{field: str(scope.shared)})
    with pytest.raises(HTTPException) as error:
        asyncio.run(agent_runtime.resolve_executor_route(
            scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, target_path=str(scope.shared)),
            authorization="Bearer browser-token", x_agent_runtime_token=None,
        ))
    assert error.value.status_code == 401
    scope.membership.assert_not_called()


@pytest.mark.parametrize("root_name", ["original", "shared", "member"])
def test_attachment_path_mapping_uses_owned_receipts_and_current_workspace_membership(execution_scope, monkeypatch, root_name):
    scope = execution_scope
    ref = {"attachmentId": "sha256:" + "b" * 64, "name": "notes.md", "bytes": 5}
    root = getattr(scope, root_name)
    path = root / "notes (1).md"
    record = SimpleNamespace(meta={"data": {"destinations": {
        "workspace:" + str(root): {"path": path.name, "absolute_path": str(path)},
        "workspace:" + str(scope.foreign): {"path": "notes.md", "absolute_path": str(scope.foreign / "notes.md")},
    }}})
    lookup = Mock(return_value=[(record, ref)])
    monkeypatch.setattr(agent_runtime, "lookup_owned_native_attachment_refs", lookup)
    form = agent_runtime.ExecutorRouteForm(run_id=scope.run.id, attachment_refs=[ref])
    value = asyncio.run(agent_runtime.resolve_executor_route(
        scope.request, form, authorization=None, x_agent_runtime_token="trusted-runtime",
    ))
    assert value["attachment_paths"] == [{**ref, "path": str(path), "root": str(root)}]
    assert value["cwd"] == str(scope.original)
    lookup.assert_called_once_with(scope.user.id, [ref])
    assert scope.validations == []


def test_attachment_refs_do_not_grant_other_conversations_or_trust_inline_paths(execution_scope, monkeypatch):
    scope = execution_scope
    ref = {"attachmentId": "sha256:" + "b" * 64, "name": "notes.md", "bytes": 5}
    record = SimpleNamespace(meta={"data": {"destinations": {
        "workspace:" + str(scope.foreign): {"path": "notes.md", "absolute_path": str(scope.foreign / "notes.md")},
    }}})
    monkeypatch.setattr(agent_runtime, "lookup_owned_native_attachment_refs", lambda *_args: [(record, ref)])
    value = asyncio.run(agent_runtime.resolve_executor_route(
        scope.request, agent_runtime.ExecutorRouteForm(run_id=scope.run.id, attachment_refs=[ref]),
        authorization=None, x_agent_runtime_token="trusted-runtime",
    ))
    assert value["attachment_paths"] == []
    for changed in ({**ref, "path": str(scope.foreign)}, {**ref, "bytes": True}, {**ref, "name": "../notes.md"}):
        with pytest.raises(ValidationError):
            agent_runtime.ExecutorRouteForm(run_id=scope.run.id, attachment_refs=[changed])
    with pytest.raises(ValidationError):
        agent_runtime.ExecutorRouteForm(run_id=scope.run.id, attachment_refs=[ref] * 65)


def test_text_only_executor_routes_do_not_query_attachment_records(execution_scope, monkeypatch):
    scope = execution_scope
    lookup = Mock(side_effect=AssertionError("text-only requests must not load attachment records"))
    monkeypatch.setattr(agent_runtime, "lookup_owned_native_attachment_refs", lookup)
    value = asyncio.run(scope.route())
    assert "attachment_paths" not in value
    lookup.assert_not_called()


def test_root_and_file_symlink_escapes_are_denied(execution_scope):
    scope = execution_scope
    alias = scope.workspace / "owned-root-alias"
    alias.symlink_to(scope.foreign, target_is_directory=True)
    scope.membership.return_value = agent_files.WorkspaceScope(scope.user.id, None, None, str(alias), "folder-1")
    with pytest.raises(HTTPException) as error:
        asyncio.run(scope.route(str(alias / "notes.md")))
    assert error.value.status_code == 403
    scope.membership.return_value = scope.folder
    link = scope.shared / "escape.md"
    link.symlink_to(scope.foreign / "notes.md")
    value = asyncio.run(scope.route(str(link)))
    with pytest.raises(HTTPException) as error:
        gateway._executor_fs_operation(scope.claims(value), {"action": "resolve", "path": str(link)})
    assert error.value.status_code == 403


def test_folder_root_validation_retains_terminal_context_and_rejects_missing_roots(execution_scope):
    scope = execution_scope
    scope.run.config["terminal_context_id"] = "existing-context"
    value = asyncio.run(scope.route(str(scope.shared / "notes.md")))
    assert value["cwd"] == str(scope.shared)
    assert scope.validations == [(str(scope.shared), "existing-context")]

    missing = scope.workspace / "missing-owned-folder"
    scope.membership.return_value = agent_files.WorkspaceScope(scope.user.id, None, None, str(missing), "folder-1")
    with pytest.raises(HTTPException) as error:
        asyncio.run(scope.route(str(missing / "notes.md")))
    assert error.value.status_code == 404
    assert not missing.exists()
    assert scope.run.config["cwd"] == str(scope.original)


def test_folder_root_validation_rejects_redirected_ancestors(execution_scope):
    scope = execution_scope
    directory = scope.foreign / "nested"
    directory.mkdir()
    alias = scope.workspace / "owned-parent-alias"
    alias.symlink_to(scope.foreign, target_is_directory=True)
    root = alias / "nested"
    scope.membership.return_value = agent_files.WorkspaceScope(scope.user.id, None, None, str(root), "folder-1")
    with pytest.raises(HTTPException) as error:
        asyncio.run(scope.route(str(root / "notes.md")))
    assert error.value.status_code == 403


def test_original_paths_and_legacy_full_access_skip_folder_lookup(execution_scope):
    scope = execution_scope
    for target, mode in ((None, "workspace-write"), (str(scope.original / "notes.md"), "workspace-write"),
                         ("/opt/wangh/skills/pdf/reference.md", "read-only"), ("/tmp/result.txt", "danger-full-access"),
                         (str(scope.shared / ".." / "other-folder" / "notes.md"), "workspace-write")):
        value = asyncio.run(scope.route(target, mode))
        assert value["cwd"] == str(scope.original)
        assert scope.claims(value)["sandbox_mode"] == mode
    scope.membership.assert_not_called()
    assert scope.validations == []


def test_default_folder_execution_keeps_native_session_key(execution_scope):
    scope = execution_scope
    scope.run.config.update(cwd=str(scope.shared), native_cwd=str(scope.original))
    scope.session.context_state = {"workspace_root": str(scope.original), "workspace_imported_root": str(scope.shared)}
    value = asyncio.run(scope.route())
    assert value["cwd"] == scope.claims(value)["cwd"] == str(scope.shared)
    assert value["native_cwd"] == str(scope.original)
    assert value["workspace_imported"] is True
    assert value["session_id"] == scope.run.harness_session_id == "harness-1"
    assert scope.session.context_state["workspace_root"] == str(scope.original)
    assert scope.validations == [(str(scope.shared), "default")]


def test_imported_old_absolute_paths_and_cwd_use_receipt_collision_aliases(execution_scope):
    scope = execution_scope
    original = scope.workspace / ".wangh/chats/original"
    (original / "data").mkdir(parents=True)
    (original / "data/notes.md").write_text("legacy file")
    (scope.shared / "data").write_text("existing destination file")
    gateway._import_workspace_files(str(original), str(scope.shared))
    scope.run.config.update(cwd=str(scope.shared), native_cwd=str(original))
    scope.session.context_state = {
        "workspace_root": str(original), "workspace_imported_root": str(scope.shared),
    }
    scope.membership.return_value = agent_files.WorkspaceScope(
        scope.user.id, None, None, str(scope.shared), "folder-1", history_roots=(str(original),),
    )
    value = asyncio.run(scope.route(str(original / "data/notes.md")))
    assert value["cwd"] == str(scope.shared) and value["workspace_imported"] is True
    claims = scope.claims(value)
    resolved = gateway._executor_fs_operation(claims, {
        "action": "resolve", "path": "notes.md", "cwd": str(original / "data"),
    })
    assert resolved["targetKey"] == str(scope.shared / "data (1)/notes.md")
    gateway._executor_fs_operation(claims, {
        "action": "writeText", "target": str(original / "data/notes.md"), "content": "canonical edit",
    })
    assert (scope.shared / "data (1)/notes.md").read_text() == "canonical edit"
    assert (original / "data/notes.md").read_text() == "legacy file"


def test_default_execution_cannot_select_an_unowned_folder(execution_scope):
    scope = execution_scope
    scope.run.config.update(cwd=str(scope.foreign), native_cwd=str(scope.original))
    scope.session.context_state = {"workspace_root": str(scope.original)}
    with pytest.raises(HTTPException) as error:
        asyncio.run(scope.route())
    assert error.value.status_code == 409


@pytest.mark.parametrize("persisted", [False, True])
def test_folder_move_out_uses_own_private_default_root(execution_scope, persisted):
    scope = execution_scope
    root = (scope.workspace / ".wangh/chats/legacy-copy" if persisted else
            Path(agent_workspace.conversation_workspace_path(None, scope.user.id, scope.session.chat_id)))
    root.mkdir(parents=True)
    scope.membership.return_value = None
    scope.run.config.update(cwd=str(root), native_cwd=str(scope.original))
    scope.session.context_state = {"workspace_root": str(scope.original), "workspace_folder_selected": True}
    if persisted:
        scope.session.context_state["workspace_private_root"] = str(root)
    value = asyncio.run(scope.route())
    assert value["cwd"] == str(root)
    assert value["native_cwd"] == str(scope.original)
    assert "workspace_imported" not in value


def test_native_file_adapter_roundtrips_scoped_cwd_with_existing_gateway(execution_scope, monkeypatch):
    """Exercise actual adapter HTTP payloads against the unchanged signed gateway."""
    from aiohttp import web

    scope = execution_scope
    secret = "scope-fixture-runtime-secret"
    internal = hmac.new(secret.encode(), b"wanglab-agent-runtime-v1", hashlib.sha256).hexdigest()
    monkeypatch.setattr(agent_runtime, "verify_internal_runtime_token", lambda value: value == internal)
    link = scope.shared / "escape.md"
    link.symlink_to(scope.foreign / "notes.md")
    repository = Path(__file__).resolve().parents[4]
    captured = []

    async def roundtrip():
        base = ""

        async def route(request):
            try:
                value = await agent_runtime.resolve_executor_route(
                    scope.request, agent_runtime.ExecutorRouteForm.model_validate(await request.json()),
                    authorization=request.headers.get("authorization"), x_agent_runtime_token=None,
                )
                return web.json_response({**value, "url": base})
            except HTTPException as error:
                return web.json_response({"detail": error.detail}, status=error.status_code)

        async def filesystem(request):
            body = await request.json()
            try:
                claims = gateway._executor_claims(request.headers)
                captured.append((claims["cwd"], body))
                return web.json_response(gateway._executor_fs_operation(claims, body))
            except HTTPException as error:
                return web.json_response({"detail": error.detail}, status=error.status_code)

        app = web.Application()
        app.router.add_post("/internal/v1/executor/route", route)
        app.router.add_post("/executor/v1/fs", filesystem)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        base = f"http://127.0.0.1:{port}"
        script = f"""import assert from 'node:assert/strict';
import {{ Context }} from '@deepseek-ai/cordis';
import FileSystem from {json.dumps((repository / 'wangh/runtime/wanglab-executor-fs.mjs').as_uri())};
const original = {json.dumps(str(scope.original))};
const shared = {json.dumps(str(scope.shared))};
const member = {json.dumps(str(scope.member))};
const foreign = {json.dumps(str(scope.foreign))};
let mode = 'workspace-write';
const ctx = new Context();
ctx.provide('agents', {{ currentInitiator: () => ({{ session: {{ requestContext: () => ({{ provider: 'wanglab-run-run-1' }}) }} }}) }});
ctx.provide('sandboxPolicy', {{ defaultMode: mode, resolve: () => ({{ mode, workspaceRoot: original }}) }});
await ctx.plugin(FileSystem, {{ gatewayURL: {json.dumps(base)} }});
try {{
  const target = await ctx.fs.resolve(`${{shared}}/notes.md`, {{ cwd: original }});
  assert.equal(await ctx.fs.readText(target), 'source:folder');
  assert.equal((await ctx.fs.lstat(`${{shared}}/notes.md`, {{ cwd: original }})).type, 'file');
  await assert.rejects(ctx.fs.resolve(`${{member}}/notes.md`, {{ cwd: original }}), error => error.code === 'FS_SANDBOX_DENIED');
  const relative = await ctx.fs.resolve('notes.md', {{ cwd: shared }});
  await ctx.fs.writeText(relative, 'edited through shared root');
  assert.equal(await ctx.fs.readText(relative), 'edited through shared root');
  mode = 'read-only';
  const readOnly = await ctx.fs.resolve(`${{shared}}/notes.md`, {{ cwd: original }});
  assert.equal(await ctx.fs.readText(readOnly), 'edited through shared root');
  await assert.rejects(ctx.fs.writeText(readOnly, 'forbidden'), error => error.code === 'FS_SANDBOX_DENIED');
  await assert.rejects(ctx.fs.resolve(`${{foreign}}/notes.md`, {{ cwd: original }}), error => error.code === 'FS_SANDBOX_DENIED');
  await assert.rejects(ctx.fs.resolve(`${{shared}}/../other-folder/notes.md`, {{ cwd: original }}), error => error.code === 'FS_SANDBOX_DENIED');
  await assert.rejects(ctx.fs.resolve(`${{original}}/../folder/notes.md`, {{ cwd: original }}), error => error.code === 'FS_SANDBOX_DENIED');
  await assert.rejects(ctx.fs.resolve(`${{shared}}/escape.md`, {{ cwd: original }}), error => error.code === 'FS_SANDBOX_DENIED');
}} finally {{ await ctx.fiber.dispose(); }}
"""
        environment = {**os.environ, "AGENT_RUNTIME_SECRET": secret,
                       "TSX_TSCONFIG_PATH": str(repository / "wangh/dsh/tsconfig.base.json")}
        try:
            process = await asyncio.create_subprocess_exec(
                "node", "--import", str(repository / "wangh/dsh/node_modules/tsx/dist/esm/index.mjs"),
                "--input-type=module", "--eval", script, cwd=repository, env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
            assert process.returncode == 0, (stdout + stderr).decode()
        finally:
            await runner.cleanup()

    asyncio.run(roundtrip())
    assert (scope.member / "notes.md").read_text() == "source:member-old-root"
    assert (scope.shared / "notes.md").read_text() == "edited through shared root"
    for root, body in captured:
        if root in {str(scope.shared), str(scope.member)} and body["action"] in {"resolve", "lstat"}:
            assert body["cwd"] == root
            assert Path(body["path"]).is_absolute()
