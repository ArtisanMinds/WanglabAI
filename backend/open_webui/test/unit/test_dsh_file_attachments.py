import hashlib
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models.files import File
from open_webui.models.folders import Folder
from open_webui.models.storage import StorageObject
from open_webui.utils import dsh_file_attachments as attachments
from open_webui.routers import dsh_attachments, agent_files, dsh_web
from fastapi import HTTPException


@pytest.fixture
def uploaded_originals(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    File.__table__.create(engine)
    StorageObject.__table__.create(engine)
    Folder.__table__.create(engine)

    @contextmanager
    def get_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(attachments, "get_db", get_db)
    attachments._original_digest.cache_clear()

    def upload(id="upload-1", user="owner", data=b"the original", saved=False, native=True):
        path = tmp_path / id
        path.write_bytes(data)
        ref = {"attachmentId": "sha256:" + hashlib.sha256(data).hexdigest(),
               "name": "paste.txt", "bytes": len(data)}
        metadata = {"size": len(data), "data": {"wangh_draft_attachment": True}}
        if native:
            metadata["data"].update(native_receipt_id="receipt-" + id, native_session_id="session")
        if saved:
            metadata["data"]["native_file_ref"] = ref
        with get_db() as db:
            db.add(File(id=id, user_id=user, filename=ref["name"], path=str(path),
                        meta=metadata, created_at=0, updated_at=0))
            db.commit()
        return ref, path

    yield upload
    engine.dispose()
    attachments._original_digest.cache_clear()


@pytest.mark.parametrize("saved", [False, True])
def test_retained_native_uploads_match_exact_owner_digest_name_and_size(uploaded_originals, saved):
    ref, _ = uploaded_originals(saved=saved)
    uploaded_originals("other-user", "other", saved=saved)
    uploaded_originals("regular-file", native=False)
    result = attachments.lookup_owned_native_attachment_refs("owner", [ref])
    assert [(record.id, value) for record, value in result] == [("upload-1", ref)]
    assert attachments.lookup_owned_native_attachment_refs("owner", [{**ref, "bytes": ref["bytes"] + 1}]) == []
    assert attachments.lookup_owned_native_attachment_refs("owner", [{**ref, "name": "other.txt"}]) == []
    assert attachments.lookup_owned_native_attachment_refs("owner", [{**ref, "attachmentId": "sha256:" + "0" * 64}]) == []


def test_legacy_original_digest_is_cached_per_file_revision(uploaded_originals, monkeypatch):
    ref, path = uploaded_originals()
    with monkeypatch.context() as clock:
        clock.setattr(attachments.time, "time_ns", lambda: 3_000_000_000 + max(
            path.stat().st_mtime_ns, path.stat().st_ctime_ns
        ))
        assert attachments.lookup_owned_native_attachment_refs("owner", [ref])
        first = attachments._original_digest.cache_info()
        assert attachments.lookup_owned_native_attachment_refs("owner", [ref])
        second = attachments._original_digest.cache_info()
        assert second.hits == first.hits + 1
    path.write_bytes(b"not original")
    assert attachments.lookup_owned_native_attachment_refs("owner", [ref]) == []


def test_recent_legacy_original_does_not_reuse_digest_for_same_tick_rewrites(uploaded_originals, monkeypatch):
    ref, path = uploaded_originals(data=b"original")
    identity = attachments._stat_identity(path.stat())
    assert attachments._original_digest(str(path), identity) == ref["attachmentId"]
    path.write_bytes(b"modified")
    monkeypatch.setattr(attachments, "_stat_identity", lambda _info: identity)
    assert attachments.lookup_owned_native_attachment_refs("owner", [ref]) == []
    assert attachments._original_digest.cache_info().hits == 0


@pytest.mark.parametrize("change", [
    {"attachmentId": "openwebui:owner:file"}, {"bytes": True}, {"bytes": -1},
    {"name": "../paste.txt"}, {"name": "bad\\paste.txt"}, {"name": "\udc00"},
])
def test_invalid_native_refs_do_not_open_the_database(monkeypatch, change):
    monkeypatch.setattr(attachments, "get_db", lambda: pytest.fail("invalid references cannot query files"))
    ref = {"attachmentId": "sha256:" + "a" * 64, "name": "paste.txt", "bytes": 1}
    assert attachments.lookup_owned_native_attachment_refs("owner", [{**ref, **change}]) == []


@pytest.mark.parametrize("key,destination,expected", [
    ("workspace:/workspace/shared", {"path": "paste (1).txt", "absolute_path": "/workspace/shared/paste (1).txt"}, "/workspace/shared/paste (1).txt"),
    ("workspace:/workspace/chat", {"path": "nested/paste.txt"}, "/workspace/chat/nested/paste.txt"),
    ("old-chat:old-session:/workspace/chat", {"path": "paste.txt"}, "/workspace/chat/paste.txt"),
    ("workspace:/workspace/chat", {"path": "../foreign/paste.txt"}, None),
    ("workspace:/workspace/chat", {"absolute_path": "/workspace/chat/../foreign/paste.txt"}, None),
    ("workspace:/workspace/chat", {"absolute_path": "/workspace//chat/paste.txt"}, None),
    ("workspace:/workspace/chat", {"absolute_path": "relative/paste.txt"}, None),
    ("unbound", {"path": "paste.txt"}, None),
])
def test_current_and_legacy_commit_addresses_keep_their_actual_destination(key, destination, expected):
    assert attachments.committed_attachment_path(key, destination) == expected


@pytest.mark.asyncio
async def test_sent_attachment_preview_survives_a_workspace_rename_and_checks_ownership(uploaded_originals, monkeypatch):
    reference, original = uploaded_originals(saved=True)
    monkeypatch.setattr(agent_files, "get_db", attachments.get_db)
    with attachments.get_db() as db:
        row = db.query(File).filter_by(id="upload-1").one()
        row.meta = {**row.meta, "data": {**row.meta["data"], "destinations": {
            "workspace:/work": {"path": "paste.txt", "absolute_path": "/work/paste.txt"},
        }}}
        db.commit()
    assert agent_files._stored_file_sources("owner", "/work") == {"paste.txt": {"id": "upload-1", "created_at": 0}}
    agent_files.move_file_locations("owner", "/work", "paste.txt", "/work", "renamed.md")
    request = SimpleNamespace(json=lambda: None)
    async def payload():
        return reference
    request.json = payload
    result = await dsh_attachments.resolve_attachment(request, SimpleNamespace(id="owner"))
    assert result == {"id": "upload-1", "name": "paste.txt", "created_at": 0}
    assert original.read_bytes() == b"the original"
    with attachments.get_db() as db:
        row = db.query(File).filter_by(id="upload-1").one()
        assert row.meta["data"]["destinations"]["workspace:/work"]["path"] == "renamed.md"
        assert row.meta["data"]["native_file_ref"] == reference
    assert agent_files._stored_file_sources("owner", "/work") == {"renamed.md": {"id": "upload-1", "created_at": 0}}
    assert agent_files._stored_file_sources("someone-else", "/work") == {}
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.resolve_attachment(request, SimpleNamespace(id="someone-else"))
    assert error.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [{"attachmentId": "../../secret", "name": "x", "bytes": 1}, None, []])
async def test_sent_attachment_preview_rejects_invalid_reference(value):
    async def payload():
        return value
    with pytest.raises(HTTPException) as error:
        await dsh_attachments.resolve_attachment(SimpleNamespace(json=payload), SimpleNamespace(id="owner"))
    assert error.value.status_code == 400


@pytest.fixture
def workspace_attachment(uploaded_originals, monkeypatch):
    owner = SimpleNamespace(id="owner")
    root = agent_files.conversation_workspace_path(None, owner.id, "chat")
    context = dsh_web.DshChatContext("chat", SimpleNamespace(user_id=owner.id),
        SimpleNamespace(user_id=owner.id, harness_session_id="session", context_state={"workspace_root": root}))
    monkeypatch.setattr(agent_files, "get_db", attachments.get_db)

    async def authorize(request, user, chat_id):
        if user.id != owner.id or chat_id != context.chat_id:
            raise HTTPException(404, "Chat not found")
        return context

    authorization = AsyncMock(side_effect=authorize)
    scope_lookup = AsyncMock(return_value=None)
    prepared = AsyncMock(return_value=root)
    response = SimpleNamespace(status=200, release=Mock(),
        read=AsyncMock(side_effect=AssertionError("Attachment navigation must not read workspace bytes")))
    opened = AsyncMock(return_value=response)
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", authorization)
    monkeypatch.setattr(dsh_web, "_current_folder_file_scope", scope_lookup)
    monkeypatch.setattr(dsh_web, "_prepare_execution_workspace", prepared)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", opened)

    def destination(file_id, path, *, session="session", created_at=0, key=None):
        with attachments.get_db() as db:
            row = db.get(File, file_id)
            row.meta = {**row.meta, "data": {**row.meta["data"], "native_session_id": session,
                "destinations": {key or f"workspace:{root}": {"path": path.rsplit("/", 1)[-1], "absolute_path": path}}}}
            row.created_at = created_at
            db.commit()

    async def resolve(reference, *, user=owner, chat_id="chat", session="session"):
        request = SimpleNamespace(json=AsyncMock(return_value={**reference, "sessionId": session}))
        return await dsh_attachments.resolve_workspace_attachment(request, chat_id, user)

    return SimpleNamespace(owner=owner, root=root, context=context, authorization=authorization,
        scope=scope_lookup, prepared=prepared, opened=opened, response=response,
        destination=destination, resolve=resolve, upload=uploaded_originals)


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["renamed.md", "nested/renamed.md"])
async def test_attachment_navigation_follows_real_rename_metadata_without_reading_edited_bytes(workspace_attachment, monkeypatch, target):
    fixture = workspace_attachment
    reference, original = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    agent_files.move_file_locations("owner", fixture.root, "paste.txt", fixture.root, target)
    # Admitted identity is retained independently of either copy's current bytes.
    original.unlink()
    monkeypatch.setattr(attachments, "_original_digest", Mock(side_effect=AssertionError("No checksum is needed for admitted receipts")))

    assert await fixture.resolve(reference) == {"id": "upload-1", "path": target}
    assert fixture.opened.await_args.args[3] == fixture.root + "/" + target
    assert fixture.opened.await_args.kwargs == {"method": "HEAD", "workspace_root": fixture.root}
    fixture.response.read.assert_not_awaited()
    fixture.response.release.assert_called_once()
    with attachments.get_db() as db:
        metadata = db.get(File, "upload-1").meta["data"]
        assert metadata["destinations"][f"workspace:{fixture.root}"]["path"] == target
        assert metadata["native_file_ref"] == reference


@pytest.mark.asyncio
async def test_attachment_navigation_follows_cross_root_move_into_shared_virtual_tree(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    shared_root = "/home/user/workspace/.folders/shared"
    shared = agent_files.WorkspaceScope("owner", None, None, shared_root, "shared")
    fixture.scope.return_value = shared
    fixture.prepared.return_value = shared_root
    agent_files.move_file_locations("owner", fixture.root, "paste.txt", shared_root, "documents/renamed.md")

    assert await fixture.resolve(reference) == {"id": "upload-1", "path": ".folder-files/documents/renamed.md"}
    assert fixture.opened.await_args.args[3] == shared_root + "/documents/renamed.md"
    assert fixture.opened.await_args.kwargs["workspace_root"] == shared_root


@pytest.mark.asyncio
async def test_attachment_navigation_uses_existing_shared_import_resolution(workspace_attachment, monkeypatch):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    shared_root = "/home/user/workspace/.folders/shared"
    fixture.scope.return_value = agent_files.WorkspaceScope("owner", None, None, shared_root, "shared",
        history_roots=(fixture.root,))
    fixture.prepared.return_value = shared_root
    imported = AsyncMock(return_value=shared_root + "/paste (1).txt")
    monkeypatch.setattr(agent_files, "resolve_imported_workspace_path", imported)

    assert await fixture.resolve(reference) == {"id": "upload-1", "path": ".folder-files/paste (1).txt"}
    assert fixture.opened.await_args.args[3] == shared_root + "/paste (1).txt"
    assert fixture.opened.await_args.kwargs["workspace_root"] == shared_root
    imported.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_attachment_navigation_missing_workspace_copy_falls_back_to_retained_original(workspace_attachment, status):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    fixture.response.status = status
    assert await fixture.resolve(reference) == {"id": "upload-1", "path": None}
    fixture.response.release.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("destination", ["none", "unrelated", "traversal"])
async def test_attachment_navigation_does_not_guess_missing_or_unbound_workspace_paths(workspace_attachment, destination):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    if destination != "none":
        path = ("/home/user/workspace/.folders/unrelated/paste.txt" if destination == "unrelated"
            else fixture.root + "/../other/paste.txt")
        fixture.destination("upload-1", path)
    assert await fixture.resolve(reference) == {"id": "upload-1", "path": None}
    fixture.opened.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("denied", ["user", "chat", "session"])
async def test_attachment_navigation_rejects_foreign_owner_chat_and_stale_session(workspace_attachment, denied):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    kwargs = {"user": SimpleNamespace(id="other")} if denied == "user" else {"chat_id": "other"} if denied == "chat" else {"session": "other"}
    with pytest.raises(HTTPException) as error:
        await fixture.resolve(reference, **kwargs)
    assert error.value.status_code == (409 if denied == "session" else 404)
    fixture.opened.assert_not_awaited()


@pytest.mark.asyncio
async def test_attachment_navigation_never_matches_another_owners_receipt(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(user="other", saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    with pytest.raises(HTTPException) as error:
        await fixture.resolve(reference)
    assert error.value.status_code == 404
    fixture.opened.assert_not_awaited()


@pytest.mark.asyncio
async def test_attachment_navigation_same_name_different_content_keeps_exact_receipt(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste (1).txt", created_at=1)
    fixture.upload(id="newer-same-name", data=b"different content", saved=True)
    fixture.destination("newer-same-name", fixture.root + "/paste.txt", created_at=100)
    assert await fixture.resolve(reference) == {"id": "upload-1", "path": "paste (1).txt"}
    assert fixture.opened.await_args.args[3] == fixture.root + "/paste (1).txt"
    fixture.opened.assert_awaited_once()


@pytest.mark.asyncio
async def test_attachment_navigation_prefers_current_session_receipt_for_identical_uploads(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/current.txt", created_at=1)
    fixture.upload(id="newer-other-session", saved=True)
    fixture.destination("newer-other-session", fixture.root + "/other.txt", created_at=100, session="other")
    assert await fixture.resolve(reference) == {"id": "upload-1", "path": "current.txt"}
    fixture.opened.assert_awaited_once()


@pytest.mark.asyncio
async def test_attachment_navigation_cannot_read_receipt_destination_in_another_session_root(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    other_root = agent_files.conversation_workspace_path(None, "owner", "other-chat")
    fixture.destination("upload-1", other_root + "/paste.txt", session="other")
    assert await fixture.resolve(reference) == {"id": "upload-1", "path": None}
    fixture.opened.assert_not_awaited()


@pytest.mark.asyncio
async def test_attachment_navigation_propagates_executor_failure_and_releases_head(workspace_attachment):
    fixture = workspace_attachment
    reference, _ = fixture.upload(saved=True)
    fixture.destination("upload-1", fixture.root + "/paste.txt")
    fixture.response.status = 503
    with pytest.raises(HTTPException) as error:
        await fixture.resolve(reference)
    assert error.value.status_code == 502
    fixture.response.release.assert_called_once()
