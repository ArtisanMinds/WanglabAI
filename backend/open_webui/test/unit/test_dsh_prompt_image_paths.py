"""Inline images keep visual bytes and gain an owned Executor file path."""

import asyncio
import base64
import gc
import io
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from open_webui.internal import db as internal_db
from open_webui.models import files
from open_webui.routers import dsh_attachments, dsh_web


def image(name="image.png", color="navy"):
    output = io.BytesIO()
    Image.new("RGB", (36, 183), color).save(output, format="PNG")
    part = {"type": "image", "mediaType": "image/png", "data": base64.b64encode(output.getvalue()).decode()}
    if name is not None:
        part["name"] = name
    return part


def marker(part):
    prefix, suffix = "\n<wangh-workspace-file>", "</wangh-workspace-file>\n"
    assert part["type"] == "text" and part["text"].startswith(prefix) and part["text"].endswith(suffix)
    return json.loads(part["text"][len(prefix):-len(suffix)])


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "files.db"))
    files.File.__table__.create(engine)

    @contextmanager
    def get_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(internal_db, "get_db", get_db)
    monkeypatch.setattr(dsh_attachments, "get_db", get_db)
    monkeypatch.setattr(files, "get_db_context", lambda db=None: get_db() if db is None else nullcontext(db))
    monkeypatch.setattr(dsh_attachments, "UPLOAD_DIR", tmp_path)
    context = SimpleNamespace(chat_id="chat-a", chat={}, session={"model_id": "model-a"},
        harness_session_id="session-a", workspace_root="/workspace/private/chat-a")
    user = SimpleNamespace(id="owner", role="user")
    request = Request({"type": "http", "method": "POST", "path": "/prompt", "headers": [],
        "query_string": b"relative_path=untrusted/other.png"})
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    transferred = []

    async def upload(request, owner, selected):
        async with request.form() as form:
            source = form["file"]
            transferred.append({"name": source.filename, "data": await source.read(),
                "directory": request.query_params["directory"], "owner": owner.id})
        return {"path": source.filename, "absolute_path": request.query_params["directory"] + "/" + source.filename}

    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)

    def records():
        with get_db() as db:
            return [files.FileModel.model_validate(record) for record in db.query(files.File).all()]

    yield SimpleNamespace(request=request, user=user, context=context, transferred=transferred, records=records, get_db=get_db)
    engine.dispose()


async def commit(uploads, content, *, user=None, session="session-a"):
    return await dsh_web._commit_native_prompt_images(
        uploads.request, user or uploads.user, uploads.context, session, content,
    )


@pytest.mark.asyncio
async def test_image_original_is_committed_beside_unchanged_visual_bytes_at_actual_folder_path(monkeypatch, uploads):
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=SimpleNamespace(root="/workspace/folders/research")))
    part = image()
    content = [{"type": "text", "text": "Extract text"}, part]
    output = await commit(uploads, content)
    assert output[:2] == content
    assert marker(output[2]) == {"name": "image.png", "path": "/workspace/folders/research/image.png"}
    assert uploads.transferred == [{"name": "image.png", "data": base64.b64decode(part["data"]),
        "directory": "/workspace/folders/research", "owner": "owner"}]
    original = uploads.records()[0]
    assert Path(original.path).read_bytes() == base64.b64decode(part["data"])
    assert original.meta["data"]["relative_path"] == "image.png"


@pytest.mark.asyncio
async def test_concurrent_retry_and_cold_process_reuse_one_original_and_destination(uploads):
    content = [image(), image()]
    first, repeated = await asyncio.gather(commit(uploads, content), commit(uploads, content))
    assert first == repeated
    assert len(uploads.records()) == len(uploads.transferred) == 1
    dsh_web._prompt_image_locks.clear()
    assert await commit(uploads, content) == first
    assert len(uploads.records()) == len(uploads.transferred) == 1
    gc.collect()
    assert not dsh_web._prompt_image_locks


@pytest.mark.asyncio
async def test_reused_image_commits_to_the_current_folder_after_a_workspace_move(monkeypatch, uploads):
    first = await commit(uploads, [image()])
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=SimpleNamespace(root="/workspace/folders/current")))
    moved = await commit(uploads, [image()])
    assert marker(first[1])["path"] == "/workspace/private/chat-a/image.png"
    assert marker(moved[1])["path"] == "/workspace/folders/current/image.png"
    assert len(uploads.records()) == 1
    assert [upload["directory"] for upload in uploads.transferred] == ["/workspace/private/chat-a", "/workspace/folders/current"]


@pytest.mark.asyncio
async def test_image_reuse_is_scoped_to_owner_session_name_and_content(uploads):
    await commit(uploads, [image()])
    await commit(uploads, [image()], user=SimpleNamespace(id="other", role="user"))
    await commit(uploads, [image()], session="other-session")
    await commit(uploads, [image("renamed.png")])
    await commit(uploads, [image(color="red")])
    assert len(uploads.records()) == len(uploads.transferred) == 5
    assert sorted(record.user_id for record in uploads.records()) == ["other", "owner", "owner", "owner", "owner"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,expected", [(None, "image.png"), (r"C:\private\source.png", "source.png"), ("..", "image.png"), ("图" * 100 + ".png", "图" * 83 + ".png")])
async def test_image_name_is_safe_and_matches_the_machine_context(uploads, name, expected):
    output = await commit(uploads, [image(name)])
    assert output[0]["name"] == marker(output[1])["name"] == uploads.records()[0].filename == expected
    assert len(expected.encode("utf-8")) <= 255


@pytest.mark.asyncio
async def test_mixed_native_files_and_images_keep_order_and_distinct_owned_paths(uploads):
    staged = await dsh_attachments.stage_attachment(
        Request({"type": "http", "query_string": b""}),
        files_upload := dsh_attachments.UploadFile(io.BytesIO(b"document"), filename="notes.txt"), uploads.user,
    )
    await files_upload.close()
    with uploads.get_db() as db:
        record = db.get(files.File, staged["id"])
        record.meta = {**record.meta, "data": {**record.meta["data"], "native_receipt_id": "receipt-a", "native_session_id": "session-a"}}
        db.commit()
    content = [{"type": "file", "receiptId": "receipt-a"}, image(), {"type": "text", "text": "Compare"}]
    prepared = await dsh_web._commit_native_prompt_files(uploads.request, uploads.user, uploads.context, "session-a", content)
    output = await commit(uploads, prepared)
    assert [part["type"] for part in output] == ["file", "text", "image", "text", "text"]
    assert marker(output[1])["path"] == "/workspace/private/chat-a/notes.txt"
    assert marker(output[3])["path"] == "/workspace/private/chat-a/image.png"
    assert output[-1] == content[-1]
    assert [item["data"] for item in uploads.transferred] == [b"document", base64.b64decode(content[1]["data"])]


def handoff(monkeypatch, uploads, *, active=True):
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *_: True)
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", Mock())
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_: SimpleNamespace(id="run-a", model_id="model-a", status="running") if active else None)
    forward = AsyncMock(return_value=dsh_web._rpc_ok("prompt-a", {"accepted": True}))
    monkeypatch.setattr(dsh_web, "_forward_active_dsh_prompt", forward)
    prepare = Mock(return_value=(SimpleNamespace(id="run-a"), False))
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", AsyncMock(return_value=uploads.context.workspace_root))
    monkeypatch.setattr(dsh_web, "_model_for_chat", lambda *_: ("model-a", {}))
    monkeypatch.setattr(dsh_web, "_default_agent_mode", lambda *_: ("standard", {"base": "standard"}))
    monkeypatch.setattr(dsh_web, "_default_terminal_permission", lambda *_: "workspace-write")
    monkeypatch.setattr(dsh_web, "_materialize_dsh_draft", AsyncMock(return_value=uploads.context))
    monkeypatch.setattr(dsh_web, "_wait_for_prompt_admission", AsyncMock(return_value=dsh_web._rpc_ok("prompt-a", {"accepted": True})))
    envelope = {"type": "client-request", "rpcId": "prompt-a", "method": "session.prompt", "payload": {
        "requestId": "prompt-a", "sessionId": "session-a", "mode": "queue", "content": [image()],
    }}
    return envelope, forward, prepare


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [False, True])
async def test_normal_prompt_preserves_image_and_path_in_durable_or_active_native_content(monkeypatch, uploads, active):
    envelope, forward, prepare = handoff(monkeypatch, uploads, active=active)
    response = await dsh_web._handoff_scoped_prompt(uploads.request, uploads.user, uploads.context, envelope)
    assert b'"accepted":true' in response.body
    content = forward.await_args.args[3]["payload"]["content"] if active else prepare.call_args.kwargs["form_data"]["dsh_prompt"]["content"]
    assert content[0] == envelope["payload"]["content"][0]
    assert marker(content[1])["path"] == "/workspace/private/chat-a/image.png"


@pytest.mark.asyncio
async def test_retained_file_edit_still_commits_inline_image(monkeypatch, uploads):
    envelope, forward, prepare = handoff(monkeypatch, uploads, active=False)
    retained = {"retained": {"file_id": "file-a", "attachment": {"name": "notes.txt"}}}
    retained_commit = AsyncMock(side_effect=lambda _r, _u, _c, content, _retained: content)
    native_commit = AsyncMock(side_effect=AssertionError("retained edits use their existing file path"))
    monkeypatch.setattr(dsh_web, "_commit_retained_edit_files", retained_commit)
    monkeypatch.setattr(dsh_web, "_commit_native_prompt_files", native_commit)
    response = await dsh_web._handoff_scoped_prompt(uploads.request, uploads.user, uploads.context, envelope,
        retained_files=retained, edit_before_seq=3)
    assert b'"accepted":true' in response.body
    content = prepare.call_args.kwargs["form_data"]["dsh_prompt"]["content"]
    assert content[0]["type"] == "image"
    assert marker(content[1])["path"] == "/workspace/private/chat-a/image.png"
    retained_commit.assert_awaited_once()
    native_commit.assert_not_awaited()
    forward.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["credit", "quota", "target"])
async def test_admission_failures_never_forward_or_create_a_run_and_retry_reuses_staging(monkeypatch, uploads, failure):
    envelope, forward, prepare = handoff(monkeypatch, uploads)
    original_upload = dsh_web._upload_dsh_workspace_file
    original_resolve = dsh_web._resolve_scoped_surface_context
    blocked = Mock(side_effect=HTTPException(403, failure))
    if failure == "credit":
        monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", blocked)
    elif failure == "quota":
        monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", AsyncMock(side_effect=HTTPException(413, failure)))
    else:
        monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(side_effect=HTTPException(403, failure)))
    response = await dsh_web._handoff_scoped_prompt(uploads.request, uploads.user, uploads.context, envelope)
    assert b'"ok":false' in response.body and failure.encode() in response.body
    forward.assert_not_awaited()
    prepare.assert_not_called()
    assert not uploads.transferred
    assert len(uploads.records()) == (0 if failure == "credit" else 1)
    if failure != "credit":
        monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", original_upload)
        monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", original_resolve)
        response = await dsh_web._handoff_scoped_prompt(uploads.request, uploads.user, uploads.context, envelope)
        assert b'"accepted":true' in response.body
        assert len(uploads.records()) == len(uploads.transferred) == 1


@pytest.mark.asyncio
async def test_text_prompt_does_no_new_image_io(monkeypatch):
    monkeypatch.setattr(internal_db, "get_db", Mock(side_effect=AssertionError("no image database lookup")))
    monkeypatch.setattr(dsh_attachments, "stage_attachment", AsyncMock(side_effect=AssertionError("no image staging")))
    content = [{"type": "text", "text": "Hello"}]
    assert await dsh_web._commit_native_prompt_images(None, None, None, None, content) is content
