"""The native raw upload bridge preserves file and normalized image contracts."""

import hashlib
import io
import json
from contextlib import asynccontextmanager, contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import aiohttp
from aiohttp import web
from fastapi import HTTPException
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from open_webui.internal import db as internal_db
from open_webui.models import cleanup, files
from open_webui.routers import dsh_attachments, dsh_web


def file_reference(name, data):
    return {"attachmentId": "sha256:" + hashlib.sha256(data).hexdigest(), "name": name, "bytes": len(data)}


def image_bytes(media_type, size=(96, 72)):
    output = io.BytesIO()
    Image.new("RGB", size, "navy").save(output, format="JPEG" if media_type == "image/jpeg" else "PNG")
    return output.getvalue()


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "files.db"))
    files.File.__table__.create(engine)
    cleanup.CleanupJob.__table__.create(engine)

    @contextmanager
    def get_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(internal_db, "get_db", get_db)
    monkeypatch.setattr(dsh_attachments, "get_db", get_db)
    monkeypatch.setattr(files, "get_db_context", lambda db=None: get_db() if db is None else nullcontext(db))
    monkeypatch.setattr(dsh_attachments, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(dsh_web, "_dsh_scope_sessions", {})
    context = SimpleNamespace(chat_id="upload-chat", chat={}, session={"user_id": "owner"},
        harness_session_id="upload-session", terminal_context_id="upload-context")

    def records():
        with get_db() as db:
            return [files.FileModel.model_validate(record) for record in db.query(files.File).all()]

    def queued():
        with get_db() as db:
            return [Path(job.payload["path"]) for job in db.query(cleanup.CleanupJob).filter_by(kind="file")]

    yield SimpleNamespace(user=SimpleNamespace(id="owner", role="user"), context=context,
        records=records, queued=queued, directory=tmp_path / ".composer")
    engine.dispose()


@asynccontextmanager
async def upload_host(monkeypatch, handler):
    app = web.Application()
    app.router.add_post("/agent/api/session/uploadFileBinary", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        async with aiohttp.ClientSession() as session:
            target = SimpleNamespace(base_url=f"http://127.0.0.1:{runner.addresses[0][1]}/agent",
                headers={"X-Upload-Owner": "owner"})
            monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(return_value=target))
            monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
            yield
    finally:
        await runner.cleanup()


async def upload(uploads, data, name, media_type=None):
    query = {"sessionId": "upload-session", "name": name}
    if media_type is not None:
        query["mediaType"] = media_type
    receive = AsyncMock(side_effect=[
        {"type": "http.request", "body": data[:7], "more_body": True},
        {"type": "http.request", "body": data[7:], "more_body": False},
    ])
    request = Request({"type": "http", "method": "POST", "scheme": "https",
        "server": ("testserver", 443), "path": "/api/session/uploadFileBinary",
        "query_string": urlencode(query).encode(),
        "headers": [(b"content-type", b"application/octet-stream"),
                    (b"content-length", str(len(data)).encode())]}, receive)
    response = await dsh_web._proxy_http(request, "api/session/uploadFileBinary", uploads.user, context=uploads.context)
    assert receive.await_count == 2
    return response, request


@pytest.mark.asyncio
@pytest.mark.parametrize("media_type,name", [("image/png", "paste & 图.png"), ("image/jpeg", "photo.jpg")])
async def test_image_upload_preserves_normalized_receipt_and_commits_owned_original(monkeypatch, uploads, media_type, name):
    original = image_bytes(media_type)
    normalized = image_bytes("image/png", (48, 36))
    image = {"attachmentId": "sha256:" + hashlib.sha256(normalized).hexdigest(), "mediaType": "image/png",
        "bytes": len(normalized), "width": 48, "height": 36, "name": name,
        "originalDimensions": {"width": 96, "height": 72}}
    result = {"ok": True, "value": {"receiptId": "image-receipt", "image": image}}
    received = []

    async def host(request):
        data = await request.read()
        received.append((dict(request.query), data, request.headers["Content-Length"], request.headers["X-Upload-Owner"]))
        # Like RC1, the presence of mediaType selects an image rather than a file receipt.
        return web.json_response(result if "mediaType" in request.query else {
            "ok": True, "value": {"receiptId": "file-receipt", "file": file_reference(name, data)}})

    async with upload_host(monkeypatch, host):
        response, request = await upload(uploads, original, name, media_type)
    assert response.status_code == 200 and json.loads(response.body) == result
    assert response.headers["cache-control"] == "private, no-store"
    assert received == [({"sessionId": "upload-session", "name": name, "mediaType": media_type}, original, str(len(original)), "owner")]
    record, = uploads.records()
    assert record.user_id == "owner" and Path(record.path).read_bytes() == original
    assert record.meta["content_type"] == media_type
    assert record.meta["data"]["native_file_ref"] == file_reference(name, original)
    assert record.meta["data"]["native_image_ref"] == image
    assert record.meta["data"]["native_receipt_id"] == "image-receipt"
    assert record.meta["data"]["native_session_id"] == "upload-session"
    content = [{"type": "file", "receiptId": "image-receipt"}]
    assert dsh_web._prompt_content(content) == ("", content, None)
    commit = AsyncMock(return_value={"absolute_path": "/workspace/" + name})
    monkeypatch.setattr(dsh_attachments, "commit_attachment", commit)
    prepared = await dsh_web._commit_native_prompt_files(request, uploads.user, uploads.context, "upload-session", content)
    assert prepared[0] == content[0]
    assert json.loads(prepared[1]["text"].split(">", 1)[1].split("</", 1)[0]) == {"name": name, "path": "/workspace/" + name}
    commit.assert_awaited_once_with(request, "upload-chat", record.id, uploads.user)


@pytest.mark.asyncio
async def test_file_upload_still_forwards_exact_stream_and_verifies_original_identity(monkeypatch, uploads):
    data, name = b"%PDF-fixture\n" * 20_000, "notes & refs.pdf"
    result = {"ok": True, "value": {"receiptId": "file-receipt", "file": file_reference(name, data)}}

    async def host(request):
        assert dict(request.query) == {"sessionId": "upload-session", "name": name}
        assert request.content_type == "application/octet-stream" and await request.read() == data
        return web.json_response(result)

    async with upload_host(monkeypatch, host):
        response, _ = await upload(uploads, data, name)
    assert json.loads(response.body) == result
    record, = uploads.records()
    assert Path(record.path).read_bytes() == data
    assert record.meta["data"]["native_file_ref"] == file_reference(name, data)
    assert "native_image_ref" not in record.meta["data"]


@pytest.mark.asyncio
async def test_upload_preserves_host_business_failure_and_discards_unaccepted_original(monkeypatch, uploads):
    result = {"ok": False, "error": {"code": "session/attachment-invalid", "message": "Image limit exceeded",
        "details": {"reason": "IMAGE_TOO_LARGE"}}}

    async def host(request):
        await request.read()
        return web.json_response(result)

    async with upload_host(monkeypatch, host):
        response, _ = await upload(uploads, image_bytes("image/png"), "paste.png", "image/png")
    assert response.status_code == 200 and json.loads(response.body) == result
    assert uploads.records() == [] and uploads.queued() == list(uploads.directory.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["image-shape", "file-digest"])
async def test_upload_rejects_invalid_receipt_and_discards_original(monkeypatch, uploads, invalid):
    data = image_bytes("image/png")
    value = {"receiptId": "invalid-receipt"}
    if invalid == "image-shape":
        value["image"] = {"attachmentId": "sha256:" + "a" * 64, "mediaType": "image/png", "bytes": 4, "width": "48", "height": 36}
    else:
        value["file"] = file_reference("paste.png", b"different bytes")

    async def host(request):
        await request.read()
        return web.json_response({"ok": True, "value": value})

    async with upload_host(monkeypatch, host):
        with pytest.raises(HTTPException) as error:
            await upload(uploads, data, "paste.png", "image/png" if invalid == "image-shape" else None)
    assert error.value.status_code == 502
    assert uploads.records() == [] and uploads.queued() == list(uploads.directory.iterdir())
