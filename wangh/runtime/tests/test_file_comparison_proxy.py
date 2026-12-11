import asyncio
import gzip
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request
from websockets.asyncio.server import serve

from terminals.routers import proxy as package_proxy
from wangh.runtime import gateway, terminals_proxy


@pytest.fixture(params=[package_proxy, terminals_proxy])
def terminal_proxy(request, monkeypatch):
    proxy = request.param
    instance = SimpleNamespace(host="executor.test", port=8000, api_key="test-only")
    monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(return_value=instance))
    if proxy is terminals_proxy:
        monkeypatch.setattr(proxy, "_activity_heartbeat", AsyncMock())

    async def send(transport, method, path, body=b"", headers=()):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            monkeypatch.setattr(proxy, "_get_proxy_client", AsyncMock(return_value=client))
            invalidate = Mock()
            state = SimpleNamespace(backend=SimpleNamespace(invalidate_status=invalidate))
            request = Request({
                "type": "http", "method": method, "path": "/" + path,
                "query_string": b"", "headers": list(headers),
                "app": SimpleNamespace(state=state),
            }, receive=AsyncMock(return_value={"type": "http.request", "body": body, "more_body": False}))
            response = await proxy._proxy_request(request, "owner", path)
            payload = getattr(response, "body", None)
            if payload is None:
                payload = b"".join([part async for part in response.body_iterator])
            if response.background:
                await response.background()
            return response.status_code, response.headers, payload, invalidate.call_count

    return send


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ReadError, httpx.RemoteProtocolError])
@pytest.mark.parametrize("method,path,body,expected", [
    ("POST", "browser/sessions", b'{"profile":"test"}', 502),
    ("POST", "files/move", b"", 502),
    ("GET", "files/download", b"payload", 502),
    ("GET", "files/download", b"", 200),
    ("HEAD", "files/download", b"", 200),
])
async def test_terminal_proxy_only_retries_empty_reads_after_a_lost_response(terminal_proxy, method, path, body, expected, error):
    upstream = []

    async def transport(request):
        upstream.append((request.method, request.content))
        if len(upstream) == 1:
            raise error("Upstream closed before sending response headers")
        return httpx.Response(200, stream=httpx.ByteStream(b""))

    code, _, _, invalidations = await terminal_proxy(transport, method, path, body)
    assert code == expected
    assert upstream == [(method, body)] * (2 if expected == 200 else 1)
    assert invalidations == 1


@pytest.mark.asyncio
async def test_terminal_proxy_retries_a_write_if_no_connection_was_established(terminal_proxy):
    accepted = []
    attempts = 0

    async def transport(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("Connection refused")
        accepted.append(request.content)
        return httpx.Response(201, stream=httpx.ByteStream(b""))

    code, _, _, invalidations = await terminal_proxy(transport, "POST", "browser/sessions", b"{}")
    assert code == 201 and attempts == 2 and invalidations == 1
    assert accepted == [b"{}"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method,code", [("GET", 200), ("GET", 206), ("HEAD", 200)])
async def test_terminal_proxy_preserves_compressed_bytes_and_headers(terminal_proxy, method, code):
    plain = b"sample text" * 100
    compressed = gzip.compress(plain)
    upstream_headers = {"Content-Encoding": "gzip", "Content-Length": str(len(compressed))}
    range_headers = ()
    if code == 206:
        upstream_headers["Content-Range"] = f"bytes 0-{len(compressed) - 1}/{len(compressed) + 10}"
        range_headers = ((b"range", f"bytes=0-{len(compressed) - 1}".encode()),)
    upstream = httpx.Response(code, headers=upstream_headers, stream=httpx.ByteStream(b"" if method == "HEAD" else compressed))

    async def transport(request):
        assert request.method == method
        assert ("range" in request.headers) == (code == 206)
        return upstream

    status, headers, body, _ = await terminal_proxy(transport, method, "files/download", headers=range_headers)
    assert status == code
    assert len(compressed) < len(plain)
    for key, value in upstream_headers.items():
        assert headers[key] == value
    if method == "HEAD":
        assert body == b""
    else:
        assert body == compressed
        assert gzip.decompress(body) == plain
    assert upstream.is_closed


@pytest.mark.parametrize("proxy", [gateway, package_proxy, terminals_proxy])
@pytest.mark.parametrize("outcome", ["complete", "disconnect", "response_race"])
def test_comparison_cancellation_reaches_each_executor_proxy(monkeypatch, proxy, outcome):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    instance = SimpleNamespace(host="executor.test", port=8000, api_key="test-only")
    if proxy is not gateway:
        monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(return_value=instance))
    if proxy is terminals_proxy:
        monkeypatch.setattr(proxy, "_activity_heartbeat", AsyncMock())

    async def exercise():
        started = asyncio.Event()
        cancelled = asyncio.Event()
        body_read = False
        upstream_response = httpx.Response(200, stream=httpx.ByteStream(b'{"hunks":[]}'))

        async def transport(request):
            assert request.headers["x-session-id"] == "chat-terminal"
            assert request.content == b'{"original":"a","revised":"b"}'
            started.set()
            if outcome == "disconnect":
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            return upstream_response

        async def receive():
            nonlocal body_read
            if not body_read:
                body_read = True
                return {"type": "http.request", "body": b'{"original":"a","revised":"b"}', "more_body": False}
            if outcome == "complete":
                await asyncio.Event().wait()
            await started.wait()
            return {"type": "http.disconnect"}

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            request = Request({
                "type": "http", "method": "POST", "path": "/files/compare",
                "query_string": b"", "headers": [(b"x-session-id", b"chat-terminal")],
                "app": SimpleNamespace(state=SimpleNamespace(client=client)),
            }, receive=receive)
            if proxy is gateway:
                pending = gateway.compare_workspace_files(request)
            else:
                monkeypatch.setattr(proxy, "_get_proxy_client", AsyncMock(return_value=client))
                pending = proxy._proxy_request(request, "owner", "files/compare")
            if outcome == "complete":
                response = await asyncio.wait_for(pending, timeout=2)
                assert response.status_code == 200
                assert b"".join([part async for part in response.body_iterator]) == b'{"hunks":[]}'
                if response.background:
                    await response.background()
                assert upstream_response.is_closed
            else:
                with pytest.raises(HTTPException) as error:
                    await asyncio.wait_for(pending, timeout=2)
                assert error.value.status_code == 499
                if outcome == "disconnect":
                    assert cancelled.is_set()
                else:
                    assert upstream_response.is_closed

    asyncio.run(exercise())


def _terminal_ws_target(proxy, session_id):
    # Terminals 0.3 generalised the package proxy to forward any WS path; the
    # Wanglab override still accepts only an interactive terminal id.
    return f"api/terminals/{session_id}" if proxy is package_proxy else session_id


@pytest.mark.parametrize("proxy", [package_proxy, terminals_proxy])
def test_terminal_websocket_preserves_the_http_session_owner(monkeypatch, proxy):
    class ConnectionInspected(Exception):
        pass

    monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(return_value=SimpleNamespace(
        host="executor.test", port=8000, api_key="test-only",
    )))
    connect = AsyncMock(side_effect=ConnectionInspected)
    monkeypatch.setattr(proxy.websockets, "connect", connect)
    websocket = SimpleNamespace(
        headers={"x-session-id": "chat-terminal", "x-user-id": "owner"}, query_params={},
    )
    with pytest.raises(ConnectionInspected):
        asyncio.run(proxy._ws_proxy(websocket, _terminal_ws_target(proxy, "chat-terminal"), "owner"))
    assert connect.call_args.kwargs["additional_headers"] == {"X-Session-Id": "chat-terminal"}


@pytest.mark.asyncio
@pytest.mark.parametrize("proxy", [package_proxy, terminals_proxy])
@pytest.mark.parametrize("chat_id", ["saved-chat", ""])
async def test_terminal_websocket_auth_keeps_chat_owner_separate_from_terminal_id(
    monkeypatch, proxy, chat_id
):
    received = []
    disconnected = asyncio.Event()
    auth = []

    async def upstream(socket):
        auth.append(json.loads(await socket.recv()))
        await socket.send("restored shell output")
        await socket.close()

    async def receive():
        await disconnected.wait()
        return {"type": "websocket.disconnect"}

    async def send_text(message):
        received.append(message)
        disconnected.set()

    async with serve(upstream, "127.0.0.1", 0, compression=None) as server:
        monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(return_value=SimpleNamespace(
            host="127.0.0.1", port=server.sockets[0].getsockname()[1], api_key="test-only",
        )))
        frontend = SimpleNamespace(
            headers={"x-session-id": chat_id} if chat_id else {},
            receive=receive,
            send_text=send_text,
            send_bytes=AsyncMock(),
            query_params={},
        )
        await asyncio.wait_for(
            proxy._ws_proxy(frontend, _terminal_ws_target(proxy, "terminal-instance"), "owner"), 2
        )

    assert auth == [{"type": "auth", "token": "test-only", "chat_id": chat_id}]
    assert received == ["restored shell output"]
