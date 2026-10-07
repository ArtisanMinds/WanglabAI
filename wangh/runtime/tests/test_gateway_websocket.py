import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from websockets.asyncio.server import serve

from wangh.runtime import gateway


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
async def test_simultaneous_pump_failures_are_both_consumed(monkeypatch):
    pumps = []

    async def fail(*args):
        pumps.append(asyncio.current_task())
        raise OSError('simultaneous transport close')

    async def upstream(socket):
        await socket.wait_closed()

    async with serve(upstream, '127.0.0.1', 0, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gateway, '_upstream', lambda _: (f'http://127.0.0.1:{port}', 'api/remote.mux', False))
        monkeypatch.setattr(gateway, '_client_to_upstream', fail)
        monkeypatch.setattr(gateway, '_upstream_to_client', fail)
        await asyncio.wait_for(gateway.proxy_websocket(Frontend(), 'api/remote.mux'), 5)
        assert len(pumps) == 2
        assert all(task.done() and not task._log_traceback for task in pumps)
