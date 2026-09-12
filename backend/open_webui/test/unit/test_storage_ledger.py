import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models.storage import (
    StorageLedger,
    StorageLedgerEntry,
    StorageObject,
    StorageQuotaExceeded,
    STORAGE_DELETED,
    STORAGE_PURGED,
)


def _database():
    engine = create_engine("sqlite://")
    StorageObject.__table__.create(engine)
    StorageLedgerEntry.__table__.create(engine)
    return engine


def test_cross_workspace_move_transfers_usage_and_leaves_recycled_files_in_place():
    engine = _database()
    with Session(engine) as session:
        for space, path, size in (("source", "src/live.txt", 10), ("source", "src/deleted.txt", 7), ("target", "moved/live.txt", 4)):
            StorageLedger.record_file(user_id="owner", workspace_id=space, path=path, size_bytes=size, db=session)
        StorageLedger.mark_deleted(user_id="owner", workspace_id="source", path="src/deleted.txt", db=session)
        StorageLedger.purge_path(user_id="owner", workspace_id="target", path="moved/live.txt", db=session)
        moved = StorageLedger.move_prefix(user_id="owner", workspace_id="source", source="src", destination="moved", destination_workspace_id="target", db=session)
        assert moved.path == "moved/live.txt" and moved.workspace_id == "target"
        assert StorageLedger.quota_status(user_id="owner", workspace_id="source", db=session).used_bytes == 7
        assert StorageLedger.quota_status(user_id="owner", workspace_id="target", db=session).used_bytes == 10
        assert session.query(StorageObject).filter_by(workspace_id="source", path="src/deleted.txt").one().status == STORAGE_DELETED
        assert StorageLedger.purge_prefix(user_id="owner", workspace_id="source", path="src", ready_only=True, db=session) == 0
        assert StorageLedger.purge_prefix(user_id="owner", workspace_id="target", path="moved", ready_only=True, db=session) == 1
        assert StorageLedger.quota_status(user_id="owner", workspace_id="target", db=session).used_bytes == 0
    engine.dispose()


def test_emptying_subfolder_trash_preserves_sibling_and_live_files():
    engine = _database()
    with Session(engine) as session:
        for path in ("src/deleted.txt", "src/live.txt", "src-other/deleted.txt"):
            StorageLedger.record_file(user_id="user-a", workspace_id="project-a", path=path, size_bytes=10, db=session)
            if path.endswith("deleted.txt"):
                StorageLedger.mark_deleted(user_id="user-a", workspace_id="project-a", path=path, db=session)
        assert StorageLedger.purge_deleted(user_id="user-a", workspace_id="project-a", path="src", db=session) == 1
        objects = {item.path: item.status for item in session.query(StorageObject).all()}
        assert objects == {"src/deleted.txt": STORAGE_PURGED, "src/live.txt": "ready", "src-other/deleted.txt": STORAGE_DELETED}


def test_upload_delete_and_purge_have_durable_quota_semantics():
    engine = _database()
    with Session(engine) as session:
        item = StorageLedger.record_file(
            user_id="user-a",
            workspace_id="workspace-a",
            path="uploads/report.pdf",
            size_bytes=100,
            quota_bytes=200,
            db=session,
        )
        assert item.status == "ready"
        assert (
            StorageLedger.quota_status(
                user_id="user-a",
                workspace_id="workspace-a",
                quota_bytes=200,
                db=session,
            ).used_bytes
            == 100
        )

        deleted = StorageLedger.mark_deleted(
            user_id="user-a",
            workspace_id="workspace-a",
            path="uploads/report.pdf",
            metadata={"trash_id": "a" * 32},
            db=session,
        )
        assert deleted is not None and deleted.status == STORAGE_DELETED
        assert deleted.metadata_json["trash_id"] == "a" * 32
        assert StorageLedger.deleted_trash_ids(
            user_id="user-a",
            workspace_id="workspace-a",
            db=session,
        ) == ["a" * 32]
        # A recycle-bin item remains counted until an explicit purge.
        assert (
            StorageLedger.quota_status(
                user_id="user-a",
                workspace_id="workspace-a",
                quota_bytes=200,
                db=session,
            ).used_bytes
            == 100
        )

        purged = StorageLedger.purge_path(
            user_id="user-a",
            workspace_id="workspace-a",
            path="uploads/report.pdf",
            db=session,
        )
        assert purged is not None and purged.status == STORAGE_PURGED
        assert (
            StorageLedger.quota_status(
                user_id="user-a",
                workspace_id="workspace-a",
                quota_bytes=200,
                db=session,
            ).used_bytes
            == 0
        )


def test_record_file_is_idempotent_and_rejects_quota_overflow():
    engine = _database()
    with Session(engine) as session:
        first = StorageLedger.record_file(
            user_id="user-a",
            workspace_id="workspace-a",
            path="notes.txt",
            size_bytes=80,
            quota_bytes=100,
            db=session,
        )
        second = StorageLedger.record_file(
            user_id="user-a",
            workspace_id="workspace-a",
            path="notes.txt",
            size_bytes=80,
            quota_bytes=100,
            db=session,
        )
        assert first.id == second.id
        assert session.query(StorageLedgerEntry).count() == 1

        with pytest.raises(StorageQuotaExceeded):
            StorageLedger.record_file(
                user_id="user-a",
                workspace_id="workspace-a",
                path="too-large.bin",
                size_bytes=21,
                quota_bytes=100,
                db=session,
            )


def test_external_terminal_bytes_are_reconciled_without_losing_object_history():
    engine = _database()
    with Session(engine) as session:
        StorageLedger.record_file(
            user_id="user-a",
            workspace_id="workspace-a",
            path="tracked.txt",
            size_bytes=40,
            quota_bytes=200,
            db=session,
        )
        quota = StorageLedger.reconcile_external_usage(
            user_id="user-a",
            workspace_id="workspace-a",
            observed_bytes=100,
            quota_bytes=200,
            db=session,
        )
        assert quota.used_bytes == 100
        assert quota.object_count == 1

        # A later status after the external file is removed releases only the
        # synthetic reconcile portion; the tracked durable object remains.
        quota = StorageLedger.reconcile_external_usage(
            user_id="user-a",
            workspace_id="workspace-a",
            observed_bytes=40,
            quota_bytes=200,
            db=session,
        )
        assert quota.used_bytes == 40


def test_upload_adopts_bytes_already_seen_by_status_reconciliation():
    engine = _database()
    with Session(engine) as session:
        StorageLedger.reconcile_external_usage(
            user_id="user-a",
            workspace_id="workspace-a",
            observed_bytes=60,
            quota_bytes=100,
            db=session,
        )
        StorageLedger.record_file(
            user_id="user-a",
            workspace_id="workspace-a",
            path="uploads/new.txt",
            size_bytes=60,
            quota_bytes=100,
            db=session,
        )
        quota = StorageLedger.quota_status(
            user_id="user-a", workspace_id="workspace-a", quota_bytes=100, db=session
        )
        assert quota.used_bytes == 60
        assert quota.object_count == 1


def test_paths_cannot_escape_the_workspace():
    engine = _database()
    with Session(engine) as session:
        with pytest.raises(ValueError):
            StorageLedger.record_file(
                user_id="user-a",
                workspace_id="workspace-a",
                path="../outside.txt",
                size_bytes=1,
                db=session,
            )


def test_directory_delete_and_purge_cover_descendants():
    engine = _database()
    with Session(engine) as session:
        for path in ("project/a.txt", "project/nested/b.txt", "other.txt"):
            StorageLedger.record_file(
                user_id="user-a",
                workspace_id="workspace-a",
                path=path,
                size_bytes=10,
                quota_bytes=100,
                db=session,
            )
        assert (
            StorageLedger.mark_deleted_prefix(
                user_id="user-a",
                workspace_id="workspace-a",
                path="project",
                db=session,
            )
            == 2
        )
        assert (
            StorageLedger.purge_prefix(
                user_id="user-a",
                workspace_id="workspace-a",
                path="project",
                db=session,
            )
            == 2
        )
        assert (
            StorageLedger.quota_status(
                user_id="user-a",
                workspace_id="workspace-a",
                quota_bytes=100,
                db=session,
            ).used_bytes
            == 10
        )


def test_directory_move_rekeys_every_tracked_descendant():
    engine = _database()
    with Session(engine) as session:
        for path in ("project/a.txt", "project/nested/b.txt"):
            StorageLedger.record_file(
                user_id="user-a",
                workspace_id="workspace-a",
                path=path,
                size_bytes=10,
                quota_bytes=100,
                db=session,
            )
        moved = StorageLedger.move_prefix(
            user_id="user-a",
            workspace_id="workspace-a",
            source="project",
            destination="renamed",
            db=session,
        )
        assert moved is not None and moved.path == "renamed/a.txt"
        paths = {
            item.path
            for item in session.query(StorageObject)
            .filter(StorageObject.status != STORAGE_PURGED)
            .all()
        }
        assert paths == {"renamed/a.txt", "renamed/nested/b.txt"}
        assert (
            StorageLedger.quota_status(
                user_id="user-a",
                workspace_id="workspace-a",
                quota_bytes=100,
                db=session,
            ).used_bytes
            == 20
        )
