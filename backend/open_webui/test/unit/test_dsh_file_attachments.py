import hashlib
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.files import File
from open_webui.utils import dsh_file_attachments as attachments


@pytest.fixture
def uploaded_originals(monkeypatch, tmp_path):
    engine = create_engine("sqlite://")
    File.__table__.create(engine)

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
