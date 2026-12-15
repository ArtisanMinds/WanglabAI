import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from wangh.runtime import gateway


@pytest.mark.asyncio
@pytest.mark.parametrize("managed", [False, True])
async def test_executor_control_is_binary_duplex_with_independent_eof(tmp_path, monkeypatch, managed):
    if managed and shutil.which("bwrap") is None:
        pytest.skip("bubblewrap is not installed")
    cwd = tmp_path / "conversation"
    cwd.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("OPEN_TERMINAL_WORKSPACE_TERMINAL", str(managed))
    claims = {"run": "control-run", "session": "control-session", "cwd": str(cwd)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    child = """import os,socket,time
s=socket.socket(fileno=7)
print(os.environ['DSH_SUBPROCESS_CONTROL'], flush=True)
os.write(2,b'separate stderr')
while chunk:=s.recv(65536): s.sendall(chunk)
s.shutdown(socket.SHUT_WR)
time.sleep(10)
"""
    created = await gateway.executor_spawn_process(JsonRequest({
        "argv": [sys.executable, "-c", child], "cwd": str(cwd), "graceMs": 1000,
        "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe", "control": "pipe"},
    }))
    process_id = created["id"]
    managed = gateway._executor_processes[process_id]
    payload = bytes(range(256)) * 1024
    try:
        await gateway.executor_process_input(JsonRequest({"channel": "control", "data": base64.b64encode(payload).decode()}), process_id)
        await gateway.executor_process_input(JsonRequest({"channel": "control", "data": "", "close": True}), process_id)
        result = bytearray()
        for _ in range(100):
            polled = await gateway.executor_poll_process(JsonRequest({"controlOffset": len(result), "waitMs": 10}), process_id)
            assert polled["control"]["lossy"] is False
            result.extend(base64.b64decode(polled["control"]["data"]))
            if polled["control"]["eof"]:
                break
        else:
            pytest.fail("control EOF must be visible while the child is alive")
        assert result == payload
        assert polled["outcome"] is None
        assert base64.b64decode(polled["stdout"]["data"]) == b"pipe\n"
        assert base64.b64decode(polled["stderr"]["data"]) == b"separate stderr"
    finally:
        await managed.terminate()
        gateway._executor_processes.pop(process_id, None)
    assert managed.process.returncode < 0


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [16 * 1024 * 1024 + 13, 20 * 1024 * 1024 + 13])
@pytest.mark.parametrize("cancel", [False, True])
async def test_executor_control_backpressure_preserves_more_than_transport_buffer(tmp_path, monkeypatch, size, cancel):
    claims = {"run": "control-run", "session": "control-session", "cwd": str(tmp_path)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    child = f"import socket; s=socket.socket(fileno=7); s.sendall(b'x'*{size}); s.shutdown(socket.SHUT_WR)"
    created = await gateway.executor_spawn_process(JsonRequest({
        "argv": [sys.executable, "-c", child], "cwd": str(tmp_path), "graceMs": 50,
        "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe", "control": "pipe"},
    }))
    managed = gateway._executor_processes[created["id"]]
    try:
        for _ in range(200):
            if managed.control_output.total_bytes >= managed.control_output.max_bytes - 65536:
                break
            await asyncio.sleep(0.01)
        assert 16 * 1024 * 1024 - 65536 <= managed.control_output.total_bytes <= 16 * 1024 * 1024
        assert managed.control_output.base_offset == 0
        if size < 17 * 1024 * 1024:
            for _ in range(100):
                if managed.process.returncode is not None:
                    break
                await asyncio.sleep(.01)
            assert managed.process.returncode == 0
            await asyncio.sleep(.1)
            assert managed.done.done() is False
        if cancel:
            assert await asyncio.wait_for(gateway.executor_terminate_process(JsonRequest({}), created["id"]), 2) == {"status": True}
            assert managed.process.returncode is not None
            assert managed.control_eof is True
            assert managed.done.exception() is None
            return
        received = bytearray()
        for _ in range(200):
            polled = await gateway.executor_poll_process(JsonRequest({"controlOffset": len(received), "waitMs": 10}), created["id"])
            assert polled["control"]["lossy"] is False
            received.extend(base64.b64decode(polled["control"]["data"]))
            if polled["control"]["eof"]:
                break
        assert received == b"x" * size
        assert polled["control"]["eof"] is True
        managed.read_control(0)
        assert managed.control_offset > 0
    finally:
        await managed.terminate()
        gateway._executor_processes.pop(created["id"], None)


@pytest.mark.asyncio
async def test_executor_control_reset_with_unread_input_ends_and_cleans_process(tmp_path, monkeypatch):
    claims = {"run": "control-run", "session": "control-session", "cwd": str(tmp_path)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    child = "import socket,time; s=socket.socket(fileno=7); s.sendall(b'ready'); time.sleep(.2); s.close(); time.sleep(10)"
    created = await gateway.executor_spawn_process(JsonRequest({
        "argv": [sys.executable, "-c", child], "cwd": str(tmp_path), "graceMs": 1000,
        "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe", "control": "pipe"},
    }))
    managed = gateway._executor_processes[created["id"]]
    try:
        while managed.control_output.total_bytes < 5:
            await asyncio.sleep(.005)
        await managed.write_control(b"unread input", False)
        for _ in range(100):
            if managed.control_eof:
                break
            await asyncio.sleep(.01)
        assert managed.control_eof is True
        assert managed.process.returncode is None
        assert await gateway.executor_terminate_process(JsonRequest({}), created["id"]) == {"status": True}
        assert managed.process.returncode < 0
        assert managed.done.exception() is None
    finally:
        await managed.terminate()
        gateway._executor_processes.pop(created["id"], None)


@pytest.mark.asyncio
async def test_executor_control_pending_write_settles_when_process_is_cancelled(tmp_path, monkeypatch):
    claims = {"run": "control-run", "session": "control-session", "cwd": str(tmp_path)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    created = await gateway.executor_spawn_process(JsonRequest({
        "argv": [sys.executable, "-c", "import time; time.sleep(10)"], "cwd": str(tmp_path), "graceMs": 100,
        "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe", "control": "pipe"},
    }))
    managed = gateway._executor_processes[created["id"]]
    writing = asyncio.create_task(managed.write_control(b"x" * (1024 * 1024), False))
    try:
        await asyncio.sleep(.05)
        assert writing.done() is False
        await asyncio.wait_for(managed.terminate(), 2)
        with pytest.raises(gateway.HTTPException) as error:
            await asyncio.wait_for(writing, 2)
        assert error.value.status_code == 409
        assert managed.done.exception() is None
    finally:
        await managed.terminate()
        await asyncio.gather(writing, return_exceptions=True)
        gateway._executor_processes.pop(created["id"], None)


@pytest.mark.asyncio
async def test_executor_control_spawn_failure_closes_descriptors_and_rejects_marker(tmp_path, monkeypatch):
    claims = {"run": "control-run", "session": "control-session", "cwd": str(tmp_path)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    body = {"argv": ["/nonexistent-wanglab-control-test"], "cwd": str(tmp_path), "graceMs": 100,
            "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe", "control": "pipe"}}
    before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(Exception) as error:
        await gateway.executor_spawn_process(JsonRequest(body))
    assert error.value.status_code == 400
    assert len(os.listdir("/proc/self/fd")) == before
    body["env"] = {"dsh_subprocess_control": "pipe"}
    with pytest.raises(Exception, match="reserved"):
        await gateway.executor_spawn_process(JsonRequest(body))


class JsonRequest(SimpleNamespace):
    def __init__(self, body, *, headers=None):
        super().__init__(headers=headers or {})
        self.body = body

    async def json(self):
        return self.body


async def _poll_terminal(terminal_id: str, *, attempts: int = 80):
    output = bytearray()
    offset = 0
    outcome = None
    for _ in range(attempts):
        polled = await gateway.executor_poll_terminal(
            JsonRequest({"offset": offset, "waitMs": 100}), terminal_id
        )
        frame = polled["output"]
        output.extend(base64.b64decode(frame["data"]))
        offset = int(frame["next_offset"])
        outcome = polled["outcome"]
        if outcome is not None:
            break
    return output.decode("utf-8", errors="replace"), outcome


async def _run_executor_process(argv, cwd: Path, *, env=None):
    created = await gateway.executor_spawn_process(
        JsonRequest(
            {
                "argv": argv,
                "cwd": str(cwd),
                "env": env,
                "graceMs": 1000,
                "stdio": {
                    "stdin": "ignore",
                    "stdout": {"maxBytes": 65536},
                    "stderr": {"maxBytes": 65536},
                },
            }
        )
    )
    process_id = str(created["id"])
    managed = gateway._executor_processes[process_id]
    try:
        await asyncio.wait_for(asyncio.shield(managed.done), timeout=5)
        result = await gateway.executor_poll_process(
            JsonRequest({"stdoutOffset": 0, "stderrOffset": 0, "waitMs": 0}),
            process_id,
        )
        assert result["outcome"] == {"exit_code": 0, "signal": None}
        assert base64.b64decode(result["stderr"]["data"]) == b""
        return base64.b64decode(result["stdout"]["data"]).decode("utf-8")
    finally:
        await managed.terminate()
        gateway._executor_processes.pop(process_id, None)


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
@pytest.mark.parametrize("mode", ["workspace-write", "read-only", "danger-full-access"])
async def test_managed_executor_process_and_pty_use_signed_workspace(tmp_path, monkeypatch, mode):
    workspace = tmp_path / "workspace"
    selected = workspace / ".wangh" / "chats" / "selected"
    other = selected.with_name("other")
    cwd = selected / "subdirectory"
    cwd.mkdir(parents=True)
    other.mkdir()
    (selected / "own.txt").write_text("visible")
    (other / "private.txt").write_text("private")
    (selected / "shortcut").symlink_to(other, target_is_directory=True)
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("OPEN_TERMINAL_WORKSPACE_TERMINAL", "true")
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: {
        "run": "run", "session": "session", "cwd": str(selected), "sandbox_mode": mode,
    })
    command = (
        'test -r ../own.txt && printf "read-selected\\n"; '
        'test -r ../../other/private.txt && printf "read-other\\n"; '
        'test -r ../shortcut/private.txt && printf "read-alias\\n"; '
        '(printf written > ../output.txt) 2>/dev/null && printf "write-selected\\n"; true'
    )
    native_profile = [
        "/usr/bin/bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid",
        "--proc", "/proc", "--die-with-parent", "--bind", "/tmp", "/tmp",
        "--bind", str(workspace), str(workspace), "--",
    ]
    # Feed the existing DSH wrapper with a broad grant. The signed scope still
    # controls the mount, and a bare PTY uses the same restriction.
    argv = ["/bin/sh", "-c", command]
    output = await _run_executor_process(argv if mode == "danger-full-access" else [*native_profile, *argv], cwd)
    terminal = await gateway.executor_spawn_terminal(JsonRequest({
        "argv": argv, "cwd": str(cwd), "rows": 24, "cols": 80, "graceMs": 1000,
    }))
    terminal_id = terminal["id"]
    try:
        terminal_output, outcome = await _poll_terminal(terminal_id)
        assert outcome == {"exit_code": 0, "signal": None}
        for result in (output, terminal_output):
            assert "read-selected" in result
            assert ("read-other" in result) == (mode == "danger-full-access")
            assert ("read-alias" in result) == (mode == "danger-full-access")
            assert ("write-selected" in result) == (mode != "read-only")
    finally:
        await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
        gateway._executor_terminals.pop(terminal_id, None)


@pytest.mark.asyncio
async def test_executor_preserves_temporary_files_across_tool_processes(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    temporary = workspace / ".wangh-runtime" / "tmp"
    temporary.mkdir(parents=True)
    claims = {"run": "run-a", "session": "session-a", "cwd": str(workspace)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    environment = {"TMPDIR": str(temporary)}
    await _run_executor_process(
        ["/bin/sh", "-c", "printf 'invoice subtotal: 125.00' > \"$TMPDIR/invoice.txt\""],
        workspace,
        env=environment,
    )
    claims["run"] = "run-b"
    text = await _run_executor_process(
        ["/bin/sh", "-c", "cat \"$TMPDIR/invoice.txt\""],
        workspace,
        env=environment,
    )
    assert text == "invoice subtotal: 125.00"
    assert gateway._executor_fs_operation(
        claims,
        {"action": "readText", "target": str(temporary / "invoice.txt")},
    )["content"] == text


@pytest.mark.asyncio
async def test_executor_spill_is_readable_by_a_later_tool_process(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    claims = {"run": "run-a", "session": "parent-session", "cwd": str(workspace)}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    content = "invoice subtotal: 125.00\n" * 600
    saved = gateway._executor_fs_operation(
        claims,
        {
            "action": "spillText",
            "ownerSessionId": "parent-session/child:extract-pdf",
            "suggestedName": "read-output.txt",
            "content": content,
        },
    )
    assert await _run_executor_process(
        ["/bin/cat", saved["path"]], workspace
    ) == content
    assert gateway._executor_fs_operation(
        claims, {"action": "readText", "target": saved["path"]}
    )["content"] == content


@pytest.mark.asyncio
async def test_executor_terminal_runs_in_claimed_cwd(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    cwd.mkdir(parents=True)
    claims = {
        "v": 1,
        "run": "run-a",
        "session": "session-a",
        "cwd": str(cwd),
        "exp": 1,
    }
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)

    created = await gateway.executor_spawn_terminal(
        JsonRequest(
            {
                "argv": ["/bin/sh"],
                "cwd": str(cwd),
                "env": {"TERM": "dumb"},
                "terminalType": "xterm-256color",
                "shellActivity": True,
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    initial = await gateway.executor_terminal_activity(JsonRequest({}), terminal_id)
    assert initial["state"] == "unknown"
    await gateway.executor_terminal_resize(JsonRequest({"cols": 111, "rows": 37}), terminal_id)
    await gateway.executor_terminal_input(
        JsonRequest({"data": "pwd; stty size; printf 'term=%s\\n' \"$TERM\"; printf 'remote-pty-ready\\n'; exit\n"}),
        terminal_id,
    )

    text, outcome = await _poll_terminal(terminal_id)

    assert outcome == {"exit_code": 0, "signal": None}
    assert str(cwd) in text
    assert "remote-pty-ready" in text
    assert "37 111" in text
    assert "term=xterm-256color" in text
    await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
    assert (await gateway.executor_terminal_activity(JsonRequest({}), terminal_id))["state"] == "idle"
    gateway._executor_terminals.pop(terminal_id, None)


@pytest.mark.asyncio
async def test_executor_terminal_delivers_sigint(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    cwd.mkdir(parents=True)
    claims = {
        "v": 1,
        "run": "run-sigint",
        "session": "session-sigint",
        "cwd": str(cwd),
        "exp": 1,
    }
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    program = (
        "import signal, sys, time\n"
        "def stop(*_args):\n"
        "    print('sigint-received', flush=True)\n"
        "    raise SystemExit(130)\n"
        "signal.signal(signal.SIGINT, stop)\n"
        "print('sigint-ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    created = await gateway.executor_spawn_terminal(
        JsonRequest(
            {
                "argv": [sys.executable, "-u", "-c", program],
                "cwd": str(cwd),
                "env": {"TERM": "dumb"},
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    try:
        for _ in range(50):
            text, outcome = await _poll_terminal(terminal_id, attempts=1)
            if "sigint-ready" in text or outcome is not None:
                break
        assert "sigint-ready" in text
        await gateway.executor_terminal_signal(
            JsonRequest({"signal": "SIGINT"}), terminal_id
        )
        text, outcome = await _poll_terminal(terminal_id)
        assert "sigint-ready" in text
        assert "sigint-received" in text
        assert outcome == {"exit_code": 130, "signal": None}
    finally:
        await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
        gateway._executor_terminals.pop(terminal_id, None)


@pytest.mark.asyncio
async def test_executor_terminal_termination_reaps_background_processes(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    cwd.mkdir(parents=True)
    claims = {
        "v": 1,
        "run": "run-background",
        "session": "session-background",
        "cwd": str(cwd),
        "exp": 1,
    }
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    created = await gateway.executor_spawn_terminal(
        JsonRequest(
            {
                "argv": ["/bin/sh"],
                "cwd": str(cwd),
                "env": {"TERM": "dumb"},
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    await gateway.executor_terminal_input(
        JsonRequest({"data": "sleep 60 & printf 'child=%s\\n' \"$!\"\n"}),
        terminal_id,
    )
    child_id = None
    child_started = None
    offset = 0
    try:
        for _ in range(40):
            polled = await gateway.executor_poll_terminal(
                JsonRequest({"offset": offset, "waitMs": 100}), terminal_id
            )
            frame = polled["output"]
            text = base64.b64decode(frame["data"]).decode("utf-8", errors="replace")
            offset = int(frame["next_offset"])
            match = re.search(r"child=(\d+)", text)
            if match:
                child_id = int(match.group(1))
                info = gateway._proc_stat(child_id)
                child_started = info[3] if info is not None else None
                break
        assert child_id is not None and child_started is not None
        assert gateway._process_identity_alive(child_id, child_started)
        await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
        assert not gateway._process_identity_alive(child_id, child_started)
    finally:
        managed = gateway._executor_terminals.pop(terminal_id, None)
        if managed is not None:
            await managed.terminate()


@pytest.mark.asyncio
async def test_executor_terminal_handles_are_scoped_to_run_session_and_cwd(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    cwd_a = workspace / "a"
    cwd_b = workspace / "b"
    cwd_a.mkdir(parents=True)
    cwd_b.mkdir()
    claims_a = {
        "v": 1,
        "run": "run-a",
        "session": "session-a",
        "cwd": str(cwd_a),
        "exp": 1,
    }
    current = {"claims": claims_a}
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(
        gateway, "_executor_claims", lambda _headers: current["claims"]
    )
    created = await gateway.executor_spawn_terminal(
        JsonRequest(
            {
                "argv": ["/bin/sh"],
                "cwd": str(cwd_a),
                "env": {"TERM": "dumb"},
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    try:
        for foreign in (
            {**claims_a, "run": "run-b"},
            {**claims_a, "session": "session-b"},
            {**claims_a, "cwd": str(cwd_b)},
        ):
            current["claims"] = foreign
            with pytest.raises(Exception) as error:
                await gateway.executor_poll_terminal(
                    JsonRequest({"offset": 0, "waitMs": 0}), terminal_id
                )
            assert getattr(error.value, "status_code", None) == 404
            for operation, body in (
                (gateway.executor_terminal_activity, {}),
                (gateway.executor_terminal_resize, {"cols": 80, "rows": 24}),
            ):
                with pytest.raises(Exception) as error:
                    await operation(JsonRequest(body), terminal_id)
                assert getattr(error.value, "status_code", None) == 404
    finally:
        current["claims"] = claims_a
        await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
        gateway._executor_terminals.pop(terminal_id, None)


@pytest.mark.asyncio
async def test_executor_process_exit_reaps_background_processes(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    cwd.mkdir(parents=True)
    claims = {
        "v": 1,
        "run": "run-process-background",
        "session": "session-process-background",
        "cwd": str(cwd),
        "exp": 1,
    }
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    created = await gateway.executor_spawn_process(
        JsonRequest(
            {
                "argv": ["/bin/sh", "-c", "sleep 60 & printf 'child=%s\\n' \"$!\""],
                "cwd": str(cwd),
                "graceMs": 1000,
                "stdio": {
                    "stdin": "ignore",
                    "stdout": {"maxBytes": 65536},
                    "stderr": {"maxBytes": 65536},
                },
            }
        )
    )
    process_id = str(created["id"])
    try:
        outcome = None
        text = ""
        for _ in range(40):
            polled = await gateway.executor_poll_process(
                JsonRequest(
                    {"stdoutOffset": 0, "stderrOffset": 0, "waitMs": 100}
                ),
                process_id,
            )
            text = base64.b64decode(polled["stdout"]["data"]).decode()
            outcome = polled["outcome"]
            if outcome is not None:
                break
        match = re.search(r"child=(\d+)", text)
        assert match is not None
        child_id = int(match.group(1))
        assert outcome == {"exit_code": 0, "signal": None}
        assert gateway._proc_stat(child_id) is None or not gateway._process_identity_alive(
            child_id, (gateway._proc_stat(child_id) or (0, 0, "", ""))[3]
        )
    finally:
        managed = gateway._executor_processes.pop(process_id, None)
        if managed is not None:
            await managed.terminate()


@pytest.mark.asyncio
async def test_persistent_executor_terminal_follows_session_across_runs(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    foreign_cwd = workspace / "other"
    cwd.mkdir(parents=True)
    foreign_cwd.mkdir()
    claims_a = {
        "v": 1,
        "run": "run-a",
        "session": "session-a",
        "cwd": str(cwd),
        "persistent_terminal": True,
        "exp": 1,
    }
    claims_b = {**claims_a, "run": "run-b"}
    current = {"claims": claims_a}
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(
        gateway, "_executor_claims", lambda _headers: current["claims"]
    )
    created = await gateway.executor_spawn_terminal(
        JsonRequest(
            {
                "argv": ["/bin/sh"],
                "cwd": str(cwd),
                "env": {"TERM": "dumb"},
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    try:
        # The PTY is created by one AgentRun and then used by its next run.
        current["claims"] = claims_b
        await gateway.executor_terminal_input(
            JsonRequest({"data": "printf 'persistent-pty-ready\\n'; exit\n"}),
            terminal_id,
        )
        text, outcome = await _poll_terminal(terminal_id)
        assert "persistent-pty-ready" in text
        assert outcome == {"exit_code": 0, "signal": None}

        # Session and workspace fences remain mandatory for a persistent token.
        for foreign in (
            {**claims_b, "session": "session-b"},
            {**claims_b, "cwd": str(foreign_cwd)},
            {**claims_b, "persistent_terminal": False},
        ):
            current["claims"] = foreign
            with pytest.raises(Exception) as error:
                await gateway.executor_poll_terminal(
                    JsonRequest({"offset": 0, "waitMs": 0}), terminal_id
                )
            assert getattr(error.value, "status_code", None) == 404
    finally:
        current["claims"] = claims_b
        await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
        gateway._executor_terminals.pop(terminal_id, None)


def test_executor_capability_rejects_payload_tampering(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "workspace"
    cwd = workspace / "conversation"
    cwd.mkdir(parents=True)
    key = "executor-test-key"
    claims = {
        "v": 1,
        "run": "run-token",
        "session": "session-token",
        "cwd": str(cwd),
        "exp": int(time.time()) + 60,
    }

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

    encoded = encode(json.dumps(claims, separators=(",", ":")).encode())
    signature = encode(hmac.new(key.encode(), encoded.encode(), hashlib.sha256).digest())
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setenv("OPEN_TERMINAL_API_KEY", key)
    assert gateway._executor_claims(
        {"authorization": f"Bearer {encoded}.{signature}"}
    )["run"] == "run-token"

    tampered = encode(
        json.dumps({**claims, "cwd": str(workspace)}, separators=(",", ":")).encode()
    )
    with pytest.raises(Exception) as error:
        gateway._executor_claims(
            {"authorization": f"Bearer {tampered}.{signature}"}
        )
    assert getattr(error.value, "status_code", None) == 401


def test_executor_path_rejects_structured_cwd_without_type_error(
    tmp_path: Path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    claims = {"cwd": str(workspace)}

    with pytest.raises(Exception) as error:
        gateway._executor_path(claims, "file.txt", cwd={"invalid": True})

    assert "cwd must be a path" in str(error.value)
