from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers
from starlette.requests import Request

from open_webui.routers import dsh_attachments, dsh_web


def _request():
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""})


@pytest.fixture
def cache(monkeypatch, tmp_path):
    records = {}
    user = SimpleNamespace(id="owner", role="user")
    monkeypatch.setattr(dsh_attachments, "UPLOAD_DIR", tmp_path)

    def insert(user_id, form):
        record = SimpleNamespace(**form.model_dump(), user_id=user_id, updated_at=0)
        records[record.id] = record
        return record

    def owned(attachment_id, user_id):
        record = records.get(attachment_id)
        return record if record is not None and record.user_id == user_id else None

    monkeypatch.setattr(dsh_attachments.Files, "insert_new_file", insert)
    monkeypatch.setattr(dsh_attachments.Files, "get_file_by_id_and_user_id", owned)
    return user, records


async def _stage(user, filename="report.html", content=b"<h1>Draft</h1>"):
    upload = UploadFile(file=BytesIO(content), filename=filename, headers=Headers({"content-type": "text/html"}))
    return await dsh_attachments.stage_attachment(_request(), upload, user)


@pytest.mark.asyncio
async def test_staging_and_preview_do_not_bind_a_chat_or_executor(monkeypatch, cache):
    user, records = cache
    resolve = AsyncMock(side_effect=AssertionError("staging must not resolve a workspace"))
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    result = await _stage(user, "../report.html")
    record = records[result["id"]]
    assert result["name"] == "report.html"
    assert Path(record.path).read_bytes() == b"<h1>Draft</h1>"
    preview = await dsh_attachments.preview_attachment(result["id"], user)
    assert preview == {"path": "report.html", "mediaType": "text/html", "encoding": "utf8", "content": "<h1>Draft</h1>", "size": 14}
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_cached_preview_is_owned_even_for_another_administrator(cache):
    user, _ = cache
    result = await _stage(user)
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.preview_attachment(result["id"], SimpleNamespace(id="other", role="admin"))
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_open_download_survives_removal_and_later_reads_are_not_found(cache):
    user, records = cache
    staged = await _stage(user)
    response = await dsh_attachments.download_attachment(staged["id"], user)
    Path(records[staged["id"]].path).unlink()
    assert b"".join([chunk async for chunk in response.body_iterator]) == b"<h1>Draft</h1>"
    await response.background()
    for read in (dsh_attachments.download_attachment, dsh_attachments.preview_attachment):
        with pytest.raises(HTTPException) as error:
            await read(staged["id"], user)
        assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_send_promotes_bytes_once_and_retry_reuses_the_same_path(monkeypatch, cache):
    user, records = cache
    staged = await _stage(user, "invoice copy.pdf", b"%PDF-fixture")
    record = records[staged["id"]]
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    context = SimpleNamespace(chat_id="chat-a", workspace_root="/workspace/project/src")
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    uploads = []

    async def upload(request, owner, selected):
        async with request.form() as form:
            file = form["file"]
            uploads.append((file.filename, await file.read(), owner.id, selected.workspace_root))
        return {"path": "invoice copy.pdf", "size": 12}

    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    first = await dsh_attachments.commit_attachment(_request(), "chat-a", record.id, user)
    second = await dsh_attachments.commit_attachment(_request(), "chat-a", record.id, user)
    assert first == second == {"path": "invoice copy.pdf", "size": 12}
    assert uploads == [("invoice copy.pdf", b"%PDF-fixture", "owner", "/workspace/project/src")]
    assert Path(record.path).exists()
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_discard_removes_only_the_cache_and_refuses_regular_uploads(monkeypatch, cache, tmp_path):
    user, records = cache
    staged = await _stage(user)
    record = records[staged["id"]]
    workspace_copy = tmp_path / "sent-report.html"
    workspace_copy.write_text("sent file")
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    assert await dsh_attachments.discard_attachment(record.id, user) == {"removed": True}
    assert not Path(record.path).exists()
    assert workspace_copy.read_text() == "sent file"
    record.meta = {"data": {}}
    record.path = str(workspace_copy)
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.discard_attachment(record.id, user)
    assert error.value.status_code == 404
    assert workspace_copy.exists()
