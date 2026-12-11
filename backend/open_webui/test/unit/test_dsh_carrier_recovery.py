import logging
import asyncio
import errno
import time
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
from fastapi import HTTPException
import pytest

from open_webui.routers import dsh_web


async def _connected_browser_receive():
    await asyncio.Event().wait()


@pytest.fixture
def draft(monkeypatch):
    user = SimpleNamespace(id="draft-owner")
    chat_id = "draft-" + "a" * 32
    monkeypatch.setattr(dsh_web, "_draft_contexts", {})
    monkeypatch.setattr(dsh_web, "_draft_cleanup_at", 0)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {
        "chosen-model": {"id": "chosen-model", "api_type": "responses"},
    })
    monkeypatch.setattr(dsh_web, "_default_agent_mode", lambda *_: ("minimal", {"base": "minimal"}))
    monkeypatch.setattr(dsh_web.Chats, "get_chat_metadata_by_id_and_user_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Agents, "get_draft_session_by_route_id", lambda *_: None)
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_: [])
    create = Mock(side_effect=AssertionError("recovery must not create a native session"))
    monkeypatch.setattr(dsh_web.Agents, "get_or_create_session", create)
    monkeypatch.setattr(dsh_web.Projects, "get_project_by_id", lambda project_id, owner: (
        SimpleNamespace(id=project_id, name="Research") if owner == user.id else None
    ))
    monkeypatch.setattr(dsh_web, "_select_workspace_folder", lambda *_: ("chosen-folder", [
        SimpleNamespace(id="chosen-folder", name="src", parent_id=None,
            meta={"wanglab_project_id": 7}),
    ], 7))
    request = SimpleNamespace(query_params={"model": "chosen-model", "projectId": "7", "folderId": "chosen-folder"})
    context = dsh_web._ephemeral_draft_context(user, chat_id, request)
    return user, chat_id, context, request, create


@pytest.mark.asyncio
async def test_expired_draft_recovers_the_same_owned_binding_without_native_creation(monkeypatch, draft):
    user, chat_id, original, request, create = draft
    dsh_web._draft_contexts[(user.id, chat_id)]["updated_at"] = time.time() - dsh_web._DRAFT_TTL_SECONDS - 60
    with pytest.raises(HTTPException) as missing:
        dsh_web._resolve_chat_context(user, chat_id)
    assert missing.value.status_code == 404
    request.query_params.update(recoverSessionId=original.harness_session_id, recoverWorkspaceRoot=original.workspace_root, recoverAgentPreset="minimal")
    binding = AsyncMock(side_effect=lambda _request, _user, context: {
        "chatId": context.chat_id, "sessionId": context.harness_session_id, "root": context.workspace_root,
    })
    monkeypatch.setattr(dsh_web, "_embedded_workspace_binding", binding)
    response = await dsh_web.dsh_chat_workspace(request, chat_id, user)
    restored = dsh_web._resolve_chat_context(user, chat_id)
    assert response == {"chatId": chat_id, "sessionId": original.harness_session_id, "root": original.workspace_root}
    assert restored.session["model_id"] == "chosen-model"
    assert restored.session["context_state"]["workspace_folder_id"] == "chosen-folder"
    assert restored.workspace_root == original.workspace_root
    create.assert_not_called()


@pytest.mark.asyncio
async def test_expired_filed_draft_keeps_original_native_header_and_current_custom_mode(monkeypatch, draft):
    user, chat_id, _initial, request, create = draft
    dsh_web._draft_contexts.clear()
    original_request = SimpleNamespace(query_params={"model": "chosen-model"})
    original = dsh_web._ephemeral_draft_context(user, chat_id, original_request)
    original_id, original_root = original.harness_session_id, original.workspace_root
    # Folder filing changes execution metadata, while the native header stays held.
    dsh_web._update_ephemeral_draft(user.id, chat_id, project_id=7,
        workspace_folder_id="chosen-folder", workspace_folder_selected=True,
        agent_mode="research-mode", agent_preset="standard")
    user.settings = {"wangh": {"agent_modes": {"default": "minimal",
        "items": {"research-mode": {"base": "standard"}}}}}
    dsh_web._draft_contexts.clear()
    request.query_params.update(recoverSessionId=original_id, recoverWorkspaceRoot=original_root,
        recoverAgentPreset="research-mode")
    binding = AsyncMock(side_effect=lambda _request, _user, context: {
        "chatId": context.chat_id, "sessionId": context.harness_session_id, "root": context.workspace_root,
    })
    monkeypatch.setattr(dsh_web, "_embedded_workspace_binding", binding)
    await dsh_web.dsh_chat_workspace(request, chat_id, user)
    restored = dsh_web._resolve_chat_context(user, chat_id)
    assert restored.harness_session_id == original_id
    assert restored.workspace_root == original_root
    assert restored.session["model_id"] == "chosen-model"
    assert restored.session["project_id"] == 7
    assert restored.session["context_state"] == {"workspace_root": original_root,
        "agent_mode": "research-mode", "agent_preset": "standard",
        "workspace_folder_id": "chosen-folder", "workspace_folder_selected": True}
    create.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", [None, "deleted-mode"])
async def test_expired_recovery_never_substitutes_default_for_unknown_resident_mode(monkeypatch, draft, preset):
    user, chat_id, original, request, create = draft
    dsh_web._draft_contexts.clear()
    request.query_params.update(recoverSessionId=original.harness_session_id,
        recoverWorkspaceRoot=original.workspace_root)
    if preset is not None:
        request.query_params["recoverAgentPreset"] = preset
    with pytest.raises(HTTPException) as rejected:
        await dsh_web.dsh_chat_workspace(request, chat_id, user)
    assert rejected.value.status_code == 409
    assert (user.id, chat_id) not in dsh_web._draft_contexts
    create.assert_not_called()


@pytest.mark.asyncio
async def test_recovery_rejects_arbitrary_root_even_with_owner_derived_session_id(monkeypatch, draft):
    user, chat_id, _original, request, create = draft
    dsh_web._draft_contexts.clear()
    foreign_root = "/home/user/workspace/foreign-folder"
    request.query_params.update(recoverSessionId=dsh_web._workspace_harness_session_id(
        user.id, chat_id, None, workspace_root=foreign_root),
        recoverWorkspaceRoot=foreign_root, recoverAgentPreset="minimal")
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_: [])
    with pytest.raises(HTTPException) as rejected:
        await dsh_web.dsh_chat_workspace(request, chat_id, user)
    assert rejected.value.status_code == 409
    assert (user.id, chat_id) not in dsh_web._draft_contexts
    create.assert_not_called()


@pytest.mark.asyncio
async def test_recovery_uses_original_owned_project_in_native_identity_hash(monkeypatch, draft):
    user, chat_id, original, request, create = draft
    dsh_web._draft_contexts.clear()
    original_folder = SimpleNamespace(id="original-folder", name="Original", parent_id=None,
        meta={"wanglab_project_id": 7})
    selected_folder = SimpleNamespace(id="next-folder", name="Next", parent_id=None,
        meta={"wanglab_project_id": 8})
    monkeypatch.setattr(dsh_web.Folders, "get_folders_by_user_id", lambda *_: [original_folder, selected_folder])
    monkeypatch.setattr(dsh_web, "_select_workspace_folder", lambda *_: ("next-folder", [selected_folder], 8))
    request.query_params.update(projectId="8", folderId="next-folder", recoverSessionId=original.harness_session_id,
        recoverWorkspaceRoot=original.workspace_root, recoverAgentPreset="minimal")
    monkeypatch.setattr(dsh_web, "_embedded_workspace_binding", AsyncMock(return_value={}))
    await dsh_web.dsh_chat_workspace(request, chat_id, user)
    restored = dsh_web._resolve_chat_context(user, chat_id)
    assert restored.session["project_id"] == 8
    assert restored.session["context_state"]["workspace_folder_id"] == "next-folder"
    assert restored.harness_session_id == original.harness_session_id
    assert restored.harness_session_id != dsh_web._workspace_harness_session_id(
        user.id, chat_id, 8, workspace_root=original.workspace_root)
    create.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", [{"resolution": "2K", "aspectRatio": "16:9"},
    {"resolution": "4K", "aspectRatio": "9:16"}])
async def test_expired_image_draft_keeps_resident_quality_and_ratio(monkeypatch, draft, selection):
    user, chat_id, original, request, create = draft
    dsh_web._draft_contexts.clear()
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {"chosen-model": {
        "id": "chosen-model", "api_type": "responses", "info": {"meta": {"capabilities": {
            "is_image_model": True, "image_resolutions": ["1K", "2K", "4K"],
        }}},
    }})
    request.query_params.update(recoverSessionId=original.harness_session_id,
        recoverWorkspaceRoot=original.workspace_root, recoverAgentPreset="minimal",
        recoverImageGeneration=json.dumps(selection))
    monkeypatch.setattr(dsh_web, "_embedded_workspace_binding", AsyncMock(return_value={}))
    await dsh_web.dsh_chat_workspace(request, chat_id, user)
    restored = dsh_web._resolve_chat_context(user, chat_id)
    assert restored.session["context_state"]["image_options"] == selection
    create.assert_not_called()


@pytest.mark.asyncio
async def test_foreign_draft_recovery_rejects_the_resident_identity(monkeypatch, draft):
    owner, chat_id, original, request, create = draft
    dsh_web._draft_contexts.clear()
    request.query_params.pop("projectId")
    request.query_params.pop("folderId")
    request.query_params.update(recoverSessionId=original.harness_session_id, recoverWorkspaceRoot=original.workspace_root, recoverAgentPreset="minimal")
    with pytest.raises(HTTPException) as rejected:
        await dsh_web.dsh_chat_workspace(request, chat_id, SimpleNamespace(id="other-owner"))
    assert rejected.value.status_code == 409
    assert ("other-owner", chat_id) not in dsh_web._draft_contexts
    create.assert_not_called()


@pytest.mark.asyncio
async def test_durable_foreign_chat_is_rejected_before_recovery_or_upstream(monkeypatch, draft, caplog):
    owner, chat_id, _context, request, create = draft
    monkeypatch.setattr(dsh_web.Chats, "get_chat_owner_id", lambda *_: owner.id)
    other = SimpleNamespace(id="other-owner")
    with pytest.raises(HTTPException) as rejected:
        await dsh_web.dsh_chat_workspace(request, chat_id, other)
    assert rejected.value.status_code == 404
    monkeypatch.setattr(dsh_web, "_websocket_user", AsyncMock(return_value=other))
    upstream = AsyncMock()
    monkeypatch.setattr(dsh_web, "_proxy_websocket", upstream)
    socket = SimpleNamespace(close=AsyncMock(), cookies={"token": "private-token"})
    with caplog.at_level(logging.INFO, logger=dsh_web.__name__):
        await dsh_web.dsh_websocket_chat_proxy(socket, chat_id, "api/remote.mux")
    socket.close.assert_awaited_once_with(code=4404, reason="WanglabAI chat not found")
    upstream.assert_not_awaited()
    assert "reason=context-unavailable" in caplog.text
    assert "private-token" not in caplog.text and chat_id not in caplog.text
    create.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["identity", "permission"])
async def test_failed_restore_returns_an_error_without_installing_replacement_metadata(monkeypatch, draft, change):
    user, chat_id, original, request, create = draft
    dsh_web._draft_contexts.clear()
    request.query_params.update(recoverSessionId=original.harness_session_id, recoverWorkspaceRoot=original.workspace_root, recoverAgentPreset="minimal")
    if change == "identity":
        request.query_params["recoverSessionId"] = "different-native"
    else:
        monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *_: {})
    with pytest.raises(HTTPException) as rejected:
        await dsh_web.dsh_chat_workspace(request, chat_id, user)
    assert rejected.value.status_code in {404, 409}
    assert (user.id, chat_id) not in dsh_web._draft_contexts
    create.assert_not_called()


@pytest.mark.asyncio
async def test_normal_owned_websocket_does_not_request_rest_recovery(monkeypatch, draft):
    user, chat_id, original, _request, create = draft
    monkeypatch.setattr(dsh_web, "_websocket_user", AsyncMock(return_value=user))
    proxy = AsyncMock()
    monkeypatch.setattr(dsh_web, "_proxy_websocket", proxy)
    rest = AsyncMock(side_effect=AssertionError("normal connection must not request recovery"))
    monkeypatch.setattr(dsh_web, "dsh_chat_workspace", rest)
    socket = SimpleNamespace(close=AsyncMock(), cookies={"token": "private-token"})
    await dsh_web.dsh_websocket_chat_proxy(socket, chat_id, "api/remote.mux")
    assert proxy.await_args.args == (socket, "api/remote.mux", user)
    assert proxy.await_args.kwargs["context"].harness_session_id == original.harness_session_id
    rest.assert_not_awaited()
    socket.close.assert_not_awaited()
    create.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["disconnect", "refused", "rejected"])
async def test_handshake_failure_logs_connection_details_without_secrets(monkeypatch, caplog, failure):
    secret = "never-log-credentials"
    context = SimpleNamespace(chat_id="private-chat", harness_session_id="private-native", workspace_root="/private-cwd")
    target = dsh_web.DshProxyTarget(base_url=f"http://username:{secret}@worker-3:8000/agent",
        headers={"Authorization": f"Bearer {secret}"}, connection={}, policy_id="shared-dsh", context_id="test", direct=False)
    if failure == "refused":
        error = aiohttp.ClientConnectorError(
            SimpleNamespace(host="worker-3", port=8000, ssl=True),
            ConnectionRefusedError(errno.ECONNREFUSED, secret),
        )
        reason, error_number, response_status = "connect-failed", errno.ECONNREFUSED, None
    elif failure == "rejected":
        error = aiohttp.WSServerHandshakeError(request_info=None, history=(), status=503, message=secret)
        reason, error_number, response_status = "handshake-rejected", None, 503
    else:
        error = aiohttp.ServerDisconnectedError(secret)
        reason, error_number, response_status = "server-disconnected", None, None
    client = SimpleNamespace(ws_connect=AsyncMock(side_effect=error))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=client))
    socket = SimpleNamespace(receive=_connected_browser_receive, headers={}, query_params={}, url=SimpleNamespace(query=f"secret={secret}"),
        close=AsyncMock(), accept=AsyncMock())
    with caplog.at_level(logging.INFO, logger=dsh_web.__name__):
        await dsh_web._proxy_websocket(socket, "api/remote.mux", SimpleNamespace(id="private-owner"),
            context=context, streams=SimpleNamespace(), target=target)
    socket.accept.assert_not_awaited()
    socket.close.assert_awaited_once_with(code=1013, reason="Conversation runtime is starting")
    client.ws_connect.assert_awaited_once()
    assert client.ws_connect.await_args.args == (f"ws://username:{secret}@worker-3:8000/agent/api/remote.mux?secret={secret}",)
    record, = caplog.records
    assert "worker=worker-3:" in record.message and "elapsed_ms=" in record.message
    assert f"reason={reason} error_type={type(error).__name__} status={response_status}" in record.message
    assert f"phase=webui-to-worker-handshake upstream_port=8000 errno={error_number}" in record.message
    assert record.exc_info is None
    for value in [secret, "private-owner", "private-chat", "username", "private-cwd"]:
        assert value not in caplog.text


@pytest.mark.asyncio
async def test_stalled_upstream_handshake_is_cancelled_at_the_deadline(monkeypatch, caplog):
    cancelled = asyncio.Event()
    async def stalled(*_args, **_kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    client = SimpleNamespace(ws_connect=AsyncMock(side_effect=stalled))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=client))
    monkeypatch.setattr(dsh_web, "_DSH_WEBSOCKET_HANDSHAKE_TIMEOUT_SECONDS", 0.01)
    context = SimpleNamespace(chat_id="chat", harness_session_id="native", workspace_root="/cwd")
    target = dsh_web.DshProxyTarget(base_url="http://worker/agent", headers={}, connection={},
        policy_id="shared-dsh", context_id="test", direct=False)
    socket = SimpleNamespace(receive=_connected_browser_receive, headers={}, query_params={}, url=SimpleNamespace(query=""), close=AsyncMock(), accept=AsyncMock())
    with caplog.at_level(logging.INFO, logger=dsh_web.__name__):
        await asyncio.wait_for(dsh_web._proxy_websocket(socket, "api/remote.mux", SimpleNamespace(id="owner"),
            context=context, streams=SimpleNamespace(), target=target), 1)
    assert cancelled.is_set()
    socket.accept.assert_not_awaited()
    socket.close.assert_awaited_once_with(code=1013, reason="Conversation runtime is starting")
    client.ws_connect.assert_awaited_once()
    assert "reason=timeout" in caplog.text
    assert "phase=webui-to-worker-handshake upstream_port=80 errno=None" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["upstream", "closed-browser", "timeout"])
async def test_handshake_deadline_does_not_end_an_established_stream(monkeypatch, caplog, end):
    caplog.set_level(logging.INFO, logger=dsh_web.__name__)
    streaming = asyncio.Event()
    release = asyncio.Event()
    async def uplink(*_args, **_kwargs):
        await asyncio.Event().wait()
    async def downlink(*_args, **_kwargs):
        streaming.set()
        await release.wait()
        if end == "closed-browser":
            socket.application_state = dsh_web.WebSocketState.DISCONNECTED
            raise dsh_web.WebSocketDisconnected('Cannot call "send" once a close message has been sent.')
        if end == "timeout":
            raise asyncio.TimeoutError()
    upstream = SimpleNamespace(protocol=None, close=AsyncMock())
    client = SimpleNamespace(ws_connect=AsyncMock(return_value=upstream))
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=client))
    monkeypatch.setattr(dsh_web, "_client_to_upstream", uplink)
    monkeypatch.setattr(dsh_web, "_upstream_to_client", downlink)
    monkeypatch.setattr(dsh_web, "_DSH_WEBSOCKET_HANDSHAKE_TIMEOUT_SECONDS", 0.01)
    context = SimpleNamespace(chat_id="chat", harness_session_id="native", workspace_root="/cwd")
    target = dsh_web.DshProxyTarget(base_url="http://worker/agent", headers={}, connection={},
        policy_id="shared-dsh", context_id="test", direct=False)
    socket = SimpleNamespace(receive=_connected_browser_receive, headers={}, query_params={}, url=SimpleNamespace(query=""), close=AsyncMock(), accept=AsyncMock())
    carrier = asyncio.create_task(dsh_web._proxy_websocket(socket, "api/remote.mux", SimpleNamespace(id="owner"),
        context=context, streams=SimpleNamespace(), target=target))
    try:
        await asyncio.wait_for(streaming.wait(), 1)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(carrier), 0.03)
        assert not carrier.done()
        socket.close.assert_not_awaited()
    finally:
        release.set()
        await asyncio.wait_for(carrier, 1)
    socket.accept.assert_awaited_once()
    if end == "closed-browser":
        socket.close.assert_not_awaited()
    else:
        socket.close.assert_awaited_once_with(code=1013, reason="Conversation connection lost")
    upstream.close.assert_awaited_once()
    assert ("DSH Remote stream failed" in caplog.text) == (end == "timeout")
    assert "phase=webui-to-worker-handshake" not in caplog.text


@pytest.mark.asyncio
async def test_cancelling_a_pending_handshake_reclaims_the_upstream_wait(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()
    async def handshake(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=SimpleNamespace(
        ws_connect=AsyncMock(side_effect=handshake))))
    context = SimpleNamespace(chat_id="chat", harness_session_id="native", workspace_root="/cwd")
    target = dsh_web.DshProxyTarget(base_url="http://worker/agent", headers={}, connection={},
        policy_id="shared-dsh", context_id="test", direct=False)
    socket = SimpleNamespace(receive=_connected_browser_receive, headers={}, query_params={}, url=SimpleNamespace(query=""), close=AsyncMock(), accept=AsyncMock())
    carrier = asyncio.create_task(dsh_web._proxy_websocket(socket, "api/remote.mux", SimpleNamespace(id="owner"),
        context=context, streams=SimpleNamespace(), target=target))
    await asyncio.wait_for(started.wait(), 1)
    carrier.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrier
    assert cancelled.is_set()
    socket.accept.assert_not_awaited()
