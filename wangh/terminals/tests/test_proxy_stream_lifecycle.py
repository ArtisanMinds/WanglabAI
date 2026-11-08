from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from terminals.routers import proxy


def make_request(scope):
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive=receive)


@pytest.mark.asyncio
async def test_download_closes_upstream_after_response_background(monkeypatch):
    closed = False

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            yield b"second"

        async def aclose(self):
            nonlocal closed
            closed = True

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: httpx.Response(200, stream=Stream()))) as client:
        instance = SimpleNamespace(host="executor.test", port=8000, api_key="fixture")
        monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(return_value=instance))
        monkeypatch.setattr(proxy, "_get_proxy_client", AsyncMock(return_value=client))
        request = make_request({"type": "http", "method": "GET", "path": "/files/download", "query_string": b"", "headers": []})
        response = await proxy._proxy_request(request, "owner", "files/download")
        assert b"".join([chunk async for chunk in response.body_iterator]) == b"firstsecond"
        await response.background()
        assert closed


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadError])
async def test_retry_preserves_actionable_http_failure(monkeypatch, failure):
    async def fail(_request):
        raise failure("stale executor")

    instance = SimpleNamespace(host="executor.test", port=8000, api_key="fixture")
    monkeypatch.setattr(proxy, "_resolve_instance", AsyncMock(side_effect=[instance, HTTPException(503, "Quota mount unavailable")]))
    monkeypatch.setattr(proxy.asyncio, "sleep", AsyncMock())
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        monkeypatch.setattr(proxy, "_get_proxy_client", AsyncMock(return_value=client))
        request = make_request({"type": "http", "method": "GET", "path": "/config", "query_string": b"", "headers": [],
            "app": SimpleNamespace(state=SimpleNamespace(backend=SimpleNamespace(invalidate_status=lambda *_args: None))),
        })
        with pytest.raises(HTTPException) as error:
            await proxy._proxy_request(request, "owner", "config")
        assert error.value.status_code == 503
        assert error.value.detail == "Quota mount unavailable"
