"""Durable WangH workspace storage accounting.

The terminal gateway is responsible for safely writing bytes.  This module is
the control-plane ledger for those bytes: it records ownership, lifecycle and
quota deltas without attempting to replace DSH's filesystem semantics.
"""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from contextlib import nullcontext
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from open_webui.env import AGENT_WORKSPACE_QUOTA_BYTES
from open_webui.internal.db import Base, get_db_context

STORAGE_READY = "ready"
STORAGE_DELETED = "deleted"
STORAGE_PURGED = "purged"
STORAGE_OBJECT_TYPES = {"file", "directory", "artifact", "cache", "reconcile"}


class StorageQuotaExceeded(RuntimeError):
    """Raised when a durable object would exceed the workspace quota."""

    def __init__(self, message: str, *, used_bytes: int, quota_bytes: int) -> None:
        super().__init__(message)
        self.used_bytes = max(0, int(used_bytes))
        self.quota_bytes = max(0, int(quota_bytes))


class StorageObject(Base):
    __tablename__ = "storage_objects"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    folder_id = Column(String, nullable=True)
    session_id = Column(String, nullable=True)
    object_type = Column(String, nullable=False, default="file")
    path = Column(Text, nullable=False)
    content_type = Column(String, nullable=True)
    logical_size_bytes = Column(BigInteger, nullable=False, default=0)
    physical_size_bytes = Column(BigInteger, nullable=False, default=0)
    counted_size_bytes = Column(BigInteger, nullable=False, default=0)
    quota_scope = Column(String, nullable=False, default="user")
    is_counted = Column(Boolean, nullable=False, default=True)
    status = Column(String, nullable=False, default=STORAGE_READY)
    revision = Column(BigInteger, nullable=False, default=0)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    deleted_at = Column(BigInteger, nullable=True)
    purged_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "workspace_id",
            "path",
            name="uq_storage_objects_owner_path",
        ),
        Index("ix_storage_objects_owner_status", "user_id", "status"),
        Index("ix_storage_objects_workspace_counted", "workspace_id", "is_counted"),
    )


class StorageLedgerEntry(Base):
    __tablename__ = "storage_ledger"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False, index=True)
    delta_bytes = Column(BigInteger, nullable=False)
    reason = Column(String, nullable=False)
    idempotency_key = Column(String, nullable=False, unique=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index("ix_storage_ledger_owner_created", "user_id", "created_at"),
        Index("ix_storage_ledger_workspace_created", "workspace_id", "created_at"),
    )


class StorageObjectModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    workspace_id: str
    folder_id: Optional[str] = None
    session_id: Optional[str] = None
    object_type: str
    path: str
    content_type: Optional[str] = None
    logical_size_bytes: int
    physical_size_bytes: int
    counted_size_bytes: int
    quota_scope: str
    is_counted: bool
    status: str
    revision: int
    metadata_json: dict = Field(default_factory=dict)
    created_at: int
    updated_at: int
    deleted_at: Optional[int] = None
    purged_at: Optional[int] = None


class StorageLedgerEntryModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    workspace_id: str
    object_id: str
    delta_bytes: int
    reason: str
    idempotency_key: str
    metadata_json: dict = Field(default_factory=dict)
    created_at: int


class StorageQuotaModel(BaseModel):
    user_id: str
    workspace_id: str
    quota_bytes: int
    used_bytes: int
    available_bytes: int
    deleted_bytes: int = 0
    object_count: int = 0
    hard_limit: bool = False


def _now_ms() -> int:
    return int(time.time() * 1000)


def _db_context(db: Optional[Session]):
    return nullcontext(db) if db is not None else get_db_context()


def _begin_sqlite_write(session: Session) -> None:
    # A quota check must hold SQLite's write lock before reading the current
    # aggregate, otherwise two concurrent uploads can both pass the check.
    if session.get_bind().dialect.name != "sqlite":
        return
    connection = session.connection()
    if not getattr(connection.connection, "in_transaction", False):
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def _lock_quota_scope(session: Session, user_id: str, workspace_id: str) -> None:
    """Serialize quota reservations on PostgreSQL as well as SQLite."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
            {"scope": f"wangh-storage:{user_id}:{workspace_id}"},
        )


def _safe_size(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _safe_path(value: Any) -> str:
    path = str(value or "").strip().replace("\\", "/")
    while path.startswith("/"):
        path = path[1:]
    parts = [part for part in path.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise ValueError("workspace path escapes its root")
    return "/".join(parts)


def storage_object_id(user_id: str, workspace_id: str, path: str) -> str:
    """Return a stable id for one owner/workspace/path tuple."""
    digest = hashlib.sha256(
        f"{user_id}\x00{workspace_id}\x00{_safe_path(path)}".encode("utf-8")
    ).hexdigest()
    return f"storage-{digest}"


def _workspace_quota(value: Optional[int]) -> int:
    if value is not None:
        return _safe_size(value)
    return _safe_size(AGENT_WORKSPACE_QUOTA_BYTES)


def _hard_quota_enabled() -> bool:
    return os.environ.get("AGENT_WORKSPACE_HARD_QUOTA", "") == "1"


class StorageLedgerTable:
    """Transactional object state plus append-only quota deltas."""

    def _used(self, session: Session, user_id: str, workspace_id: str) -> int:
        ledger_value = (
            session.query(func.coalesce(func.sum(StorageLedgerEntry.delta_bytes), 0))
            .filter(
                StorageLedgerEntry.user_id == user_id,
                StorageLedgerEntry.workspace_id == workspace_id,
            )
            .scalar()
        )
        # The object aggregate lets a freshly migrated database account for
        # legacy workspace rows before the first ledger reconciliation. Once
        # deltas exist both values should agree; taking the conservative
        # maximum prevents an under-count during recovery from a partial write.
        object_value = (
            session.query(func.coalesce(func.sum(StorageObject.counted_size_bytes), 0))
            .filter(
                StorageObject.user_id == user_id,
                StorageObject.workspace_id == workspace_id,
                StorageObject.is_counted.is_(True),
            )
            .scalar()
        )
        return max(0, int(ledger_value or 0), int(object_value or 0))

    def _append_delta(
        self,
        session: Session,
        *,
        item: StorageObject,
        delta: int,
        reason: str,
        operation_key: str,
        metadata: Optional[dict] = None,
        now: Optional[int] = None,
    ) -> Optional[StorageLedgerEntry]:
        if not delta:
            return None
        created_at = _now_ms() if now is None else int(now)
        key = str(operation_key)
        existing = (
            session.query(StorageLedgerEntry)
            .filter(StorageLedgerEntry.idempotency_key == key)
            .with_for_update()
            .first()
        )
        if existing is not None:
            return existing
        entry = StorageLedgerEntry(
            id=str(uuid.uuid4()),
            user_id=item.user_id,
            workspace_id=item.workspace_id,
            object_id=item.id,
            delta_bytes=int(delta),
            reason=reason,
            idempotency_key=key,
            metadata_json=metadata or {},
            created_at=created_at,
        )
        session.add(entry)
        return entry

    def record_file(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str,
        size_bytes: int,
        physical_size_bytes: Optional[int] = None,
        object_type: str = "file",
        content_type: Optional[str] = None,
        folder_id: Optional[str] = None,
        session_id: Optional[str] = None,
        metadata: Optional[dict] = None,
        quota_bytes: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> StorageObjectModel:
        normalized_path = _safe_path(path)
        if not normalized_path:
            raise ValueError("workspace path is required")
        if object_type not in STORAGE_OBJECT_TYPES:
            raise ValueError(f"unsupported storage object type: {object_type}")
        logical_size = _safe_size(size_bytes)
        physical_size = (
            logical_size
            if physical_size_bytes is None
            else _safe_size(physical_size_bytes)
        )
        object_id = storage_object_id(user_id, workspace_id, normalized_path)

        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            item = (
                session.query(StorageObject)
                .filter(StorageObject.id == object_id)
                .with_for_update()
                .first()
            )
            # Capture the aggregate before mutating the object. SQLAlchemy's
            # autoflush would otherwise count the new size once through the
            # object table and again through the pending ledger delta.
            used_before = self._used(session, user_id, workspace_id)
            now = _now_ms()
            if item is None:
                item = StorageObject(
                    id=object_id,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    folder_id=folder_id,
                    session_id=session_id,
                    object_type=object_type,
                    path=normalized_path,
                    content_type=content_type,
                    logical_size_bytes=logical_size,
                    physical_size_bytes=physical_size,
                    counted_size_bytes=logical_size,
                    quota_scope="user",
                    is_counted=True,
                    status=STORAGE_READY,
                    revision=0,
                    metadata_json=metadata or {},
                    created_at=now,
                    updated_at=now,
                )
                old_counted = 0
                session.add(item)
            else:
                old_counted = (
                    _safe_size(item.counted_size_bytes)
                    if item.is_counted and item.status != STORAGE_PURGED
                    else 0
                )
                item.folder_id = folder_id or item.folder_id
                item.session_id = session_id or item.session_id
                item.object_type = object_type
                item.content_type = content_type or item.content_type
                item.logical_size_bytes = logical_size
                item.physical_size_bytes = physical_size
                item.counted_size_bytes = logical_size
                item.is_counted = True
                item.status = STORAGE_READY
                item.deleted_at = None
                item.purged_at = None
                item.metadata_json = metadata or item.metadata_json or {}
                item.revision = _safe_size(item.revision) + 1
                item.updated_at = now

            delta = logical_size - old_counted
            # A status poll may have already accounted for this just-created
            # file as an unknown terminal byte range. Transfer that portion
            # from the synthetic reconcile object to the real object so the
            # same bytes are not charged twice.
            synthetic = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.object_type == "reconcile",
                    StorageObject.is_counted.is_(True),
                )
                .with_for_update()
                .first()
            )
            synthetic_consumption = min(
                _safe_size(synthetic.counted_size_bytes) if synthetic else 0,
                max(0, delta),
            )
            quota = _workspace_quota(quota_bytes)
            effective_delta = delta - synthetic_consumption
            if quota and used_before + effective_delta > quota:
                session.rollback()
                raise StorageQuotaExceeded(
                    "Wanglab workspace quota exceeded",
                    used_bytes=used_before,
                    quota_bytes=quota,
                )
            if synthetic_consumption and synthetic is not None:
                synthetic.counted_size_bytes = max(
                    0, _safe_size(synthetic.counted_size_bytes) - synthetic_consumption
                )
                synthetic.logical_size_bytes = synthetic.counted_size_bytes
                synthetic.physical_size_bytes = synthetic.counted_size_bytes
                synthetic.revision = _safe_size(synthetic.revision) + 1
                synthetic.updated_at = now
                self._append_delta(
                    session,
                    item=synthetic,
                    delta=-synthetic_consumption,
                    reason="workspace.reconcile.adopted",
                    operation_key=f"object:{synthetic.id}:revision:{synthetic.revision}",
                    metadata={"adopted_path": normalized_path},
                    now=now,
                )
            if delta:
                revision = _safe_size(item.revision)
                self._append_delta(
                    session,
                    item=item,
                    delta=delta,
                    reason="file.ready" if old_counted == 0 else "file.updated",
                    operation_key=f"object:{item.id}:revision:{revision}",
                    metadata={"path": normalized_path},
                    now=now,
                )
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                # A concurrent writer may have inserted the same stable object
                # id. Retry as an update so duplicate uploads remain harmless.
                if db is not None:
                    return self.record_file(
                        user_id=user_id,
                        workspace_id=workspace_id,
                        path=normalized_path,
                        size_bytes=logical_size,
                        physical_size_bytes=physical_size,
                        object_type=object_type,
                        content_type=content_type,
                        folder_id=folder_id,
                        session_id=session_id,
                        metadata=metadata,
                        quota_bytes=quota_bytes,
                        db=db,
                    )
                raise
            session.refresh(item)
            return StorageObjectModel.model_validate(item)

    def observe_file(self, **kwargs: Any) -> Optional[StorageObjectModel]:
        """Best-effort wrapper for files discovered in a terminal listing."""
        try:
            return self.record_file(**kwargs)
        except StorageQuotaExceeded:
            # An already-written terminal artifact must remain visible even if
            # it was created outside the upload endpoint. Reconciliation will
            # report the over-quota state; it must not make listing fail.
            return None

    def mark_deleted(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str,
        metadata: Optional[dict] = None,
        db: Optional[Session] = None,
    ) -> Optional[StorageObjectModel]:
        normalized_path = _safe_path(path)
        object_id = storage_object_id(user_id, workspace_id, normalized_path)
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            item = (
                session.query(StorageObject)
                .filter(StorageObject.id == object_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            if item.status != STORAGE_PURGED:
                item.status = STORAGE_DELETED
                item.deleted_at = item.deleted_at or _now_ms()
                item.updated_at = _now_ms()
                if metadata:
                    item.metadata_json = {**(item.metadata_json or {}), **metadata}
                session.commit()
                session.refresh(item)
            return StorageObjectModel.model_validate(item)

    def mark_deleted_prefix(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str,
        metadata: Optional[dict] = None,
        db: Optional[Session] = None,
    ) -> int:
        """Move a directory and all tracked descendants to the recycle bin."""
        prefix = _safe_path(path)
        if not prefix:
            raise ValueError("workspace path is required")
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            items = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status != STORAGE_PURGED,
                )
                .with_for_update()
                .all()
            )
            now = _now_ms()
            changed = 0
            for item in items:
                if item.path != prefix and not item.path.startswith(prefix + "/"):
                    continue
                if item.status == STORAGE_DELETED:
                    continue
                item.status = STORAGE_DELETED
                item.deleted_at = item.deleted_at or now
                item.updated_at = now
                if metadata:
                    relative = "" if item.path == prefix else item.path[len(prefix) + 1 :]
                    item.metadata_json = {
                        **(item.metadata_json or {}),
                        **metadata,
                        "trash_relative_path": relative,
                    }
                changed += 1
            session.commit()
            return changed

    def restore_trash(
        self, *, user_id: str, workspace_id: str, trash_id: str, db: Optional[Session] = None
    ) -> None:
        """Restore tracked rows without changing their retained quota bytes."""
        with _db_context(db) as session:
            _lock_quota_scope(session, user_id, workspace_id)
            items = session.query(StorageObject).filter(
                StorageObject.user_id == user_id,
                StorageObject.workspace_id == workspace_id,
                StorageObject.status == STORAGE_DELETED,
            ).all()
            for item in items:
                if (item.metadata_json or {}).get("trash_id") == trash_id:
                    item.status = STORAGE_READY
                    item.deleted_at = None
                    item.updated_at = _now_ms()
                    item.metadata_json = {key: value for key, value in (item.metadata_json or {}).items() if not key.startswith("trash_")}
            session.commit()

    def deleted_trash_ids(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> list[str]:
        """Return physical trash ids referenced by deleted ledger objects."""
        normalized_path = _safe_path(path) if path is not None else None
        with _db_context(db) as session:
            query = session.query(StorageObject).filter(
                StorageObject.user_id == user_id,
                StorageObject.workspace_id == workspace_id,
                StorageObject.status == STORAGE_DELETED,
            )
            items = query.all()
            result: list[str] = []
            for item in items:
                if normalized_path is not None and (
                    item.path != normalized_path
                    and not item.path.startswith(normalized_path + "/")
                ):
                    continue
                trash_id = (item.metadata_json or {}).get("trash_id")
                if isinstance(trash_id, str) and trash_id not in result:
                    result.append(trash_id)
            return result

    def move_path(
        self,
        *,
        user_id: str,
        workspace_id: str,
        source: str,
        destination: str,
        db: Optional[Session] = None,
    ) -> Optional[StorageObjectModel]:
        moved = self.move_prefix(
            user_id=user_id,
            workspace_id=workspace_id,
            source=source,
            destination=destination,
            db=db,
        )
        return moved

    def move_prefix(
        self,
        *,
        user_id: str,
        workspace_id: str,
        source: str,
        destination: str,
        destination_workspace_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[StorageObjectModel]:
        """Move one object or a directory subtree in the ledger."""
        old_path = _safe_path(source)
        new_path = _safe_path(destination)
        target_workspace = destination_workspace_id or workspace_id
        if not old_path or not new_path:
            raise ValueError("workspace source and destination are required")
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            for key in sorted({workspace_id, target_workspace}):
                _lock_quota_scope(session, user_id, key)
            items = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status == STORAGE_READY,
                )
                .with_for_update()
                .all()
            )
            selected = [
                item
                for item in items
                if item.path == old_path or item.path.startswith(old_path + "/")
            ]
            if not selected:
                return None
            destinations = {
                item.path: (
                    new_path
                    if item.path == old_path
                    else f"{new_path}/{item.path[len(old_path) + 1:]}"
                )
                for item in selected
            }
            destination_paths = set(destinations.values())
            conflicts = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == target_workspace,
                    StorageObject.path.in_(destination_paths),
                    ~StorageObject.id.in_([item.id for item in selected]),
                )
                .with_for_update()
                .all()
            )
            if any(item.status != STORAGE_PURGED for item in conflicts):
                raise ValueError("workspace destination is already tracked")
            for item in conflicts:
                session.delete(item)
            # Change ids in two phases so a rename such as a -> a/b cannot
            # transiently collide with another selected row.
            now = _now_ms()
            operation = uuid.uuid4().hex
            for item in selected:
                if target_workspace != workspace_id:
                    self._append_delta(
                        session, item=item,
                        delta=-item.counted_size_bytes if item.is_counted else 0,
                        reason="workspace.move_out", operation_key=f"move:{operation}:{item.id}:out",
                        metadata={"destination_workspace_id": target_workspace}, now=now,
                    )
                item.id = f"{item.id}-move-{uuid.uuid4().hex}"
            session.flush()
            first = next(
                (item for item in selected if item.path == old_path), selected[0]
            )
            for item in selected:
                item.path = destinations[item.path]
                item.workspace_id = target_workspace
                item.id = storage_object_id(user_id, target_workspace, item.path)
                item.revision = _safe_size(item.revision) + 1
                item.updated_at = now
                if target_workspace != workspace_id:
                    self._append_delta(
                        session, item=item,
                        delta=item.counted_size_bytes if item.is_counted else 0,
                        reason="workspace.move_in", operation_key=f"move:{operation}:{item.id}:in",
                        metadata={"source_workspace_id": workspace_id}, now=now,
                    )
            session.commit()
            session.refresh(first)
            return StorageObjectModel.model_validate(first)

    def purge_path(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str,
        db: Optional[Session] = None,
    ) -> Optional[StorageObjectModel]:
        normalized_path = _safe_path(path)
        object_id = storage_object_id(user_id, workspace_id, normalized_path)
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            item = (
                session.query(StorageObject)
                .filter(StorageObject.id == object_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            if item.status == STORAGE_PURGED:
                return StorageObjectModel.model_validate(item)
            now = _now_ms()
            old_counted = _safe_size(item.counted_size_bytes) if item.is_counted else 0
            item.status = STORAGE_PURGED
            item.is_counted = False
            item.counted_size_bytes = 0
            item.updated_at = now
            item.purged_at = now
            item.revision = _safe_size(item.revision) + 1
            self._append_delta(
                session,
                item=item,
                delta=-old_counted,
                reason="file.purged",
                operation_key=f"object:{item.id}:purge:{item.revision}",
                metadata={"path": normalized_path},
                now=now,
            )
            session.commit()
            session.refresh(item)
            return StorageObjectModel.model_validate(item)

    def purge_deleted(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str | None = None,
        trash_ids: list[str] | None = None,
        db: Optional[Session] = None,
    ) -> int:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            query = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status == STORAGE_DELETED,
                )
            )
            if trash_ids is not None:
                query = query.filter(StorageObject.metadata_json["trash_id"].as_string().in_(trash_ids))
            items = query.with_for_update().all()
            count = 0
            now = _now_ms()
            for item in items:
                if path not in (None, ".") and item.path != path and not item.path.startswith(path + "/"):
                    continue
                if trash_ids is not None and (item.metadata_json or {}).get("trash_id") not in trash_ids:
                    continue
                old_counted = (
                    _safe_size(item.counted_size_bytes) if item.is_counted else 0
                )
                item.status = STORAGE_PURGED
                item.is_counted = False
                item.counted_size_bytes = 0
                item.purged_at = now
                item.updated_at = now
                item.revision = _safe_size(item.revision) + 1
                self._append_delta(
                    session,
                    item=item,
                    delta=-old_counted,
                    reason="recycle_bin.purged",
                    operation_key=f"object:{item.id}:purge:{item.revision}",
                    metadata={"path": item.path},
                    now=now,
                )
                count += 1
            session.commit()
            return count

    def purge_prefix(
        self,
        *,
        user_id: str,
        workspace_id: str,
        path: str,
        ready_only: bool = False,
        db: Optional[Session] = None,
    ) -> int:
        """Purge a path and all descendants, releasing their quota deltas."""
        prefix = _safe_path(path)
        if not prefix:
            raise ValueError("workspace path is required")
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            items = (
                session.query(StorageObject)
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status != STORAGE_PURGED,
                )
                .with_for_update()
                .all()
            )
            now = _now_ms()
            count = 0
            for item in items:
                if ready_only and item.status != STORAGE_READY:
                    continue
                if item.path != prefix and not item.path.startswith(prefix + "/"):
                    continue
                old_counted = (
                    _safe_size(item.counted_size_bytes) if item.is_counted else 0
                )
                item.status = STORAGE_PURGED
                item.is_counted = False
                item.counted_size_bytes = 0
                item.purged_at = now
                item.updated_at = now
                item.revision = _safe_size(item.revision) + 1
                self._append_delta(
                    session,
                    item=item,
                    delta=-old_counted,
                    reason="recycle_bin.purged",
                    operation_key=f"object:{item.id}:purge:{item.revision}",
                    metadata={"path": item.path},
                    now=now,
                )
                count += 1
            session.commit()
            return count

    def reconcile_external_usage(
        self,
        *,
        user_id: str,
        workspace_id: str,
        observed_bytes: int,
        quota_bytes: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> StorageQuotaModel:
        """Account for DSH/Terminal writes not seen by the upload route.

        The synthetic reconcile object is adjusted to the difference between
        the gateway's filesystem measurement and tracked durable objects. It
        makes quota enforcement conservative while preserving object history.
        """
        observed = _safe_size(observed_bytes)
        reconcile_path = ".wangh-reconcile"
        reconcile_id = storage_object_id(user_id, workspace_id, reconcile_path)
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            _lock_quota_scope(session, user_id, workspace_id)
            tracked = (
                session.query(
                    func.coalesce(func.sum(StorageObject.counted_size_bytes), 0)
                )
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.is_counted.is_(True),
                    StorageObject.id != reconcile_id,
                )
                .scalar()
            )
            external = max(0, observed - _safe_size(tracked))
            item = (
                session.query(StorageObject)
                .filter(StorageObject.id == reconcile_id)
                .with_for_update()
                .first()
            )
            now = _now_ms()
            old = 0
            if item is None:
                item = StorageObject(
                    id=reconcile_id,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    object_type="reconcile",
                    path=reconcile_path,
                    logical_size_bytes=external,
                    physical_size_bytes=external,
                    counted_size_bytes=external,
                    quota_scope="user",
                    is_counted=True,
                    status=STORAGE_READY,
                    revision=0,
                    metadata_json={"source": "terminal.workspace.status"},
                    created_at=now,
                    updated_at=now,
                )
                session.add(item)
            else:
                old = _safe_size(item.counted_size_bytes) if item.is_counted else 0
                item.logical_size_bytes = external
                item.physical_size_bytes = external
                item.counted_size_bytes = external
                item.is_counted = True
                item.status = STORAGE_READY
                item.updated_at = now
                item.revision = _safe_size(item.revision) + 1
            delta = external - old
            if delta:
                self._append_delta(
                    session,
                    item=item,
                    delta=delta,
                    reason="workspace.reconcile",
                    operation_key=f"object:{item.id}:revision:{item.revision}",
                    metadata={
                        "observed_bytes": observed,
                        "tracked_bytes": _safe_size(tracked),
                    },
                    now=now,
                )
            session.commit()
            used = self._used(session, user_id, workspace_id)
            quota = _workspace_quota(quota_bytes)
            deleted = (
                session.query(
                    func.coalesce(func.sum(StorageObject.counted_size_bytes), 0)
                )
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status == STORAGE_DELETED,
                    StorageObject.is_counted.is_(True),
                )
                .scalar()
            )
            count = (
                session.query(func.count(StorageObject.id))
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status != STORAGE_PURGED,
                    StorageObject.object_type != "reconcile",
                )
                .scalar()
            )
            return StorageQuotaModel(
                user_id=user_id,
                workspace_id=workspace_id,
                quota_bytes=quota,
                used_bytes=used,
                available_bytes=max(0, quota - used) if quota else 0,
                deleted_bytes=_safe_size(deleted),
                object_count=_safe_size(count),
                hard_limit=_hard_quota_enabled(),
            )

    def quota_status(
        self,
        *,
        user_id: str,
        workspace_id: str,
        quota_bytes: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> StorageQuotaModel:
        with _db_context(db) as session:
            used = self._used(session, user_id, workspace_id)
            quota = _workspace_quota(quota_bytes)
            deleted = (
                session.query(
                    func.coalesce(func.sum(StorageObject.counted_size_bytes), 0)
                )
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status == STORAGE_DELETED,
                    StorageObject.is_counted.is_(True),
                )
                .scalar()
            )
            count = (
                session.query(func.count(StorageObject.id))
                .filter(
                    StorageObject.user_id == user_id,
                    StorageObject.workspace_id == workspace_id,
                    StorageObject.status != STORAGE_PURGED,
                    StorageObject.object_type != "reconcile",
                )
                .scalar()
            )
            return StorageQuotaModel(
                user_id=user_id,
                workspace_id=workspace_id,
                quota_bytes=quota,
                used_bytes=used,
                available_bytes=max(0, quota - used) if quota else 0,
                deleted_bytes=_safe_size(deleted),
                object_count=_safe_size(count),
                hard_limit=_hard_quota_enabled(),
            )

    def delete_user_data(self, user_id: str, *, db: Optional[Session] = None) -> int:
        """Purge a user's ledger rows when the account is permanently removed."""
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            try:
                object_count = (
                    session.query(StorageObject.id)
                    .filter(StorageObject.user_id == user_id)
                    .count()
                )
                session.query(StorageLedgerEntry).filter(
                    StorageLedgerEntry.user_id == user_id
                ).delete(synchronize_session=False)
                session.query(StorageObject).filter(
                    StorageObject.user_id == user_id
                ).delete(synchronize_session=False)
                session.commit()
                return int(object_count)
            except OperationalError:
                # Account deletion can run during a rolling deployment before
                # the storage migration has reached every replica.
                session.rollback()
                return 0


StorageLedger = StorageLedgerTable()
