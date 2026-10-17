import asyncio
import importlib
import importlib.metadata
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.fixture
def terminal(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY_FILE", raising=False)
    monkeypatch.setenv("OPEN_TERMINAL_API_KEY", "terminal-test-key")
    monkeypatch.setenv("OPEN_TERMINAL_MULTI_USER", "false")
    monkeypatch.setenv("OPEN_TERMINAL_ENABLE_NOTEBOOKS", "false")
    monkeypatch.setenv("OPEN_TERMINAL_LOG_DIR", str(tmp_path / "logs"))
    version = importlib.metadata.version
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: "0.14.0" if name == "open-terminal" else version(name),
    )
    module = importlib.import_module("open_terminal.main")
    monkeypatch.setattr(module, "API_KEY", "terminal-test-key")
    monkeypatch.setattr(module, "_processes", {})
    monkeypatch.setattr(module, "_terminal_sessions", {})
    return module


@pytest.mark.asyncio
@pytest.mark.parametrize("requested_cwd", [None, "project"])
async def test_execute_reports_resolved_starting_directory(
    terminal, monkeypatch, tmp_path, requested_cwd
):
    from starlette.requests import Request
    from open_terminal.utils.fs import UserFS

    home = tmp_path / "home"
    session_cwd = home / "conversation"
    fs = UserFS(home=str(home))
    monkeypatch.setattr(terminal, "get_filesystem", lambda _request: fs)
    monkeypatch.setattr(terminal, "_get_session_cwd", lambda _session, _fs: str(session_cwd))
    create_runner = AsyncMock(return_value=SimpleNamespace(pid=123))
    monkeypatch.setattr(terminal, "create_runner", create_runner)
    monkeypatch.setattr(terminal, "log_process", AsyncMock())
    monkeypatch.setattr(terminal, "read_log", AsyncMock(return_value=([], 0, False)))
    request = Request({
        "type": "http", "headers": [(b"x-session-id", b"chat-a"), (b"x-user-id", b"user-a")],
    })
    result = await terminal.execute(
        request, terminal.ExecRequest(command="true", cwd=requested_cwd), wait=1, tail=None,
    )
    expected = str(session_cwd / "project") if requested_cwd else str(session_cwd)
    assert result["cwd"] == expected == create_runner.call_args.args[1]
    process = terminal._processes[result["id"]]
    assert process.user_id == "user-a"
    assert process.session_id == "chat-a"


@pytest.mark.asyncio
async def test_terminal_writes_all_bytes_in_request_order(terminal, monkeypatch):
    accepted = bytearray()
    calls = 0

    def write(descriptor, data):
        nonlocal calls
        assert descriptor == 123
        calls += 1
        if calls == 2:
            raise BlockingIOError()
        chunk = data[:4096]
        accepted.extend(chunk)
        return len(chunk)

    monkeypatch.setattr(terminal, "os", SimpleNamespace(write=write))
    session = {
        "backend": "pty",
        "master_fd": 123,
        "input_lock": asyncio.Lock(),
    }
    first = b"first request\n" * 10000
    second = b"second request\n" * 1000
    await asyncio.gather(
        terminal._write_terminal(session, first),
        terminal._write_terminal(session, second),
    )

    assert accepted == first + second


@pytest.mark.asyncio
async def test_second_terminal_connection_keeps_first_shell(terminal, monkeypatch):
    session = {
        "backend": "pty",
        "process": SimpleNamespace(poll=lambda: None),
        "connected": True,
        "user_id": "user-a",
        "chat_id": "chat-a",
    }
    terminal._terminal_sessions["fixed-terminal-id"] = session
    cleanup = Mock()
    monkeypatch.setattr(terminal, "_cleanup_session", cleanup)
    websocket = SimpleNamespace(
        headers={"x-user-id": "user-a", "x-session-id": "chat-a"},
        accept=AsyncMock(),
        receive_text=AsyncMock(return_value=json.dumps({
            "type": "auth", "token": "terminal-test-key",
        })),
        close=AsyncMock(),
    )

    await terminal.ws_terminal(websocket, "fixed-terminal-id")

    websocket.close.assert_awaited_once_with(
        code=4009, reason="Session already connected"
    )
    cleanup.assert_not_called()
    assert terminal._terminal_sessions["fixed-terminal-id"] is session


@pytest.mark.asyncio
async def test_rotated_final_output_is_saved_before_done(terminal, monkeypatch, tmp_path):
    from open_terminal.utils import log

    monkeypatch.setattr(log, "MAX_PROCESS_LOG_SIZE", 512)
    monkeypatch.setattr(log, "LOG_FLUSH_INTERVAL", 60)
    monkeypatch.setattr(log, "LOG_FLUSH_BUFFER", 0)
    path = tmp_path / "process.jsonl"

    class Writer(log.BoundedLogWriter):
        async def write(self, data):
            if json.loads(data)["type"] == "end":
                assert process.status == "running"
                assert process.finished_at is None
            await super().write(data)

    monkeypatch.setattr(log, "BoundedLogWriter", Writer)

    async def read_output(writer):
        for index in range(8):
            await writer.write(json.dumps({
                "type": "output", "data": f"chunk-{index}:" + "x" * 100,
            }) + "\n")

    runner = SimpleNamespace(
        pid=321,
        read_output=read_output,
        wait=AsyncMock(return_value=0),
        close=Mock(),
    )
    process = terminal.BackgroundProcess(
        id="rotated-process", command="test", runner=runner, log_path=str(path)
    )

    await log.log_process(process)

    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert records[0]["type"] == "log_rotated"
    assert records[-1]["type"] == "end"
    assert records[-1]["exit_code"] == 0
    assert records[-1]["log_rotated"] is True
    assert any(record.get("data", "").startswith("chunk-7:") for record in records)
    assert process.status == "done"
    assert process.finished_at is not None
    runner.close.assert_called_once()


@pytest.mark.asyncio
async def test_killed_process_retains_its_final_output(terminal, tmp_path):
    from open_terminal.utils import log

    started = asyncio.Event()
    stop_requested = asyncio.Event()
    killed = asyncio.Event()
    path = tmp_path / "killed.jsonl"

    async def read_output(writer):
        started.set()
        await killed.wait()
        await asyncio.sleep(0)
        runner.close.assert_not_called()
        await writer.write(json.dumps({
            "type": "output", "data": "last output before exit\n",
        }) + "\n")

    def kill(*, force):
        stop_requested.set()
        if force:
            killed.set()

    runner = SimpleNamespace(
        pid=321,
        read_output=read_output,
        kill=Mock(side_effect=kill),
        wait=AsyncMock(return_value=-15),
        close=Mock(),
    )
    process = terminal.BackgroundProcess(
        id="killed-process", command="test", runner=runner, log_path=str(path)
    )
    terminal._processes[process.id] = process
    process.log_task = asyncio.create_task(log.log_process(process))
    await started.wait()
    request = SimpleNamespace(headers={})

    stopping = asyncio.create_task(terminal.kill_process(process.id, request, force=False))
    try:
        await stop_requested.wait()
        assert await terminal.kill_process(process.id, request, force=True) == {"status": "killed"}
        assert await asyncio.wait_for(stopping, 1) == {"status": "killed"}
    finally:
        killed.set()
        await process.log_task

    assert process.log_task.done()
    assert terminal._get_process(process.id, request) is process
    assert process.status == "killed"
    assert process.exit_code == -15
    assert process.finished_at is not None
    output, _, _ = await log.read_log(str(path))
    assert output == [{"type": "output", "data": "last output before exit\n"}]
    runner.close.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("user_id,chat_id", [("user-b", "chat-a"), ("user-a", "chat-b"), ("", "")])
async def test_other_owner_cannot_list_read_or_stop_process(terminal, user_id, chat_id):
    process = terminal.BackgroundProcess(
        id="owned-process", command="private command", runner=Mock(),
        user_id="user-a", session_id="chat-a",
    )
    terminal._processes[process.id] = process
    request = SimpleNamespace(headers={"x-user-id": user_id, "x-session-id": chat_id})
    assert await terminal.list_processes(request) == []
    for operation in (
        lambda: terminal.get_status(process.id, request, wait=None, offset=0, tail=None),
        lambda: terminal.kill_process(process.id, request, force=True),
        lambda: terminal.send_input(process.id, terminal.InputRequest(input="exit\n"), request),
    ):
        with pytest.raises(terminal.HTTPException) as error:
            await operation()
        assert error.value.status_code == 404
    owner = SimpleNamespace(headers={"x-user-id": "user-a", "x-session-id": "chat-a"})
    assert terminal._get_process(process.id, owner) is process
    assert len(await terminal.list_processes(owner)) == 1
    process.runner.kill.assert_not_called()


@pytest.mark.asyncio
async def test_other_chat_cannot_attach_or_delete_terminal(terminal, monkeypatch):
    session = {
        "user_id": "user-a", "chat_id": "chat-a", "backend": "pty",
        "process": SimpleNamespace(poll=lambda: None), "connected": False,
    }
    terminal._terminal_sessions["chat-a"] = session
    other = SimpleNamespace(
        headers={"x-user-id": "user-a", "x-session-id": "chat-b"},
        close=AsyncMock(), accept=AsyncMock(),
    )
    cleanup = Mock()
    monkeypatch.setattr(terminal, "_cleanup_session", cleanup)
    assert await terminal.list_terminals(other) == []
    assert (await terminal.get_terminal("chat-a", other)).status_code == 404
    assert (await terminal.delete_terminal("chat-a", other)).status_code == 404
    await terminal.ws_terminal(other, "chat-a")
    other.close.assert_awaited_once_with(code=4004, reason="Session not found")
    other.accept.assert_not_awaited()
    cleanup.assert_not_called()


@pytest.mark.asyncio
async def test_duplicate_terminal_create_preserves_live_process(terminal, monkeypatch):
    session = {"backend": "pty", "process": SimpleNamespace(poll=lambda: None)}
    terminal._terminal_sessions["chat-a"] = session
    monkeypatch.setattr(terminal, "_TERMINAL_BACKEND", "pty")
    spawn = Mock()
    monkeypatch.setattr(terminal.pty, "openpty", spawn)
    request = SimpleNamespace(headers={"x-session-id": "chat-a"})
    assert (await terminal.create_terminal(request)).status_code == 409
    assert terminal._terminal_sessions["chat-a"] is session
    spawn.assert_not_called()


@pytest.mark.asyncio
async def test_user_shell_io_stays_with_the_connected_chat(terminal, monkeypatch):
    own = {
        "user_id": "user-a", "chat_id": "chat-a", "connected": True,
        "backend": "pty", "process": SimpleNamespace(poll=lambda: None),
        "sandbox_mode": "read-only", "output": bytearray(b"ready\r\n"),
    }
    other = {**own, "chat_id": "chat-b", "output": bytearray(b"private\r\n")}
    terminal._terminal_sessions.update(own=own, other=other)
    write = AsyncMock()
    monkeypatch.setattr(terminal, "_write_terminal", write)
    request = SimpleNamespace(headers={"x-user-id": "user-a", "x-session-id": "chat-a"})
    assert await terminal.read_user_terminal(request) == {"output": "ready\r\n"}
    assert await terminal.send_user_terminal_input(request, terminal.InputRequest(input="pwd\n")) == {"status": "ok"}
    write.assert_awaited_once_with(own, b"pwd\n")
    assert own["sandbox_mode"] == "read-only"
    for headers in ({"x-user-id": "user-b", "x-session-id": "chat-a"}, {}):
        with pytest.raises(terminal.HTTPException) as failure:
            await terminal.read_user_terminal(SimpleNamespace(headers=headers))
        assert failure.value.status_code == 404
    own["connected"] = False
    with pytest.raises(terminal.HTTPException) as failure:
        await terminal.send_user_terminal_input(request, terminal.InputRequest(input="pwd\n"))
    assert failure.value.status_code == 404
    assert write.await_count == 1


@pytest.mark.asyncio
async def test_process_tail_cursor_does_not_repeat_output_after_rotation(terminal, tmp_path):
    from open_terminal.utils.log import read_log

    path = tmp_path / "cursor.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in [
        {"type": "log_rotated", "offset": 8},
        {"type": "output", "data": "eight"},
        {"type": "output", "data": "nine"},
        {"type": "output", "data": "ten"},
    ]))
    entries, cursor, truncated = await read_log(str(path), tail=2)
    assert [entry["data"] for entry in entries] == ["nine", "ten"]
    assert (cursor, truncated) == (11, True)
    assert await read_log(str(path), offset=cursor) == ([], 11, False)
    with path.open("a") as output:
        output.write(json.dumps({"type": "output", "data": "eleven"}) + "\n")
    entries, cursor, truncated = await read_log(str(path), offset=cursor)
    assert entries == [{"type": "output", "data": "eleven"}]
    assert (cursor, truncated) == (12, False)
