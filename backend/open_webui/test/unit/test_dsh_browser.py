import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import asyncio
import aiohttp

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import dsh_browser


def request(path="/api/v1/wanglab/dsh/chats/chat/_wangh/browser/sessions", method="POST", body=b"{}"):
    async def receive():
        return {"type": "http.request", "body": body}
    return Request({"type": "http", "method": method, "scheme": "http", "path": path,
                    "query_string": b"", "headers": []}, receive)


@pytest.fixture
def setup(monkeypatch):
    user = SimpleNamespace(id="owner", role="user")
    context = SimpleNamespace(chat_id="chat", workspace_root="/workspace", terminal_context_id="default")
    target = SimpleNamespace(base_url="http://executor/agent", headers={}, direct=True)
    monkeypatch.setattr(dsh_browser, "_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_browser, "_terminal_id", lambda *_: "terminal-id")
    dsh = SimpleNamespace(
        _resolve_terminal_target=AsyncMock(return_value=target),
        _refresh_workspace_read_route=AsyncMock(return_value=target),
        _terminal_http=AsyncMock(return_value=(200, json.dumps({"id": "s" * 20, "token": "t" * 20}).encode())),
        _terminal_target=lambda value: value,
        _get_proxy_session=AsyncMock(),
        _request_headers=lambda *_: {},
        _response_headers=lambda headers: dict(headers),
        _upstream_url=lambda target, path, query: f"{target.base_url}/{path}" + (f"?{query}" if query else ""),
    )
    monkeypatch.setattr(dsh_browser, "_dsh", lambda: dsh)
    return user, context


@pytest.mark.asyncio
async def test_create_session_mints_chat_capability(setup):
    user, _ = setup
    value = await dsh_browser.create_session(request(body=b'{"url":"https://example.test"}'), "chat", user)
    assert value["id"] == "s" * 20
    assert "/chats/chat/_wangh/browser/view/" in value["viewPath"]
    assert "~" in value["viewPath"]
    assert "/frame/https/example.test/" in value["viewPath"]
    assert "token" not in value


@pytest.mark.asyncio
async def test_create_rejects_malformed_payload(setup):
    user, _ = setup
    with pytest.raises(HTTPException) as error:
        await dsh_browser.create_session(request(body=b'{"url":3}'), "chat", user)
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_close_and_update_forward_only_chat_scoped_session(setup):
    user, _ = setup
    calls = []
    dsh = dsh_browser._dsh()
    dsh._terminal_http = AsyncMock(side_effect=lambda target, method, path, session, **kwargs: (
        calls.append((method, path, session, kwargs)) or
        (200, json.dumps({"id": "s" * 20, "token": "t" * 20, "url": "https://example.test/"}).encode()
         if method == "PATCH" else b'{"status":"closed"}')
    ))
    await dsh_browser.update_session(request(method="PATCH", body=b'{"title":"Page"}'), "chat", "s" * 20, user)
    await dsh_browser.close_session(request(method="DELETE"), "chat", "s" * 20, user)
    assert [(method, path, session) for method, path, session, _ in calls] == [
        ("PATCH", "browser/sessions/" + "s" * 20, "terminal-id"),
        ("DELETE", "browser/sessions/" + "s" * 20, "terminal-id"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [401, 403])
@pytest.mark.parametrize("method,path,payload", [
    ("POST", "browser/sessions", {"url": "https://example.test/"}),
    ("PATCH", "browser/sessions/" + "s" * 20, {"url": "https://example.test/next"}),
    ("DELETE", "browser/sessions/" + "s" * 20, None),
])
async def test_session_credential_rejection_refreshes_once_without_changing_scope(setup, code, method, path, payload):
    user, context = setup
    dsh = dsh_browser._dsh()
    old = dsh._resolve_terminal_target.return_value
    refreshed = SimpleNamespace(base_url="http://executor-new/agent", headers={}, direct=True)
    dsh._refresh_workspace_read_route.return_value = refreshed
    dsh._terminal_http.side_effect = [(code, b"credential expired"), (200, b"ok")]
    req = request()
    if method == "DELETE":
        dsh._resolve_terminal_target.side_effect = [old, refreshed]
    assert await dsh_browser._session_request(req, user, context, method, path, payload=payload) == (200, b"ok")
    if method == "DELETE":
        dsh._resolve_terminal_target.assert_awaited_with(req, user, context_id="default", existing_only=True, force_refresh=True)
        dsh._refresh_workspace_read_route.assert_not_awaited()
    else:
        dsh._refresh_workspace_read_route.assert_awaited_once_with(req, user, context, old)
    assert dsh._terminal_http.await_args_list == [
        ((old, method, path, "terminal-id"), {"payload": payload}),
        ((refreshed, method, path, "terminal-id"), {"payload": payload}),
    ]


@pytest.mark.asyncio
async def test_session_does_not_repeat_rejected_credentials_or_refresh_compatibility_routes(setup):
    user, context = setup
    dsh = dsh_browser._dsh()
    dsh._terminal_http.return_value = (401, b"expired")
    assert await dsh_browser._session_request(request(), user, context, "POST", "browser/sessions") == (401, b"expired")
    assert dsh._terminal_http.await_count == 2
    assert dsh._refresh_workspace_read_route.await_count == 1
    dsh._terminal_http.reset_mock()
    dsh._refresh_workspace_read_route.reset_mock()
    dsh._resolve_terminal_target.return_value.direct = False
    assert await dsh_browser._session_request(request(), user, context, "POST", "browser/sessions") == (401, b"expired")
    assert dsh._terminal_http.await_count == 1
    dsh._refresh_workspace_read_route.assert_not_awaited()


@pytest.mark.asyncio
async def test_session_network_failure_does_not_replay_mutation(setup):
    user, context = setup
    dsh = dsh_browser._dsh()
    dsh._terminal_http.side_effect = aiohttp.ClientConnectionError("executor disconnected")
    with pytest.raises(HTTPException) as error:
        await dsh_browser._session_request(request(), user, context, "POST", "browser/sessions", payload={"url": "https://example.test/"})
    assert error.value.status_code == 503
    assert dsh._terminal_http.await_count == 1
    dsh._refresh_workspace_read_route.assert_not_awaited()


def test_capability_rejects_foreign_scope(monkeypatch):
    token = dsh_browser.create_token({"user": "owner", "browser_chat_id": "chat", "browser_session_id": "s" * 20})
    with pytest.raises(HTTPException):
        import asyncio
        asyncio.run(dsh_browser._view_identity(request(method="GET"), "other", "s" * 20, token + "~" + "t" * 20))


def test_capability_rejects_id_claim(monkeypatch):
    token = dsh_browser.create_token({"id": "owner", "browser_chat_id": "chat", "browser_session_id": "s" * 20})
    with pytest.raises(HTTPException):
        import asyncio
        asyncio.run(dsh_browser._view_identity(request(method="GET"), "chat", "s" * 20, token + "~" + "t" * 20))


def test_view_path_rejects_non_http_url():
    with pytest.raises(HTTPException) as error:
        dsh_browser._view_path(request(method="GET"), "chat", "s" * 20, "cap", "tok", "file:///tmp/a")
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_website_streams_and_conversation_calls_have_separate_connection_pools(monkeypatch):
    from open_webui.routers import dsh_web
    monkeypatch.setattr(dsh_web, "_proxy_sessions", {})
    monkeypatch.setattr(dsh_web, "_proxy_session_locks", {})
    site, chat = await asyncio.gather(dsh_web._get_proxy_session(browser=True), dsh_web._get_proxy_session())
    try:
        assert site.connector is not chat.connector
        assert await dsh_web._get_proxy_session(browser=True) is site
        assert isinstance(site.cookie_jar, aiohttp.DummyCookieJar)
    finally:
        await asyncio.gather(site.close(), chat.close())


def test_view_rejects_malformed_capability_token():
    import asyncio
    with pytest.raises(HTTPException) as error:
        asyncio.run(dsh_browser.view(request(method="GET"), "chat", "s" * 20, "short-token"))
    assert error.value.status_code == 404


def test_view_token_separator_cannot_conflict_with_base64url():
    capability = "a" * 20 + "--" + "b" * 20
    assert dsh_browser._split_view_token(capability + "~" + "t" * 20) == (capability, "t" * 20)
    with pytest.raises(HTTPException):
        dsh_browser._split_view_token(capability + "~" + "t" * 20 + "~extra")


@pytest.mark.asyncio
async def test_closing_or_loading_an_expired_tab_never_starts_an_executor(setup):
    user, context = setup
    dsh = dsh_browser._dsh()
    dsh._resolve_terminal_target.side_effect = dsh_browser._WorkspaceExecutorIdle()
    req = request(method="DELETE")
    assert (await dsh_browser.close_session(req, "chat", "s" * 20, user)).status_code == 200
    dsh._resolve_terminal_target.assert_awaited_with(req, user, context_id="default", existing_only=True)
    req = request(method="GET")
    with pytest.raises(HTTPException) as error:
        await dsh_browser._view_response(req, user, context, "s" * 20, "a" * 20 + "~" + "b" * 20, "runtime.js")
    assert error.value.status_code == 404
    dsh._resolve_terminal_target.assert_awaited_with(req, user, context_id="default", existing_only=True, force_refresh=False)
    dsh._terminal_http.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("headers, body", [
    ([], b""), ([(b"content-length", b"0")], b""),
    ([(b"content-length", b"3")], b"abc"),
    ([(b"transfer-encoding", b"chunked")], b"abc"),
])
async def test_frame_preserves_form_body_and_framing(setup, headers, body):
    user, context = setup
    req = request(method="POST", body=body)
    req.scope["headers"] = headers
    async def send(method, url, **options):
        stream = options["data"]
        assert (b"".join([chunk async for chunk in stream]) if stream is not None else b"") == body
        assert bool(stream) == bool(body)
        assert options["headers"].get("Content-Length") == req.headers.get("content-length")
        return SimpleNamespace(status=200, headers={"content-type": "text/html"}, charset="utf-8",
                               read=AsyncMock(return_value=b"done"), release=Mock())
    dsh_browser._dsh()._get_proxy_session.return_value = SimpleNamespace(request=send)
    assert (await dsh_browser._view_response(req, user, context, "s" * 20, "a" * 20 + "~" + "b" * 20, "frame/https/example.test/")).body == b"done"


@pytest.mark.asyncio
async def test_resources_preserve_relative_paths_and_relay_absolute_paths(setup):
    user, context = setup
    sid, inner = "s" * 20, "t" * 20
    token = "capability" * 5 + "~" + inner
    prefix = f"/api/v1/wanglab/dsh/chats/chat/_wangh/browser/view/{sid}/{token}"
    upstream_prefix = f"/browser/view/{sid}/{inner}"
    html = f'<script src="../../../runtime.js"></script><a href="../../../frame/https/example.test/next">relative</a><img src="{upstream_prefix}/frame/https/example.test/image.png">'
    upstream = SimpleNamespace(
        headers={"content-type": "text/html", "content-security-policy": "sandbox allow-scripts allow-forms"},
        status=200, charset="utf-8", read=AsyncMock(return_value=html.encode()), release=Mock(),
    )
    session = SimpleNamespace(request=AsyncMock(return_value=upstream))
    dsh_browser._dsh()._get_proxy_session.return_value = session
    response = await dsh_browser._view_response(
        request(prefix + "/frame/https/example.test/", "GET"), user, context,
        sid, token, "frame/https/example.test/",
    )
    assert response.headers["content-security-policy"] == "sandbox allow-scripts allow-forms"
    assert response.body.decode() == html.replace(upstream_prefix, prefix)
    assert "../../../runtime.js" in response.body.decode()
    assert session.request.call_args.args[1].endswith(f"browser/view/{sid}/{inner}/frame/https/example.test/")
    assert token not in session.request.call_args.args[1]
    assert session.request.call_args.kwargs["headers"]["X-Session-Id"] == "terminal-id"
    upstream.release.assert_called_once()


@pytest.mark.asyncio
async def test_redirects_use_chat_prefix_and_preserve_relative_location(setup):
    user, context = setup
    sid, inner = "s" * 20, "t" * 20
    token = "capability" * 5 + "~" + inner
    prefix = f"/api/v1/wanglab/dsh/chats/chat/_wangh/browser/view/{sid}/{token}"
    upstream = SimpleNamespace(headers={"location": f"/browser/view/{sid}/{inner}/frame/https/example.test/next"}, status=302, release=Mock())
    dsh_browser._dsh()._get_proxy_session.return_value = SimpleNamespace(request=AsyncMock(return_value=upstream))
    response = await dsh_browser._view_response(request(prefix, "HEAD"), user, context, sid, token, "")
    assert response.headers["location"] == prefix + "/frame/https/example.test/next"
    upstream.headers["location"] = "../../../frame/https/example.test/next"
    response = await dsh_browser._view_response(request(prefix, "HEAD"), user, context, sid, token, "")
    assert response.headers["location"] == "../../../frame/https/example.test/next"


@pytest.mark.asyncio
async def test_websocket_rejects_invalid_capability_before_executor_resolution(setup):
    websocket = SimpleNamespace(close=AsyncMock(), accept=AsyncMock())
    await dsh_browser.websocket_view(websocket, "chat", "s" * 20, "invalid")
    websocket.close.assert_awaited_once_with(code=4404, reason="Browser session expired")
    websocket.accept.assert_not_awaited()
    dsh_browser._dsh()._resolve_terminal_target.assert_not_awaited()


@pytest.mark.asyncio
async def test_websocket_forwards_inner_capability_and_closes_upstream(setup, monkeypatch):
    user, _ = setup
    monkeypatch.setattr(dsh_browser, "_view_identity", AsyncMock(return_value=user))
    sid, inner = "s" * 20, "t" * 20
    token = "capability" * 5 + "~" + inner

    class Upstream:
        close = AsyncMock()
        async def __aiter__(self):
            yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="ready")
            yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=b"pixels")

    upstream = Upstream()
    session = SimpleNamespace(ws_connect=AsyncMock(return_value=upstream))
    dsh_browser._dsh()._get_proxy_session.return_value = session
    websocket = SimpleNamespace(close=AsyncMock(), accept=AsyncMock(), send_text=AsyncMock(), send_bytes=AsyncMock(), receive=AsyncMock(side_effect=lambda: asyncio.Future()))
    await dsh_browser.websocket_view(websocket, "chat", sid, token)
    assert session.ws_connect.call_args.args[0].endswith(f"browser/view/{sid}/{inner}/ws")
    assert session.ws_connect.call_args.args[0].startswith("ws://")
    assert token not in session.ws_connect.call_args.args[0]
    websocket.send_text.assert_awaited_once_with("ready")
    websocket.send_bytes.assert_awaited_once_with(b"pixels")
    upstream.close.assert_awaited_once()
