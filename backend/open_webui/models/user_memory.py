"""Per-user long-term memory stored in the OpenWebUI control plane.

Every read and write takes the owning ``user_id`` explicitly and filters by it.
There is intentionally no method that lists memories across accounts; admin
inspection goes through the same owner-scoped methods after the router has
checked ``ENABLE_ADMIN_CHAT_ACCESS``.
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from typing import Optional

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    inspect,
    or_,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from open_webui.internal.db import Base, get_db_context

log = logging.getLogger(__name__)

MAX_MEMORY_CHARS = 2000
MAX_SOURCE_CHARS = 4000
MAX_MEMORIES_PER_USER = 500
MAX_TURN_ATTEMPTS = 3
TURN_LEASE_SECONDS = 180
TURN_RETRY_BASE_SECONDS = 300

TURN_PENDING = "pending"
TURN_RUNNING = "running"
TURN_DONE = "done"
TURN_SKIPPED = "skipped"
TURN_FAILED = "failed"
TURN_INVALID = "invalid"


class UserMemory(Base):
    __tablename__ = "user_memory"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="auto")
    content = Column(Text, nullable=False)
    outcome = Column(String, nullable=True)
    triples = Column(JSON, nullable=True)
    source_question = Column(Text, nullable=True)
    source_answer = Column(Text, nullable=True)
    source_chat_id = Column(String, nullable=True)
    source_turn_id = Column(String, nullable=True)
    rating = Column(Integer, nullable=False, default=0)
    recall_count = Column(Integer, nullable=False, default=0)
    last_recalled_at = Column(BigInteger, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "source_turn_id", name="uq_user_memory_turn"),
        Index("ix_user_memory_user_rating", "user_id", "rating"),
        Index("ix_user_memory_source_chat", "source_chat_id"),
    )


class UserMemoryTurn(Base):
    """One completed turn waiting for (or finished with) its single extraction."""

    __tablename__ = "user_memory_turn"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    chat_id = Column(String, nullable=False)
    run_id = Column(String, nullable=True)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    status = Column(String, nullable=False, default=TURN_PENDING)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(BigInteger, nullable=False, default=0)
    lease_until = Column(BigInteger, nullable=False, default=0)
    error = Column(Text, nullable=True)
    memory_id = Column(String, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index("ix_user_memory_turn_due", "user_id", "status", "next_attempt_at"),
        Index("ix_user_memory_turn_chat", "chat_id"),
    )


class UserMemoryRecall(Base):
    """Audit row: which memories were injected into which prompt."""

    __tablename__ = "user_memory_recall"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    chat_id = Column(String, nullable=False)
    request_id = Column(String, nullable=True)
    memory_ids = Column(JSON, nullable=False)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (Index("ix_user_memory_recall_chat", "user_id", "chat_id"),)


class UserMemorySetting(Base):
    __tablename__ = "user_memory_setting"

    user_id = Column(String, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    updated_at = Column(BigInteger, nullable=False)


MEMORY_TABLES = ("user_memory", "user_memory_turn", "user_memory_recall", "user_memory_setting")


class UserMemoryModel(BaseModel):
    id: str
    user_id: str
    kind: str
    content: str
    outcome: Optional[str] = None
    triples: Optional[list] = None
    source_question: Optional[str] = None
    source_answer: Optional[str] = None
    source_chat_id: Optional[str] = None
    source_turn_id: Optional[str] = None
    rating: int = 0
    recall_count: int = 0
    last_recalled_at: Optional[int] = None
    created_at: int
    updated_at: int

    model_config = ConfigDict(from_attributes=True)


class UserMemoryTurnModel(BaseModel):
    id: str
    user_id: str
    chat_id: str
    run_id: Optional[str] = None
    question: str
    answer: str
    status: str
    attempts: int = 0
    next_attempt_at: int = 0
    error: Optional[str] = None
    memory_id: Optional[str] = None
    created_at: int
    updated_at: int

    model_config = ConfigDict(from_attributes=True)


class UserMemoryRecallModel(BaseModel):
    id: str
    user_id: str
    chat_id: str
    request_id: Optional[str] = None
    memory_ids: list[str]
    created_at: int

    model_config = ConfigDict(from_attributes=True)


def _now() -> int:
    return int(time.time())


def _clip(value: Optional[str], limit: int) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()
    return value if len(value) <= limit else value[:limit]


def turn_id_for(user_id: str, chat_id: str, request_id: str) -> str:
    digest = hashlib.sha256(f"{user_id}\0{chat_id}\0{request_id}".encode("utf-8")).hexdigest()
    return f"umt-{digest[:40]}"


class UserMemoriesTable:
    # ---------------------------------------------------------------- settings
    def is_enabled(self, user_id: str, db: Optional[Session] = None) -> bool:
        with get_db_context(db) as db:
            row = db.get(UserMemorySetting, str(user_id))
            return bool(row and row.enabled)

    def set_enabled(self, user_id: str, enabled: bool, db: Optional[Session] = None) -> bool:
        with get_db_context(db) as db:
            row = db.get(UserMemorySetting, str(user_id))
            if row is None:
                row = UserMemorySetting(user_id=str(user_id), enabled=bool(enabled), updated_at=_now())
                db.add(row)
            else:
                row.enabled = bool(enabled)
                row.updated_at = _now()
            db.commit()
            return bool(row.enabled)

    # ---------------------------------------------------------------- memories
    def list_memories(self, user_id: str, *, limit: int = MAX_MEMORIES_PER_USER,
                      db: Optional[Session] = None) -> list[UserMemoryModel]:
        with get_db_context(db) as db:
            rows = (
                db.query(UserMemory)
                .filter(UserMemory.user_id == str(user_id))
                .order_by(UserMemory.created_at.desc(), UserMemory.id)
                .limit(max(1, int(limit)))
                .all()
            )
            return [UserMemoryModel.model_validate(row) for row in rows]

    def get_memory(self, user_id: str, memory_id: str, db: Optional[Session] = None) -> Optional[UserMemoryModel]:
        with get_db_context(db) as db:
            row = db.query(UserMemory).filter_by(id=str(memory_id), user_id=str(user_id)).first()
            return UserMemoryModel.model_validate(row) if row else None

    def add_manual(self, user_id: str, content: str, db: Optional[Session] = None) -> Optional[UserMemoryModel]:
        content = _clip(content, MAX_MEMORY_CHARS) or ""
        if not content:
            return None
        now = _now()
        with get_db_context(db) as db:
            row = UserMemory(
                id=str(uuid.uuid4()), user_id=str(user_id), kind="manual", content=content,
                outcome=None, triples=[], rating=0, recall_count=0,
                created_at=now, updated_at=now,
            )
            db.add(row)
            db.commit()
            self._prune(db, str(user_id))
            return UserMemoryModel.model_validate(row)

    def add_extracted(
        self,
        user_id: str,
        *,
        turn: UserMemoryTurnModel,
        summary: str,
        outcome: str,
        triples: list[dict],
        db: Optional[Session] = None,
    ) -> Optional[UserMemoryModel]:
        """Insert one memory for one turn; a repeated turn returns the existing row."""
        if str(turn.user_id) != str(user_id):
            raise PermissionError("turn does not belong to this user")
        now = _now()
        with get_db_context(db) as db:
            existing = db.query(UserMemory).filter_by(user_id=str(user_id), source_turn_id=turn.id).first()
            if existing is not None:
                return UserMemoryModel.model_validate(existing)
            row = UserMemory(
                id=str(uuid.uuid4()), user_id=str(user_id), kind="auto",
                content=_clip(summary, MAX_MEMORY_CHARS) or "", outcome=outcome, triples=triples,
                source_question=_clip(turn.question, MAX_SOURCE_CHARS),
                source_answer=_clip(turn.answer, MAX_SOURCE_CHARS),
                source_chat_id=turn.chat_id, source_turn_id=turn.id,
                rating=0, recall_count=0, created_at=now, updated_at=now,
            )
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = db.query(UserMemory).filter_by(user_id=str(user_id), source_turn_id=turn.id).first()
                return UserMemoryModel.model_validate(existing) if existing else None
            self._prune(db, str(user_id))
            return UserMemoryModel.model_validate(row)

    def update_content(self, user_id: str, memory_id: str, content: str,
                       db: Optional[Session] = None) -> Optional[UserMemoryModel]:
        content = _clip(content, MAX_MEMORY_CHARS) or ""
        if not content:
            return None
        with get_db_context(db) as db:
            row = db.query(UserMemory).filter_by(id=str(memory_id), user_id=str(user_id)).first()
            if row is None:
                return None
            if row.content != content:
                row.content = content
                # Navigation triples were derived from the old summary.
                row.triples = []
            row.updated_at = _now()
            db.commit()
            return UserMemoryModel.model_validate(row)

    def rate(self, user_id: str, memory_id: str, rating: int,
             db: Optional[Session] = None) -> Optional[UserMemoryModel]:
        rating = 1 if rating > 0 else -1 if rating < 0 else 0
        with get_db_context(db) as db:
            row = db.query(UserMemory).filter_by(id=str(memory_id), user_id=str(user_id)).first()
            if row is None:
                return None
            row.rating = rating
            row.updated_at = _now()
            db.commit()
            return UserMemoryModel.model_validate(row)

    def delete(self, user_id: str, memory_id: str, db: Optional[Session] = None) -> bool:
        with get_db_context(db) as db:
            count = db.query(UserMemory).filter_by(id=str(memory_id), user_id=str(user_id)).delete(
                synchronize_session=False
            )
            db.commit()
            return count > 0

    def clear(self, user_id: str, db: Optional[Session] = None) -> int:
        """Remove every memory and pending extraction of this user."""
        with get_db_context(db) as db:
            count = db.query(UserMemory).filter_by(user_id=str(user_id)).delete(synchronize_session=False)
            db.query(UserMemoryTurn).filter_by(user_id=str(user_id)).delete(synchronize_session=False)
            db.query(UserMemoryRecall).filter_by(user_id=str(user_id)).delete(synchronize_session=False)
            db.commit()
            return count

    def recall_candidates(self, user_id: str, db: Optional[Session] = None) -> list[UserMemoryModel]:
        """Memories eligible for recall: this user's, not rated "not useful"."""
        with get_db_context(db) as db:
            rows = (
                db.query(UserMemory)
                .filter(UserMemory.user_id == str(user_id), UserMemory.rating >= 0)
                .order_by(UserMemory.updated_at.desc(), UserMemory.id)
                .limit(MAX_MEMORIES_PER_USER)
                .all()
            )
            return [UserMemoryModel.model_validate(row) for row in rows]

    def rejected_summaries(self, user_id: str, limit: int = 20, db: Optional[Session] = None) -> list[str]:
        with get_db_context(db) as db:
            rows = (
                db.query(UserMemory.content)
                .filter(UserMemory.user_id == str(user_id), UserMemory.rating < 0)
                .order_by(UserMemory.updated_at.desc())
                .limit(max(0, int(limit)))
                .all()
            )
            return [row.content for row in rows]

    def recent_summaries_for_chat(self, user_id: str, chat_id: str, limit: int = 3,
                                  db: Optional[Session] = None) -> list[str]:
        with get_db_context(db) as db:
            rows = (
                db.query(UserMemory.content)
                .filter(UserMemory.user_id == str(user_id), UserMemory.source_chat_id == str(chat_id))
                .order_by(UserMemory.created_at.desc())
                .limit(max(0, int(limit)))
                .all()
            )
            return [row.content for row in reversed(rows)]

    # ------------------------------------------------------------------ recall
    def recalled_ids_for_chat(self, user_id: str, chat_id: str, db: Optional[Session] = None) -> set[str]:
        with get_db_context(db) as db:
            rows = db.query(UserMemoryRecall.memory_ids).filter_by(
                user_id=str(user_id), chat_id=str(chat_id)
            ).all()
            found: set[str] = set()
            for row in rows:
                found.update(str(item) for item in (row.memory_ids or []))
            return found

    def record_recall(self, user_id: str, chat_id: str, memory_ids: list[str],
                      request_id: Optional[str] = None, db: Optional[Session] = None) -> None:
        if not memory_ids:
            return
        now = _now()
        with get_db_context(db) as db:
            db.add(UserMemoryRecall(
                id=str(uuid.uuid4()), user_id=str(user_id), chat_id=str(chat_id),
                request_id=request_id, memory_ids=list(memory_ids), created_at=now,
            ))
            db.execute(
                update(UserMemory)
                .where(UserMemory.user_id == str(user_id), UserMemory.id.in_(list(memory_ids)))
                .values(recall_count=UserMemory.recall_count + 1, last_recalled_at=now)
                .execution_options(synchronize_session=False)
            )
            db.commit()

    def recall_for_request(self, user_id: str, chat_id: str, request_id: str,
                           db: Optional[Session] = None) -> Optional[list[str]]:
        with get_db_context(db) as db:
            row = db.query(UserMemoryRecall.memory_ids).filter_by(
                user_id=str(user_id), chat_id=str(chat_id), request_id=str(request_id)
            ).first()
            return [str(item) for item in (row.memory_ids or [])] if row else None

    def list_recalls(self, user_id: str, chat_id: Optional[str] = None, limit: int = 50,
                     db: Optional[Session] = None) -> list[UserMemoryRecallModel]:
        with get_db_context(db) as db:
            query = db.query(UserMemoryRecall).filter(UserMemoryRecall.user_id == str(user_id))
            if chat_id:
                query = query.filter(UserMemoryRecall.chat_id == str(chat_id))
            rows = query.order_by(UserMemoryRecall.created_at.desc()).limit(max(1, int(limit))).all()
            return [UserMemoryRecallModel.model_validate(row) for row in rows]

    # ------------------------------------------------------------------- turns
    def enqueue_turn(self, user_id: str, chat_id: str, request_id: str, question: str, answer: str,
                     run_id: Optional[str] = None, db: Optional[Session] = None) -> Optional[UserMemoryTurnModel]:
        """Insert one pending turn; a replayed turn returns the existing row unchanged."""
        turn_id = turn_id_for(str(user_id), str(chat_id), str(request_id))
        now = _now()
        with get_db_context(db) as db:
            existing = db.get(UserMemoryTurn, turn_id)
            if existing is not None:
                return UserMemoryTurnModel.model_validate(existing)
            row = UserMemoryTurn(
                id=turn_id, user_id=str(user_id), chat_id=str(chat_id), run_id=run_id,
                question=_clip(question, MAX_SOURCE_CHARS) or "", answer=_clip(answer, MAX_SOURCE_CHARS) or "",
                status=TURN_PENDING, attempts=0, next_attempt_at=now, lease_until=0,
                created_at=now, updated_at=now,
            )
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = db.get(UserMemoryTurn, turn_id)
                return UserMemoryTurnModel.model_validate(existing) if existing else None
            return UserMemoryTurnModel.model_validate(row)

    def due_turn_ids(self, user_id: str, limit: int = 1, db: Optional[Session] = None) -> list[str]:
        now = _now()
        with get_db_context(db) as db:
            rows = (
                db.query(UserMemoryTurn.id)
                .filter(
                    UserMemoryTurn.user_id == str(user_id),
                    UserMemoryTurn.attempts < MAX_TURN_ATTEMPTS,
                    or_(
                        and_(UserMemoryTurn.status == TURN_PENDING, UserMemoryTurn.next_attempt_at <= now),
                        and_(UserMemoryTurn.status == TURN_RUNNING, UserMemoryTurn.lease_until < now),
                    ),
                )
                .order_by(UserMemoryTurn.created_at)
                .limit(max(1, int(limit)))
                .all()
            )
            return [row.id for row in rows]

    def claim_turn(self, turn_id: str, db: Optional[Session] = None) -> Optional[UserMemoryTurnModel]:
        """Atomically lease one due turn. Only one process can win the update."""
        now = _now()
        with get_db_context(db) as db:
            result = db.execute(
                update(UserMemoryTurn)
                .where(
                    UserMemoryTurn.id == str(turn_id),
                    UserMemoryTurn.attempts < MAX_TURN_ATTEMPTS,
                    or_(
                        and_(UserMemoryTurn.status == TURN_PENDING, UserMemoryTurn.next_attempt_at <= now),
                        and_(UserMemoryTurn.status == TURN_RUNNING, UserMemoryTurn.lease_until < now),
                    ),
                )
                .values(
                    status=TURN_RUNNING, lease_until=now + TURN_LEASE_SECONDS,
                    attempts=UserMemoryTurn.attempts + 1, updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            db.commit()
            if result.rowcount != 1:
                return None
            row = db.get(UserMemoryTurn, str(turn_id))
            if row is not None:
                db.refresh(row)
            return UserMemoryTurnModel.model_validate(row) if row else None

    def finish_turn(self, turn_id: str, status: str, *, memory_id: Optional[str] = None,
                    error: Optional[str] = None, db: Optional[Session] = None) -> None:
        with get_db_context(db) as db:
            row = db.get(UserMemoryTurn, str(turn_id))
            if row is None:
                return
            row.status = status
            row.memory_id = memory_id
            row.error = _clip(error, 500)
            row.lease_until = 0
            row.updated_at = _now()
            if status in {TURN_DONE, TURN_SKIPPED}:
                # The pair is no longer needed once its memory (if any) exists.
                row.question = ""
                row.answer = ""
            db.commit()

    def fail_turn(self, turn_id: str, error: str, db: Optional[Session] = None) -> None:
        """Keep a transient failure pending with backoff until attempts run out."""
        now = _now()
        with get_db_context(db) as db:
            row = db.get(UserMemoryTurn, str(turn_id))
            if row is None:
                return
            attempts = int(row.attempts or 0)
            row.error = _clip(error, 500)
            row.lease_until = 0
            row.updated_at = now
            if attempts >= MAX_TURN_ATTEMPTS:
                row.status = TURN_FAILED
            else:
                row.status = TURN_PENDING
                row.next_attempt_at = now + TURN_RETRY_BASE_SECONDS * (2 ** max(0, attempts - 1))
            db.commit()

    def get_turn(self, user_id: str, turn_id: str, db: Optional[Session] = None) -> Optional[UserMemoryTurnModel]:
        with get_db_context(db) as db:
            row = db.query(UserMemoryTurn).filter_by(id=str(turn_id), user_id=str(user_id)).first()
            return UserMemoryTurnModel.model_validate(row) if row else None

    def drop_pending_turns(self, user_id: str, db: Optional[Session] = None) -> int:
        """Opt-out: discard queued conversation text that was never extracted."""
        with get_db_context(db) as db:
            count = db.query(UserMemoryTurn).filter(
                UserMemoryTurn.user_id == str(user_id),
                UserMemoryTurn.status.in_([TURN_PENDING, TURN_RUNNING]),
            ).delete(synchronize_session=False)
            db.commit()
            return count

    def pending_count(self, user_id: str, db: Optional[Session] = None) -> int:
        with get_db_context(db) as db:
            return db.query(UserMemoryTurn).filter(
                UserMemoryTurn.user_id == str(user_id),
                UserMemoryTurn.status.in_([TURN_PENDING, TURN_RUNNING]),
            ).count()

    # ----------------------------------------------------------------- cascade
    def _prune(self, db: Session, user_id: str) -> None:
        """Keep at most MAX_MEMORIES_PER_USER; drop the oldest unrated first."""
        total = db.query(UserMemory).filter_by(user_id=user_id).count()
        excess = total - MAX_MEMORIES_PER_USER
        if excess <= 0:
            return
        victims = (
            db.query(UserMemory.id)
            .filter(UserMemory.user_id == user_id)
            .order_by((UserMemory.rating > 0).asc(), UserMemory.updated_at.asc())
            .limit(excess)
            .all()
        )
        ids = [row.id for row in victims]
        if ids:
            db.query(UserMemory).filter(UserMemory.user_id == user_id, UserMemory.id.in_(ids)).delete(
                synchronize_session=False
            )
            db.commit()


def _memory_tables_present(db: Session) -> bool:
    # Inspect through the session's own connection so no second pool
    # connection is needed while the caller holds row locks.
    try:
        from open_webui.internal.db import DATABASE_SCHEMA

        return inspect(db.connection()).has_table("user_memory", schema=DATABASE_SCHEMA or None)
    except Exception:
        return False


def delete_memories_for_chats(db: Session, chat_ids: list[str]) -> None:
    """Chat-deletion cascade, run inside the caller's transaction (no commit).

    Automatic memories derived from a deleted chat are removed, except ones the
    owner rated useful: those keep the summary but lose the source excerpt and
    link. Pending turns and recall rows for the chat are removed.
    """
    ids = [str(chat_id) for chat_id in chat_ids if chat_id]
    if not ids or not _memory_tables_present(db):
        return
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        db.query(UserMemory).filter(
            UserMemory.source_chat_id.in_(batch), UserMemory.rating <= 0
        ).delete(synchronize_session=False)
        db.execute(
            update(UserMemory)
            .where(UserMemory.source_chat_id.in_(batch))
            .values(source_chat_id=None, source_question=None, source_answer=None)
            .execution_options(synchronize_session=False)
        )
        db.query(UserMemoryTurn).filter(UserMemoryTurn.chat_id.in_(batch)).delete(synchronize_session=False)
        db.query(UserMemoryRecall).filter(UserMemoryRecall.chat_id.in_(batch)).delete(synchronize_session=False)


def delete_memories_for_user(db: Session, user_id: str) -> None:
    """User-deletion cascade, run inside the caller's transaction (no commit)."""
    if not user_id or not _memory_tables_present(db):
        return
    for table in (UserMemory, UserMemoryTurn, UserMemoryRecall, UserMemorySetting):
        db.query(table).filter(table.user_id == str(user_id)).delete(synchronize_session=False)


UserMemories = UserMemoriesTable()
