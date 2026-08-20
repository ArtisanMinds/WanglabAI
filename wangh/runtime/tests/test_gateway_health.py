import json

import pytest

from wangh.runtime import gateway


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
