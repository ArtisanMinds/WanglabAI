"""Executor identities and sandbox settings are part of safe container reuse."""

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
    "terminal_isolation_backend", _ROOT / "runtime/terminals_backend.py"
)
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("TERMINALS_INSTANCE_NAMESPACE", "wanglabai-rc13")
    monkeypatch.setenv("TERMINALS_AGENT_CONTAINER_UID", "1000")
    monkeypatch.setenv("TERMINALS_AGENT_CONTAINER_GID", "1000")
    # Adoption tests use a one-minute idle policy; the reaper grace is tested separately.
    monkeypatch.setenv("TERMINALS_AGENT_IDLE_GRACE_SECONDS", "0")
    monkeypatch.setattr(backend.settings, "docker_network", "wanglabai-rc13")

    def config(user):
        return backend._agent_container_config(
            user,
            "wanglabai-rc13",
            "default",
            {"image": "wanglabai-executor:rc32-isolation-test"},
            "test-executor-key",
            backend._WorkspaceQuotaState(None, 1024**3, False),
        )

    return config


def test_executor_users_have_disjoint_private_mounts(configured):
    first = configured("first-user")
    second = configured("second-user")
    first_sources = {bind.split(":", 1)[0] for bind in first["HostConfig"]["Binds"]}
    second_sources = {bind.split(":", 1)[0] for bind in second["HostConfig"]["Binds"]}
    assert first_sources.isdisjoint(second_sources)
    assert len(first_sources) == len(second_sources) == 2
    assert first["User"] == "1000:1000"
    assert first["HostConfig"]["CapDrop"] == ["ALL"]
    assert first["HostConfig"]["ShmSize"] == 512 * 1024**2
    assert "IpcMode" not in first["HostConfig"]
    assert "no-new-privileges" in first["HostConfig"]["SecurityOpt"]
    assert first["HostConfig"]["ReadonlyPaths"] == []
    assert all(path.startswith("/sys/") for path in first["HostConfig"]["MaskedPaths"])


@pytest.mark.parametrize(
    ("section", "field", "value", "reason"),
    [
        ("Config", "User", "0:0", "container user differs"),
        ("HostConfig", "CapAdd", ["SYS_ADMIN"], "CapAdd differs"),
        ("HostConfig", "CapDrop", [], "CapDrop differs"),
        ("HostConfig", "SecurityOpt", ["seccomp=unconfined"], "SecurityOpt differs"),
        ("HostConfig", "MaskedPaths", ["/proc/keys"], "MaskedPaths differs"),
        ("HostConfig", "ReadonlyPaths", ["/proc/sys"], "ReadonlyPaths differs"),
        ("HostConfig", "ShmSize", 64 * 1024**2, "ShmSize differs"),
    ],
)
def test_executor_with_changed_security_settings_is_not_reused(
    configured, section, field, value, reason
):
    expected = configured("first-user")
    actual = {
        "Config": {
            key: copy.deepcopy(value)
            for key, value in expected.items()
            if key != "HostConfig"
        },
        "HostConfig": copy.deepcopy(expected["HostConfig"]),
    }
    assert backend._agent_container_matches(actual, expected) == (True, "")
    actual[section][field] = value
    assert backend._agent_container_matches(actual, expected) == (False, reason)


def test_rolling_image_adoption_still_checks_full_private_spec(configured):
    expected = configured("first-user")
    old = copy.deepcopy(expected)
    old["Image"] = "wanglabai-executor:previous-release"
    old["Labels"]["openwebui.com/agent-spec"] = backend._agent_config_fingerprint(old)
    actual = {
        "Config": {key: value for key, value in old.items() if key != "HostConfig"},
        "HostConfig": old["HostConfig"],
        "Image": "old-image-id",
    }
    assert not backend._agent_container_matches(actual, expected)[0]
    assert backend._agent_container_matches(
        actual, expected, expected_image_id="new-image-id", allow_image_mismatch=True
    ) == (True, "")
    actual["HostConfig"]["Binds"][0] = "/another-user:/home/user"
    assert backend._agent_container_matches(
        actual, expected, allow_image_mismatch=True
    ) == (False, "private mounts differ")


class ExistingExecutor:
    def __init__(self, name, config, store):
        self.name = name
        self.store = store
        self.deleted = False
        self.info = {
            "Id": name + "-id",
            "Name": "/" + name,
            "Config": {key: copy.deepcopy(value) for key, value in config.items() if key != "HostConfig"},
            "HostConfig": copy.deepcopy(config["HostConfig"]),
            "Image": config["Image"] + "-id",
            "State": {"Running": True},
        }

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
def rolling_executor(configured, monkeypatch):
    spec = {
        "storage_mode": "workspace", "image": "wanglabai-executor:next-release",
        "idle_timeout_minutes": 1,
    }
    service = backend.DockerBackend()
    name = service._container_name("wanglabai-rc13", "first-user")
    config = backend._agent_container_config(
        "first-user", "wanglabai-rc13", "default",
        {**spec, "image": "wanglabai-executor:previous-release"},
        "original-key",
        backend._WorkspaceQuotaState(None, 0, False, scope=backend._agent_quota_scope()),
    )
    store = {}
    old = ExistingExecutor(name, config, store)
    store[name] = old

    async def create(config, name):
        if name in store:
            raise backend.aiodocker.exceptions.DockerError(409, {"message": "name exists"})
        container = ExistingExecutor(name, config, store)
        store[name] = container
        return container

    async def get(identifier):
        return next(item for item in store.values() if identifier in (item.name, item.info["Id"]))

    async def inspect(image):
        return {"Id": image + "-id"}

    service._docker = SimpleNamespace(
        containers=SimpleNamespace(
            create=create, get=get,
            list=AsyncMock(side_effect=lambda **_kwargs: list(store.values())),
        ),
        images=SimpleNamespace(inspect=inspect),
    )
    monkeypatch.setattr(backend, "_prepare_agent_directory", lambda *_args: None)
    monkeypatch.setattr(service, "_wait_until_ready", AsyncMock())
    monkeypatch.setattr(service, "_adopted_spec", AsyncMock(return_value=spec))
    monkeypatch.setattr(service, "_seed_adopted_activity", AsyncMock(side_effect=lambda key, *_args: service._record_activity(key)))
    return service, spec, old, store


@pytest.mark.asyncio
async def test_first_access_adopts_running_old_image_without_deleting(rolling_executor):
    service, spec, old, _ = rolling_executor
    info = await service.provision("first-user", policy_id="wanglabai-rc13", spec=spec)
    assert info["api_key"] == "original-key"
    assert info["instance_id"] == old.info["Id"]
    assert not old.deleted


@pytest.mark.asyncio
async def test_reconcile_adopts_old_image_and_idle_refresh_preserves_data(rolling_executor):
    service, spec, old, store = rolling_executor
    workspace = backend._agent_workspace_path("first-user")
    workspace.mkdir(parents=True)
    (workspace / "keep.txt").write_text("persistent user work")
    await service.reconcile()
    key = service._key("first-user", "wanglabai-rc13")
    assert key in service._instances
    assert (await service.refresh(only_idle=True)).skipped_active == 1
    assert not old.deleted

    service._activity[key] = time.monotonic() - 61
    refreshed = await service.refresh(only_idle=True)
    assert refreshed.refreshed == 1 and old.deleted
    assert (workspace / "keep.txt").read_text() == "persistent user work"
    await service.provision("first-user", policy_id="wanglabai-rc13", spec=spec)
    replacement = next(iter(store.values()))
    assert replacement.info["Config"]["Image"] == spec["image"]
    assert replacement.info["HostConfig"]["Binds"] == old.info["HostConfig"]["Binds"]
    assert (workspace / "keep.txt").read_text() == "persistent user work"


@pytest.mark.asyncio
async def test_running_container_with_wrong_mounts_is_preserved_but_not_adopted(rolling_executor):
    service, spec, old, _ = rolling_executor
    old.info["HostConfig"]["Binds"][0] = "/another-user:/home/user"
    with pytest.raises(RuntimeError, match="private mounts differ"):
        await service.provision("first-user", policy_id="wanglabai-rc13", spec=spec)
    assert not old.deleted
    await service.reconcile()
    assert not service._instances and not old.deleted


def test_isolated_extra_mount_uses_existing_user_and_instance_paths():
    from terminals.utils.docker_mounts import parse_docker_mounts

    mount, shared = parse_docker_mounts(
        '[{"source":"/fixture/data","target":"/data","isolated":true},'
        '{"source":"/fixture/shared","target":"/shared"}]'
    )
    first_name = backend.DockerBackend._container_name('default', 'first-user', 'chat:one')
    second_name = backend.DockerBackend._container_name('default', 'first-user', 'chat:two')
    first = mount.for_instance('first-user', first_name, 'chat:one')
    second = mount.for_instance('first-user', second_name, 'chat:two')
    assert first['Source'] == '/fixture/data/' + first_name
    assert second['Source'] == '/fixture/data/' + second_name
    assert first['Source'] != second['Source']
    assert first['ReadOnly'] is True
    assert first['BindOptions'] == {'CreateMountpoint': True}
    assert mount.for_instance('first-user', first_name, 'default')['Source'] == '/fixture/data/first-user'
    assert mount.for_instance('second-user', second_name, 'default')['Source'] == '/fixture/data/second-user'
    assert shared.for_instance('first-user', first_name, 'chat:one') == {
        'Type': 'bind', 'Source': '/fixture/shared', 'Target': '/shared', 'ReadOnly': True,
    }
