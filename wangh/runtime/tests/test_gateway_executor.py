import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from wangh.runtime import gateway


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
                "rows": 24,
                "cols": 80,
                "graceMs": 1000,
            }
        )
    )
    terminal_id = str(created["id"])
    await gateway.executor_terminal_input(
        JsonRequest({"data": "pwd; printf 'remote-pty-ready\\n'; exit\n"}),
        terminal_id,
    )

    text, outcome = await _poll_terminal(terminal_id)

    assert outcome == {"exit_code": 0, "signal": None}
    assert str(cwd) in text
    assert "remote-pty-ready" in text
    await gateway.executor_terminate_terminal(JsonRequest({}), terminal_id)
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
                "argv": ["/usr/bin/python3", "-u", "-c", program],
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
        for _ in range(40):
            foreground = await gateway.executor_terminal_foreground(
                JsonRequest({}), terminal_id
            )
            if foreground["foreground"] is not None:
                break
            await asyncio.sleep(0.025)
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
