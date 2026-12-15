import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import dsh_web
from open_webui.utils import admin_chat_inspection
from open_webui.utils.dsh_scope_wire import scoped_access_baseline


@pytest.fixture
def fixture(monkeypatch):
    user = SimpleNamespace(id="office-owner", role="user")
    context = dsh_web.DshChatContext(chat_id="office-chat", chat={}, session=SimpleNamespace(
        id="office-session", user_id=user.id, harness_session_id="office-native", context_state={}))
    target = dsh_web.DshProxyTarget(base_url="http://executor.test/agent",
        headers={"Authorization": "Bearer fixture"}, connection={}, policy_id="fixture", context_id="default", direct=True)
    path = context.workspace_root + "/report.docx"
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target))
    monkeypatch.setattr(dsh_web, "_current_draft_workspace_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", AsyncMock(return_value=SimpleNamespace(
        path=path, scope=SimpleNamespace(root=context.workspace_root))))
    return user, context, path


@pytest.mark.asyncio
async def test_preview_header_wait_includes_converter_queue_and_process_deadline(fixture, monkeypatch):
    user, context, path = fixture
    upstream = SimpleNamespace(status=200)
    request = AsyncMock(return_value=upstream)
    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=SimpleNamespace(request=request)))
    for preview, budget in [(False, 60), (True, 90)]:
        assert await dsh_web._open_scoped_workspace_download(object(), user, context, path, preview=preview) is upstream
        call = request.await_args
        assert call.kwargs["timeout"].sock_read == budget
        assert call.kwargs["timeout"].connect == 15
        assert call.kwargs["allow_redirects"] is False
        query = parse_qs(urlsplit(call.args[1]).query)
        assert query["path"] == [path]
        assert query["root"] == [context.workspace_root]
        assert ("preview" in query) is preview


@pytest.mark.asyncio
@pytest.mark.parametrize("error, reason", [
    (asyncio.TimeoutError(), "timeout"),
    (aiohttp.ServerDisconnectedError("private transport detail"), "unavailable"),
])
@pytest.mark.parametrize("phase", ["source", "convert", "check"])
async def test_office_transport_failure_returns_native_render_error_and_releases_open_files(fixture, monkeypatch, error, reason, phase):
    user, context, path = fixture
    source = SimpleNamespace(status=200, headers={"content-length": "12", "etag": '"fixture"'}, release=MagicMock())
    converted = SimpleNamespace(status=200, release=MagicMock())
    results = {"source": [error], "convert": [source, error], "check": [source, converted, error]}[phase]
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", AsyncMock(side_effect=results))
    response = await dsh_web._proxy_office_resource(object(), user, context, {
        "rpcId": "office-rpc", "method": "officeToPdf.convert", "payload": {"path": path, "priority": "foreground"}})
    result = json.loads(response.body)["result"]
    assert result == {"ok": False, "error": {"code": "document-render/failed", "message": "Document preview failed", "details": {"reason": reason}}}
    assert b"private transport detail" not in response.body
    if phase != "source":
        source.release.assert_called_once()
    if phase == "check":
        converted.release.assert_called_once()


@pytest.mark.asyncio
async def test_office_request_cancellation_stays_cancelled_and_releases_source(fixture, monkeypatch):
    user, context, path = fixture
    source = SimpleNamespace(status=200, headers={"content-length": "12", "etag": '"fixture"'}, release=MagicMock())
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", AsyncMock(side_effect=[source, asyncio.CancelledError()]))
    with pytest.raises(asyncio.CancelledError):
        await dsh_web._proxy_office_resource(object(), user, context, {
            "rpcId": "office-rpc", "method": "officeToPdf.convert", "payload": {"path": path, "priority": "foreground"}})
    source.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("namespace", ["officeKit", "officeToPdf"])
@pytest.mark.parametrize("surface", ["conversation", "history"])
async def test_office_remote_generation_and_render_follow_the_scoped_browser_route(fixture, monkeypatch, namespace, surface):
    user, context, _ = fixture
    original = SimpleNamespace(
        status=200, headers={"content-length": "12", "etag": '"fixture"'}, release=MagicMock(),
    )
    pdf = b"%PDF-1.7\nfixture"

    async def chunks(_size):
        yield pdf

    converted = SimpleNamespace(
        status=200, headers={"content-length": str(len(pdf))}, release=MagicMock(),
        content=SimpleNamespace(iter_chunked=chunks),
    )
    download = AsyncMock(side_effect=[original, converted, original])
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", download)
    history_root = f"{context.workspace_root}-old"
    path = f"{history_root}/slides.ppt"
    resolve = AsyncMock(side_effect=lambda *args: SimpleNamespace(
        path=path, scope=SimpleNamespace(root=history_root),
    ) if args[-1] == path else None)
    monkeypatch.setattr(dsh_web, "_resolved_folder_resource_path", resolve)

    async def call(action, args):
        endpoint = f"{namespace}/{action}"
        envelope = {"type": "client-request", "rpcId": action, "method": endpoint, "payload": {"args": args}}
        wire_path = f"api/{endpoint}"

        async def receive():
            return {"type": "http.request", "body": json.dumps(envelope).encode()}

        request = Request({"type": "http", "method": "POST", "path": f"/{wire_path}", "query_string": b"",
                           "headers": [(b"x-wanglab-dsh-wire", b"rc1")]}, receive)
        if surface == "history":
            return await admin_chat_inspection._inspection_remote_http(
                request, SimpleNamespace(user_id=user.id), user, context, wire_path, envelope,
            )
        return await dsh_web._proxy_http(request, wire_path, user, context=context)

    grants = scoped_access_baseline([context.harness_session_id], read_only=surface == "history")["grants"]
    assert f"{namespace}/generation" in grants[0]["actions"]
    assert f"{namespace}/render" in grants[1]["actions"]
    response = await call("generation", {})
    result = json.loads(response.body)["result"]
    assert result["ok"] and isinstance(result["value"], str)
    generation = result["value"]

    args = {"workspaceFileScopeId": context.harness_session_id, "path": path, "priority": "foreground"}
    invalid = {**args, "workspaceFileScopeId": "other-session"}
    if surface == "history":
        with pytest.raises(HTTPException) as denied:
            await call("render", invalid)
        assert denied.value.status_code == 404
    else:
        response = await call("render", invalid)
        assert json.loads(response.body)["result"]["error"]["code"] == "session-not-found"
    download.assert_not_called()
    response = await call("render", {**args, "path": f"{history_root}/foreign.ppt"})
    assert json.loads(response.body)["result"]["error"]["code"] == "gateway/bad-request"
    download.assert_not_called()

    response = await call("render", args)
    body = b"".join([part async for part in response.body_iterator])
    assert pdf in body and generation.encode() in body
    assert b'"absolutePath":' in body and path.encode() in body
    assert [call.args[3] for call in download.await_args_list] == [path] * 3
    assert all(call.kwargs["workspace_root"] == history_root for call in download.await_args_list)
    assert download.await_args_list[1].kwargs["preview"] is True
    converted.release.assert_called_once()
