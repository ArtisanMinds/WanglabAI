"""Reuse/repair real temporary destination files through the scoped RPC contract."""

import asyncio
import base64
import copy
import hashlib
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.routers import agent_files, dsh_attachments, dsh_web
from open_webui.utils.dsh_file_attachments import retained_attachment_reference


def request():
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""})


@pytest.fixture
def destination(monkeypatch, tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    original = tmp_path / "original"
    original.write_bytes(b"ORIGINAL")
    record = SimpleNamespace(id="attachment", user_id="owner", filename="notes.txt", path=str(original),
        updated_at=0, meta={"size": 8, "data": {"wangh_draft_attachment": True, "relative_path": "notes.txt"}})
    user = SimpleNamespace(id="owner")
    context = SimpleNamespace(chat_id="chat", workspace_root=str(root), terminal_context_id="context", harness_session_id="native")
    db = MagicMock()
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = record
    db.query.return_value.filter.return_value.with_for_update.return_value.all.return_value = [record]
    monkeypatch.setattr(dsh_attachments, "get_db", lambda: nullcontext(db))
    monkeypatch.setattr(agent_files, "get_db", lambda: nullcontext(db))
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", AsyncMock(return_value=None))
    target = dsh_web.DshProxyTarget(base_url="http://executor.test/agent", headers={"Authorization": "Bearer test-route-key"},
        connection={}, policy_id="policy", context_id="context", direct=True)
    monkeypatch.setattr(dsh_web, "_resolve_terminal_target", AsyncMock(return_value=target))
    uploads, checks = [], []

    async def upload(internal, _user, _context):
        async with internal.form() as form:
            incoming = form["file"]
            content = await incoming.read()
            parent = Path(internal.query_params["directory"])
            parent.mkdir(parents=True, exist_ok=True)
            path = parent / incoming.filename
            suffix = 0
            while path.exists():
                suffix += 1
                path = parent / f"{Path(incoming.filename).stem} ({suffix}){Path(incoming.filename).suffix}"
            path.write_bytes(content)
            uploads.append(path)
            return {"path": str(path.relative_to(root)), "absolute_path": str(path), "size": len(content)}

    async def verify(scoped, method, route, _terminal_id, *, payload, **kwargs):
        assert method == "POST" and route == "executor/v1/fs"
        token = scoped.headers["Authorization"].removeprefix("Bearer ").split(".")[0]
        claims = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        assert claims["cwd"] == str(root) and claims["sandbox_mode"] == "read-only"
        assert claims["session"] == "native"
        assert payload["action"] == "verifyAttachments"
        ref, = payload["files"]
        path = Path(ref["path"])
        assert path.is_relative_to(root)
        checks.append(path)
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            content = None
        valid = content is not None and len(content) == ref["bytes"] and "sha256:" + hashlib.sha256(content).hexdigest() == ref["attachmentId"]
        return 200, json.dumps({"attachment_paths": [{**ref, "root": str(root)}] if valid else []}).encode()

    monkeypatch.setattr(dsh_web, "_upload_dsh_workspace_file", upload)
    monkeypatch.setattr(dsh_web, "_terminal_http", verify)

    async def commit():
        return await dsh_attachments.commit_attachment(request(), "chat", "attachment", user)

    return SimpleNamespace(root=root, original=original, record=record, user=user, context=context,
        db=db, uploads=uploads, checks=checks, commit=commit, verify=verify)


@pytest.mark.asyncio
async def test_unchanged_destination_reuses_bytes_and_only_checks_cache_hits(destination):
    first = await destination.commit()
    assert destination.checks == []
    assert await destination.commit() == first
    assert destination.checks == [Path(first["absolute_path"])]
    assert len(destination.uploads) == 1
    assert destination.original.read_bytes() == b"ORIGINAL"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["edited", "deleted"])
async def test_shared_copy_keeps_directories_and_never_replaces_receiver_changes(destination, change):
    destination.record.meta["data"] = {
        "shared_chat_copy": True, "chat_id": "chat", "relative_path": "figures/notes.txt",
    }
    first = await destination.commit()
    path = Path(first["absolute_path"])
    assert path == destination.root / "figures/notes.txt"
    assert path.read_bytes() == b"ORIGINAL"
    if change == "edited":
        path.write_bytes(b"RECEIVER")
    else:
        path.unlink()
    assert await destination.commit() == first
    assert len(destination.uploads) == 1 and destination.checks == []
    assert path.read_bytes() == b"RECEIVER" if change == "edited" else not path.exists()
    destination.context.chat_id = "another-chat"
    with pytest.raises(HTTPException) as error:
        await destination.commit()
    assert error.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["deleted", "recreated-workspace", "same-size-write", "same-size-new-inode"])
async def test_missing_or_changed_destination_recopies_without_overwriting(destination, change):
    first = await destination.commit()
    path = Path(first["absolute_path"])
    if change in {"deleted", "recreated-workspace", "same-size-new-inode"}:
        path.unlink()
    if change == "recreated-workspace":
        destination.root.rmdir()
        destination.root.mkdir()
    if change in {"same-size-write", "same-size-new-inode"}:
        path.write_bytes(b"REPLACED")
    repaired = await destination.commit()
    assert Path(repaired["absolute_path"]).read_bytes() == b"ORIGINAL"
    assert len(destination.uploads) == 2
    if change.startswith("same-size"):
        assert path.read_bytes() == b"REPLACED"
        assert repaired["absolute_path"] != first["absolute_path"]
    assert await destination.commit() == repaired
    assert len(destination.uploads) == 2
    assert destination.original.read_bytes() == b"ORIGINAL"


@pytest.mark.asyncio
@pytest.mark.parametrize("directory,folder_alias", [(False, False), (True, False), (True, True)])
async def test_authorized_move_updates_both_paths_and_reuses_moved_original(destination, directory, folder_alias):
    if directory:
        destination.record.meta["data"]["relative_path"] = "research/notes.txt"
    first = await destination.commit()
    if folder_alias:
        first["path"] = ".folder-files/" + first["path"]
    source = "research" if directory else "notes.txt"
    target = "renamed" if directory else "renamed.txt"
    (destination.root / source).rename(destination.root / target)
    agent_files.move_file_locations("owner", str(destination.root), source, str(destination.root), target)
    moved = await destination.commit()
    relative = "renamed/notes.txt" if directory else "renamed.txt"
    assert moved["path"] == (".folder-files/" if folder_alias else "") + relative
    assert moved["absolute_path"] == str(destination.root / relative)
    assert Path(moved["absolute_path"]).read_bytes() == b"ORIGINAL"
    assert len(destination.uploads) == 1


@pytest.mark.asyncio
async def test_legacy_receipt_without_absolute_path_is_verified_and_upgraded(destination):
    first = await destination.commit()
    destination.record.meta["data"]["destinations"] = {f"old-chat:{destination.root}": {"path": "notes.txt", "size": 8}}
    assert await destination.commit() == first
    assert len(destination.uploads) == 1 and len(destination.checks) == 1
    assert destination.record.meta["data"]["destinations"][f"workspace:{destination.root}"] == first


@pytest.mark.asyncio
async def test_receipt_from_old_root_never_verifies_or_reuses_outside_current_scope(destination):
    first = await destination.commit()
    destination.record.meta["data"]["destinations"] = {"workspace:/other-root": {
        "path": "secret.txt", "absolute_path": "/other-root/secret.txt"}}
    fresh = await destination.commit()
    assert fresh != first and destination.checks == [] and len(destination.uploads) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["403", "404", "timeout", "malformed", "wrong-root", "outside", "wrong-digest", "extra-row", "cancel"])
async def test_verification_failure_does_not_upload_or_persist_a_false_receipt(destination, monkeypatch, fault):
    await destination.commit()
    before = copy.deepcopy(destination.record.meta)

    async def failed(*args, **kwargs):
        if fault in {"403", "404"}:
            return int(fault), b'{"detail":"not available"}'
        if fault == "timeout":
            raise asyncio.TimeoutError()
        if fault == "cancel":
            raise asyncio.CancelledError()
        code, body = await destination.verify(*args, **kwargs)
        value = json.loads(body)
        row = value["attachment_paths"][0]
        if fault == "malformed":
            return 200, b'{}'
        if fault == "wrong-root":
            row["root"] = "/other-root"
        if fault == "outside":
            row["path"] = "/other-root/secret.txt"
        if fault == "wrong-digest":
            row["attachmentId"] = "sha256:" + "0" * 64
        if fault == "extra-row":
            value["attachment_paths"].append(row)
        return code, json.dumps(value).encode()

    monkeypatch.setattr(dsh_web, "_terminal_http", failed)
    expected = asyncio.CancelledError if fault == "cancel" else HTTPException
    with pytest.raises(expected):
        await destination.commit()
    assert destination.record.meta == before
    assert len(destination.uploads) == 1
    assert destination.original.read_bytes() == b"ORIGINAL"
    assert (destination.root / "notes.txt").read_bytes() == b"ORIGINAL"
    assert destination.db.commit.call_count == 1


@pytest.mark.asyncio
async def test_missing_original_fails_repair_without_replacing_user_bytes(destination):
    await destination.commit()
    destination.record.meta["data"]["original_file_ref"] = retained_attachment_reference(destination.record)
    destination.original.unlink()
    (destination.root / "notes.txt").write_bytes(b"REPLACED")
    before = copy.deepcopy(destination.record.meta)
    with pytest.raises(HTTPException) as error:
        await destination.commit()
    assert error.value.status_code == 404
    assert destination.record.meta == before
    assert len(destination.uploads) == 1
    assert (destination.root / "notes.txt").read_bytes() == b"REPLACED"
