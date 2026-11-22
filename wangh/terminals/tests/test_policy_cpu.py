from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from terminals.config import settings
from terminals.routers import policy, proxy
from terminals.utils.policy_specs import merge_policy_defaults


@pytest.mark.parametrize(
    ("cap", "requested", "effective"),
    [
        ("750m", "1.5", "750m"),
        ("1", "2000m", "1"),
        ("750m", "500m", "500m"),
        ("750m", "0.75", "0.75"),
        ("750m", "0", "750m"),
        ("750m", None, "750m"),
        ("", None, None),
        ("", "1.5", "1.5"),
    ],
)
def test_saved_and_existing_cpu_quota(monkeypatch, cap, requested, effective):
    monkeypatch.setattr(settings, "max_cpu", cap)
    data = {"cpu_limit": requested} if requested is not None else {}
    assert merge_policy_defaults(data).get("cpu_limit") == effective
    saved = policy._clamp_policy(data)
    assert merge_policy_defaults(saved).get("cpu_limit") == effective


@pytest.mark.parametrize("invalid", ["invalid", "-1", "inf"])
def test_invalid_cpu_is_rejected_before_saving(invalid):
    with pytest.raises(HTTPException) as error:
        policy._clamp_policy({"cpu_limit": invalid})
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_default_terminal_uses_deployment_cpu_cap(monkeypatch):
    monkeypatch.setattr(settings, "max_cpu", "750m")
    backend = SimpleNamespace(
        ensure_terminal=AsyncMock(return_value={
            "instance_id": "id", "host": "executor.test", "port": 8000, "api_key": "fixture",
        }),
        touch_activity=AsyncMock(),
    )
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(backend=backend)))
    await proxy._resolve_instance(request, "user")
    assert backend.ensure_terminal.await_args.kwargs["spec"] == {"cpu_limit": "750m"}
