"""An executor shares its DSH session's idle clock and is never reaped while busy."""

import asyncio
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
    "executor_idle_backend", _ROOT / "runtime/terminals_backend.py"
)
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)

BASELINE = [
    ["1000", "1", "0", "/usr/bin/tini -- /app/executor-entrypoint.sh"],
    ["1000", "7", "1", "bash /app/executor-entrypoint.sh"],
    ["1000", "8", "7", "bash /app/executor-entrypoint.sh"],
    ["1000", "9", "8", "python3 /opt/wangh/browser_egress_proxy.py"],
    ["1000", "10", "7", "/bin/bash /app/open-terminal-entrypoint.sh run --host 127.0.0.1 --port 8001 --cwd /home/user/workspace"],
    ["1000", "11", "10", "/usr/local/bin/python3.12 /usr/local/bin/open-terminal run --host 127.0.0.1 --port 8001 --cwd /home/user/workspace"],
    ["1000", "12", "7", "/usr/local/bin/python3 /usr/local/bin/uvicorn gateway:app --host 0.0.0.0 --port 8000 --no-access-log --log-level warning"],
]


def top(*extra):
    return {"Titles": ["UID", "PID", "PPID", "CMD"], "Processes": [*BASELINE, *extra]}


def test_service_processes_alone_are_idle():
    assert backend._executor_user_processes(top()) == []


@pytest.mark.parametrize(
    "command",
    [
        "bwrap --unshare-pid --ro-bind / / -- bash -lc npm run dev",
        "python3 train.py",
        "/usr/lib/chromium/chromium --headless=new --remote-debugging-port=0",
        "/usr/local/bin/python3 /usr/local/bin/uvicorn app:app --port 5000",
        "sleep 600",
    ],
)
def test_user_work_keeps_the_executor(command):
    assert backend._executor_user_processes(top(["1000", "99", "12", command])) == [command]


def test_unknown_docker_top_layout_is_treated_as_busy():
    assert backend._executor_user_processes({"Titles": ["PID"], "Processes": [["1"]]})


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("TERMINALS_AGENT_IDLE_GRACE_SECONDS", "60")
    instance = backend.DockerBackend()
    key = instance._key("user", "wanglabai")
    instance._instances[key] = {"instance_id": "executor-id", "instance_name": "executor"}
    instance._specs[key] = {"storage_mode": "workspace", "idle_timeout_minutes": 15}
    instance._record_activity(key)
    instance.teardown = AsyncMock()
    monkeypatch.setattr(backend, "terminal_last_active_at", AsyncMock(return_value=None), raising=False)
    base = sys.modules["terminals.backends.base"]
    monkeypatch.setattr(base, "terminal_last_active_at", AsyncMock(return_value=None))
    monkeypatch.setattr(base, "reset_due_for", AsyncMock(return_value=False))
    processes = {"top": top()}

    async def get(_id):
        return SimpleNamespace(top=AsyncMock(side_effect=lambda: processes["top"]))

    instance._docker = SimpleNamespace(containers=SimpleNamespace(get=get))
    return instance, key, processes


def idle_for(instance, key, seconds):
    instance._activity[key] = time.monotonic() - seconds


def test_grace_keeps_the_executor_behind_its_dsh_session(service):
    instance, key, _ = service
    idle_for(instance, key, 15 * 60 + 30)
    asyncio.run(instance._reap_idle())
    instance.teardown.assert_not_awaited()
    idle_for(instance, key, 15 * 60 + 61)
    asyncio.run(instance._reap_idle())
    instance.teardown.assert_awaited_once()


def test_running_background_job_is_activity_not_idleness(service):
    instance, key, processes = service
    processes["top"] = top(["1000", "50", "12", "bwrap -- python3 long_job.py"])
    idle_for(instance, key, 3 * 3600)
    asyncio.run(instance._reap_idle())
    instance.teardown.assert_not_awaited()
    assert time.monotonic() - instance._activity[key] < 5  # the clock restarted
    processes["top"] = top()
    idle_for(instance, key, 16 * 60 + 1)
    asyncio.run(instance._reap_idle())
    instance.teardown.assert_awaited_once()


def test_idle_refresh_also_respects_running_work(service):
    instance, key, processes = service
    processes["top"] = top(["1000", "50", "12", "node server.js"])
    idle_for(instance, key, 3 * 3600)
    instance.status = AsyncMock(return_value="running")
    result = asyncio.run(instance.refresh(only_idle=True))
    assert result.skipped_active == 1 and result.refreshed == 0


def test_uninspectable_executor_is_kept_and_vanished_one_is_not(service):
    instance, key, _ = service
    info = instance._instances[key]

    async def failing(status):
        async def get(_id):
            raise backend.aiodocker.exceptions.DockerError(status, {"message": "x"})
        instance._docker = SimpleNamespace(containers=SimpleNamespace(get=get))
        return await instance.has_running_work(key, info)

    assert asyncio.run(failing(500)) is True
    assert asyncio.run(failing(404)) is False


def test_openwebui_workspace_root_is_checked_not_overwritten(monkeypatch, tmp_path):
    monkeypatch.setenv("TERMINALS_AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TERMINALS_AGENT_WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(backend.settings, "docker_network", "wanglabai")
    state = backend._WorkspaceQuotaState(None, 0, False)

    def config(env):
        return backend._agent_container_config(
            "user", "wanglabai", "default", {"image": "executor:test", "env": env}, "key", state,
        )

    built = config({"AGENT_WORKSPACE": "/home/user/workspace/"})
    assert "AGENT_WORKSPACE=/home/user/workspace" in built["Env"]
    assert built["HostConfig"]["Binds"][1].endswith(":/home/user/workspace")
    with pytest.raises(backend.ProvisioningError, match="workspace mount"):
        config({"AGENT_WORKSPACE": "/srv/elsewhere"})


def test_activity_endpoint_touches_only_tracked_executors(monkeypatch):
    from wangh.runtime import terminals_proxy

    touched = []
    state = SimpleNamespace(
        _key=lambda user, policy, context: (user, policy, context),
        _instances={("a" * 64, "wanglabai", "default"): {}},
        touch_activity=AsyncMock(side_effect=lambda *args, **kwargs: touched.append(args)),
    )
    monkeypatch.setattr(terminals_proxy, "_resolve_policy_spec", AsyncMock(
        return_value=("wanglabai", {"storage_mode": "workspace"})
    ))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(backend=state)))

    def call(user):
        return asyncio.run(terminals_proxy.record_agent_runtime_activity(
            request, {"user_id": user, "policy_id": "wanglabai", "context_id": "chat:x"}
        ))

    assert call("a" * 64) == {"tracked": True}
    assert call("b" * 64) == {"tracked": False}
    assert touched == [("a" * 64,)]
    with pytest.raises(terminals_proxy.HTTPException):
        call("not-a-key")
