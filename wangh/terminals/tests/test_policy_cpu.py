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
    assert backend.ensure_terminal.await_args.kwargs["spec"]["cpu_limit"] == "750m"


@pytest.mark.parametrize("requested", [None, "", "0", "8Gi"])
def test_saved_policy_memory_and_storage_follow_current_caps(monkeypatch, requested):
    monkeypatch.setattr(settings, "backend", "docker")
    monkeypatch.setattr(settings, "max_memory", "2Gi")
    monkeypatch.setattr(settings, "max_storage", "4Gi")
    data = {"memory_limit": requested, "storage": requested}
    effective = merge_policy_defaults(data)
    assert effective["memory_limit"] == "2Gi"
    assert effective["storage"] == "4Gi"
    smaller = merge_policy_defaults({"memory_limit": "1Gi", "storage": "2Gi"})
    assert smaller["memory_limit"] == "1Gi"
    assert smaller["storage"] == "2Gi"


def test_kubernetes_storage_cap_keeps_native_units_and_ephemeral_mode(monkeypatch):
    monkeypatch.setattr(settings, "backend", "kubernetes")
    monkeypatch.setattr(settings, "kubernetes_storage_size", "10Gi")
    monkeypatch.setattr(settings, "max_storage", "5G")
    assert merge_policy_defaults({})["storage"] == "5G"
    assert merge_policy_defaults({"storage": "2G"})["storage"] == "2G"
    assert merge_policy_defaults({"storage": ""})["storage"] == ""


def test_machine_environment_aliases_preserve_terminal_settings(monkeypatch):
    from terminals.config import Settings
    monkeypatch.setenv("MACHINES_PROVISION_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("MACHINES_DOCKER_NETWORK", "machine-network")
    monkeypatch.setenv("TERMINALS_DOCKER_NETWORK", "current-network")
    values = Settings(_env_file=None)
    assert values.provision_timeout_seconds == 45
    assert values.docker_network == "current-network"
