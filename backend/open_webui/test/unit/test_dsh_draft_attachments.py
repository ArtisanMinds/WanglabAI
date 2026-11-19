from contextlib import nullcontext
import hashlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
import httpx
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette import formparsers
from starlette.formparsers import MultiPartException

from open_webui.routers import dsh_attachments, dsh_web


def _request(query=b""):
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": query})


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
    # These cases isolate composer streaming; checksum/RPC behavior is covered
    # against a temporary filesystem in test_dsh_attachment_destination.py.
    async def verified(_request, _user, _context, root, _record, destination):
        return {**destination, "absolute_path": destination.get("absolute_path") or str(Path(root) / destination["path"])}
    monkeypatch.setattr(dsh_attachments, "_verify_attachment_destination", verified)
    return user, records


async def _stage(user, filename="report.html", content=b"<h1>Draft</h1>", query=b""):
    upload = UploadFile(file=BytesIO(content), filename=filename, headers=Headers({"content-type": "text/html"}))
    return await dsh_attachments.stage_attachment(_request(query), upload, user)


@pytest.mark.asyncio
async def test_staging_and_preview_do_not_bind_a_chat_or_executor(monkeypatch, cache):
    user, records = cache
    resolve = AsyncMock(side_effect=AssertionError("staging must not resolve a workspace"))
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    result = await _stage(user, "../report.html")
    record = records[result["id"]]
    assert result["name"] == "report.html"
    assert Path(record.path).read_bytes() == b"<h1>Draft</h1>"
    assert record.meta["data"]["original_file_ref"] == {
        "attachmentId": "sha256:" + hashlib.sha256(b"<h1>Draft</h1>").hexdigest(),
        "name": "report.html", "bytes": 14,
    }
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
    app = FastAPI()
    app.get("/opened")(lambda: response)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://preview.test") as client:
        downloaded = await client.get("/opened")
    assert downloaded.content == b"<h1>Draft</h1>"
    for read in (dsh_attachments.download_attachment, dsh_attachments.preview_attachment):
        with pytest.raises(HTTPException) as error:
            await read(staged["id"], user)
        assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_pdf_reader_uses_owned_ranges_and_head_without_a_chat(monkeypatch, cache):
    user, _ = cache
    original = b"%PDF-1.7\n" + b"0123456789" * 200
    staged = await _stage(user, "report.pdf", original)
    resolve = AsyncMock(side_effect=AssertionError("Draft PDF must not create a chat or executor"))
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", resolve)
    app = FastAPI()
    app.include_router(dsh_attachments.router)
    app.dependency_overrides[dsh_attachments.get_verified_user] = lambda: user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://preview.test") as client:
        url = f"/attachments/{staged['id']}/pdf"
        head = await client.head(url)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["content-length"] == str(len(original))
        assert head.headers["content-type"] == "application/pdf"
        assert head.headers["accept-ranges"] == "bytes"
        assert head.headers["content-disposition"].startswith("inline;")
        assert head.headers["cache-control"] == "private, no-store"
        for value, expected in (("bytes=0-15", original[:16]), ("bytes=-10", original[-10:])):
            response = await client.get(url, headers={"Range": value, "If-Range": head.headers["etag"]})
            assert response.status_code == 206 and response.content == expected
            assert response.headers["content-length"] == str(len(expected))
        changed = await client.get(url, headers={"Range": "bytes=0-15", "If-Range": '"old-version"'})
        assert changed.status_code == 200 and changed.content == original
        invalid = await client.get(url, headers={"Range": "bytes=99999-"})
        assert invalid.status_code == 416
        assert invalid.headers["content-range"] == f"bytes */{len(original)}"
        multiple = await client.get(url, headers={"Range": "bytes=0-4,9-15"})
        assert multiple.status_code == 206
        assert multiple.headers["content-type"].startswith("multipart/byteranges;")
        app.dependency_overrides[dsh_attachments.get_verified_user] = lambda: SimpleNamespace(id="other", role="admin")
        assert (await client.get(url)).status_code == 404
        assert (await client.head(url)).status_code == 404
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_office_preview_authenticates_before_provisioning_an_executor(monkeypatch, cache):
    user, _ = cache
    staged = await _stage(user, "report.docx")
    resolve = AsyncMock(side_effect=AssertionError("Unauthorized preview must not provision an executor"))
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", resolve)
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.preview_office_attachment(_request(), staged["id"], SimpleNamespace(id="other", role="admin"))
    assert error.value.status_code == 404
    resolve.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("cached,method", [(False, "HEAD"), (True, "HEAD"), (True, "GET")])
async def test_office_preview_reuses_cached_revision_without_reupload(monkeypatch, cache, cached, method):
    user, _ = cache
    staged = await _stage(user, "report.docx", b"office source")
    target = dsh_web.DshProxyTarget(base_url="http://executor.test/agent", headers={"Authorization": "Bearer route-key"},
                                    connection={}, policy_id="p", context_id="default", direct=True)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target))
    upstream = MagicMock(status=200, headers={"Content-Type": "application/pdf", "Content-Length": "4", "ETag": '"pdf"'})
    missing = MagicMock(status=404)
    calls = []

    async def proxy(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            assert b"".join([chunk async for chunk in kwargs["data"]]) == b"office source"
            return upstream
        return upstream if cached else missing

    monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=SimpleNamespace(request=proxy)))
    request = Request({"type": "http", "method": method, "path": "/", "query_string": b"",
                       "headers": [(b"range", b"bytes=0-3"), (b"authorization", b"untrusted")]})
    response = await dsh_attachments.preview_office_attachment(request, staged["id"], user)
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-length"] == "4"
    assert len(calls) == (1 if cached else 2)
    for _, url, kwargs in calls:
        assert "/files/preview?" in url and "key=" in url
        assert kwargs["headers"]["range"] == "bytes=0-3"
        assert kwargs["headers"]["Authorization"] == "Bearer route-key"
    if not cached:
        missing.release.assert_called_once()
    if method == "HEAD":
        upstream.release.assert_called_once()
    else:
        upstream.release()


@pytest.mark.asyncio
async def test_pdf_preview_checks_whole_file_size_even_for_small_ranges(cache):
    user, records = cache
    staged = await _stage(user, "large.pdf", b"%PDF-1.7")
    with open(records[staged["id"]].path, "r+b") as source:
        source.truncate(dsh_web._WORKSPACE_FILE_MAX_BYTES + 1)
    app = FastAPI()
    app.include_router(dsh_attachments.router)
    app.dependency_overrides[dsh_attachments.get_verified_user] = lambda: user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://preview.test") as client:
        url = f"/attachments/{staged['id']}/pdf"
        for method in ("GET", "HEAD"):
            response = await client.request(method, url, headers={"Range": "bytes=0-7"})
            assert response.status_code == 413
    html = await _stage(user)
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.preview_pdf_attachment(html["id"], user)
    assert error.value.status_code == 415


@pytest.mark.asyncio
async def test_open_pdf_range_survives_attachment_removal_and_closes_descriptor(cache):
    user, records = cache
    original = b"%PDF-1.7\noriginal"
    staged = await _stage(user, "report.pdf", original)
    response = await dsh_attachments.preview_pdf_attachment(staged["id"], user)
    Path(records[staged["id"]].path).unlink()
    sent = []

    async def send(message):
        sent.append(message)

    await response({"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-7")],
                    "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    assert sent[0]["status"] == 206
    assert b"".join(message.get("body", b"") for message in sent) == original[:8]
    assert response.stream.closed
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.preview_pdf_attachment(staged["id"], user)
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_pdf_disconnect_closes_descriptor(cache):
    from starlette.requests import ClientDisconnect

    user, _ = cache
    staged = await _stage(user, "report.pdf", b"%PDF-1.7\noriginal")
    response = await dsh_attachments.preview_pdf_attachment(staged["id"], user)

    async def send(_message):
        raise BrokenPipeError("reader closed")

    with pytest.raises(ClientDisconnect):
        await response({"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    assert response.stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("relative", ["invoice copy.pdf", "folder/nested/invoice copy.pdf"])
async def test_send_promotes_bytes_once_and_retry_reuses_the_same_path(monkeypatch, cache, relative):
    user, records = cache
    staged = await _stage(user, "invoice copy.pdf", b"%PDF-fixture", urlencode({"relative_path": relative}).encode())
    record = records[staged["id"]]
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    context = SimpleNamespace(chat_id="chat-a", workspace_root="/workspace/project/src")
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    uploads = []

    async def upload(request, owner, selected):
        async with request.form() as form:
            file = form["file"]
            uploads.append((file.filename, await file.read(), owner.id, request.query_params["directory"]))
        return {"path": "invoice copy.pdf", "size": 12}

    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    first = await dsh_attachments.commit_attachment(_request(), "chat-a", record.id, user)
    second = await dsh_attachments.commit_attachment(_request(), "chat-a", record.id, user)
    assert first == second == {"path": "invoice copy.pdf", "size": 12,
        "absolute_path": "/workspace/project/src/invoice copy.pdf"}
    assert uploads == [("invoice copy.pdf", b"%PDF-fixture", "owner", str(Path(context.workspace_root) / Path(relative).parent))]
    assert Path(record.path).exists()
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_moved_chat_and_branch_commit_one_shared_folder_file(monkeypatch, cache):
    user, records = cache
    staged = await _stage(user, "notes.txt", b"shared", b"relative_path=research/notes.txt")
    record = records[staged["id"]]
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    contexts = [SimpleNamespace(chat_id=chat, workspace_root=f"/workspace/chats/{chat}") for chat in ("parent", "branch")]
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(side_effect=contexts))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=SimpleNamespace(root="/workspace/folders/ral")))
    uploads = []

    async def upload(request, owner, selected):
        async with request.form() as form:
            uploads.append((request.query_params["directory"], await form["file"].read()))
        return {"path": ".folder-files/research/notes.txt", "absolute_path": "/workspace/folders/ral/research/notes.txt"}

    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    first = await dsh_attachments.commit_attachment(_request(), "parent", record.id, user)
    second = await dsh_attachments.commit_attachment(_request(), "branch", record.id, user)
    assert first == second
    assert uploads == [("/workspace/folders/ral/research", b"shared")]
    assert Path(record.path).read_bytes() == b"shared"
    db.commit.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("same_root", [True, False])
async def test_legacy_attachment_receipt_reuses_only_its_actual_destination(monkeypatch, cache, same_root):
    user, records = cache
    staged = await _stage(user, "notes.txt", b"shared")
    record = records[staged["id"]]
    previous = "/workspace/folders/ral" if same_root else "/workspace/chats/old"
    receipt = {"path": "notes.txt", "absolute_path": f"{previous}/notes.txt"}
    record.meta["data"]["destinations"] = {"parent:/workspace/chats/old": receipt}
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    context = SimpleNamespace(chat_id="branch", workspace_root="/workspace/chats/old")
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=SimpleNamespace(root="/workspace/folders/ral")))
    uploaded = {"path": ".folder-files/notes.txt", "absolute_path": "/workspace/folders/ral/notes.txt"}
    upload = AsyncMock(return_value=uploaded)
    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    result = await dsh_attachments.commit_attachment(_request(), "branch", record.id, user)
    assert result == (receipt if same_root else uploaded)
    assert upload.await_count == (0 if same_root else 1)
    assert record.meta["data"]["destinations"]["parent:/workspace/chats/old"] == receipt


@pytest.mark.asyncio
async def test_attachment_move_out_uses_owned_original_and_distinct_physical_receipt(monkeypatch, cache):
    user, records = cache
    original_bytes = b"original shared attachment"
    staged = await _stage(user, "notes.txt", original_bytes)
    record = records[staged["id"]]
    shared = "/home/user/workspace/.folders/project-a"
    original_receipt = {"path": ".folder-files/notes.txt", "absolute_path": shared + "/notes.txt"}
    record.meta["data"]["destinations"] = {f"workspace:{shared}": original_receipt}
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    context = dsh_web.DshChatContext("chat-a", {"folder_id": None},
        {"id": "session", "user_id": user.id, "chat_id": "chat-a", "harness_session_id": "native-a",
            "context_state": {"workspace_root": shared, "workspace_folder_selected": True}})
    private = dsh_web.conversation_workspace_path(None, user.id, context.chat_id)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(side_effect=[None, SimpleNamespace(root=shared)]))
    uploads = []
    async def upload(request, owner, selected):
        async with request.form() as form:
            uploads.append((request.query_params["directory"], await form["file"].read()))
        return {"path": "notes (1).txt", "absolute_path": private + "/notes (1).txt"}
    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    moved = await dsh_attachments.commit_attachment(_request(), context.chat_id, record.id, user)
    restored = await dsh_attachments.commit_attachment(_request(), context.chat_id, record.id, user)
    assert uploads == [(private, original_bytes)]
    assert moved["absolute_path"] == private + "/notes (1).txt"
    assert restored == original_receipt
    assert record.meta["data"]["destinations"][f"workspace:{shared}"] == original_receipt
    assert record.meta["data"]["destinations"][f"workspace:{private}"] == moved
    assert Path(record.path).read_bytes() == original_bytes
    assert context.workspace_root == shared and context.harness_session_id == "native-a"


@pytest.mark.asyncio
async def test_discard_queues_only_the_cache_and_refuses_regular_uploads(monkeypatch, cache, tmp_path):
    user, records = cache
    staged = await _stage(user)
    record = records[staged["id"]]
    workspace_copy = tmp_path / "sent-report.html"
    workspace_copy.write_text("sent file")
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    assert await dsh_attachments.discard_attachment(record.id, user) == {"removed": True}
    assert Path(record.path).exists()  # Physical deletion runs after commit.
    job = db.add.call_args.args[0]
    assert job.kind == "file" and job.payload == {"path": record.path}
    db.delete.assert_called_once_with(record)
    db.commit.assert_called_once()
    assert workspace_copy.read_text() == "sent file"
    record.meta = {"data": {}}
    record.path = str(workspace_copy)
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.discard_attachment(record.id, user)
    assert error.value.status_code == 404
    assert workspace_copy.exists()


@pytest.mark.asyncio
async def test_draft_upload_caps_actual_bytes_and_cleans_partial_files(monkeypatch, cache, tmp_path):
    user, records = cache
    monkeypatch.setattr(dsh_attachments, "MAX_UPLOAD_BYTES", 4)
    with pytest.raises(HTTPException) as error:
        await _stage(user, "too-large.txt", b"12345")
    assert error.value.status_code == 413
    assert records == {}
    assert list((tmp_path / ".composer").iterdir()) == []
    saved = await _stage(user, "exact.txt", b"1234")
    assert saved["size"] == 4


@pytest.mark.asyncio
async def test_draft_upload_checks_disk_space_before_committing(monkeypatch, cache, tmp_path):
    user, records = cache
    monkeypatch.setattr(dsh_attachments.shutil, "disk_usage", lambda path: SimpleNamespace(free=0))
    with pytest.raises(HTTPException) as error:
        await _stage(user, "full.txt", b"1234")
    assert error.value.status_code == 507
    assert records == {}
    assert list((tmp_path / ".composer").iterdir()) == []


@pytest.mark.asyncio
async def test_upload_declared_size_is_rejected_before_multipart_parsing(cache):
    user, records = cache
    scope = {"type": "http", "method": "POST", "path": "/", "query_string": b"", "headers": [(b"x-file-size", b"52428801")]}
    receive = AsyncMock(side_effect=AssertionError("Oversized upload body must not be read"))
    upload = dsh_attachments._composer_upload(Request(scope, receive), user)
    with pytest.raises(HTTPException) as error:
        await anext(upload)
    assert error.value.status_code == 413
    receive.assert_not_called()
    assert records == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [True, False])
async def test_multipart_cancel_and_actual_size_limit_close_temporary_files(monkeypatch, cache, interrupted):
    from open_webui.utils import upload_limits

    user, records = cache
    temporary = BytesIO()
    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", lambda **kwargs: temporary)
    prefix = b'--upload\r\nContent-Disposition: form-data; name="file"; filename="large.txt"\r\n\r\n123'
    monkeypatch.setattr(upload_limits, "MAX_MULTIPART_BYTES", len(prefix) + 1)
    scope = {"type": "http", "method": "POST", "path": "/", "query_string": b"",
             "headers": [(b"content-type", b"multipart/form-data; boundary=upload")]}
    receive = AsyncMock(side_effect=[
        {"type": "http.request", "body": prefix, "more_body": True},
        {"type": "http.disconnect"} if interrupted else {"type": "http.request", "body": b"45", "more_body": True},
    ])
    with pytest.raises((MultiPartException, HTTPException)) as error:
        await anext(dsh_attachments._composer_upload(Request(scope, receive), user))
    if not interrupted:
        assert error.value.status_code == 413
    assert temporary.closed
    assert records == {}


@pytest.mark.asyncio
async def test_folder_staging_keeps_duplicate_basenames_in_distinct_subfolders(cache):
    user, records = cache
    for relative in ("folder/a/data.csv", "folder/b/data.csv"):
        result = await _stage(user, "data.csv", b"x,y", urlencode({"relative_path": relative}).encode())
        assert result["relative_path"] == relative
        assert records[result["id"]].meta["data"]["relative_path"] == relative
    assert len(records) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("relative", ["../data.csv", "/data.csv", "folder/../../data.csv", "folder/other.csv"])
async def test_folder_staging_rejects_escaping_or_mismatched_paths(cache, relative):
    user, records = cache
    with pytest.raises(HTTPException) as error:
        await _stage(user, "data.csv", b"x,y", urlencode({"relative_path": relative}).encode())
    assert error.value.status_code == 400
    assert records == {}
