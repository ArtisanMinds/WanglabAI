from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from open_webui.models.agents import AgentRun, AgentSession, AgentWorkspace
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.cleanup import CleanupJob, enqueue_cleanup
from open_webui.models.files import File, FileForm, Files
from open_webui.models.users import User
from open_webui.storage import provider
from open_webui.utils import file_cleanup
from open_webui.utils.chat_file_references import chat_file_references


@pytest.fixture
def database(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cleanup.db'}")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    for model in (User, Chat, File, ChatFile, ChatMessage, AgentWorkspace, AgentSession, AgentRun, CleanupJob):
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


def test_bulk_delete_reports_only_the_owner_chats_in_its_snapshot(database, monkeypatch):
    db = database
    db.add(Chat(id="foreign", user_id="other", title="Foreign", chat={}, created_at=1, updated_at=1))
    db.commit()
    delete_rows = Chats._delete_chat_rows

    def delete_after_new_chat(session, ids):
        with Session(session.get_bind()) as writer:
            writer.add(Chat(id="later", user_id="owner", title="Later", chat={}, created_at=2, updated_at=2))
            writer.commit()
        delete_rows(session, ids)

    with monkeypatch.context() as patch:
        patch.setattr(Chats, "_delete_chat_rows", delete_after_new_chat)
        deleted = Chats.delete_and_list_chats_by_user_id("owner", db=db)

    assert set(deleted) == {"first", "second", "empty"}
    assert {row.id for row in db.query(Chat.id)} == {"foreign", "later"}
    assert Chats.delete_chats_by_user_id("owner", db=db) is True
    assert Chats.delete_and_list_chats_by_user_id("owner", db=db) == []


def test_chat_delete_unlinks_only_its_owners_paper_qa_and_preserves_notes(database):
    from open_webui.models.library import LibraryPaper, LibraryNote
    db = database
    for table in (LibraryPaper, LibraryNote):
        table.__table__.create(db.get_bind())
    for pid, owner, chat in (("p", "owner", "first"), ("other", "someone", "first"), ("second-p", "owner", "second")):
        db.add(LibraryPaper(id=pid, user_id=owner, document_id="doc-" + pid, title=pid,
                            created_at=1, updated_at=1, metadata_json={"library_chat_id": chat,
                            "library_chat_model_id": "model", "bib": {"title": pid}}))
    db.add(LibraryNote(id="note", paper_id="p", user_id="owner", content="keep", created_at=1, updated_at=1))
    db.commit()
    assert Chats.delete_chat_by_id_and_user_id("first", "owner", db=db)
    assert db.get(LibraryPaper, "p").metadata_json == {"bib": {"title": "p"}}
    assert db.get(LibraryNote, "note").content == "keep"
    assert db.get(LibraryPaper, "other").metadata_json["library_chat_id"] == "first"
    assert db.get(LibraryPaper, "second-p").metadata_json["library_chat_id"] == "second"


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


def _insert_workspace_context(database, *, id, user_id, raw_state):
    database.add(AgentSession(
        id=id, user_id=user_id, harness_session_id=id,
        context_state={}, created_at=1, updated_at=1,
    ))
    database.flush()
    database.execute(text(
        "UPDATE agent_session SET context_state = :raw_state WHERE id = :id"
    ), {"id": id, "raw_state": raw_state})
    database.commit()


def test_workspace_reference_reads_owned_raw_json_without_sql_extraction(database):
    root = "/home/user/workspace/.wangh/chats/retained"
    raw_state = '{"workspace_root": "' + root + '", "preview": "\\ud800"}'
    _insert_workspace_context(database, id="retained", user_id="owner", raw_state=raw_state)
    # Another owner's unreadable JSON must never block this owner's cleanup.
    _insert_workspace_context(database, id="foreign", user_id="other", raw_state="{")
    statements = []

    def capture(connection, statement, multiparams, params, execution_options):
        statements.append(str(statement.compile(dialect=postgresql.dialect())))

    event.listen(database.bind, "before_execute", capture)
    try:
        assert file_cleanup._workspace_is_referenced("owner", root)
        assert not file_cleanup._workspace_is_referenced("owner", root + "-unused")
        assert not file_cleanup._workspace_is_referenced("empty-owner", root)
    finally:
        event.remove(database.bind, "before_execute", capture)
    assert len(statements) == 3
    for statement in statements:
        assert "CAST(agent_session.context_state AS TEXT)" in statement
        assert "WHERE agent_session.user_id = " in statement
        assert "->" not in statement
        assert "JSON_EXTRACT" not in statement
    # The query does not sanitize or rewrite either historic context.
    assert database.execute(text(
        "SELECT context_state FROM agent_session WHERE id = 'retained'"
    )).scalar_one() == raw_state
    assert database.execute(text(
        "SELECT context_state FROM agent_session WHERE id = 'foreign'"
    )).scalar_one() == "{"


@pytest.mark.parametrize("raw_state", [
    "{", "null", "[]", '"not an object"',
    '{"workspace_root": ["unknown"]}',
    '{"workspace_root": "\\ud800"}',
])
def test_uncertain_owned_workspace_reference_is_retained(database, raw_state):
    _insert_workspace_context(database, id="uncertain", user_id="owner", raw_state=raw_state)
    assert file_cleanup._workspace_is_referenced("owner", "/workspace/candidate")
    assert database.execute(text(
        "SELECT context_state FROM agent_session WHERE id = 'uncertain'"
    )).scalar_one() == raw_state


@pytest.mark.parametrize("raw_state", ["{}", '{"workspace_root": null}'])
def test_workspace_context_without_a_root_does_not_block_cleanup(database, raw_state):
    _insert_workspace_context(database, id="empty", user_id="owner", raw_state=raw_state)
    assert not file_cleanup._workspace_is_referenced("owner", "/workspace/candidate")


@pytest.mark.asyncio
async def test_workspace_reference_query_failure_cannot_purge(monkeypatch):
    @contextmanager
    def unavailable_db():
        raise ConnectionError("database unavailable")
        yield

    async def purge(*args, **kwargs):
        pytest.fail("An unsuccessful reference query must not purge a workspace")

    monkeypatch.setattr(file_cleanup, "get_db", unavailable_db)
    monkeypatch.setattr("open_webui.utils.agent_terminal.purge_agent_terminal_user", purge)
    with pytest.raises(ConnectionError, match="database unavailable"):
        await file_cleanup._process_job(SimpleNamespace(), {
            "kind": "workspace", "payload": {"user_id": "owner", "root": "/workspace/candidate"},
        })


@pytest.mark.asyncio
async def test_workspace_cleanup_skips_uncertainty_and_completes_other_jobs(database, monkeypatch):
    root = "/home/user/workspace/.wangh/chats/retained"
    _insert_workspace_context(
        database, id="retained", user_id="owner",
        raw_state='{"workspace_root": "' + root + '", "preview": "\\udc00"}',
    )
    _insert_workspace_context(database, id="uncertain", user_id="unknown-owner", raw_state="{")
    jobs = [
        ("owner", root),
        ("owner", root + "-unused"),
        ("unknown-owner", root + "-uncertain"),
        ("other-owner", root + "-other"),
    ]
    for user_id, candidate in jobs:
        enqueue_cleanup(database, "workspace", {"user_id": user_id, "root": candidate})
    database.commit()
    purged = []

    async def purge(_, user_id, *, workspace_root):
        purged.append((user_id, workspace_root))
        return True

    monkeypatch.setattr("open_webui.utils.agent_terminal.purge_agent_terminal_user", purge)
    claimed = file_cleanup._claim_jobs()
    assert len(claimed) == len(jobs)
    for job in claimed:
        await file_cleanup._process_job(SimpleNamespace(), job)
        file_cleanup._finish_job(job, True)
    assert set(purged) == {jobs[1], jobs[3]}
    assert file_cleanup._claim_jobs() == []
    assert database.query(CleanupJob).count() == 0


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


def test_deleting_an_independent_branch_queues_its_own_directory_not_the_parents(database):
    from open_webui.utils.agent_workspace import conversation_workspace_path

    root = conversation_workspace_path(None, "owner", "first")
    database.add(AgentSession(
        id="session", user_id="owner", chat_id="first", harness_session_id="native",
        context_state={"workspace_root": root}, created_at=1, updated_at=1,
    ))
    database.commit()
    child = Chats.insert_dsh_fork(
        user_id="owner", source_chat_id="first", harness_session_id="fork", harness_worker_url="http://worker",
        workspace_root=root, independent_workspace=True, db=database,
    )
    own = conversation_workspace_path(None, "owner", child.id)
    assert not file_cleanup._workspace_is_referenced("owner", root + "-other")
    assert file_cleanup._workspace_is_referenced("owner", own)
    assert Chats.delete_chat_by_id(child.id, db=database)
    # The parent still runs in its directory; only the branch's copy is released.
    assert [row.payload["root"] for row in database.query(CleanupJob).filter_by(kind="workspace")] == [own]
    assert not file_cleanup._workspace_is_referenced("owner", own)
    assert file_cleanup._workspace_is_referenced("owner", root)


def test_deleting_a_moved_branch_releases_its_private_copy_and_keeps_shared_files(database):
    from open_webui.utils.agent_workspace import conversation_workspace_path

    original = conversation_workspace_path(None, "owner", "first")
    own = conversation_workspace_path(None, "owner", "fork")
    database.add(AgentSession(id="session", user_id="owner", chat_id="first", harness_session_id="native",
        context_state={"workspace_root": original}, created_at=1, updated_at=1))
    database.commit()
    child = Chats.insert_dsh_fork(user_id="owner", source_chat_id="first", harness_session_id="fork",
        harness_worker_url="http://worker", workspace_root=original, independent_workspace=True, db=database)
    assert Chats.update_chat_folder_id_by_id_and_user_id(child.id, "owner", "work", db=database)
    assert file_cleanup._workspace_is_referenced("owner", own)
    assert Chats.delete_chat_by_id(child.id, db=database)
    assert [row.payload["root"] for row in database.query(CleanupJob).filter_by(kind="workspace")] == [own]
    assert file_cleanup._workspace_is_referenced("owner", original)


@pytest.mark.parametrize("reference_field", ["workspace_roots", "workspace_private_root"])
def test_retained_private_reference_delays_cleanup_until_last_chat(database, reference_field):
    from open_webui.utils.agent_workspace import conversation_workspace_path

    root = conversation_workspace_path(None, "owner", "first")
    reference = [root] if reference_field == "workspace_roots" else root
    database.add_all([
        AgentSession(id="original", user_id="owner", chat_id="first", harness_session_id="original",
                     context_state={"workspace_root": root}, created_at=1, updated_at=1),
        AgentSession(id="retained", user_id="owner", chat_id="second", harness_session_id="retained",
                     context_state={"workspace_root": "/home/user/workspace/.folders/shared",
                                    reference_field: reference}, created_at=1, updated_at=1),
    ])
    database.commit()
    assert file_cleanup._workspace_is_referenced("owner", root)
    assert not file_cleanup._workspace_is_referenced("other", root)
    assert Chats.delete_chat_by_id("first", db=database)
    assert database.query(CleanupJob).filter_by(kind="workspace").count() == 0
    assert file_cleanup._workspace_is_referenced("owner", root)
    assert Chats.delete_chat_by_id("second", db=database)
    assert [row.payload for row in database.query(CleanupJob).filter_by(kind="workspace")] == [
        {"user_id": "owner", "root": root},
    ]
    assert not file_cleanup._workspace_is_referenced("owner", root)


def test_deleting_chat_does_not_use_another_users_same_chat_id_session(database):
    from open_webui.utils.agent_workspace import conversation_workspace_path

    own = conversation_workspace_path(None, "owner", "first")
    foreign = conversation_workspace_path(None, "other", "first")
    database.add_all([
        AgentSession(id="owned", user_id="owner", chat_id="first", harness_session_id="owned",
                     context_state={"workspace_root": own}, created_at=1, updated_at=1),
        AgentSession(id="foreign", user_id="other", chat_id="first", harness_session_id="foreign",
                     context_state={"workspace_root": foreign}, created_at=1, updated_at=1),
    ])
    database.commit()
    assert Chats.delete_chat_by_id_and_user_id("first", "other", db=database) is False
    assert database.query(CleanupJob).count() == 0
    assert Chats.delete_chat_by_id_and_user_id("first", "owner", db=database)
    assert [row.payload for row in database.query(CleanupJob).filter_by(kind="workspace")] == [
        {"user_id": "owner", "root": own},
    ]


@pytest.mark.asyncio
async def test_explicit_file_delete_retries_physical_failure(database, tmp_path, monkeypatch):
    upload = tmp_path / "original.pdf"
    upload.write_bytes(b"document")
    database.add(File(id="explicit", user_id="owner", filename="original.pdf", path=str(upload)))
    database.commit()
    assert Files.delete_file_by_id("explicit", db=database)
    assert database.get(File, "explicit") is None
    assert upload.exists()
    job, = file_cleanup._claim_jobs()

    def unavailable(_):
        raise OSError("storage unavailable")

    monkeypatch.setattr(provider.Storage, "delete_file", unavailable)
    with pytest.raises(OSError, match="storage unavailable"):
        await file_cleanup._process_job(None, job)
    file_cleanup._finish_job(job, False)
    assert upload.exists()
    assert database.query(CleanupJob).count() == 1

    now = file_cleanup.time.time()
    monkeypatch.setattr(file_cleanup.time, "time", lambda: now + 61)
    monkeypatch.setattr(provider.Storage, "delete_file", lambda path: upload.unlink())
    retry, = file_cleanup._claim_jobs()
    await file_cleanup._process_job(None, retry)
    file_cleanup._finish_job(retry, True)
    assert not upload.exists()
    assert database.query(CleanupJob).count() == 0


def test_chat_delete_includes_pending_native_receipts_and_preserves_shared_files(database):
    database.add(AgentSession(id="native-owner", user_id="owner", chat_id="first",
        harness_session_id="native", context_state={}, created_at=1, updated_at=1))
    for id, owner in (("pending", "owner"), ("shared-native", "owner"), ("foreign", "another")):
        database.add(File(id=id, user_id=owner, filename=id, path="/uploads/" + id,
            meta={"data": {"wangh_draft_attachment": True, "native_session_id": "native"}}))
    database.flush()
    database.add(ChatFile(id="branch-link", user_id="owner", chat_id="second",
        file_id="shared-native", created_at=1, updated_at=1))
    database.commit()
    assert Chats.delete_chat_by_id("first", db=database)
    assert database.get(File, "pending") is None
    assert database.get(File, "shared-native") is not None
    assert database.get(File, "foreign") is not None
    assert {job.payload["path"] for job in database.query(CleanupJob).filter_by(kind="file")} == {"/uploads/pending"}
    assert Chats.delete_chat_by_id("second", db=database)
    assert database.get(File, "shared-native") is None


def test_retired_receipt_reconciliation_preserves_live_drafts_branches_and_workspace_copies(database):
    now = int(file_cleanup.time.time())
    database.add(AgentSession(id="active", user_id="owner", harness_session_id="active",
        context_state={}, created_at=1, updated_at=1))
    database.add(Chat(id="uncertain-fork", user_id="another", title="fork", chat={},
        meta={"fork_source_chat_id": "missing-parent"}, created_at=1, updated_at=1))
    for id, owner, data, extra, updated in (
        ("retired", "owner", {"native_session_id": "gone"}, {}, 1),
        ("live-chat", "owner", {"native_session_id": "gone", "chat_id": "first"}, {}, 1),
        ("live-session", "owner", {"native_session_id": "active"}, {}, 1),
        ("unsubmitted", "owner", {}, {}, 1),
        ("linked", "owner", {"native_session_id": "gone"}, {}, 1),
        ("workspace-copy", "owner", {"native_session_id": "gone", "destinations": {"workspace:/folder": {}}}, {}, 1),
        ("library", "owner", {"native_session_id": "gone"}, {"library": {"root": "/folder"}}, 1),
        ("recent", "owner", {"native_session_id": "gone"}, {}, now),
        ("uncertain", "another", {"native_session_id": "gone"}, {}, 1),
    ):
        database.add(File(id=id, user_id=owner, filename=id, path="/uploads/" + id,
            meta={**extra, "data": {"wangh_draft_attachment": True, **data}}, created_at=1, updated_at=updated))
    database.flush()
    database.add(ChatFile(id="keep-link", user_id="owner", chat_id="second", file_id="linked", created_at=1, updated_at=1))
    database.commit()
    preview = file_cleanup.reconcile_retired_uploads()
    assert preview["candidates"] == 1
    assert database.query(File).count() == 9
    assert database.query(CleanupJob).count() == 0
    applied = file_cleanup.reconcile_retired_uploads(apply=True)
    assert applied["removed"] == 1
    assert database.get(File, "retired") is None
    assert database.query(File).count() == 8
    assert [job.payload for job in database.query(CleanupJob)] == [{"path": "/uploads/retired"}]
    assert file_cleanup.reconcile_retired_uploads(apply=True)["removed"] == 0
