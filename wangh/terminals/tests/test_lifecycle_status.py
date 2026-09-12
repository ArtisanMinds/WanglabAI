import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from terminals.routers import lifecycle, proxy


@pytest.mark.asyncio
@pytest.mark.parametrize("completion", ["normal", "error", "cancel"])
async def test_status_tracks_websocket_handler_entry_and_exit(monkeypatch, completion):
    entered = asyncio.Event()
    release = asyncio.Event()
    websocket = SimpleNamespace(close=AsyncMock())
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                backend=SimpleNamespace(list_terminals=AsyncMock(return_value=[]))
            )
        )
    )
    monkeypatch.setattr(lifecycle, "async_session", None)
    monkeypatch.setattr(proxy, "active_ws_connections", 0)

    async def run_proxy(*_args, **_kwargs):
        entered.set()
        await release.wait()
        if completion == "error":
            raise RuntimeError("upstream disconnected")

    monkeypatch.setattr(proxy, "_ws_proxy", run_proxy)
    assert (await lifecycle.admin_status(request))["active_websocket_connections"] == 0

    handler = asyncio.create_task(
        proxy._ws_proxy_handler(websocket, "session-a", "user-a")
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        assert (await lifecycle.admin_status(request))[
            "active_websocket_connections"
        ] == 1

        if completion == "cancel":
            handler.cancel()
            with pytest.raises(asyncio.CancelledError):
                await handler
        else:
            release.set()
            if completion == "error":
                with pytest.raises(RuntimeError, match="upstream disconnected"):
                    await handler
            else:
                await handler

        assert (await lifecycle.admin_status(request))[
            "active_websocket_connections"
        ] == 0
        websocket.close.assert_awaited_once()
    finally:
        release.set()
        if not handler.done():
            handler.cancel()
        await asyncio.gather(handler, return_exceptions=True)
