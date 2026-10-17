import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocket, WebSocketState
from websockets.asyncio.server import serve

from wangh.runtime import gateway


UVICORN_CLOSED_SEND = (
    "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' "
    "or response already completed."
)


class Frontend:
    def __init__(self):
        self.headers = {}
        self.scope = {'headers': []}
        self.url = SimpleNamespace(query='')
        self.received = []
        self.disconnect = asyncio.Event()
        self.accept = AsyncMock()
        self.close = AsyncMock()

    async def receive(self):
        await self.disconnect.wait()
        return {'type': 'websocket.disconnect'}

    async def send_text(self, message):
        self.received.append(message)
        self.disconnect.set()

    async def send_bytes(self, message):
        self.received.append(message)
        self.disconnect.set()


@pytest.mark.asyncio
@pytest.mark.parametrize('binary', [False, True])
@pytest.mark.parametrize('closed_in', ['starlette', 'uvicorn'])
async def test_frontend_close_during_downlink_ends_proxy(monkeypatch, binary, closed_in):
    payload = b'late frame' if binary else 'late frame'
    incoming = asyncio.Queue()
    incoming.put_nowait({'type': 'websocket.connect'})
    receive_cancelled = asyncio.Event()
    upstream_closed = asyncio.Event()
    attempted = []

    async def receive():
        try:
            return await incoming.get()
        except asyncio.CancelledError:
            receive_cancelled.set()
            raise

    async def send(message):
        if message['type'] == 'websocket.accept' and closed_in == 'starlette':
            await frontend.close()
        elif message['type'] == 'websocket.send':
            attempted.append(message)
            # Uvicorn can close before Starlette's application state catches up.
            raise RuntimeError(UVICORN_CLOSED_SEND)

    frontend = WebSocket({
        'type': 'websocket', 'scheme': 'ws', 'path': '/api/remote.mux',
        'query_string': b'', 'headers': [], 'server': ('127.0.0.1', 80),
    }, receive, send)

    async def upstream(socket):
        await socket.send(payload)
        await socket.wait_closed()
        upstream_closed.set()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        assert receive_cancelled.is_set()
        await asyncio.wait_for(upstream_closed.wait(), 5)

    if closed_in == 'starlette':
        assert frontend.application_state is WebSocketState.DISCONNECTED
        assert attempted == []
    else:
        assert frontend.application_state is WebSocketState.CONNECTED
        assert attempted == [{'type': 'websocket.send', 'bytes' if binary else 'text': payload}]


@pytest.mark.asyncio
@pytest.mark.parametrize('binary', [False, True])
async def test_unexpected_frontend_send_error_propagates(monkeypatch, binary):
    payload = b'frame' if binary else 'frame'
    failure = RuntimeError('unexpected frontend failure')

    async def upstream(socket):
        await socket.send(payload)
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        frontend = Frontend()
        sender = AsyncMock(side_effect=failure)
        setattr(frontend, 'send_bytes' if binary else 'send_text', sender)
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        assert caught.value is failure
        sender.assert_awaited_once_with(payload)


@pytest.mark.asyncio
async def test_closed_send_message_from_receive_still_propagates(monkeypatch):
    failure = RuntimeError(UVICORN_CLOSED_SEND)

    async def upstream(socket):
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        frontend = Frontend()
        frontend.receive = AsyncMock(side_effect=failure)
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        assert caught.value is failure


@pytest.mark.asyncio
@pytest.mark.parametrize('binary', [False, True])
async def test_native_snapshot_above_one_megabyte_crosses_gateway(monkeypatch, binary):
    payload = b'x' * 1_066_851 if binary else 'x' * 1_066_851

    async def upstream(socket):
        await socket.send(payload)
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        frontend = Frontend()
        await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        assert frontend.received == [payload]


@pytest.mark.asyncio
async def test_native_snapshot_limit_remains_bounded(monkeypatch):
    closed = asyncio.Future()

    async def upstream(socket):
        await socket.send(b'x' * (16 * 1024 * 1024 + 1))
        await socket.wait_closed()
        closed.set_result(socket.close_code)

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        frontend = Frontend()
        await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        assert frontend.received == []
        assert await asyncio.wait_for(closed, 5) == 1009


@pytest.mark.asyncio
async def test_upstream_closing_before_handshake_returns_retryable_close(monkeypatch):
    async def close_early(reader, writer):
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(close_early, '127.0.0.1', 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        frontend = Frontend()
        await asyncio.wait_for(gateway.proxy_websocket(frontend, 'api/remote.mux'), 5)
        frontend.close.assert_awaited_once_with(code=1013, reason='Conversation runtime is starting')
        frontend.accept.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('error_type', [OSError, RuntimeError])
async def test_simultaneous_pump_failures_are_both_consumed(monkeypatch, error_type):
    pumps = []

    async def fail(*args):
        pumps.append(asyncio.current_task())
        raise error_type('simultaneous transport close')

    async def upstream(socket):
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        monkeypatch.setattr(gateway, '_client_to_upstream', fail)
        monkeypatch.setattr(gateway, '_upstream_to_client', fail)
        if error_type is RuntimeError:
            with pytest.raises(RuntimeError, match='simultaneous transport close'):
                await asyncio.wait_for(gateway.proxy_websocket(Frontend(), 'api/remote.mux'), 5)
        else:
            await asyncio.wait_for(gateway.proxy_websocket(Frontend(), 'api/remote.mux'), 5)
        assert len(pumps) == 2
        assert all(task.done() and not task._log_traceback for task in pumps)


@pytest.mark.asyncio
async def test_proxy_cancellation_drains_both_pumps(monkeypatch):
    pumps = []
    ready = asyncio.Event()

    async def wait(*args):
        pumps.append(asyncio.current_task())
        if len(pumps) == 2:
            ready.set()
        await asyncio.Event().wait()

    async def upstream(socket):
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        monkeypatch.setattr(gateway, '_client_to_upstream', wait)
        monkeypatch.setattr(gateway, '_upstream_to_client', wait)
        proxy = asyncio.create_task(gateway.proxy_websocket(Frontend(), 'api/remote.mux'))
        try:
            await asyncio.wait_for(ready.wait(), 5)
            proxy.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(proxy, 5)
        finally:
            proxy.cancel()
            await asyncio.gather(proxy, return_exceptions=True)
        assert len(pumps) == 2
        assert all(task.done() and task.cancelled() and not task._log_traceback for task in pumps)
