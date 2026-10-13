import asyncio
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from wangh.runtime import gateway


@pytest.fixture
def files(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    path = root / "text.txt"
    path.write_bytes("\ufefforiginal\r\n中文😀".encode())
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"private")
    monkeypatch.setenv("AGENT_WORKSPACE", str(root))
    claims = {"cwd": str(root), "sandbox_mode": "read-only"}
    monkeypatch.setattr(gateway, "_executor_claims", lambda _headers: claims)
    return root, path, outside, claims


@pytest.mark.asyncio
async def test_existing_filesystem_endpoint_streams_authorized_original_bytes(files):
    root, path, outside, _ = files
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway.app), base_url="http://executor.test") as client:
        response = await client.post("/executor/v1/fs", json={"action": "readText", "target": str(path), "stream": True})
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.content == path.read_bytes()
        legacy = await client.post("/executor/v1/fs", json={"action": "readText", "target": str(path)})
        assert legacy.json()["content"] == path.read_bytes().decode()
        for candidate, code in [(outside, "FS_SANDBOX_DENIED"), (root, "FS_NOT_REGULAR_FILE"), (root / "absent", "FS_NOT_FOUND")]:
            failure = await client.post("/executor/v1/fs", json={"action": "readText", "target": str(candidate), "stream": True})
            assert failure.status_code >= 400
            assert failure.json()["detail"]["code"] == code


@pytest.mark.asyncio
async def test_stream_keeps_opened_inode_after_target_becomes_an_outside_symlink(files):
    _, path, outside, claims = files
    original = path.read_bytes()
    stream, info = gateway._executor_open_text_stream(claims, str(path))
    response = gateway._ExecutorTextStreamResponse(stream, info)
    path.rename(path.with_suffix(".retained"))
    path.symlink_to(outside)
    frames = []

    async def send(frame):
        frames.append(frame)

    async def receive():
        await asyncio.Event().wait()

    await response({"type": "http", "method": "POST", "headers": [], "asgi": {"spec_version": "2.4"}}, receive, send)
    assert b"".join(frame.get("body", b"") for frame in frames) == original
    assert stream.closed
    with pytest.raises(HTTPException) as failure:
        gateway._executor_open_text_stream(claims, str(path))
    assert failure.value.detail["code"] == "FS_SANDBOX_DENIED"


@pytest.mark.asyncio
@pytest.mark.parametrize("spec", ["2.3", "2.4"])
async def test_disconnect_or_cancellation_closes_the_descriptor(files, spec):
    _, path, _, claims = files
    stream, info = gateway._executor_open_text_stream(claims, str(path))
    response = gateway._ExecutorTextStreamResponse(stream, info)
    started = asyncio.Event()

    async def send(_frame):
        started.set()
        await asyncio.Event().wait()

    async def receive():
        await started.wait()
        return {"type": "http.disconnect"}

    task = asyncio.create_task(response({"type": "http", "method": "POST", "headers": [], "asgi": {"spec_version": spec}}, receive, send))
    await started.wait()
    if spec == "2.4":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert stream.closed


@pytest.mark.asyncio
async def test_cancelled_open_awaits_the_worker_and_closes_its_descriptor(files, monkeypatch):
    _, path, _, claims = files
    opened, release = threading.Event(), threading.Event()
    retained = []
    actual = gateway._executor_open_text_stream

    def opening(*args):
        value = actual(*args)
        retained.append(value[0])
        opened.set()
        release.wait(timeout=5)
        return value

    async def body():
        return {"action": "readText", "target": str(path), "stream": True}

    monkeypatch.setattr(gateway, "_executor_open_text_stream", opening)
    task = asyncio.create_task(gateway.executor_filesystem(SimpleNamespace(headers={}, json=body)))
    assert await asyncio.to_thread(opened.wait, 5)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert retained[0].closed
