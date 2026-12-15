import asyncio
import importlib
import importlib.metadata
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.asyncio
async def test_quiet_process_flushes_buffered_output_before_exit(terminal, tmp_path):
    import aiofiles
    from open_terminal.utils.log import BoundedLogWriter

    path = tmp_path / "quiet.jsonl"
    flushed = asyncio.Event()
    output = await aiofiles.open(path, "w", encoding="utf-8")

    async def flush():
        await output.flush()
        flushed.set()

    file = SimpleNamespace(write=output.write, flush=flush, close=output.close)
    writer = BoundedLogWriter(file, str(path), flush_interval=0.01)
    try:
        await writer.write('{"type":"output","data":"ready"}\n')
        await asyncio.wait_for(flushed.wait(), timeout=1)
        assert path.read_text() == '{"type":"output","data":"ready"}\n'
        assert writer._flush_task is None
    finally:
        await writer.close()


@pytest.mark.asyncio
async def test_log_close_cancels_pending_flush(terminal, tmp_path):
    from open_terminal.utils.log import BoundedLogWriter

    file = SimpleNamespace(write=AsyncMock(), flush=AsyncMock(), close=AsyncMock())
    writer = BoundedLogWriter(file, str(tmp_path / "quiet.jsonl"), flush_interval=60)
    await writer.write("buffered output")
    pending = writer._flush_task
    await writer.close()
    assert pending.cancelled()
    file.close.assert_awaited_once()
    file.flush.assert_not_awaited()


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
    # Credential checks live in dependencies.py and bind API_KEY at import.
    monkeypatch.setattr(importlib.import_module("open_terminal.dependencies"), "API_KEY", "terminal-test-key")
    monkeypatch.setattr(module, "_processes", {})
    monkeypatch.setattr(module, "_terminal_sessions", {})
    return module


@pytest.mark.asyncio
async def test_isolated_tab_starts_chrome_before_returning_to_chat(terminal, monkeypatch):
    from open_terminal.browser import router as browser
    from open_terminal.browser.chrome import Chrome

    monkeypatch.setattr(browser, "sessions", {})
    monkeypatch.setattr(browser, "profiles", {})
    monkeypatch.setattr(browser, "BROWSER_MODE", "managed")
    monkeypatch.setattr(browser, "reaper", asyncio.current_task())
    create = AsyncMock()
    monkeypatch.setattr(Chrome, "create", create)
    req = SimpleNamespace(headers={"x-session-id": "chat"})
    body = browser.CreateSession(url="https://example.org/", isolated=True)
    tab = await browser.create(req, body, SimpleNamespace())
    session = browser.sessions[tab["id"]]
    create.assert_awaited_once_with(session)
    assert session.url == body.url and session.chat == "chat"
    assert tab["mode"] == "chrome" and tab["isolated"] is True
    assert not browser.profiles
    await browser.remove(session)
    create.side_effect = RuntimeError("Chrome unavailable")
    with pytest.raises(browser.HTTPException) as error:
        await browser.create(req, body, SimpleNamespace())
    assert error.value.status_code == 409 and not browser.sessions


@pytest.mark.asyncio
async def test_browser_websocket_without_subprotocol_echoes(terminal, monkeypatch):
    import httpx
    import websockets
    from open_terminal.browser import router as browser

    async def echo(socket):
        await socket.send(await socket.recv())

    session = SimpleNamespace(owner="browser-owner", peers=set())
    monkeypatch.setattr(browser, "capability", lambda *_: session)
    messages = asyncio.Queue()
    messages.put_nowait({"type": "websocket.receive", "text": "browser-echo"})
    async with httpx.AsyncClient() as profile:
        monkeypatch.setattr(browser, "profiles", {session.owner: profile})
        async with websockets.serve(echo, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            websocket = Mock(
                accept=AsyncMock(), close=AsyncMock(), send_json=AsyncMock(),
                send_text=AsyncMock(), receive=messages.get,
                receive_json=AsyncMock(return_value={"url": f"ws://127.0.0.1:{port}/"}),
            )
            await asyncio.wait_for(browser.proxy_socket(websocket, "session", "capability"), 3)
    websocket.send_json.assert_awaited_once_with({"type": "open", "protocol": ""})
    websocket.send_text.assert_awaited_once_with("browser-echo")
    assert not session.peers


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
    request = Request({
        "type": "http", "headers": [(b"x-session-id", b"chat-a"), (b"x-user-id", b"user-a")],
    })
    response = await terminal.execute(
        request, terminal.ExecRequest(command="true", cwd=requested_cwd), wait=1, tail=None,
    )
    try:
        result = json.loads(Path(response.path).read_text())
    finally:
        Path(response.path).unlink()
    expected = str(session_cwd / "project") if requested_cwd else str(session_cwd)
    assert result["cwd"] == expected == create_runner.call_args.args[1]
    process = terminal._processes[result["id"]]
    assert process.user_id == "user-a"
    assert process.session_id == "chat-a"


@pytest.mark.asyncio
async def test_terminal_writes_all_bytes_in_request_order(terminal, monkeypatch):
    import os

    accepted = bytearray()
    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    os.set_blocking(writer, False)
    session = {
        "backend": "pty",
        "master_fd": writer,
        "input_lock": asyncio.Lock(),
    }
    first = b"first request\n" * 10000
    second = b"second request\n" * 1000
    async def drain():
        while len(accepted) < len(first) + len(second):
            accepted.extend(await terminal.read_pty(reader))

    try:
        await asyncio.wait_for(asyncio.gather(
            terminal._write_terminal(session, first),
            terminal._write_terminal(session, second),
            drain(),
        ), 3)
    finally:
        os.close(reader)
        os.close(writer)

    assert accepted == first + second


@pytest.mark.asyncio
async def test_second_terminal_connection_keeps_first_shell(terminal, monkeypatch, tmp_path):
    from open_terminal.utils.fs import UserFS

    monkeypatch.setattr(terminal, "get_filesystem", lambda _request: UserFS(home=str(tmp_path)))
    monkeypatch.setattr(terminal, "WORKSPACE_TERMINAL", False)
    owner = {"x-user-id": "user-a", "x-session-id": "chat-a"}
    await terminal.create_terminal(SimpleNamespace(headers=owner))
    session = terminal._terminal_sessions["chat-a"]
    pid = session["pid"]
    queues = [asyncio.Queue(), asyncio.Queue()]
    sent = [bytearray(), bytearray()]
    tasks = []
    monkeypatch.setattr(terminal, "_authenticate_websocket", AsyncMock(return_value={"resume": True}))

    def socket(index):
        async def send(data):
            sent[index].extend(data)
        return SimpleNamespace(headers=owner, send_bytes=send, send_json=AsyncMock(),
            receive=queues[index].get, close=AsyncMock())

    async def wait_for(predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.01)

    try:
        tasks = [asyncio.create_task(terminal.ws_terminal(socket(i), "chat-a")) for i in range(2)]
        await wait_for(lambda: len(session["viewers"]) == 2)
        queues[0].put_nowait({"type": "websocket.receive", "bytes": b"printf 'viewer-shared\\n'\r"})
        await wait_for(lambda: all(b"viewer-shared" in output for output in sent))
        queues[1].put_nowait({"type": "websocket.disconnect"})
        await asyncio.wait_for(tasks[1], 1)
        assert len(session["viewers"]) == 1
        assert terminal._terminal_sessions["chat-a"]["pid"] == pid
        assert session["process"].poll() is None
        queues[0].put_nowait({"type": "websocket.disconnect"})
        await asyncio.wait_for(tasks[0], 1)
        assert session["viewers"] == []
        assert session["process"].poll() is None
        sent[1].clear()
        tasks.append(asyncio.create_task(terminal.ws_terminal(socket(1), "chat-a")))
        await wait_for(lambda: b"viewer-shared" in sent[1])
        assert session["pid"] == pid
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await terminal._cleanup_session("chat-a")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["workspace-write", "danger-full-access"])
async def test_workspace_bash_prompt_tracks_cwd_without_revealing_chat_ids(terminal, monkeypatch, tmp_path, mode):
    from open_terminal.utils.fs import UserFS

    if mode == "workspace-write" and shutil.which("bwrap") is None:
        pytest.skip("bubblewrap is not installed")
    home = tmp_path / "home"
    workspace = home / "workspace"
    chat = workspace / ".wangh/chats/chat-with-long-id"
    child = chat / "nested"
    other = chat.with_name("other-chat-with-long-id") / "docs"
    literal = chat / '$(touch SHOULD_NOT_EXIST)'
    control = chat / "escape\x1b"
    for directory in (child, other, literal, control):
        directory.mkdir(parents=True)
    (home / ".bashrc").write_text("PROMPT_COMMAND='echo rc-ran'\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(terminal, "get_filesystem", lambda _request: UserFS(home=str(home)))
    monkeypatch.setattr(terminal, "WORKSPACE_TERMINAL", True)
    monkeypatch.setattr(terminal, "FILE_BROWSER_ROOT", str(workspace))
    monkeypatch.setattr(terminal, "_get_session_cwd", lambda _id, _fs: str(chat))
    request = SimpleNamespace(headers={"x-session-id": "chat-a", "x-wangh-sandbox-mode": mode})

    await terminal.create_terminal(request)
    session = terminal._terminal_sessions["chat-a"]
    async def read_until(prompt, offset=0):
        try:
            async with asyncio.timeout(3):
                while not session["output"][offset:].endswith(prompt):
                    session["output_changed"].clear()
                    await session["output_changed"].wait()
        except TimeoutError:
            pytest.fail(f"Expected {prompt!r}, got {bytes(session['output'])!r}")
        return bytes(session["output"][offset:])

    async def run(command, prompt):
        offset = len(session["output"])
        await terminal._write_terminal(session, command + b"\r")
        return await read_until(prompt, offset)

    try:
        output = await read_until(b"~ $ ")
        assert output.endswith(b"rc-ran\r\n~ $ ")
        assert b"chat-with-long-id" not in output
        output = await run(b"pwd; cd nested", b"~/nested $ ")
        assert str(chat).encode() + b"\r\n" in output
        await run(b"cd '../$(touch SHOULD_NOT_EXIST)'", b"~/$(touch SHOULD_NOT_EXIST) $ ")
        assert not (literal / "SHOULD_NOT_EXIST").exists()
        await run(b"cd ../escape*", b"\\E' $ ")
        if mode == "danger-full-access":
            await run(b"cd ../../other-*/docs", "~/workspace/.wangh/chats/…/docs $ ".encode())
        else:
            output = await run(b"cd ../../other-*/docs", b"\\E' $ ")
            assert b"No such file or directory" in output
        await run(b"cd /usr", b"/usr $ ")
    finally:
        await terminal._cleanup_session("chat-a")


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
        kill=AsyncMock(side_effect=kill),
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
    assert await terminal.list_sessions(request) == []
    for operation in (
        lambda: terminal.get_status(process.id, request, wait=None, offset=0, tail=None),
        lambda: terminal.kill_process(process.id, request, force=True),
        lambda: terminal.send_input(process.id, terminal.InputRequest(input="exit\n"), request),
        lambda: terminal.stop_session("command", process.id, request),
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
        "user_id": "user-a", "chat_id": "chat-a", "viewers": [{}],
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
    own["viewers"] = []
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


@pytest.mark.asyncio
async def test_cancelled_pty_read_removes_descriptor_watcher(terminal, monkeypatch):
    import os

    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    loop = asyncio.get_running_loop()
    remove = Mock(wraps=loop.remove_reader)
    monkeypatch.setattr(loop, "remove_reader", remove)
    task = asyncio.create_task(terminal.read_pty(reader))
    try:
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        remove.assert_called_once_with(reader)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        os.close(reader)
        os.close(writer)


@pytest.mark.asyncio
async def test_lifespan_reaps_processes_terminals_and_proxy(terminal, monkeypatch):
    stopped = asyncio.Event()
    runner = SimpleNamespace(kill=AsyncMock(side_effect=lambda **_: stopped.set()))
    process = terminal.BackgroundProcess(id="active", command="wait", runner=runner)
    process.log_task = asyncio.create_task(stopped.wait())
    terminal._processes[process.id] = process
    terminal._terminal_sessions["shell"] = {}
    cleanup = AsyncMock()
    proxy = SimpleNamespace(aclose=AsyncMock())
    monkeypatch.setattr(terminal, "_cleanup_session", cleanup)
    monkeypatch.setattr(terminal, "_maintenance_loop", AsyncMock(side_effect=asyncio.Event().wait))
    monkeypatch.setattr(terminal, "_port_proxy_client", proxy)
    monkeypatch.setattr(terminal, "ENABLE_NOTEBOOKS", False)
    async with terminal.lifespan(terminal.app):
        assert not process.log_task.done()
    runner.kill.assert_called_once_with(force=True)
    assert process.log_task.done()
    cleanup.assert_awaited_once_with("shell")
    proxy.aclose.assert_awaited_once()
    assert terminal._port_proxy_client is None


def test_log_retention_sweeps_expired_records_without_deleting_active_logs(terminal, tmp_path, monkeypatch):
    import os
    import time

    monkeypatch.setattr(terminal, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(terminal, "PROCESS_LOG_RETENTION", 30)
    directory = tmp_path / "processes"
    directory.mkdir()
    active = directory / "active.jsonl"
    expired = directory / "expired.jsonl"
    rotating = directory / "orphan.rotating"
    unrelated = directory / "keep.txt"
    for path in (active, expired, rotating, unrelated):
        path.write_text("data")
        os.utime(path, (time.time() - 60, time.time() - 60))
    terminal._cleanup_log_files({str(active)})
    assert active.exists() and unrelated.exists()
    assert not expired.exists() and not rotating.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("start,end", [(None, None), (2, 3), (3, 2), (6, 10)])
async def test_text_response_streams_long_unicode_lines_and_cleans_up(terminal, tmp_path, start, end):
    from open_terminal.utils.fs import text_file_response

    text = "α" * (64 * 1024 - 1) + "\r\nsecond\u2028third\rfourth\n"
    path = tmp_path / "lines.txt"
    path.write_text(text, newline="")
    response = await text_file_response(str(path), str(path), start, end)
    temporary = Path(response.path)
    data = json.loads(temporary.read_text())
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.splitlines(keepends=True)
    assert data == {
        "path": str(path), "total_lines": len(lines),
        "content": "".join(lines[(start or 1) - 1:end]),
    }
    await response({"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}, AsyncMock(), AsyncMock())
    assert not temporary.exists()


@pytest.mark.asyncio
async def test_cancelled_response_send_removes_generated_file(terminal, tmp_path):
    from open_terminal.utils.fs import TemporaryFileResponse

    path = tmp_path / "response.json"
    path.write_bytes(b"{}")
    async def send(message):
        if message["type"] == "http.response.body":
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await TemporaryFileResponse(path)({"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    assert not path.exists()


@pytest.mark.asyncio
async def test_disk_log_response_preserves_tail_and_absolute_rotation_cursor(terminal, tmp_path):
    from open_terminal.utils.log import log_response

    path = tmp_path / "process.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in [
        {"type": "log_rotated", "offset": 5},
        {"type": "output", "data": "five"},
        {"type": "output", "data": "六"},
        {"type": "stderr", "data": "seven"},
        {"type": "end", "exit_code": 0},
    ]))
    response = await log_response(str(path), {"id": "test", "status": "done"}, offset=0, tail=2)
    try:
        data = json.loads(Path(response.path).read_text())
        assert data == {
            "id": "test", "status": "done", "next_offset": 8, "truncated": True,
            "output": [{"type": "output", "data": "六"}, {"type": "stderr", "data": "seven"}],
        }
    finally:
        Path(response.path).unlink()


@pytest.mark.asyncio
async def test_cancelled_io_retains_cleanup_ownership_until_worker_stops(terminal):
    import threading
    from open_terminal.utils.limits import run_io

    entered, release = threading.Event(), threading.Event()
    def work():
        entered.set()
        release.wait(3)
    task = asyncio.create_task(run_io(work))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)


@pytest.mark.asyncio
async def test_worker_timeout_kills_descendants_and_drains_large_output(terminal, tmp_path):
    import os
    import sys
    from open_terminal.utils.limits import run_worker

    if os.name == "nt":
        pytest.skip("Process group cleanup is POSIX specific")
    marker = tmp_path / "child.pid"
    command = [sys.executable, "-c", (
        "import subprocess,sys,time,pathlib; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "pathlib.Path(sys.argv[1]).write_text(str(p.pid)); "
        "sys.stdout.write('x'*200000); sys.stdout.flush(); time.sleep(60)"
    ), str(marker)]
    with pytest.raises(terminal.HTTPException) as error:
        await asyncio.wait_for(run_worker(command, timeout=0.5), 3)
    assert error.value.status_code == 408
    child = int(marker.read_text())
    for _ in range(100):
        status = Path(f"/proc/{child}/stat")
        try:
            if status.read_text().split()[2] == "Z":
                break
        except FileNotFoundError:
            break
        await asyncio.sleep(0.01)
    else:
        os.kill(child, 9)
        pytest.fail("Worker descendant survived timeout")


@pytest.mark.asyncio
async def test_failed_log_storage_keeps_draining_process_output(terminal, monkeypatch, tmp_path):
    from open_terminal.utils import log

    file = SimpleNamespace(write=AsyncMock(side_effect=[None, OSError("disk full")]),
                           flush=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(log.aiofiles, "open", AsyncMock(return_value=file))
    consumed = []
    async def read_output(writer):
        for chunk in ("first", "last"):
            await writer.write(json.dumps({"type": "output", "data": chunk}) + "\n")
            consumed.append(chunk)
    runner = SimpleNamespace(pid=123, read_output=read_output, wait=AsyncMock(return_value=0),
                             kill=Mock(), close=Mock())
    process = terminal.BackgroundProcess(id="disk-failure", command="emit", runner=runner,
                                         log_path=str(tmp_path / "process.jsonl"))
    await log.log_process(process)
    assert consumed == ["first", "last"]
    assert process.status == "done" and process.exit_code == 0
    assert process.finished_at is not None
    runner.kill.assert_not_called()
    runner.close.assert_called_once()
    file.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("use_rg", [True, False])
async def test_disk_search_keeps_ranking_pagination_ignore_rules_and_utf16_columns(
    terminal, monkeypatch, tmp_path, use_rg,
):
    import subprocess
    from open_terminal.utils import search
    from open_terminal.utils.fs import UserFS

    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("ignored*\n")
    for name, text in {
        "needle": "exact", "needle-long.txt": "prefix", "unrelated.txt": "😀needle\n",
        "ignored-needle.txt": "ignored", ".hidden-needle": "hidden", "private-needle.txt": "private",
    }.items():
        (tmp_path / name).write_text(text)
    fs = UserFS(home=str(tmp_path))
    monkeypatch.setattr(fs, "is_path_allowed", lambda path: not Path(path).name.startswith("private"))
    if not use_rg:
        monkeypatch.setattr(search.shutil, "which", lambda _: None)
    request = SimpleNamespace(headers={})
    first = await terminal.match_files(request, query="needle", path=str(tmp_path), show_hidden=False,
                                       offset=0, limit=2, fs=fs)
    second = await terminal.match_files(request, query="needle", path=str(tmp_path), show_hidden=False,
                                        offset=2, limit=2, fs=fs)
    assert [result["name"] for result in first["results"]] == ["needle", "needle-long.txt"]
    assert first["next_offset"] == 2 and second["next_offset"] is None
    assert [result["name"] for result in second["results"]] == ["unrelated.txt"]
    assert second["results"][0]["content_matches"] == [{"line": 1, "column": 3, "text": "😀needle"}]


@pytest.mark.asyncio
async def test_execute_caps_running_background_processes(terminal, monkeypatch, tmp_path):
    from starlette.requests import Request
    from open_terminal.utils.fs import UserFS

    monkeypatch.setattr(terminal, "MAX_PROCESSES", 2)
    monkeypatch.setattr(terminal, "get_filesystem", lambda _request: UserFS(home=str(tmp_path)))
    create_runner = AsyncMock(return_value=SimpleNamespace(pid=123))
    monkeypatch.setattr(terminal, "create_runner", create_runner)
    monkeypatch.setattr(terminal, "log_process", AsyncMock())
    request = Request({"type": "http", "headers": [(b"x-user-id", b"user-a")]})
    for _ in range(2):
        await terminal.execute(request, terminal.ExecRequest(command="sleep 60"), wait=None, tail=None)
    rejected = await terminal.execute(request, terminal.ExecRequest(command="sleep 60"), wait=None, tail=None)
    assert rejected.status_code == 429
    assert create_runner.await_count == 2
    next(iter(terminal._processes.values())).finished_at = 1.0
    await terminal.execute(request, terminal.ExecRequest(command="true"), wait=None, tail=None)
    assert create_runner.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("flow_control", [False, True])
async def test_slow_viewer_bounds_pending_output_without_blocking_input(terminal, monkeypatch, flow_control):
    session = {
        "user_id": "user-a", "chat_id": "chat-a", "backend": "pty", "master_fd": -1,
        "process": SimpleNamespace(poll=lambda: None), "viewers": [], "owner": None, "seen": 0,
        "output": bytearray(b"x" * (1024 * 1024)), "output_offset": 1024 * 1024,
        "output_changed": asyncio.Event(), "output_consumed": asyncio.Event(), "reader_done": False,
    }
    terminal._terminal_sessions["chat-a"] = session
    monkeypatch.setattr(terminal, "_authenticate_websocket", AsyncMock(return_value={
        "resume": flow_control, "flow_control": flow_control,
    }))
    incoming = asyncio.Queue()
    entered = asyncio.Event()
    output = bytearray()
    advanced = asyncio.Event()
    initial_output = asyncio.Event()

    async def write(_session, data):
        assert data == b"ls\r"
        entered.set()

    async def send(data):
        output.extend(data)
        if len(output) == (256 * 1024 if flow_control else 1024 * 1024):
            initial_output.set()
        if len(output) == 512 * 1024:
            advanced.set()

    monkeypatch.setattr(terminal, "_write_terminal", write)
    socket = SimpleNamespace(headers={"x-user-id": "user-a", "x-session-id": "chat-a"},
        send_bytes=send, send_json=AsyncMock(), receive=incoming.get, close=AsyncMock())
    incoming.put_nowait({"type": "websocket.receive", "bytes": b"ls\r"})
    serving = asyncio.create_task(terminal.ws_terminal(socket, "chat-a"))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.wait_for(initial_output.wait(), 1)
        assert len(output) == (256 * 1024 if flow_control else 1024 * 1024)
        if flow_control:
            incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": "ack", "cursor": 256 * 1024})})
            await asyncio.wait_for(advanced.wait(), 1)
            assert len(output) == 512 * 1024
        incoming.put_nowait({"type": "websocket.disconnect"})
        await asyncio.wait_for(serving, 1)
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)


@pytest.mark.asyncio
async def test_workspace_search_reuses_native_ignore_literal_excludes_and_depth_order(terminal, tmp_path):
    from open_terminal.utils.fs import UserFS
    from open_terminal.utils.search import search_workspace

    paths = [
        'src/deep/Button.tsx', 'BUTTON.md', 'notes.txt', 'src/button-group/a',
        '.config/Button.ts', '.git/Button.ts', 'node_modules/Button.ts',
        'app/node_modules/Button.ts', 'a/b/target.txt', 'c/a/b/target.txt',
        'a/target.txt', 'a[1]/Button.ts', 'a1/Button.ts',
    ]
    for path in paths:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    (tmp_path / 'empty-button').mkdir()
    (tmp_path / 'link-button').symlink_to(tmp_path / 'src', target_is_directory=True)
    fs = UserFS(home=str(tmp_path))
    result = await search_workspace(fs, str(tmp_path), 'button', ['node_modules', 'a[1]'], False, False)
    assert result == {
        'matches': [
            {'path': 'BUTTON.md', 'type': 'file'},
            {'path': 'a1/Button.ts', 'type': 'file'},
            {'path': 'src/button-group', 'type': 'directory'},
            {'path': 'src/deep/Button.tsx', 'type': 'file'},
        ],
        'truncated': False, 'incomplete': False,
    }
    relative = await search_workspace(fs, str(tmp_path), 'A/B', ['a/b'], True, False)
    assert relative['matches'] == [
        {'path': 'c/a/b', 'type': 'directory'},
        {'path': 'c/a/b/target.txt', 'type': 'file'},
    ]
    hidden = await search_workspace(fs, str(tmp_path), 'button', [], True, False)
    assert {'path': '.config/Button.ts', 'type': 'file'} in hidden['matches']
    assert not any(item['path'].startswith('.git/') for item in hidden['matches'])
    (tmp_path / '.gitignore').write_text('*.log\n!keep.log\n')
    (tmp_path / 'debug.log').touch()
    (tmp_path / 'keep.log').touch()
    ignored = await search_workspace(fs, str(tmp_path), '.log', [], False, True)
    assert ignored['matches'] == [{'path': 'keep.log', 'type': 'file'}]
    all_files = await search_workspace(fs, str(tmp_path), '.log', [], False, False)
    assert [entry['path'] for entry in all_files['matches']] == ['debug.log', 'keep.log']


@pytest.mark.asyncio
async def test_workspace_search_caps_report_truncation_and_incompleteness_separately(terminal, tmp_path):
    from open_terminal.utils.fs import UserFS
    from open_terminal.utils.search import search_workspace
    fs = UserFS(home=str(tmp_path))
    for name in ('a.txt', 'b.txt', 'c.txt'):
        (tmp_path / name).touch()
    complete = await search_workspace(fs, str(tmp_path), '.txt', [], False, False, limit=1)
    assert complete == {'matches': [{'path': 'a.txt', 'type': 'file'}], 'truncated': True, 'incomplete': False}
    bounded = await search_workspace(fs, str(tmp_path), '.txt', [], False, False, limit=2, max_entries=1)
    assert bounded == {'matches': [{'path': 'a.txt', 'type': 'file'}], 'truncated': False, 'incomplete': True}


@pytest.mark.asyncio
async def test_workspace_search_endpoint_keeps_ordinary_search_contract(terminal, monkeypatch, tmp_path):
    from starlette.requests import Request
    from open_terminal.utils.fs import UserFS
    from fastapi import HTTPException
    fs = UserFS(home=str(tmp_path))
    (tmp_path / 'file.txt').touch()
    blocked = asyncio.Event()
    async def receive():
        await blocked.wait()
        return {'type': 'http.disconnect'}
    request = Request({'type': 'http', 'headers': [], 'query_string': b''}, receive)
    ordinary = await terminal.search_files(request, query='file', path='.', limit=20, type='any', show_hidden=False, fs=fs)
    assert ordinary['results'][0]['path'] == str(tmp_path / 'file.txt')
    workspace = await terminal.search_files(request, query='file', path='.', limit=20, type='any', show_hidden=False, fs=fs, workspace=True)
    assert workspace == {'matches': [{'path': 'file.txt', 'type': 'file'}], 'truncated': False, 'incomplete': False}
    for excluded in ('{}', '[1]', 'invalid'):
        with pytest.raises(HTTPException) as error:
            await terminal.search_files(request, query='file', path='.', limit=20, type='any', show_hidden=False, fs=fs, workspace=True, excluded_paths=excluded)
        assert error.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize('cancelled', [False, True])
async def test_workspace_search_deadline_and_cancellation_reap_process(terminal, monkeypatch, tmp_path, cancelled):
    import sys
    from open_terminal.utils.fs import UserFS
    from open_terminal.utils.search import search_workspace
    create = asyncio.create_subprocess_exec
    launched = asyncio.Event()
    processes = []

    async def sleeping_search(*args, **kwargs):
        process = await create(sys.executable, '-c', 'import time; time.sleep(60)', **kwargs)
        processes.append(process)
        launched.set()
        return process

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', sleeping_search)
    search = asyncio.create_task(search_workspace(
        UserFS(home=str(tmp_path)), str(tmp_path), 'file', [], False, False,
        timeout=30 if cancelled else 0.02,
    ))
    await launched.wait()
    if cancelled:
        search.cancel()
        with pytest.raises(asyncio.CancelledError):
            await search
    else:
        with pytest.raises(terminal.HTTPException) as error:
            await search
        assert error.value.status_code == 408
    assert processes[0].returncode is not None
