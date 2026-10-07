"""Executor identities and sandbox settings are part of safe container reuse."""

import copy
import importlib.util
import sys
from pathlib import Path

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
