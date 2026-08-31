import json
import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

import pytest

from open_webui.utils import harness_runtime


@pytest.fixture(autouse=True)
def _reset_epoch_state():
    """Keep process-level epoch state isolated across async test loops."""

    harness_runtime._harness_epoch_cache.clear()
    harness_runtime._harness_epoch_locks.clear()
    yield
    harness_runtime._harness_epoch_cache.clear()
    harness_runtime._harness_epoch_locks.clear()


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def read(self):
        return json.dumps(self._payload).encode()


class _Session:
    def __init__(self, response):
        self.response = response
        self.urls = []

    def get(self, url, **_kwargs):
        self.urls.append(url)
        return self.response


@pytest.mark.asyncio
async def test_harness_epoch_uses_lightweight_probe(monkeypatch):
    session = _Session(_Response(200, {"status": True, "harness_epoch": "epoch-a"}))

    async def get_session():
        return session

    monkeypatch.setattr(harness_runtime, "_get_harness_http_session", get_session)
    client = harness_runtime.HarnessClient("http://agent", {})
    await client.__aenter__()
    try:
        assert await client.epoch() == {"status": True, "harness_epoch": "epoch-a"}
    finally:
        await client.__aexit__(None, None, None)

    assert session.urls == ["http://agent/epoch"]


@pytest.mark.asyncio
async def test_harness_epoch_falls_back_to_full_health_for_legacy_gateway(monkeypatch):
    session = _Session(_Response(404, {"detail": "not found"}))
    health_calls = []

    async def get_session():
        return session

    monkeypatch.setattr(harness_runtime, "_get_harness_http_session", get_session)
    client = harness_runtime.HarnessClient("http://agent", {})

    async def health():
        health_calls.append(True)
        return {"status": True, "harness_epoch": "epoch-legacy"}

    client.health = health
    await client.__aenter__()
    try:
        assert await client.epoch() == {
            "status": True,
            "harness_epoch": "epoch-legacy",
        }
    finally:
        await client.__aexit__(None, None, None)

    assert health_calls == [True]
    assert session.urls == ["http://agent/epoch"]


@pytest.mark.asyncio
async def test_epoch_probe_failure_falls_back_without_bypassing_health(monkeypatch):
    session = _Session(_Response(200, {"status": True, "unexpected": "field"}))
    health_calls = []

    async def get_session():
        return session

    monkeypatch.setattr(harness_runtime, "_get_harness_http_session", get_session)
    client = harness_runtime.HarnessClient("http://agent", {})

    async def health():
        health_calls.append(True)
        return {"status": True, "harness_epoch": "epoch-health"}

    client.health = health
    await client.__aenter__()
    try:
        assert await client.epoch() == {
            "status": True,
            "harness_epoch": "epoch-health",
        }
    finally:
        await client.__aexit__(None, None, None)

    assert health_calls == [True]
