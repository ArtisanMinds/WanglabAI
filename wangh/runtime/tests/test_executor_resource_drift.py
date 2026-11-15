"""Capacity changes must not strand running Executors; security drift still must."""

import copy
import importlib.util
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "terminals"))
_SPEC = importlib.util.spec_from_file_location(
    "executor_resource_drift_backend", _ROOT / "runtime/terminals_backend.py"
)
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)

POLICY = "wanglabai-rc13"
NEW_SPEC = {
    "storage_mode": "workspace",
    "image": "wanglabai-executor:next-release",
    "cpu_limit": "16",
    "memory_limit": str(32 * 1024**3),
    "idle_timeout_minutes": 1,
    "env": {"OPEN_TERMINAL_MAX_SESSIONS": "8", "AGENT_EXECUTOR_MAX_PROCESSES": "8"},
}
OLD_SPEC = {
    **NEW_SPEC,
    "cpu_limit": "6",
    "memory_limit": str(12 * 1024**3),
    "env": {"OPEN_TERMINAL_MAX_SESSIONS": "4"},
}


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("TERMINALS_INSTANCE_NAMESPACE", "wanglabai-rc13")
    monkeypatch.setenv("TERMINALS_AGENT_CONTAINER_UID", "1000")
    monkeypatch.setenv("TERMINALS_AGENT_CONTAINER_GID", "1000")
    # Adoption tests use a one-minute idle policy; the reaper grace is tested separately.
    monkeypatch.setenv("TERMINALS_AGENT_IDLE_GRACE_SECONDS", "0")
    monkeypatch.delenv("TERMINALS_AGENT_PIDS_LIMIT", raising=False)
    monkeypatch.setattr(backend.settings, "docker_network", "wanglabai-rc13")


def _config(spec, key="original-key"):
    return backend._agent_container_config(
        "first-user", POLICY, "default", spec, key,
        backend._WorkspaceQuotaState(None, 0, False, scope=backend._agent_quota_scope()),
    )


def _legacy(config, *, drop=("ShmSize", "PidsLimit")):
    """Return a config as an older release created it, with its fingerprint."""
    old = copy.deepcopy(config)
    for key in drop:
        old["HostConfig"].pop(key, None)
    old["Labels"]["openwebui.com/agent-spec"] = backend._agent_config_fingerprint(old)
    return old


def _inspect(config, **host_defaults):
    host = copy.deepcopy(config["HostConfig"])
    for key, value in host_defaults.items():
        host.setdefault(key, value)
    return {
        "Id": "executor-id",
        "Name": "/executor",
        "Config": {k: copy.deepcopy(v) for k, v in config.items() if k != "HostConfig"},
        "HostConfig": host,
        "Image": config["Image"] + "-id",
        "State": {"Running": True},
    }


def test_pids_limit_defaults_and_is_configurable(configured, monkeypatch):
    assert _config(NEW_SPEC)["HostConfig"]["PidsLimit"] == 4096
    monkeypatch.setenv("TERMINALS_AGENT_PIDS_LIMIT", "8192")
    assert _config(NEW_SPEC)["HostConfig"]["PidsLimit"] == 8192
    monkeypatch.setenv("TERMINALS_AGENT_PIDS_LIMIT", "0")
    assert "PidsLimit" not in _config(NEW_SPEC)["HostConfig"]
    for invalid in ("-1", "16", "many"):
        monkeypatch.setenv("TERMINALS_AGENT_PIDS_LIMIT", invalid)
        with pytest.raises(RuntimeError, match="TERMINALS_AGENT_PIDS_LIMIT"):
            _config(NEW_SPEC)


def test_unset_optional_limits_keep_legacy_fingerprints(configured):
    config = _config(NEW_SPEC)
    legacy = _legacy(config)
    assert legacy["Labels"]["openwebui.com/agent-spec"] != config["Labels"]["openwebui.com/agent-spec"]
    stripped = copy.deepcopy(legacy)
    stripped["HostConfig"]["ShmSize"] = 0
    stripped["HostConfig"]["PidsLimit"] = 0
    assert backend._agent_config_fingerprint(stripped) == legacy["Labels"]["openwebui.com/agent-spec"]


def test_strict_match_still_reports_capacity_drift(configured):
    expected = _config(NEW_SPEC)
    actual = _inspect(_legacy(_config(OLD_SPEC)), ShmSize=64 * 1024**2, PidsLimit=None)
    matches, reason = backend._agent_container_matches(actual, expected)
    assert not matches and "differs" in reason


@pytest.mark.parametrize("drop", [(), ("PidsLimit",), ("ShmSize", "PidsLimit")])
def test_capacity_drift_is_adoptable(configured, drop):
    expected = _config(NEW_SPEC)
    old = _legacy(_config({**OLD_SPEC, "image": "wanglabai-executor:previous"}), drop=drop)
    actual = _inspect(old, ShmSize=64 * 1024**2, PidsLimit=None)
    assert backend._agent_container_matches(
        actual, expected, expected_image_id="new-id",
        allow_image_mismatch=True, allow_resource_drift=True,
    ) == (True, "")


@pytest.mark.parametrize(
    ("section", "field", "value", "reason"),
    [
        ("Config", "User", "0:0", "container user differs"),
        ("HostConfig", "CapAdd", ["SYS_ADMIN"], "CapAdd differs"),
        ("HostConfig", "SecurityOpt", ["seccomp=unconfined"], "SecurityOpt differs"),
        ("HostConfig", "MaskedPaths", [], "MaskedPaths differs"),
        ("HostConfig", "NetworkMode", "bridge", "network differs"),
    ],
)
def test_capacity_drift_mode_keeps_security_checks(configured, section, field, value, reason):
    expected = _config(NEW_SPEC)
    actual = _inspect(_legacy(_config(OLD_SPEC)))
    actual[section][field] = value
    matches, why = backend._agent_container_matches(
        actual, expected, allow_image_mismatch=True, allow_resource_drift=True,
    )
    assert not matches
    # The recomputed fingerprint covers these fields, so either check may fire.
    assert why in {reason, "label openwebui.com/agent-spec differs"}


def test_capacity_drift_mode_rejects_foreign_mounts_and_env(configured):
    expected = _config(NEW_SPEC)
    actual = _inspect(_legacy(_config(OLD_SPEC)))
    actual["HostConfig"]["Binds"][0] = "/another-user:/home/user"
    assert not backend._agent_container_matches(
        actual, expected, allow_image_mismatch=True, allow_resource_drift=True,
    )[0]
    actual = _inspect(_legacy(_config(OLD_SPEC)))
    actual["Config"]["Env"] = [
        "AGENT_WORKSPACE=/tmp" if value.startswith("AGENT_WORKSPACE=") else value
        for value in actual["Config"]["Env"]
    ]
    assert not backend._agent_container_matches(
        actual, expected, allow_image_mismatch=True, allow_resource_drift=True,
    )[0]


class Executor:
    def __init__(self, name, config, store, **host_defaults):
        self.name, self.store, self.deleted = name, store, False
        self.info = _inspect(config, **host_defaults)
        self.info["Id"], self.info["Name"] = name + "-id", "/" + name

    async def show(self):
        return copy.deepcopy(self.info)

    async def top(self, *, ps_args: str | None = None):
        # Only executor service processes: idle for the reaper.
        return {"Titles": ["PID", "CMD"], "Processes": [["1", "/usr/bin/tini -- /app/executor-entrypoint.sh"]]}

    async def start(self):
        self.info["State"]["Running"] = True

    async def stop(self, **_kwargs):
        self.info["State"]["Running"] = False

    async def delete(self, **_kwargs):
        self.deleted = True
        self.store.pop(self.name, None)


@pytest.fixture
def drifted_executor(configured, monkeypatch):
    service = backend.DockerBackend()
    name = service._container_name(POLICY, "first-user")
    store = {}
    old = Executor(
        name, _legacy(_config({**OLD_SPEC, "image": "wanglabai-executor:previous"})), store,
        ShmSize=64 * 1024**2, PidsLimit=None,
    )
    store[name] = old

    async def create(config, name):
        if name in store:
            raise backend.aiodocker.exceptions.DockerError(409, {"message": "name exists"})
        store[name] = Executor(name, config, store)
        return store[name]

    async def get(identifier):
        return next(item for item in store.values() if identifier in (item.name, item.info["Id"]))

    service._docker = SimpleNamespace(
        containers=SimpleNamespace(
            create=create, get=get,
            list=AsyncMock(side_effect=lambda **_kwargs: list(store.values())),
        ),
        images=SimpleNamespace(inspect=AsyncMock(side_effect=lambda image: {"Id": image + "-id"})),
    )
    monkeypatch.setattr(backend, "_prepare_agent_directory", lambda *_args: None)
    monkeypatch.setattr(service, "_wait_until_ready", AsyncMock())
    monkeypatch.setattr(service, "_adopted_spec", AsyncMock(return_value=NEW_SPEC))
    monkeypatch.setattr(
        service, "_seed_adopted_activity",
        AsyncMock(side_effect=lambda key, *_args: service._record_activity(key)),
    )
    return service, old, store


@pytest.mark.asyncio
async def test_first_access_adopts_executor_with_previous_limits(drifted_executor):
    service, old, _ = drifted_executor
    info = await service.provision("first-user", policy_id=POLICY, spec=NEW_SPEC)
    assert info["api_key"] == "original-key" and not old.deleted


@pytest.mark.asyncio
async def test_reconcile_adopts_then_idle_refresh_applies_new_limits(drifted_executor):
    service, old, store = drifted_executor
    await service.reconcile()
    key = service._key("first-user", POLICY)
    assert key in service._instances and not old.deleted
    assert (await service.refresh(only_idle=True)).skipped_active == 1

    service._activity[key] = time.monotonic() - 61
    assert (await service.refresh(only_idle=True)).refreshed == 1 and old.deleted
    await service.provision("first-user", policy_id=POLICY, spec=NEW_SPEC)
    host = next(iter(store.values())).info["HostConfig"]
    assert host["Memory"] == 32 * 1024**3
    assert host["NanoCpus"] == 16 * 10**9
    assert host["PidsLimit"] == 4096


def test_instance_host_follows_container_network_mode(configured):
    service = backend.DockerBackend()

    def container(mode, ports=None):
        info = {"Id": "id", "HostConfig": {"NetworkMode": mode},
                "NetworkSettings": {"Ports": ports or {}}}
        return SimpleNamespace(show=AsyncMock(return_value=info))

    import asyncio
    named = asyncio.run(service._extract_instance_info(container("wanglabai"), "exec-a", "k"))
    assert (named["host"], named["port"]) == ("exec-a", 8000)
    bridge = asyncio.run(service._extract_instance_info(
        container("bridge", {"8000/tcp": [{"HostPort": "49153"}]}), "exec-b", "k"))
    assert bridge["port"] == 49153 and bridge["host"] == backend.settings.docker_host


def test_unknown_network_profile_is_a_provisioning_error(configured, monkeypatch):
    monkeypatch.setattr(backend.settings, "network_profiles", {}, raising=False)
    with pytest.raises(backend.ProvisioningError, match="Unknown network profile"):
        _config({**NEW_SPEC, "network_profile": "lab-intranet"})


@pytest.mark.asyncio
@pytest.mark.parametrize("image", ["wanglabai-executor:latest", "wanglabai-executor"])
async def test_executor_moving_tag_never_pulls(drifted_executor, monkeypatch, image):
    service, _, store = drifted_executor
    store.clear()
    pull = AsyncMock()
    monkeypatch.setattr(backend, "ensure_docker_image", pull)
    monkeypatch.setattr(backend.settings, "image_pull_policy", "Always")
    info = await service.provision("first-user", policy_id=POLICY, spec={**NEW_SPEC, "image": image})
    assert info["instance_id"]
    service._docker.images.inspect.assert_awaited_with(image)
    pull.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_local_executor_fails_without_pull(drifted_executor, monkeypatch):
    service, _, store = drifted_executor
    store.clear()
    pull = AsyncMock()
    monkeypatch.setattr(backend, "ensure_docker_image", pull)
    service._docker.images.inspect.side_effect = backend.aiodocker.exceptions.DockerError(404, {"message": "missing"})
    with pytest.raises(backend.ProvisioningError, match="local Agent image"):
        await service.provision("first-user", policy_id=POLICY, spec={**NEW_SPEC, "image": "wanglabai-executor:latest"})
    pull.assert_not_awaited()
    assert not store
