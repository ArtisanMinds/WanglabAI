import asyncio
import importlib
import importlib.metadata
import io
import stat
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qsl
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import FormData


def upload_request(uploaded):
    return SimpleNamespace(headers={}, form=AsyncMock(return_value=FormData({"file": uploaded})))


@pytest.mark.asyncio
async def test_multipart_disconnect_closes_partially_received_upload(terminal, monkeypatch):
    import starlette.formparsers

    opened = []
    spool = starlette.formparsers.SpooledTemporaryFile
    def track_spool(*args, **kwargs):
        file = spool(*args, **kwargs)
        opened.append(file)
        return file
    monkeypatch.setattr(starlette.formparsers, "SpooledTemporaryFile", track_spool)
    async def stream():
        yield (b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="data.bin"\r\n'
               b'Content-Type: application/octet-stream\r\n\r\npartial data\r\n')
        raise asyncio.CancelledError()
    from starlette.datastructures import Headers
    parser = terminal.UploadParser(Headers({"content-type": "multipart/form-data; boundary=boundary"}), stream())
    with pytest.raises(asyncio.CancelledError):
        await parser.parse()
    assert opened and all(file.closed for file in opened)


@pytest.mark.asyncio
async def test_http_upload_keeps_validation_and_atomic_workspace_publish(terminal, tmp_path):
    import httpx
    from open_terminal.utils.fs import UserFS

    fs = UserFS(home=str(tmp_path))
    terminal.app.dependency_overrides[terminal.get_filesystem] = lambda: fs
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=terminal.app), base_url="http://terminal") as client:
            headers = {"Authorization": f"Bearer {terminal.API_KEY}"}
            response = await client.post("/files/upload", params={"directory": str(tmp_path)}, headers=headers,
                                         files={"file": ("binary.bin", b"payload\x00\xff")})
            assert response.status_code == 200 and response.json()["size"] == 9
            assert (tmp_path / "binary.bin").read_bytes() == b"payload\x00\xff"
            invalid = await client.post("/files/upload", params={"directory": str(tmp_path)}, headers=headers,
                                       data={"file": "text instead of a file"})
            assert invalid.status_code == 422
            assert invalid.json()["detail"][0]["loc"][:2] == ["body", "file"]
            assert list(tmp_path.glob(".upload-*")) == []
    finally:
        terminal.app.dependency_overrides.clear()


@pytest.fixture
def terminal(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY_FILE", raising=False)
    monkeypatch.setenv("OPEN_TERMINAL_API_KEY", "upload-test-key")
    monkeypatch.setenv("OPEN_TERMINAL_MULTI_USER", "false")
    monkeypatch.setenv("OPEN_TERMINAL_ENABLE_NOTEBOOKS", "false")
    monkeypatch.setenv("OPEN_TERMINAL_LOG_DIR", str(tmp_path / "logs"))
    version = importlib.metadata.version
    monkeypatch.setattr(importlib.metadata, "version",
                        lambda name: "0.14.1" if name == "open-terminal" else version(name))
    return importlib.import_module("open_terminal.main")


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [0, 2 * 64 * 1024 + 37])
async def test_upload_reads_bounded_binary_chunks_and_returns_exact_size(terminal, tmp_path, size):
    from open_terminal.utils.fs import UserFS

    content = (bytes(range(256)) * ((size + 255) // 256))[:size]
    reads = []

    class CountedUpload(UploadFile):
        async def read(self, size=-1):
            reads.append(size)
            assert 0 < size <= 64 * 1024
            return await super().read(size)

    uploaded = CountedUpload(filename="../../binary.bin", file=io.BytesIO(content))
    directory = tmp_path / "nested" / "destination"
    result = await terminal.upload_file(http_request=upload_request(uploaded), directory=str(directory), fs=UserFS(home=str(tmp_path)))
    path = directory / "binary.bin"
    assert result == {"path": str(path), "size": size}
    assert path.read_bytes() == content
    assert len(reads) == (4 if size else 1)
    assert uploaded.file.closed


@pytest.mark.asyncio
async def test_streamed_write_preserves_parent_creation_and_owner_fixup(terminal, monkeypatch, tmp_path):
    from open_terminal.utils.fs import UserFS

    fs = UserFS(username="alice", home=str(tmp_path))
    path = tmp_path / "new" / "nested" / "file.bin"

    async def parents(value):
        Path(value).mkdir(parents=True, exist_ok=True)

    ensure = AsyncMock(side_effect=parents)
    owner = AsyncMock()
    monkeypatch.setattr(fs, "_ensure_parents", ensure)
    monkeypatch.setattr(fs, "_chown", owner)

    async def chunks():
        yield b"first\x00"
        yield b"\xfflast"

    assert await fs.write_chunks(str(path), chunks()) == 11
    assert path.read_bytes() == b"first\x00\xfflast"
    ensure.assert_awaited_once_with(str(path.parent))
    owner.assert_awaited_once()
    temporary = Path(owner.await_args.args[0])
    assert temporary.parent == path.parent and temporary.name.startswith(".upload-")
    assert not temporary.exists()


@pytest.mark.asyncio
async def test_upload_rejects_another_users_home_before_reading(terminal):
    from open_terminal.utils.fs import UserFS

    fs = UserFS(username="alice", home="/home/alice")
    uploaded = UploadFile(filename="private.bin", file=io.BytesIO(b"private"))
    uploaded.read = AsyncMock(side_effect=AssertionError("rejected upload must not be read"))
    with pytest.raises(HTTPException) as raised:
        await terminal.upload_file(http_request=upload_request(uploaded), directory="/home/bob", fs=fs)
    assert raised.value.status_code == 403
    uploaded.read.assert_not_awaited()
    assert uploaded.file.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("failure_at", ["read", "write", "cancel", "publish", "chown"])
async def test_failed_streamed_upload_keeps_old_file_and_removes_temporary_file(
    terminal, monkeypatch, tmp_path, existing, failure_at,
):
    from open_terminal.utils import fs as filesystem

    path = tmp_path / "destination.bin"
    if existing:
        path.write_bytes(b"existing complete data")
        path.chmod(0o640)
    fs = filesystem.UserFS(home=str(tmp_path))
    reading = asyncio.Event()
    failure = OSError("interrupted upload")

    async def chunks():
        yield b"first complete chunk"
        if failure_at == "read":
            raise failure
        if failure_at == "cancel":
            reading.set()
            await asyncio.Event().wait()
        yield b"second complete chunk"

    if failure_at == "write":
        original_open = filesystem.aiofiles.open

        class InterruptedWriter:
            def __init__(self, *args, **kwargs):
                self.context = original_open(*args, **kwargs)
                self.writes = 0

            async def __aenter__(self):
                self.output = await self.context.__aenter__()
                return self

            async def write(self, content):
                self.writes += 1
                if self.writes == 2:
                    raise failure
                return await self.output.write(content)

            async def __aexit__(self, *args):
                return await self.context.__aexit__(*args)

        monkeypatch.setattr(filesystem.aiofiles, "open", InterruptedWriter)
    elif failure_at == "publish":
        monkeypatch.setattr(filesystem.os, "replace", lambda *_: (_ for _ in ()).throw(failure))
    elif failure_at == "chown":
        monkeypatch.setattr(fs, "_chown", AsyncMock(side_effect=failure))

    if failure_at == "cancel":
        task = asyncio.create_task(fs.write_chunks(str(path), chunks()))
        await asyncio.wait_for(reading.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(OSError) as raised:
            await fs.write_chunks(str(path), chunks())
        assert raised.value is failure
    if existing:
        assert path.read_bytes() == b"existing complete data"
        assert stat.S_IMODE(path.stat().st_mode) == 0o640
    else:
        assert not path.exists()
    assert list(tmp_path.glob(".upload-*")) == []


@pytest.mark.asyncio
async def test_complete_stream_replaces_old_file_without_changing_its_mode(terminal, tmp_path):
    from open_terminal.utils.fs import UserFS

    path = tmp_path / "destination.bin"
    path.write_bytes(b"old")
    path.chmod(0o640)
    uploaded = UploadFile(filename=path.name, file=io.BytesIO(b"new\x00\xffcomplete"))
    result = await terminal.upload_file(http_request=upload_request(uploaded), directory=str(tmp_path), fs=UserFS(home=str(tmp_path)))
    assert result == {"path": str(path), "size": 13}
    assert path.read_bytes() == b"new\x00\xffcomplete"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert list(tmp_path.glob(".upload-*")) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("query, expected", [
    (b"key=one&key=null&key=two&empty=&flag", [("key", "one"), ("key", "two"), ("empty", ""), ("flag", "")]),
    (b"a=NULL&b=Null&c=NuLl&d=nullish", [("d", "nullish")]),
    (b"name=%E6%B5%8B%E8%AF%95&drop=null&name=%F0%9F%8E%AC", [("name", "测试"), ("name", "🎬")]),
    (b"empty=&key=one&key=two", [("empty", ""), ("key", "one"), ("key", "two")]),
])
async def test_null_query_filter_preserves_repetition_empty_values_and_unicode(terminal, query, expected):
    seen = []
    receive, send = AsyncMock(), AsyncMock()

    async def app(scope, actual_receive, actual_send):
        seen.append(scope)
        assert actual_receive is receive and actual_send is send
        await actual_send({"type": "http.response.body", "body": b"chunk", "more_body": True})
        await actual_send({"type": "http.response.body", "body": b"tail", "more_body": False})

    scope = {"type": "http", "query_string": query, "headers": []}
    await terminal.NormalizeNullQueryMiddleware(app)(scope, receive, send)
    assert parse_qsl(seen[0]["query_string"].decode(), keep_blank_values=True) == expected
    assert scope["query_string"] == query
    assert send.await_count == 2
    assert [call.args[0]["body"] for call in send.await_args_list] == [b"chunk", b"tail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_type", ["websocket", "lifespan"])
async def test_query_middleware_passes_non_http_scope_through_unchanged(terminal, scope_type):
    scope = {"type": scope_type, "query_string": b"key=null"}
    app = AsyncMock()
    receive, send = AsyncMock(), AsyncMock()
    await terminal.NormalizeNullQueryMiddleware(app)(scope, receive, send)
    assert app.await_args.args == (scope, receive, send)
    assert app.await_args.args[0] is scope


@pytest.mark.asyncio
async def test_query_middleware_preserves_application_cancellation(terminal):
    failure = asyncio.CancelledError()
    app = AsyncMock(side_effect=failure)
    with pytest.raises(asyncio.CancelledError) as raised:
        await terminal.NormalizeNullQueryMiddleware(app)(
            {"type": "http", "query_string": b"key=null"}, AsyncMock(), AsyncMock(),
        )
    assert raised.value is failure


@pytest.mark.asyncio
async def test_create_empty_file_never_replaces_an_existing_entry(terminal, tmp_path):
    import httpx
    from open_terminal.utils.fs import UserFS

    fs = UserFS(home=str(tmp_path))
    terminal.app.dependency_overrides[terminal.get_filesystem] = lambda: fs
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=terminal.app), base_url="http://terminal") as client:
            headers = {"Authorization": f"Bearer {terminal.API_KEY}"}
            params = {"directory": str(tmp_path)}
            response = await client.post("/files/create", params=params, headers=headers,
                                         files={"file": ("new.txt", b"")})
            assert response.status_code == 200 and (tmp_path / "new.txt").read_bytes() == b""
            (tmp_path / "new.txt").write_text("keep this")
            response = await client.post("/files/create", params=params, headers=headers,
                                         files={"file": ("new.txt", b"")})
            assert response.status_code == 409
            assert (tmp_path / "new.txt").read_text() == "keep this"
            assert list(tmp_path.glob(".upload-*")) == []
    finally:
        terminal.app.dependency_overrides.clear()
