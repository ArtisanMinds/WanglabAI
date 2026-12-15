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


def process(pid, ppid, comm, command, *, state="S", wchan="do_wait"):
    return [str(pid), str(ppid), state, wchan, comm, command]


def detailed_top(*extra):
    return {
        # Real ps headers name both comm and args COMMAND.
        "Titles": ["PID", "PPID", "STAT", "WCHAN", "COMMAND", "COMMAND"],
        "Processes": [
            process(row[1], row[2], comm, row[3])
            for row, comm in zip(BASELINE, ["tini", "bash", "bash", "python3", "bash", "open-terminal", "uvicorn"])
        ] + list(extra),
    }


PROMPT = "/bin/bash --noprofile --norc -i"
WRAPPER = "/usr/bin/bwrap --ro-bind / / --unshare-pid --proc /proc -- /bin/bash --noprofile --norc -i"


def idle_prompt_tree(pid=50):
    return [
        process(pid, 12, "bwrap", WRAPPER, state="Ss", wchan="do_sys_poll"),
        process(pid + 1, pid, "bwrap", WRAPPER),
        process(pid + 2, pid + 1, "bash", PROMPT, state="S+", wchan="do_select"),
    ]


def test_service_processes_alone_are_idle():
    assert backend._executor_user_processes(top()) == []
    assert backend._executor_user_processes(detailed_top()) == []


def test_asyncio_gateway_and_user_uvicorn():
    gateway = (
        "/usr/local/bin/python3.12 /usr/local/bin/uvicorn gateway:app --loop asyncio "
        "--host 0.0.0.0 --port 8000 --no-access-log --log-level warning"
    )
    user_app = gateway.replace("gateway:app", "project:app")
    snapshot = detailed_top(process(50, 7, "uvicorn", gateway), process(51, 12, "uvicorn", user_app))
    assert backend._executor_user_processes(snapshot) == [user_app]


def test_retained_prompt_trees_are_idle():
    rows = [row for pid in range(50, 140, 3) for row in idle_prompt_tree(pid)]
    assert backend._executor_user_processes(detailed_top(*rows)) == []
    # Session leaders and reversed ps ordering do not change the process tree.
    rows[-1][2] = "Ss+"
    assert backend._executor_user_processes(detailed_top(*reversed(rows))) == []


@pytest.mark.parametrize("command,comm", [
    ("bash", "bash"), ("/bin/sh", "sh"), ("-bash", "bash"),
    ("/usr/bin/bash -il", "bash"), ("/bin/bash --norc -i", "bash"),
    ("/bin/bash --rcfile /usr/local/lib/python3.12/site-packages/open_terminal/workspace.bashrc -i", "bash"),
])
def test_known_prompt_shell_forms_are_idle(command, comm):
    row = process(50, 12, comm, command, state="S+", wchan="do_select")
    assert backend._executor_user_processes(detailed_top(row)) == []


@pytest.mark.parametrize("command,comm,state,wchan", [
    (PROMPT, "bash", "R+", "-"),  # CPU-bound shell builtin
    (PROMPT, "bash", "S+", "do_wait"),  # child/builtin wait is not a prompt
    (PROMPT, "bash", "S+", "hrtimer_nanosleep"),
    (PROMPT, "bash", "S", "do_select"),  # background shell
    (PROMPT, "bash", "T+", "do_select"),  # stopped job
    (PROMPT, "bash", "S+", "-"),  # unavailable kernel metadata
    ("bash -c 'while :; do :; done'", "bash", "S+", "do_select"),
    ("bash -ic 'read -t 600 value'", "bash", "S+", "do_select"),
    ("bash -i train.sh", "bash", "S+", "do_select"),
    ("bash train.sh", "bash", "S+", "do_select"),
    ("bash -s", "bash", "S+", "do_select"),
    ("bash --noprofile --norc", "bash", "S+", "do_select"),
    ("bash -l", "bash", "S+", "do_select"),
    ("bash --rcfile /tmp/custom -i", "bash", "S+", "do_select"),
    ("/tmp/bash -i", "bash", "S+", "do_select"),
    (PROMPT, "other-program", "S+", "do_select"),
    ("bash -i '", "bash", "S+", "do_select"),
    ("sleep 600", "sleep", "S+", "do_select"),
    ("sleep 1", "sleep", "S", "hrtimer_nanosleep"),
    ("python3 train.py", "python3", "S", "futex_wait_queue"),
    ("node server.js", "node", "S", "do_epoll_wait"),
])
def test_sleeping_or_shell_shaped_work_is_protected(command, comm, state, wchan):
    row = process(99, 12, comm, command, state=state, wchan=wchan)
    assert backend._executor_user_processes(detailed_top(row)) == [command]


def test_live_child_keeps_prompt_and_all_wrappers_busy():
    tree = idle_prompt_tree()
    job = process(53, 52, "python3", "python3 train.py", wchan="futex_wait_queue")
    assert backend._executor_user_processes(detailed_top(*tree, job)) == [
        WRAPPER, WRAPPER, PROMPT, "python3 train.py",
    ]


def test_wrapper_with_idle_prompt_and_background_job_is_busy():
    tree = idle_prompt_tree()
    job = process(53, 51, "node", "node server.js", wchan="do_epoll_wait")
    assert backend._executor_user_processes(detailed_top(*tree, job)) == [
        WRAPPER, WRAPPER, "node server.js",
    ]


@pytest.mark.parametrize("state,wchan,comm,command,has_prompt", [
    ("S", "do_wait", "bwrap", WRAPPER, False),  # no surviving idle child
    ("R", "-", "bwrap", WRAPPER, True),
    ("S", "-", "bwrap", WRAPPER, True),
    ("S", "do_wait", "bash", "bash -c 'wait'", True),
    ("S", "do_wait", "bwrap", "/tmp/bwrap -- bash -i", True),
])
def test_wrapper_pruning_requires_known_sleeping_wrapper(state, wchan, comm, command, has_prompt):
    row = process(50, 12, comm, command, state=state, wchan=wchan)
    prompt = process(52, 50, "bash", PROMPT, state="S+", wchan="do_select")
    extra = [prompt] if has_prompt else []
    assert backend._executor_user_processes(detailed_top(row, *extra)) == [command]


def test_zombie_child_does_not_keep_prompt_tree_alive():
    zombie = process(53, 52, "python3", "[python3] <defunct>", state="Z", wchan="-")
    assert backend._executor_user_processes(detailed_top(*idle_prompt_tree(), zombie)) == []


def test_only_service_retry_sleep_is_baseline():
    retry = process(50, 8, "sleep", "sleep 1", wchan="hrtimer_nanosleep")
    assert backend._executor_user_processes(detailed_top(retry)) == []
    assert backend._executor_user_processes(top(["1000", "50", "12", "sleep 1"])) == ["sleep 1"]


def test_old_top_shape_cannot_prove_a_shell_is_idle():
    assert backend._executor_user_processes(top(["1000", "50", "12", PROMPT])) == [PROMPT]


@pytest.mark.parametrize("missing", ["PID", "PPID", "STAT", "WCHAN"])
def test_missing_process_metadata_protects_prompt_tree(missing):
    snapshot = detailed_top(*idle_prompt_tree())
    column = snapshot["Titles"].index(missing)
    snapshot["Titles"].pop(column)
    for row in snapshot["Processes"]:
        row.pop(column)
    assert backend._executor_user_processes(snapshot) == [WRAPPER, WRAPPER, PROMPT]


@pytest.mark.parametrize("malformation", ["missing-command", "missing-pid", "duplicate-pid"])
def test_incomplete_tree_is_treated_as_busy(malformation):
    snapshot = detailed_top(*idle_prompt_tree())
    if malformation == "missing-command":
        snapshot["Processes"].append(["60", "52", "S", "do_wait", "python3"])
    elif malformation == "missing-pid":
        snapshot["Processes"][-1][0] = "?"
    else:
        snapshot["Processes"][-1][0] = snapshot["Processes"][-2][0]
    assert backend._executor_user_processes(snapshot)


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


@pytest.mark.parametrize("snapshot", [None, {}, {"Titles": ["CMD"]}, {"Titles": ["CMD"], "Processes": None}])
def test_missing_process_output_is_treated_as_busy(snapshot):
    assert backend._executor_user_processes(snapshot)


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

    processes["top_mock"] = AsyncMock(side_effect=lambda **kwargs: processes["top"])

    async def get(_id):
        return SimpleNamespace(top=processes["top_mock"])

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


def test_idle_prompt_tree_can_be_reaped_using_detailed_top(service):
    instance, key, processes = service
    processes["top"] = detailed_top(*idle_prompt_tree())
    idle_for(instance, key, 16 * 60 + 1)
    asyncio.run(instance._reap_idle())
    instance.teardown.assert_awaited_once()
    processes["top_mock"].assert_awaited_once_with(
        ps_args="-eo pid,ppid,stat,wchan:40,comm,args"
    )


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


def test_passive_route_discovery_only_reads_tracked_runtime(monkeypatch):
    from wangh.runtime import terminals_proxy

    key = ("a" * 64, "wanglabai", "default")
    state = SimpleNamespace(
        _key=lambda user, policy, context: (user, policy, context),
        _instances={key: {"instance_id": "executor", "host": "executor", "port": 8000, "api_key": "key"}},
        _specs={key: {"storage_mode": "workspace"}},
        status=AsyncMock(return_value="running"),
        touch_activity=AsyncMock(side_effect=AssertionError("passive discovery cannot touch")),
    )
    resolve = AsyncMock(side_effect=AssertionError("passive discovery cannot provision"))
    monkeypatch.setattr(terminals_proxy, "_resolve_instance", resolve)
    monkeypatch.setattr(terminals_proxy, "_resolve_policy_spec", resolve)
    monkeypatch.setattr(terminals_proxy.settings, "docker_network", "wanglabai")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(backend=state)))

    def call(user):
        return asyncio.run(terminals_proxy.resolve_agent_runtime_route(request, {
            "user_id": user, "policy_id": "wanglabai", "context_id": "chat:x", "provision": False,
        }))

    assert call("a" * 64) == {"direct": True, "url": "http://executor:8000", "api_key": "key",
        "instance_id": "executor", "policy_id": "wanglabai", "context_id": "default"}
    with pytest.raises(terminals_proxy.HTTPException) as error:
        call("b" * 64)
    assert error.value.status_code == 404
    resolve.assert_not_awaited()
    state.touch_activity.assert_not_awaited()
