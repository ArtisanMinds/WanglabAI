import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
from aiohttp import web
from fastapi import HTTPException
import pytest

from open_webui.routers import dsh_attachments, dsh_web
from open_webui.utils import agent_runtime, dsh_file_attachments, harness_runtime


def reference(name="paste.txt", data=b"Original text"):
    return {"attachmentId": "sha256:" + hashlib.sha256(data).hexdigest(), "name": name, "bytes": len(data)}


@pytest.mark.asyncio
async def test_edit_keeps_file_order_and_reuses_owned_originals_across_forks(monkeypatch):
    first, second = reference(), reference("other.txt", b"Second file")
    record_a, record_b = SimpleNamespace(id="file-a"), SimpleNamespace(id="file-b")
    lookup = Mock(return_value=[(record_b, second), (record_a, first), (SimpleNamespace(id="duplicate-a"), first)])
    monkeypatch.setattr(dsh_file_attachments, "lookup_owned_native_attachment_refs", lookup)
    content = [{"type": "file", "attachment": first}, {"type": "text", "text": "Revised"},
               {"type": "file", "attachment": second}, {"type": "file", "attachment": first}]
    prepared, retained = await dsh_web._retained_edit_content(SimpleNamespace(id="owner"), content)
    lookup.assert_called_once_with("owner", [first, second, first])
    assert prepared == [
        {"type": "file", "receiptId": "wangh-edit:0:file-a"}, {"type": "text", "text": "Revised"},
        {"type": "file", "receiptId": "wangh-edit:1:file-b"}, {"type": "file", "receiptId": "wangh-edit:2:file-a"},
    ]
    assert retained["wangh-edit:0:file-a"] == retained["wangh-edit:2:file-a"] == {"file_id": "file-a", "attachment": first}
    assert retained["wangh-edit:1:file-b"] == {"file_id": "file-b", "attachment": second}
    assert content[0] == {"type": "file", "attachment": first}


@pytest.mark.asyncio
@pytest.mark.parametrize("part", [
    {"type": "file", "receiptId": "old-retired-receipt"},
    {"type": "file", "attachment": {"attachmentId": "/etc/passwd", "name": "paste.txt", "bytes": 12}},
    {"type": "file", "attachment": reference()},
])
async def test_edit_rejects_unknown_or_invalid_file_references_before_admission(monkeypatch, part):
    lookup = Mock(return_value=[])
    monkeypatch.setattr(dsh_file_attachments, "lookup_owned_native_attachment_refs", lookup)
    with pytest.raises(HTTPException) as error:
        await dsh_web._retained_edit_content(SimpleNamespace(id="owner"), [part])
    assert error.value.status_code in {400, 403}


@pytest.mark.asyncio
async def test_edit_workspace_commit_uses_existing_original_and_physical_destination(monkeypatch):
    ref = reference()
    retained = {"wangh-edit:0:file-a": {"file_id": "file-a", "attachment": ref}}
    content = [{"type": "file", "receiptId": "wangh-edit:0:file-a"}, {"type": "text", "text": "Revised"}]
    commit = AsyncMock(return_value={"path": ".folder-files/paste.txt", "absolute_path": "/workspace/ral/paste.txt"})
    monkeypatch.setattr(dsh_attachments, "commit_attachment", commit)
    request, user = SimpleNamespace(), SimpleNamespace(id="owner")
    result = await dsh_web._commit_retained_edit_files(request, user, SimpleNamespace(chat_id="chat"), content, retained)
    commit.assert_awaited_once_with(request, "chat", "file-a", user)
    assert result == [content[0], {"type": "text", "text": '\n<wangh-workspace-file>{"name":"paste.txt","path":"/workspace/ral/paste.txt"}</wangh-workspace-file>\n'}, content[1]]


def executor(retained, content):
    value = object.__new__(harness_runtime.HarnessRunExecutor)
    value.metadata = {"dsh_edit_before_seq": 3, "dsh_retained_file_refs": retained}
    value.run = SimpleNamespace(harness_session_id="edited-child")
    value.user = SimpleNamespace(id="owner")
    value.prompt_rpc_id = "edit-request"
    value.prompt = harness_runtime.HarnessPrompt(text="Revised", files=(), native_content=tuple(content), client_time_zone="UTC")
    value.client = SimpleNamespace(stage_retained_file=AsyncMock(return_value={"type": "file", "receiptId": "new-child-receipt"}))
    return value


def test_encrypted_run_snapshot_keeps_verified_retained_refs_without_file_bytes():
    ref = reference()
    retained = {"wangh-edit:0:file-a": {"file_id": "file-a", "attachment": ref}}
    content = [{"type": "file", "receiptId": "wangh-edit:0:file-a"}, {"type": "text", "text": "Revised"}]
    payload = agent_runtime._minimal_agent_payload(
        model_id="selected-model", form_data={"dsh_prompt": {"requestId": "edit-request", "content": content}},
        metadata={"dsh_native": True, "dsh_edit_before_seq": 3, "dsh_retained_file_refs": retained}, api_request=False,
    )
    assert payload["metadata"]["dsh_retained_file_refs"] == retained
    prompt = harness_runtime.extract_harness_prompt(payload["form_data"], payload["metadata"])
    assert prompt.content() == content


@pytest.mark.asyncio
async def test_worker_restages_owned_files_under_the_edited_child_and_preserves_prompt(monkeypatch):
    ref = reference()
    record = SimpleNamespace(id="file-a", path="/retained/original")
    retained = {"wangh-edit:0:file-a": {"file_id": "file-a", "attachment": ref}}
    content = [{"type": "file", "receiptId": "wangh-edit:0:file-a"}, {"type": "text", "text": "Revised"}]
    lookup = Mock(return_value=[(SimpleNamespace(id="another-original"), ref), (record, ref)])
    monkeypatch.setattr(dsh_file_attachments, "lookup_owned_native_attachment_refs", lookup)
    worker = executor(retained, content)
    payload = await worker._native_prompt_payload()
    worker.client.stage_retained_file.assert_awaited_once_with("edited-child", record, ref)
    assert payload == {"sessionId": "edited-child", "requestId": "edit-request", "mode": "queue", "clientTimeZone": "UTC",
                       "content": [{"type": "file", "receiptId": "new-child-receipt"}, {"type": "text", "text": "Revised"}]}
    assert worker.prompt.content() == content


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["ordinary", "unknown-receipt", "wrong-owner"])
async def test_worker_never_restages_unverified_or_ordinary_prompt_files(monkeypatch, failure):
    ref = reference()
    retained = {"wangh-edit:0:file-a": {"file_id": "file-a", "attachment": ref}}
    worker = executor(retained, [{"type": "file", "receiptId": "wangh-edit:0:file-a"}])
    monkeypatch.setattr(dsh_file_attachments, "lookup_owned_native_attachment_refs", Mock(return_value=[]))
    if failure == "ordinary":
        worker.metadata.pop("dsh_edit_before_seq")
    elif failure == "unknown-receipt":
        worker.metadata["dsh_retained_file_refs"] = {"unknown": retained["wangh-edit:0:file-a"]}
    with pytest.raises(harness_runtime.HarnessRuntimeError):
        await worker._native_prompt_payload()
    worker.client.stage_retained_file.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [b"", b"Original text" * 20_000])
async def test_retained_file_staging_uses_existing_raw_upload_and_exact_digest(tmp_path, data):
    ref = reference(data=data)
    original = tmp_path / "original"
    original.write_bytes(data)
    requests = []

    async def upload(request):
        body = await request.read()
        requests.append((dict(request.query), request.content_type, request.headers["Content-Length"], body))
        return web.json_response({"ok": True, "value": {"receiptId": "new-receipt", "file": reference(data=body)}})

    app = web.Application()
    app.router.add_post("/agent/api/session/uploadFileBinary", upload)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        async with aiohttp.ClientSession() as session:
            client = harness_runtime.HarnessClient(f"http://127.0.0.1:{port}", {})
            client.session = session
            result = await client.stage_retained_file("edited-child", SimpleNamespace(path=str(original)), ref)
        assert result == {"type": "file", "receiptId": "new-receipt"}
        assert requests == [({"sessionId": "edited-child", "name": "paste.txt"}, "application/octet-stream", str(len(data)), data)]
        assert original.read_bytes() == data
    finally:
        await runner.cleanup()
