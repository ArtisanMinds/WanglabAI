import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from wangh.runtime import gateway


@pytest.mark.parametrize("method, expected_calls", [("GET", 2), ("POST", 1)])
def test_closed_upstream_connection_retries_only_reads(monkeypatch, method, expected_calls):
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    monkeypatch.setattr(gateway, "HAS_TERMINAL", True)
    calls = []

    async def transport(request):
        calls.append(request.method)
        if len(calls) == 1:
            raise httpx.ReadError("idle connection closed")
        return httpx.Response(200, stream=httpx.ByteStream(b"files"))

    async def exercise():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            request = Request({
                "type": "http", "method": method, "path": "/files/list",
                "query_string": b"directory=notes", "headers": [],
                "app": SimpleNamespace(state=SimpleNamespace(client=client)),
            }, receive=receive)
            if method == "GET":
                response = await gateway.proxy_http(request, "files/list")
                assert response.status_code == 200
                assert b"".join([chunk async for chunk in response.body_iterator]) == b"files"
                await response.background()
            else:
                with pytest.raises(HTTPException) as error:
                    await gateway.proxy_http(request, "files/list")
                assert error.value.status_code == 502

    asyncio.run(exercise())
    assert len(calls) == expected_calls
