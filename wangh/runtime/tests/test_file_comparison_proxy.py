import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request
from websockets.asyncio.server import serve

from terminals.routers import proxy as package_proxy
from wangh.runtime import gateway, terminals_proxy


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
