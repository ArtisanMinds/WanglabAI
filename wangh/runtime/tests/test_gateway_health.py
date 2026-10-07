import json
from unittest.mock import AsyncMock

import httpx
import pytest

from wangh.runtime import gateway


@pytest.mark.asyncio
async def test_harness_probe_checks_authenticated_session_controller(monkeypatch):
    client = AsyncMock()
    client.post.return_value = httpx.Response(200, json={"result": {"ok": True}})
    headers = {"host": "127.0.0.1:8765", "origin": gateway.HARNESS_ORIGIN, "cookie": "dsh-auth-worker=session"}
    monkeypatch.setattr(gateway, "_harness_auth_headers", lambda: headers)

    assert await gateway._harness_ready(client) is True

    client.post.assert_awaited_once_with(
        f"{gateway.HARNESS_ORIGIN}/api/session/modelCatalog",
        headers=headers,
        json={
            "type": "client-request",
            "rpcId": "wangh-health",
            "method": "session/modelCatalog",
            "payload": {"args": {}},
        },
        timeout=2,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{"result": {"ok": False}}, {}, {"result": {"ok": True}}])
async def test_harness_probe_requires_successful_rpc(monkeypatch, body):
    monkeypatch.setattr(gateway, "_harness_auth_headers", lambda: {})
    client = AsyncMock()
    client.post.return_value = httpx.Response(401 if body.get("result", {}).get("ok") else 200, json=body)
    assert await gateway._harness_ready(client) is False


@pytest.mark.asyncio
async def test_epoch_probe_does_not_run_readiness_checks(monkeypatch):
    async def unexpected_harness_probe(_client):
        raise AssertionError("the epoch endpoint must not call DSH")

    monkeypatch.setattr(gateway, "_harness_ready", unexpected_harness_probe)

    response = await gateway.epoch()

    assert response.status_code == 200
    assert json.loads(response.body) == {
        "status": True,
        "harness_epoch": gateway.HARNESS_EPOCH,
    }
