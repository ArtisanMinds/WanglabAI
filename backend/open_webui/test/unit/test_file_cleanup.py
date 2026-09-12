from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from open_webui.models.agents import AgentRun, AgentSession, AgentWorkspace
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.cleanup import CleanupJob, enqueue_cleanup
from open_webui.models.files import File, FileForm, Files
from open_webui.storage import provider
from open_webui.utils import file_cleanup
from open_webui.utils.chat_file_references import chat_file_references


@pytest.fixture
def database(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cleanup.db'}")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    for model in (Chat, File, ChatFile, ChatMessage, AgentWorkspace, AgentSession, AgentRun, CleanupJob):
        model.__table__.create(engine)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)

    @contextmanager
    def get_db():
        with Session(engine, autoflush=False) as session:
            yield session

    monkeypatch.setattr(file_cleanup, "get_db", get_db)
    with get_db() as session:
        for id in ("first", "second", "empty"):
            session.add(Chat(id=id, user_id="owner", title=id, chat={}, created_at=1, updated_at=1))
        session.commit()
        yield session
    engine.dispose()


def test_deletion_keeps_other_chat_files_and_removes_the_last_reference(database):
    db = database
    db.add_all([
        File(id="shared", user_id="owner", filename="shared.png", path="/uploads/shared.png", meta={"data": {"chat_id": "first"}}),
        File(id="only", user_id="owner", filename="only.png", path="/uploads/only.png"),
    ])
    db.flush()
    for chat_id, file_id in (("first", "shared"), ("second", "shared"), ("first", "only")):
        db.add(ChatFile(id=f"{chat_id}:{file_id}", user_id="owner", chat_id=chat_id, file_id=file_id, created_at=1, updated_at=1))
    db.commit()
    assert Chats.delete_chat_by_id("first", db=db)
    assert db.get(File, "shared") is not None
    assert db.get(File, "only") is None
    assert [row.payload for row in db.query(CleanupJob).filter_by(kind="file")] == [{"path": "/uploads/only.png"}]
    assert Chats.delete_chat_by_id("second", db=db)
    assert db.get(File, "shared") is None
    assert db.query(CleanupJob).filter_by(kind="file").count() == 2
    assert Chats.delete_chat_by_id("empty", db=db)
    assert db.query(CleanupJob).filter_by(kind="file").count() == 2


def test_generated_file_metadata_creates_an_owned_chat_link(database):
    saved = Files.insert_new_file("owner", FileForm(
        id="image", filename="image.png", path="/uploads/image.png",
        meta={"data": {"chat_id": "first", "message_id": "reply"}},
    ), db=database)
    assert saved is not None
    assert database.query(ChatFile).filter_by(file_id="image", chat_id="first", message_id="reply").count() == 1
    assert Chats.delete_chat_by_id("first", db=database)
    assert database.get(File, "image") is None


@pytest.mark.parametrize("delete_source_first", [True, False])
def test_fork_preserves_file_and_workspace_until_its_last_chat_is_deleted(database, delete_source_first):
    root = "/home/user/workspace/.wangh/chats/" + "a" * 64
    database.add(AgentSession(
        id="session", user_id="owner", chat_id="first", harness_session_id="native",
        context_state={"workspace_root": root}, created_at=1, updated_at=1,
    ))
    Files.insert_new_file("owner", FileForm(
        id="retained", filename="photo.png", path="/uploads/photo.png", meta={"data": {"chat_id": "first"}},
    ), db=database)
    child = Chats.insert_dsh_fork(
        user_id="owner", source_chat_id="first", harness_session_id="fork", harness_worker_url="http://worker",
        workspace_root=root, db=database,
    )
    assert database.query(ChatFile).filter_by(chat_id=child.id, file_id="retained").count() == 1
    first, last = ("first", child.id) if delete_source_first else (child.id, "first")
    assert Chats.delete_chat_by_id(first, db=database)
    assert database.query(File).filter_by(id="retained").count() == 1
    assert database.query(CleanupJob).filter_by(kind="workspace").count() == 0
    assert Chats.delete_chat_by_id(last, db=database)
    assert database.query(File).filter_by(id="retained").count() == 0
    assert [row.payload["root"] for row in database.query(CleanupJob).filter_by(kind="workspace")] == [root]


def test_multiple_forks_retain_legacy_uploads_and_generated_images(database):
    root = "/home/user/workspace/.wangh/chats/" + "b" * 64
    database.get(Chat, "first").chat = {"messages": [{
        "id": "reply", "role": "assistant", "content": "![image](/api/v1/files/image/content)",
    }]}
    database.add_all([
        AgentSession(id="legacy-session", user_id="owner", chat_id="first", harness_session_id="native",
                     context_state={"workspace_root": root}, created_at=1, updated_at=1),
        File(id="image", user_id="owner", filename="image.png", path="/uploads/image.png"),
        File(id="upload", user_id="owner", filename="upload.pdf", path="/uploads/upload.pdf",
             meta={"data": {"chat_id": "first", "message_id": "prompt"}}),
    ])
    database.commit()
    for source, child in (("first", "branch-one"), ("branch-one", "branch-two")):
        Chats.insert_dsh_fork(user_id="owner", source_chat_id=source, harness_session_id=child,
                             harness_worker_url="http://worker", workspace_root=root, db=database)
        assert {row.file_id for row in database.query(ChatFile).filter_by(chat_id=child)} == {"image", "upload"}
    for chat_id in ("branch-one", "first"):
        assert Chats.delete_chat_by_id(chat_id, db=database)
        assert database.query(File).count() == 2
        assert database.query(CleanupJob).count() == 0
    assert Chats.delete_chat_by_id("branch-two", db=database)
    assert database.query(File).count() == 0
    assert database.query(CleanupJob).filter_by(kind="file").count() == 2
    assert database.query(CleanupJob).filter_by(kind="workspace").count() == 1


def test_cleanup_claims_are_exclusive_and_failed_work_is_retried(database, monkeypatch):
    monkeypatch.setattr(file_cleanup.time, "time", lambda: 100)
    enqueue_cleanup(database, "file", {"path": "/uploads/gone.png"})
    database.commit()
    jobs = file_cleanup._claim_jobs()
    assert len(jobs) == 1
    assert file_cleanup._claim_jobs() == []
    file_cleanup._finish_job({**jobs[0], "token": "stale"}, True)
    assert file_cleanup._claim_jobs() == []
    file_cleanup._finish_job(jobs[0], False)
    assert file_cleanup._claim_jobs() == []
    monkeypatch.setattr(file_cleanup.time, "time", lambda: 161)
    retry = file_cleanup._claim_jobs()
    assert len(retry) == 1
    file_cleanup._finish_job(retry[0], True)
    assert file_cleanup._claim_jobs() == []


def test_cleanup_removes_nested_composer_file_and_rejects_outside_paths(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    nested = uploads / ".composer" / "owner"
    nested.mkdir(parents=True)
    attachment = nested / "image.png"
    attachment.write_bytes(b"image")
    outside = tmp_path / "keep.png"
    outside.write_bytes(b"keep")
    monkeypatch.setattr(provider, "UPLOAD_DIR", uploads)
    provider.LocalStorageProvider.delete_file(str(attachment))
    assert not attachment.exists()
    with pytest.raises(ValueError):
        provider.LocalStorageProvider.delete_file(str(outside))
    assert outside.read_bytes() == b"keep"


def test_legacy_and_native_file_references_include_generated_images():
    payload = {"history": {"messages": {
        "prompt": {"id": "prompt", "role": "user", "files": [{"file": {"id": "document"}}]},
        "reply": {"id": "reply", "role": "assistant", "content": "![plot](/api/v1/files/plot/content)"},
    }}, "attachments": [{"attachmentId": "openwebui:owner:photo"}]}
    assert chat_file_references(payload) == {"photo": None, "plot": "reply", "document": "prompt"}


def test_historical_repair_keeps_plain_chats_and_inherited_images(database):
    from open_webui.utils.repair_chat_files import repair_chat_files

    database.get(Chat, "first").chat = {"messages": [{"id": "question", "role": "user", "files": [{"id": "photo"}]}]}
    database.get(Chat, "second").meta = {"fork_source_chat_id": "first"}
    database.add_all([
        File(id="photo", user_id="owner", filename="photo.png", path="/uploads/photo", created_at=1),
        File(id="unused", user_id="owner", filename="unused.png", path="/uploads/unused", created_at=1),
        File(id="draft", user_id="owner", filename="draft.pdf", path="/uploads/draft", created_at=1,
             meta={"data": {"wangh_draft_attachment": True}}),
    ])
    database.commit()
    preview = repair_chat_files(database)
    assert preview["links_added"] == 2
    assert preview["orphan_candidates"] == 1
    assert database.query(File).count() == 3
    assert database.query(ChatFile).count() == 0
    result = repair_chat_files(database, apply=True)
    assert result["orphan_records_removed"] == 1
    assert database.query(Chat).count() == 3
    assert {row.chat_id for row in database.query(ChatFile).filter_by(file_id="photo")} == {"first", "second"}
    assert database.get(File, "draft") is not None


def test_historical_repair_does_not_grant_file_access_to_another_owner(database):
    from open_webui.utils.repair_chat_files import repair_chat_files

    payload = {"messages": [{"role": "user", "files": [{"id": "photo"}]}]}
    database.get(Chat, "first").chat = payload
    database.add(Chat(id="foreign", user_id="other", title="foreign", chat=payload,
                      created_at=1, updated_at=1))
    database.add(File(id="photo", user_id="owner", filename="photo.png", created_at=1,
                      meta={"data": {"chat_id": "foreign"}}))
    database.commit()
    result = repair_chat_files(database, apply=True)
    assert result["links_added"] == 1
    assert {row.chat_id for row in database.query(ChatFile).filter_by(file_id="photo")} == {"first"}


def test_missing_asset_audit_preserves_plain_chats_and_existing_empty_files(database, tmp_path):
    from open_webui.utils.audit_chat_files import audit_chat_files

    existing = tmp_path / "empty.txt"
    existing.touch()
    database.get(Chat, "first").chat = {"messages": [
        {"role": "assistant", "content": "![lost](/api/v1/files/missing/content)"},
    ]}
    database.get(Chat, "second").chat = {"messages": [
        {"role": "user", "content": "Explain /api/v1/files/example/content"},
    ]}
    database.get(Chat, "empty").chat = {"messages": [
        {"role": "user", "files": [{"id": "kept"}]},
    ]}
    Files.insert_new_file("owner", FileForm(
        id="kept", filename="empty.txt", path=str(existing),
        meta={"data": {"chat_id": "empty"}},
    ), db=database)
    database.commit()

    result = audit_chat_files(database, apply=True)

    assert result["chats_removed"] == 1
    assert {row.id for row in database.query(Chat)} == {"second", "empty"}
    assert database.get(File, "kept") is not None
    assert existing.is_file()
