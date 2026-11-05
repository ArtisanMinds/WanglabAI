from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.agents import AgentSession, AgentWorkspace
from open_webui.models.chats import Chat, ChatFile
from open_webui.models.cleanup import CleanupJob, enqueue_cleanup
from open_webui.models.files import File
from open_webui.models.storage import StorageLedgerEntry, StorageObject
from open_webui.models.users import User
from open_webui.utils import file_cleanup, trash_retention


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'retention.db'}")
    for model in (User, Chat, File, ChatFile, AgentWorkspace, AgentSession, CleanupJob, StorageObject, StorageLedgerEntry):
        model.__table__.create(engine)

    @contextmanager
    def get_db():
        with Session(engine, autoflush=False) as db:
            yield db

    monkeypatch.setattr(trash_retention, "get_db", get_db)
    monkeypatch.setattr(file_cleanup, "get_db", get_db)
    monkeypatch.setattr("open_webui.models.storage.get_db_context", get_db)
    with get_db() as db:
        db.add(User(id="owner", email="owner@example.test"))
        db.commit()
        yield db
    engine.dispose()


def test_daily_jobs_are_deduplicated_and_do_not_reset_an_active_lease(database, monkeypatch):
    monkeypatch.setattr(trash_retention.time, "time", lambda: 100)
    trash_retention.schedule_trash_retention_jobs()
    jobs = file_cleanup._claim_jobs()
    assert len(jobs) == 1
    trash_retention.schedule_trash_retention_jobs()
    assert file_cleanup._claim_jobs() == []
    jobs[0].update(payload={"cursors": {"manager": "a" * 32}}, repeat_after=2)
    file_cleanup._finish_job(jobs[0], True)
    assert file_cleanup._claim_jobs() == []
    monkeypatch.setattr(trash_retention.time, "time", lambda: 102)
    next_page = file_cleanup._claim_jobs()
    assert next_page[0]["payload"] == jobs[0]["payload"]
    next_page[0].update(payload={}, repeat_after=trash_retention.TRASH_SWEEP_INTERVAL)
    file_cleanup._finish_job(next_page[0], True)
    assert file_cleanup._claim_jobs() == []


def test_regular_deletions_take_priority_over_bounded_retention_work(database):
    database.add_all(User(id=f"user-{index}", email=f"user-{index}@example.test") for index in range(8))
    database.commit()
    trash_retention.schedule_trash_retention_jobs()
    enqueue_cleanup(database, "file", {"path": "/uploads/deleted.txt"})
    database.commit()
    jobs = file_cleanup._claim_jobs()
    assert jobs[0]["kind"] == "file"
    assert len([job for job in jobs if job["kind"] == "trash-retention"]) == 4


@pytest.mark.asyncio
async def test_live_branches_and_linked_project_files_are_retained(database, monkeypatch):
    root = "/home/user/workspace/.wangh/chats/" + "a" * 64
    project = "/home/user/workspace/.projects/7"
    database.add_all([
        Chat(id="branch", user_id="owner", title="branch", chat={}, created_at=1, updated_at=1, archived=True),
        Chat(id="project", user_id="owner", title="project", chat={}, project_id=7, created_at=1, updated_at=1),
        AgentSession(id="branch-session", chat_id="branch", user_id="owner", harness_session_id="native-branch",
                     context_state={"workspace_root": root}, created_at=1, updated_at=1),
        File(id="image", user_id="owner", filename="image.png", meta={"workspace": {"root": project, "path": "images/image.png"}}),
        ChatFile(id="link", user_id="owner", chat_id="project", file_id="image", created_at=1, updated_at=1),
    ])
    database.commit()
    search = AsyncMock(return_value={})
    monkeypatch.setattr("open_webui.routers.chats._search_harness_chats", search)
    entries = [
        {"trash_id": "a", "original_path": root.removeprefix("/home/user/workspace/") + "/report.txt"},
        {"trash_id": "b", "original_path": ".projects/7/images"},
        {"trash_id": "c", "original_path": ".projects/7/unused.txt"},
    ]
    references = trash_retention._live_references("owner")
    assert await trash_retention._unreferenced_entries("owner", entries, references) == [entries[2]]
    assert len(search.call_args_list) == 1


@pytest.mark.asyncio
async def test_native_reference_search_fails_closed(monkeypatch):
    entry = {"trash_id": "a", "original_path": ".projects/7/report.txt"}

    async def incomplete(*args, **kwargs):
        kwargs["partial"].add("offline-worker")
        return {}

    monkeypatch.setattr("open_webui.routers.chats._search_harness_chats", incomplete)
    assert await trash_retention._unreferenced_entries("owner", [entry], (set(), set(), [])) == []
    monkeypatch.setattr("open_webui.routers.chats._search_harness_chats", AsyncMock(return_value={"branch": "@report.txt"}))
    assert await trash_retention._unreferenced_entries("owner", [entry], (set(), set(), [])) == []


def test_purge_accounting_is_owner_scoped_idempotent_and_keeps_restored_rows(database):
    for name, owner, status in (("deleted", "owner", "deleted"), ("restored", "owner", "ready"), ("foreign", "other", "deleted")):
        database.add(StorageObject(id=name, user_id=owner, workspace_id="project", path=name,
                                   status=status, is_counted=True, counted_size_bytes=25,
                                   logical_size_bytes=25, physical_size_bytes=25, created_at=1, updated_at=1,
                                   metadata_json={"trash_id": "a" * 32}))
    database.commit()
    trash_retention._record_purged("owner", ["a" * 32])
    trash_retention._record_purged("owner", ["a" * 32])
    database.expire_all()
    assert database.get(StorageObject, "deleted").status == "purged"
    assert database.get(StorageObject, "restored").counted_size_bytes == 25
    assert database.get(StorageObject, "foreign").status == "deleted"
    assert [row.delta_bytes for row in database.query(StorageLedgerEntry)] == [-25]


@pytest.mark.asyncio
async def test_cleanup_acknowledges_bytes_only_after_accounting_and_resumes_pages(database, monkeypatch):
    entry = {"trash_id": "a" * 32, "original_path": ".folders/notes/old.txt", "deleted_at": 1}
    monkeypatch.setattr(trash_retention, "_maintenance_connections", lambda _: [("http://manager", "private-key", "policy")])
    monkeypatch.setattr("open_webui.routers.chats._search_harness_chats", AsyncMock(return_value={}))
    calls = []

    async def request(connection, owner, operation, **payload):
        calls.append(operation)
        assert owner == "owner"
        if operation == "list":
            return {"entries": [entry], "cursor": "b" * 32}
        return {"completed": [entry["trash_id"]]}

    def record(owner, ids):
        calls.append("ledger")
        assert ids == [entry["trash_id"]]

    monkeypatch.setattr(trash_retention, "maintain_agent_terminal_trash", request)
    monkeypatch.setattr(trash_retention, "_record_purged", record)
    job = {"id": "trash-retention:owner", "payload": {}}
    await trash_retention.process_trash_retention(SimpleNamespace(), job)
    assert calls == ["list", "purge", "ledger", "ack"]
    assert job["repeat_after"] == 2
    assert list(job["payload"]["cursors"].values()) == ["b" * 32]


@pytest.mark.asyncio
async def test_failed_accounting_keeps_receipt_for_retry(database, monkeypatch):
    entry = {"trash_id": "a" * 32, "original_path": ".folders/notes/old.txt", "deleted_at": 1, "purged": True}
    monkeypatch.setattr(trash_retention, "_maintenance_connections", lambda _: [("http://manager", "key", "policy")])
    operations = []

    async def request(connection, owner, operation, **payload):
        operations.append(operation)
        return {"entries": [entry], "cursor": None} if operation == "list" else {"completed": [entry["trash_id"]]}

    def unavailable(*args):
        raise RuntimeError("database temporarily unavailable")

    monkeypatch.setattr(trash_retention, "maintain_agent_terminal_trash", request)
    monkeypatch.setattr(trash_retention, "_record_purged", unavailable)
    job = {"id": "trash-retention:owner", "payload": {}}
    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        await trash_retention.process_trash_retention(SimpleNamespace(), job)
    assert operations == ["list", "purge"]
    assert job["payload"] == {}


@pytest.mark.asyncio
async def test_empty_bin_does_not_read_historical_references(database, monkeypatch):
    monkeypatch.setattr(trash_retention, "_maintenance_connections", lambda _: [("http://manager", "key", "policy")])
    monkeypatch.setattr(trash_retention, "maintain_agent_terminal_trash", AsyncMock(return_value={"entries": [], "cursor": None}))

    def forbidden(*args):
        raise AssertionError("An empty recycle bin needs no conversation query")

    monkeypatch.setattr(trash_retention, "_live_references", forbidden)
    job = {"id": "trash-retention:owner", "payload": {}}
    await trash_retention.process_trash_retention(SimpleNamespace(), job)
    assert job["repeat_after"] == trash_retention.TRASH_SWEEP_INTERVAL


def test_unused_directories_exclude_every_live_chat_branch_folder_and_file_root(database, monkeypatch):
    from open_webui.utils.agent_workspace import AGENT_WORKSPACE_ROOT, conversation_workspace_path

    moved_native = AGENT_WORKSPACE_ROOT + "/.folders/old-folder"
    history = AGENT_WORKSPACE_ROOT + "/.folders/history"
    database.add_all([
        Chat(id="legacy", user_id="owner", title="legacy", chat={}, created_at=1, updated_at=1),
        Chat(id="moved", user_id="owner", title="moved", chat={}, created_at=1, updated_at=1),
        AgentSession(id="moved-session", chat_id="moved", user_id="owner", harness_session_id="native-moved",
            context_state={"workspace_root": moved_native, "workspace_folder_selected": True,
                "workspace_roots": [history]}, created_at=1, updated_at=1),
        File(id="file", user_id="owner", filename="a", meta={"workspace": {"root": AGENT_WORKSPACE_ROOT + "/.folders/filed", "path": "a"}}),
    ])
    database.commit()
    folders = [SimpleNamespace(id="live", name="Live", parent_id=None, meta={"workspace_root": AGENT_WORKSPACE_ROOT + "/.folders/live/Nested"})]
    monkeypatch.setattr("open_webui.models.folders.Folders.get_folders_by_user_id", lambda owner: folders)
    live = trash_retention._live_workspace_roots("owner")
    old = 0
    names = {
        ".wangh/chats/" + conversation_workspace_path(None, "owner", "legacy").rsplit("/", 1)[1]: False,
        ".wangh/chats/" + conversation_workspace_path(None, "owner", "moved").rsplit("/", 1)[1]: False,
        ".folders/old-folder": False, ".folders/history": False, ".folders/filed": False,
        ".folders/live": False,  # contains a live nested folder root
        ".folders/abandoned": True, ".wangh/chats/" + "d" * 64: True,
    }
    entries = [{"path": path, "modified": old} for path in names] + [{"path": ".folders/fresh", "modified": 10**13}]
    chosen = trash_retention._orphan_directories(entries, live, 10**13)
    assert sorted(chosen) == sorted(path for path, orphan in names.items() if orphan)
    assert trash_retention._live_workspace_roots("someone-else") is None


@pytest.mark.asyncio
async def test_orphans_are_recycled_once_per_daily_pass(database, monkeypatch):
    calls = []

    async def orphans(connection, user_id, operation, **payload):
        calls.append((operation, payload))
        return {"entries": [{"path": ".folders/abandoned", "modified": 0}]} if operation == "list" else {"recycled": []}

    monkeypatch.setattr("open_webui.utils.agent_terminal.maintain_agent_terminal_orphans", orphans)
    monkeypatch.setattr(trash_retention, "_maintenance_connections", lambda _app: [("http://manager", "key", "default")])
    monkeypatch.setattr(trash_retention, "maintain_agent_terminal_trash", AsyncMock(return_value={"entries": [], "cursor": None}))
    monkeypatch.setattr("open_webui.models.folders.Folders.get_folders_by_user_id", lambda owner: [])
    job = {"id": trash_retention.TRASH_JOB_PREFIX + "owner", "payload": {}}
    await trash_retention.process_trash_retention(SimpleNamespace(), job)
    assert calls == [("list", {}), ("recycle", {"paths": [".folders/abandoned"]})]
    calls.clear()
    await trash_retention.process_trash_retention(SimpleNamespace(), {**job, "payload": {"cursors": {"x": "a" * 32}}})
    assert calls == []
