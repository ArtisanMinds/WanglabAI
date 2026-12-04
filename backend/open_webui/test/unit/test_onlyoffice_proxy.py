from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import asyncio
import aiohttp
from starlette.datastructures import URL

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import onlyoffice_proxy as proxy


@pytest.mark.parametrize("path", ["web-apps/apps/api/documents/api.js", "9.2.1-a1/web-apps/apps/documenteditor/main/index.html",
    "9.2.1-a1/sdkjs/word/sdk-all.js", "fonts/a.woff2", "dictionaries/en-US/en_US.aff", "cache/files/key/output.docx",
    "doc/key-123/c/info", "9.2.1-a1/doc/key-123/c/1/session/websocket", "9.2.1-a1/plugins.json", "9.2.1-a1/themes.json"])
def test_editor_paths(path):
    assert proxy._allowed(path)


@pytest.mark.parametrize("path", ["", "healthcheck", "ConvertService.ashx", "coauthoring/CommandService.ashx",
    "internal/cluster/invalidate", "info/info.json", "example/editor", "9.2.1-a1/internal/cluster/invalidate",
    "web-apps/../internal", "web-apps/%2e%2e/internal", "web-apps/x\\..\\internal", "https://elsewhere.test/x"])
def test_blocks_admin_conversion_and_traversal(path):
    assert not proxy._allowed(path)


def test_only_document_transport_accepts_websocket_and_post():
    assert proxy._allowed("doc/key/c/1/s/websocket", websocket=True)
    assert proxy._allowed("doc/key/c/1/s/xhr_send", method="POST")
    assert not proxy._allowed("sdkjs/word/sdk.js", websocket=True)
    assert not proxy._allowed("web-apps/x.js", method="POST")


@pytest.mark.asyncio
async def test_fixed_upstream_and_subpath_never_forward_host_credentials(monkeypatch):
    monkeypatch.setenv("ONLYOFFICE_DOCUMENT_SERVER_URL", "http://documentserver")
    upstream = SimpleNamespace(status=302, headers={"location": "http://app.test/onlyoffice/9.2.1-a1/web-apps/apps/documenteditor/main/index.html"}, release=Mock())
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    monkeypatch.setattr(proxy, "_session", AsyncMock(return_value=session))
    request = Request({"type": "http", "scheme": "http", "method": "HEAD", "path": "/onlyoffice/web-apps/apps/documenteditor/main/index.html",
        "query_string": b"lang=en", "headers": [(b"host", b"app.test"), (b"cookie", b"token=private"),
            (b"authorization", b"Bearer private"), (b"x-forwarded-host", b"attacker.test"), (b"x-user-id", b"private")]})
    response = await proxy.resource(request, "web-apps/apps/documenteditor/main/index.html")
    call = session.request.call_args
    assert call.args[1] == "http://documentserver/web-apps/apps/documenteditor/main/index.html?lang=en"
    assert call.kwargs["headers"] == {"Accept-Encoding": "identity", "X-Forwarded-Host": "app.test",
        "X-Forwarded-Proto": "http", "X-Forwarded-Prefix": "/onlyoffice"}
    assert response.headers["location"] == "/onlyoffice/9.2.1-a1/web-apps/apps/documenteditor/main/index.html"
    upstream.release.assert_called_once()


@pytest.mark.asyncio
async def test_blocked_path_does_not_contact_upstream(monkeypatch):
    session = AsyncMock()
    monkeypatch.setattr(proxy, "_session", session)
    with pytest.raises(HTTPException) as error:
        await proxy.resource(SimpleNamespace(method="GET"), "ConvertService.ashx")
    assert error.value.status_code == 404
    session.assert_not_awaited()


@pytest.mark.asyncio
async def test_socket_reuses_binary_text_forwarding_without_host_credentials(monkeypatch):
    monkeypatch.setenv("ONLYOFFICE_DOCUMENT_SERVER_URL", "http://documentserver")

    class Upstream:
        close = AsyncMock()
        async def __aiter__(self):
            yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="ready")
            yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=b"document")

    upstream = Upstream()
    session = SimpleNamespace(ws_connect=AsyncMock(return_value=upstream))
    monkeypatch.setattr(proxy, "_session", AsyncMock(return_value=session))
    websocket = SimpleNamespace(url=URL("ws://app.test/onlyoffice/doc/key/c/1/s/websocket"), query_params="EIO=4&transport=websocket",
        headers={"authorization": "Bearer private", "cookie": "token=private"}, close=AsyncMock(), accept=AsyncMock(),
        send_text=AsyncMock(), send_bytes=AsyncMock(), receive=AsyncMock(side_effect=lambda: asyncio.Future()))
    await proxy.socket(websocket, "doc/key/c/1/s/websocket")
    assert session.ws_connect.call_args.args[0] == "ws://documentserver/doc/key/c/1/s/websocket?EIO=4&transport=websocket"
    assert set(session.ws_connect.call_args.kwargs["headers"]) == {
        "Accept-Encoding", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Prefix"}
    websocket.send_text.assert_awaited_once_with("ready")
    websocket.send_bytes.assert_awaited_once_with(b"document")
    upstream.close.assert_awaited_once()
