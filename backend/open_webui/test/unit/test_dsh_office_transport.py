import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest

from open_webui.routers import dsh_web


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
