import copy
import time
import uuid
from contextlib import nullcontext
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    and_,
    BigInteger,
    Boolean,
    case,
    Column,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    or_,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only

from open_webui.env import AGENT_MAX_CONCURRENT_RUNS_PER_USER
from open_webui.internal.db import Base, get_db_context
from open_webui.models.projects import Project
from open_webui.utils.agent_workspace import conversation_workspace_path
from open_webui.utils.new_api_billing import (
    authoritative_new_api_cost,
    new_api_log_usage,
    new_api_billed_cost,
    stored_new_api_log,
)
from open_webui.utils.response import USAGE_COST_KEYS

ACTIVE_RUN_STATUSES = ("queued", "leased", "running", "cancelling")
TERMINAL_RUN_STATUSES = ("completed", "failed", "cancelled")

_METADATA_REQUEST_PURPOSES = frozenset({"session-title", "chat-tags"})


class AgentLeaseLost(RuntimeError):
    pass


class AgentRunNotFound(ValueError):
    """The durable run was removed before a late usage receipt arrived."""


class AgentRunConflict(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        run_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.run_id = run_id
        self.status = status


def _now_ms() -> int:
    return int(time.time() * 1000)


def _settled_usage_price(cost: object) -> Optional[Decimal]:
    """Return the balance deduction represented by one authoritative receipt."""

    if not authoritative_new_api_cost(cost):
        return None
    return new_api_billed_cost(cost)


def _decimal_text(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." not in rendered:
        return rendered
    return rendered.rstrip("0").rstrip(".") or "0"


def _settled_token_usage(
    items: list["AgentUsage"], *, require_complete: bool = True
) -> Optional[dict]:
    """Sum distinct confirmed receipts; optionally exclude requests still settling.

    Unknown counters on a confirmed receipt keep the total unavailable. Native
    mirrors and pending provider estimates never contribute to billed totals.
    """

    receipts: dict[str, tuple[tuple[bool, bool, bool], AgentUsage]] = {}
    for item in items:
        provider_usage = item.provider_usage if isinstance(item.provider_usage, dict) else {}
        cost = item.cost if isinstance(item.cost, dict) else {}
        pending = (
            provider_usage.get("new_api_billing_pending") is True
            or cost.get("new_api_billing_pending") is True
        )
        request_id = provider_usage.get("new_api_request_id") or cost.get("new_api_request_id")
        if not isinstance(request_id, str) or not request_id.strip():
            if require_complete and (pending or item.step_key.startswith("relay:")):
                return None
            # Native assistant events can mirror a relay without its request id.
            continue
        source = provider_usage.get("new_api_billing_source") or cost.get("new_api_billing_source")
        rank = (
            source == "new_api" and not pending,
            stored_new_api_log(provider_usage) is not None,
            item.total_tokens is not None,
        )
        previous = receipts.get(request_id)
        if previous is None or rank >= previous[0]:
            receipts[request_id] = (rank, item)
    if not receipts:
        return None

    buckets = {
        "uncachedInputTokens": "uncached_input_tokens",
        "cacheReadTokens": "cache_read_tokens",
        "cacheWriteTokens": "cache_write_tokens",
        "outputTokens": "output_tokens",
    }
    totals = dict.fromkeys(buckets, 0)
    reasoning_total = 0
    reasoning_complete = True
    counted = False
    for rank, item in receipts.values():
        if not rank[0]:
            if require_complete:
                return None
            continue
        if rank[1]:
            # The stored consume log is authoritative even if a native event
            # later enriched the same row with different provider counters.
            usage = new_api_log_usage(stored_new_api_log(item.provider_usage))
        elif rank[2]:
            usage = {field: getattr(item, field) for field in buckets.values()}
        else:
            # Historical cost-only receipts do not establish token counts.
            return None
        for key, field in buckets.items():
            value = usage.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                return None
            totals[key] += value
        reasoning = usage.get("reasoning_tokens")
        if (
            isinstance(reasoning, int)
            and not isinstance(reasoning, bool)
            and 0 <= reasoning <= usage["output_tokens"]
        ):
            reasoning_total += reasoning
        else:
            reasoning_complete = False
        counted = True
    # This is a displayed sum of disjoint buckets, never a billing estimate.
    if not counted:
        return None
    return {
        **totals,
        "totalTokens": sum(totals.values()),
        **({"reasoningTokens": reasoning_total} if reasoning_complete else {}),
    }


def _db_context(db: Optional[Session]):
    return nullcontext(db) if db is not None else get_db_context()


def _assert_run_lease(
    run: "AgentRun",
    *,
    lease_owner: Optional[str],
    lease_generation: Optional[int],
    now: Optional[int] = None,
) -> None:
    if lease_owner is None and lease_generation is None:
        return
    current_time = _now_ms() if now is None else now
    if (
        not lease_owner
        or lease_generation is None
        or run.lease_owner != lease_owner
        or int(run.lease_generation or 0) != int(lease_generation)
        or run.status not in ACTIVE_RUN_STATUSES
        or (run.lease_expires_at or 0) <= current_time
    ):
        raise AgentLeaseLost(f"Agent run lease was lost: {run.id}")


def _allocate_event_seq(
    session: Session,
    session_id: str,
    now: int,
) -> Optional[int]:
    row = session.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id)
        .values(
            last_event_seq=AgentSession.last_event_seq + 1,
            updated_at=now,
        )
        .returning(AgentSession.last_event_seq)
        .execution_options(synchronize_session=False)
    ).first()
    return int(row[0]) if row else None


def _begin_sqlite_write(session: Session) -> None:
    """Acquire SQLite's write lock before reads used by a write transaction."""
    if session.get_bind().dialect.name != "sqlite":
        return
    connection = session.connection()
    if not getattr(connection.connection, "in_transaction", False):
        connection.exec_driver_sql("BEGIN IMMEDIATE")


class AgentWorkspace(Base):
    __tablename__ = "agent_workspace"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False, unique=True, index=True)
    terminal_id = Column(String, nullable=True)
    policy_id = Column(String, nullable=False, default="default")
    status = Column(String, nullable=False, default="pending")
    project_id = Column(BigInteger, nullable=True)
    quota_bytes = Column(BigInteger, nullable=False)
    used_bytes = Column(BigInteger, nullable=False, default=0)
    cpu_limit = Column(String, nullable=False, default="4")
    memory_limit = Column(String, nullable=False, default="4GiB")
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class AgentSession(Base):
    __tablename__ = "agent_session"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False, index=True)
    chat_id = Column(
        String, ForeignKey("chat.id", ondelete="CASCADE"), nullable=True, index=True
    )
    harness_session_id = Column(String, nullable=False, index=True)
    workspace_id = Column(
        String, ForeignKey("agent_workspace.id", ondelete="SET NULL"), nullable=True
    )
    project_id = Column(BigInteger, nullable=True, index=True)
    model_id = Column(String, nullable=True)
    protocol = Column(String, nullable=False, default="openai-completions")
    status = Column(String, nullable=False, default="idle")
    current_run_id = Column(String, nullable=True)
    last_event_seq = Column(BigInteger, nullable=False, default=-1)
    context_state = Column(JSON, nullable=False, default=dict)
    context_version = Column(BigInteger, nullable=False, default=0)
    context_source_seq = Column(BigInteger, nullable=False, default=-1)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "chat_id", name="uq_agent_session_user_chat"),
        UniqueConstraint(
            "user_id",
            "harness_session_id",
            name="uq_agent_session_user_harness",
        ),
        Index("ix_agent_session_user_updated", "user_id", "updated_at"),
    )


class AgentRun(Base):
    __tablename__ = "agent_run"

    id = Column(String, primary_key=True)
    session_id = Column(
        String,
        ForeignKey("agent_session.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(String, nullable=False, index=True)
    chat_id = Column(String, nullable=True, index=True)
    harness_session_id = Column(String, nullable=False, index=True)
    message_id = Column(String, nullable=False, index=True)
    parent_run_id = Column(
        String, ForeignKey("agent_run.id", ondelete="SET NULL"), nullable=True
    )
    model_id = Column(String, nullable=False)
    protocol = Column(String, nullable=False)
    status = Column(String, nullable=False, default="queued")
    task_id = Column(String, nullable=False, unique=True, index=True)
    current_turn = Column(BigInteger, nullable=False, default=1)
    current_step = Column(BigInteger, nullable=False, default=0)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    lease_owner = Column(String, nullable=True)
    lease_generation = Column(BigInteger, nullable=False, default=0)
    lease_expires_at = Column(BigInteger, nullable=True)
    request_payload = Column(Text, nullable=False)
    config = Column(JSON, nullable=False, default=dict)
    error = Column(JSON, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    started_at = Column(BigInteger, nullable=True)
    updated_at = Column(BigInteger, nullable=False)
    finished_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "message_id", name="uq_agent_run_user_message"),
        Index("ix_agent_run_session_created", "session_id", "created_at"),
        Index("ix_agent_run_user_status", "user_id", "status"),
        Index("ix_agent_run_status_lease", "status", "lease_expires_at"),
    )


class AgentEvent(Base):
    __tablename__ = "agent_event"

    id = Column(String, primary_key=True)
    session_id = Column(
        String, ForeignKey("agent_session.id", ondelete="CASCADE"), nullable=False
    )
    run_id = Column(
        String, ForeignKey("agent_run.id", ondelete="CASCADE"), nullable=False
    )
    chat_id = Column(String, nullable=True)
    message_id = Column(String, nullable=True)
    seq = Column(BigInteger, nullable=False)
    version = Column(BigInteger, nullable=False, default=1)
    type = Column(String, nullable=False)
    turn = Column(BigInteger, nullable=True)
    step = Column(BigInteger, nullable=True)
    dedupe_key = Column(String, nullable=True)
    data = Column(JSON, nullable=False, default=dict)
    replay_state = Column(Text, nullable=True)
    source_event_seqs = Column(JSON, nullable=False, default=list)
    surface_op = Column(String, nullable=True)
    ignorable = Column(Boolean, nullable=False, default=False)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_agent_event_session_seq"),
        UniqueConstraint("run_id", "dedupe_key", name="uq_agent_event_run_dedupe"),
        Index("ix_agent_event_session_seq", "session_id", "seq"),
        Index("ix_agent_event_run_seq", "run_id", "seq"),
        Index("ix_agent_event_chat_created", "chat_id", "created_at"),
    )


class AgentProjection(Base):
    __tablename__ = "agent_projection"

    session_id = Column(
        String, ForeignKey("agent_session.id", ondelete="CASCADE"), primary_key=True
    )
    key = Column(String, primary_key=True)
    state = Column(JSON, nullable=False, default=dict)
    state_version = Column(BigInteger, nullable=False, default=1)
    event_seq = Column(BigInteger, nullable=False, default=-1)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (Index("ix_agent_projection_key_updated", "key", "updated_at"),)


class AgentUsage(Base):
    __tablename__ = "agent_usage"

    id = Column(String, primary_key=True)
    run_id = Column(
        String, ForeignKey("agent_run.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(String, nullable=False)
    provider = Column(String, nullable=False)
    provider_response_id = Column(String, nullable=True)
    step_key = Column(String, nullable=False)
    idempotency_key = Column(String, nullable=False)
    uncached_input_tokens = Column(BigInteger, nullable=False, default=0)
    cache_read_tokens = Column(BigInteger, nullable=False, default=0)
    cache_write_tokens = Column(BigInteger, nullable=False, default=0)
    output_tokens = Column(BigInteger, nullable=False, default=0)
    reasoning_tokens = Column(BigInteger, nullable=False, default=0)
    total_tokens = Column(BigInteger, nullable=True)
    provider_usage = Column(JSON, nullable=False, default=dict)
    cost = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "run_id", "idempotency_key", name="uq_agent_usage_run_idempotency"
        ),
        Index("ix_agent_usage_user_created", "user_id", "created_at"),
        Index("ix_agent_usage_provider_response", "provider", "provider_response_id"),
    )


class AgentJob(Base):
    __tablename__ = "agent_job"

    id = Column(String, primary_key=True)
    session_id = Column(
        String,
        ForeignKey("agent_session.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    run_id = Column(
        String,
        ForeignKey("agent_run.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(String, nullable=False, index=True)
    parent_job_id = Column(
        String, ForeignKey("agent_job.id", ondelete="SET NULL"), nullable=True
    )
    provider_job_id = Column(String, nullable=True)
    idempotency_key = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="tool")
    label = Column(Text, nullable=False)
    status = Column(String, nullable=False, default="running")
    turn = Column(BigInteger, nullable=True)
    step = Column(BigInteger, nullable=True)
    progress = Column(BigInteger, nullable=True)
    request = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=True)
    error = Column(JSON, nullable=True)
    resource_limits = Column(JSON, nullable=False, default=dict)
    started_at = Column(BigInteger, nullable=False)
    heartbeat_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    finished_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "run_id", "idempotency_key", name="uq_agent_job_run_idempotency"
        ),
        UniqueConstraint(
            "session_id",
            "provider_job_id",
            name="uq_agent_job_session_provider",
        ),
        Index("ix_agent_job_user_updated", "user_id", "updated_at"),
        Index("ix_agent_job_session_updated", "session_id", "updated_at"),
        Index("ix_agent_job_status_heartbeat", "status", "heartbeat_at"),
    )


class AgentWorkspaceModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    terminal_id: Optional[str] = None
    policy_id: str
    status: str
    project_id: Optional[int] = None
    quota_bytes: int
    used_bytes: int
    cpu_limit: str
    memory_limit: str
    data: dict = Field(default_factory=dict)
    created_at: int
    updated_at: int


class AgentSessionModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    chat_id: Optional[str] = None
    harness_session_id: str
    workspace_id: Optional[str] = None
    project_id: Optional[int] = None
    model_id: Optional[str] = None
    protocol: str
    status: str
    current_run_id: Optional[str] = None
    last_event_seq: int
    context_state: dict = Field(default_factory=dict)
    context_version: int
    context_source_seq: int
    created_at: int
    updated_at: int


class AgentRunModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    user_id: str
    chat_id: Optional[str] = None
    harness_session_id: str
    message_id: str
    parent_run_id: Optional[str] = None
    model_id: str
    protocol: str
    status: str
    task_id: str
    current_turn: int
    current_step: int
    cancel_requested: bool
    lease_owner: Optional[str] = None
    lease_generation: int
    lease_expires_at: Optional[int] = None
    config: dict = Field(default_factory=dict)
    error: Optional[dict | str] = None
    created_at: int
    started_at: Optional[int] = None
    updated_at: int
    finished_at: Optional[int] = None


class AgentEventModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    session_id: str
    run_id: str
    chat_id: Optional[str] = None
    message_id: Optional[str] = None
    seq: int
    version: int
    type: str
    turn: Optional[int] = None
    step: Optional[int] = None
    data: Any
    source_event_seqs: list[int] = Field(default_factory=list)
    surface_op: Optional[str] = None
    ignorable: bool = False
    created_at: int


class AgentUsageModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    user_id: str
    provider: str
    provider_response_id: Optional[str] = None
    step_key: str
    idempotency_key: str
    uncached_input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    reasoning_tokens: int
    total_tokens: Optional[int] = None
    provider_usage: dict = Field(default_factory=dict)
    cost: dict = Field(default_factory=dict)
    created_at: int


class AgentJobModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    run_id: str
    user_id: str
    parent_job_id: Optional[str] = None
    provider_job_id: Optional[str] = None
    idempotency_key: str
    kind: str
    label: str
    status: str
    turn: Optional[int] = None
    step: Optional[int] = None
    progress: Optional[int] = None
    request: dict = Field(default_factory=dict)
    result: Optional[dict | list | str] = None
    error: Optional[dict | str] = None
    resource_limits: dict = Field(default_factory=dict)
    started_at: int
    heartbeat_at: int
    updated_at: int
    finished_at: Optional[int] = None


def _event_model(event: AgentEvent) -> AgentEventModel:
    return AgentEventModel(
        event_id=event.id,
        session_id=event.session_id,
        run_id=event.run_id,
        chat_id=event.chat_id,
        message_id=event.message_id,
        seq=event.seq,
        version=event.version,
        type=event.type,
        turn=event.turn,
        step=event.step,
        data=event.data,
        source_event_seqs=event.source_event_seqs or [],
        surface_op=event.surface_op,
        ignorable=event.ignorable,
        created_at=event.created_at,
    )


class AgentsTable:
    @staticmethod
    def _assert_project_access(
        session: Session, *, user_id: str, project_id: Optional[int]
    ) -> Optional[Project]:
        """Validate a project binding before it enters durable runtime state.

        Project ids are user-facing integers, so checking ownership only in a
        router leaves direct runtime workers vulnerable to cross-user
        bindings. Keeping this check in the table makes every write path use
        the same tenant boundary.
        """
        if project_id is None:
            return None
        project = (
            session.query(Project)
            .filter(
                Project.id == project_id,
                Project.user_id == user_id,
                Project.deleted_at.is_(None),
            )
            .first()
        )
        if project is None:
            raise ValueError("WanglabAI project not found")
        return project

    @staticmethod
    def _project_context(project: Optional[Project]) -> dict:
        if project is None:
            return {}
        return {"project_id": int(project.id)}

    def get_or_create_workspace(
        self,
        *,
        workspace_id: str,
        user_id: str,
        terminal_id: Optional[str] = None,
        quota_bytes: int,
        cpu_limit: str,
        memory_limit: str,
        policy_id: str = "default",
        project_id: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> AgentWorkspaceModel:
        with _db_context(db) as session:

            def apply_workspace_values(workspace: AgentWorkspace, now: int) -> None:
                workspace.terminal_id = terminal_id or workspace.terminal_id
                workspace.policy_id = policy_id
                workspace.project_id = project_id or workspace.project_id
                workspace.quota_bytes = quota_bytes
                workspace.cpu_limit = cpu_limit
                workspace.memory_limit = memory_limit
                workspace.updated_at = now

            workspace = (
                session.query(AgentWorkspace)
                .filter(AgentWorkspace.user_id == user_id)
                .with_for_update()
                .first()
            )
            now = _now_ms()
            if workspace is None:
                workspace = AgentWorkspace(
                    id=workspace_id,
                    user_id=user_id,
                    terminal_id=terminal_id,
                    policy_id=policy_id,
                    status="ready",
                    project_id=project_id,
                    quota_bytes=quota_bytes,
                    used_bytes=0,
                    cpu_limit=cpu_limit,
                    memory_limit=memory_limit,
                    data={},
                    created_at=now,
                    updated_at=now,
                )
                session.add(workspace)
            else:
                apply_workspace_values(workspace, now)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                workspace = (
                    session.query(AgentWorkspace)
                    .filter(AgentWorkspace.user_id == user_id)
                    .with_for_update()
                    .one()
                )
                apply_workspace_values(workspace, _now_ms())
                session.commit()
            session.refresh(workspace)
            return AgentWorkspaceModel.model_validate(workspace)

    def get_workspace_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> Optional[AgentWorkspaceModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentWorkspace)
                .filter(AgentWorkspace.user_id == user_id)
                .first()
            )
            return AgentWorkspaceModel.model_validate(item) if item else None

    def update_workspace(
        self, user_id: str, *, db: Optional[Session] = None, **updates
    ) -> Optional[AgentWorkspaceModel]:
        allowed = {"terminal_id", "status", "project_id", "used_bytes", "data"}
        with _db_context(db) as session:
            item = (
                session.query(AgentWorkspace)
                .filter(AgentWorkspace.user_id == user_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            for key, value in updates.items():
                if key in allowed:
                    setattr(item, key, value)
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentWorkspaceModel.model_validate(item)

    def delete_user_data(self, user_id: str, db: Optional[Session] = None) -> bool:
        """Delete durable Agent state without relying on database cascades."""
        with _db_context(db) as session:
            run_ids = session.query(AgentRun.id).filter(AgentRun.user_id == user_id)
            session_ids = session.query(AgentSession.id).filter(
                AgentSession.user_id == user_id
            )
            session.query(AgentJob).filter(AgentJob.user_id == user_id).delete(
                synchronize_session=False
            )
            session.query(AgentUsage).filter(AgentUsage.user_id == user_id).delete(
                synchronize_session=False
            )
            session.query(AgentEvent).filter(AgentEvent.run_id.in_(run_ids)).delete(
                synchronize_session=False
            )
            session.query(AgentProjection).filter(
                AgentProjection.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
            session.query(AgentRun).filter(AgentRun.user_id == user_id).delete(
                synchronize_session=False
            )
            session.query(AgentSession).filter(AgentSession.user_id == user_id).delete(
                synchronize_session=False
            )
            session.query(AgentWorkspace).filter(
                AgentWorkspace.user_id == user_id
            ).delete(synchronize_session=False)
            session.commit()
            return True

    def get_or_create_session(
        self,
        *,
        user_id: str,
        chat_id: Optional[str],
        model_id: str,
        protocol: str,
        workspace_id: Optional[str],
        project_id: Optional[int] = None,
        harness_session_id: Optional[str] = None,
        harness_worker_url: Optional[str] = None,
        agent_preset: Optional[str] = None,
        agent_mode: Optional[str] = None,
        workspace_root: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> AgentSessionModel:
        with _db_context(db) as session:
            project = self._assert_project_access(
                session, user_id=user_id, project_id=project_id
            )
            resolved_harness_session_id = (
                harness_session_id or chat_id or f"api-{uuid.uuid4()}"
            )

            def apply_session_values(item: AgentSession, now: int) -> None:
                state = copy.deepcopy(item.context_state or {})
                changed = False
                if "workspace_root" not in state:
                    state["workspace_root"] = conversation_workspace_path(
                        item.project_id,
                        user_id,
                        item.chat_id or chat_id,
                        workspace_root=workspace_root,
                    )
                    changed = True
                item.workspace_id = workspace_id or item.workspace_id
                item.project_id = (
                    project_id if project_id is not None else item.project_id
                )
                item.model_id = model_id
                item.protocol = protocol
                item.updated_at = now
                if harness_worker_url:
                    harness = copy.deepcopy(state.get("harness") or {})
                    if not harness.get("worker_url"):
                        harness["worker_url"] = harness_worker_url
                        state["harness"] = harness
                        changed = True
                if project is not None:
                    project_context = self._project_context(project)
                    if state.get("project") != project_context:
                        state["project"] = project_context
                        changed = True
                if changed:
                    item.context_state = state
                    item.context_version += 1

            lookup = session.query(AgentSession).filter(AgentSession.user_id == user_id)
            lookup = (
                lookup.filter(AgentSession.chat_id == chat_id)
                if chat_id is not None
                else lookup.filter(
                    AgentSession.harness_session_id == resolved_harness_session_id
                )
            )
            item = lookup.with_for_update().first()
            now = _now_ms()
            if item is None:
                context_state = {"agent_preset": agent_preset} if agent_preset else {}
                context_state["workspace_root"] = conversation_workspace_path(
                    project_id, user_id, chat_id, workspace_root=workspace_root
                )
                if agent_mode and agent_mode != agent_preset:
                    context_state["agent_mode"] = agent_mode
                if harness_worker_url:
                    context_state["harness"] = {"worker_url": harness_worker_url}
                if project is not None:
                    context_state["project"] = self._project_context(project)
                item = AgentSession(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    chat_id=chat_id,
                    harness_session_id=resolved_harness_session_id,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    model_id=model_id,
                    protocol=protocol,
                    status="idle",
                    last_event_seq=-1,
                    context_state=context_state,
                    context_version=0,
                    context_source_seq=-1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(item)
            else:
                apply_session_values(item, now)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                lookup = session.query(AgentSession).filter(
                    AgentSession.user_id == user_id
                )
                lookup = (
                    lookup.filter(AgentSession.chat_id == chat_id)
                    if chat_id is not None
                    else lookup.filter(
                        AgentSession.harness_session_id == resolved_harness_session_id
                    )
                )
                item = lookup.with_for_update().one()
                apply_session_values(item, _now_ms())
                session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def bind_session_to_project(
        self,
        session_id: str,
        *,
        user_id: str,
        project_id: Optional[int],
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.id == session_id,
                    AgentSession.user_id == user_id,
                )
                .with_for_update()
                .first()
            )
            if item is None:
                # Do not silently turn a cross-tenant bind into a no-op. The
                # caller must be able to distinguish an owned missing session
                # from an attempted access to another user's durable state.
                existing = (
                    session.query(AgentSession.id)
                    .filter(AgentSession.id == session_id)
                    .first()
                )
                if existing is not None:
                    raise ValueError("WanglabAI session is not owned by this user")
                return None
            project = self._assert_project_access(
                session, user_id=user_id, project_id=project_id
            )
            state = copy.deepcopy(item.context_state or {})
            state.setdefault(
                "workspace_root",
                conversation_workspace_path(
                    item.project_id,
                    user_id,
                    item.chat_id or state.get("draft_route_id"),
                ),
            )
            item.project_id = project_id
            if project is None:
                state.pop("project", None)
            else:
                state["project"] = self._project_context(project)
            if state != (item.context_state or {}):
                item.context_state = state
                item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def bind_empty_chat_workspace(
        self,
        chat_id: str,
        *,
        user_id: str,
        project_id: Optional[int],
        folder_id: Optional[str] = None,
        harness_session_id: str,
        expected_harness_session_id: Optional[str] = None,
        workspace_root: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> AgentSessionModel:
        """Atomically rebind an empty chat and rotate its native DSH identity.

        An expected native id turns the update into a compare-and-swap across
        WebUI workers. Repeating the same committed target is idempotent;
        competing targets fail before changing the database binding.
        """

        # Imported locally to keep the model modules' existing dependency
        # direction: Chat already references AgentSession through its FK table.
        from open_webui.models.chats import Chat

        with _db_context(db) as session:
            _begin_sqlite_write(session)
            chat = (
                session.query(Chat)
                .filter(Chat.id == chat_id, Chat.user_id == user_id)
                .with_for_update()
                .first()
            )
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.chat_id == chat_id,
                    AgentSession.user_id == user_id,
                )
                .with_for_update()
                .first()
            )
            if chat is None or item is None:
                raise ValueError("WanglabAI chat session not found")
            current_harness_session_id = str(item.harness_session_id or "")
            if (
                expected_harness_session_id is not None
                and current_harness_session_id != expected_harness_session_id
            ):
                if (
                    current_harness_session_id == harness_session_id
                    and item.project_id == project_id
                    and chat.folder_id == folder_id
                    and (
                        workspace_root is None
                        or (item.context_state or {}).get("workspace_root")
                        == workspace_root
                    )
                ):
                    return AgentSessionModel.model_validate(item)
                raise AgentRunConflict(
                    "Workspace changed in another browser session",
                    code="workspace-changed",
                )
            if (
                session.query(AgentRun.id)
                .filter(AgentRun.chat_id == chat_id, AgentRun.user_id == user_id)
                .first()
                is not None
            ):
                raise AgentRunConflict(
                    "Workspace is locked after the first message",
                    code="workspace-locked",
                )

            project = self._assert_project_access(
                session, user_id=user_id, project_id=project_id
            )
            if project is not None and project.archived:
                raise ValueError("WanglabAI project is archived")

            chat.project_id = project_id
            chat.folder_id = folder_id
            chat.updated_at = int(time.time())
            item.project_id = project_id
            item.harness_session_id = harness_session_id
            item.current_run_id = None
            state = copy.deepcopy(item.context_state or {})
            state["workspace_root"] = conversation_workspace_path(
                project_id, user_id, chat_id, workspace_root=workspace_root
            )
            if project is None:
                state.pop("project", None)
            else:
                state["project"] = self._project_context(project)
            if folder_id is None:
                state.pop("workspace_folder_id", None)
            else:
                state["workspace_folder_id"] = folder_id
            if state != (item.context_state or {}):
                item.context_state = state
                item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def set_session_agent_preset(
        self,
        session_id: str,
        *,
        user_id: str,
        agent_preset: str,
        agent_mode: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Persist DSH's committed preset as a WangH session projection."""
        if not agent_preset:
            raise ValueError("DSH agent preset is required")
        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.id == session_id,
                    AgentSession.user_id == user_id,
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            state = copy.deepcopy(item.context_state or {})
            if agent_mode and agent_mode != agent_preset:
                state["agent_mode"] = agent_mode
            else:
                state.pop("agent_mode", None)
            if state.get("agent_preset") == agent_preset and state == (
                item.context_state or {}
            ):
                model = AgentSessionModel.model_validate(item)
                session.commit()
                return model
            state["agent_preset"] = agent_preset
            item.context_state = state
            item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def set_session_model(
        self,
        session_id: str,
        *,
        user_id: str,
        model_id: str,
        protocol: str,
        image_options: Optional[dict] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Persist the model route committed by the chat-scoped DSH UI.

        DSH owns reasoning selection. WangH stores the authorized route and
        the native image request options used by its image relay.
        """
        model_id = str(model_id or "").strip()
        protocol = str(protocol or "").strip()
        if not model_id:
            raise ValueError("WanglabAI model id is required")
        if not protocol:
            raise ValueError("WanglabAI model protocol is required")

        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.id == session_id,
                    AgentSession.user_id == user_id,
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return None

            state = copy.deepcopy(item.context_state or {})
            # Remove the pre-DSH local effort projection when an old session
            # is touched. New selections are never written here.
            state.pop("reasoning_effort", None)
            if image_options is not None:
                state["image_options"] = dict(image_options)
            elif item.model_id != model_id:
                state.pop("image_options", None)

            changed = (
                item.model_id != model_id
                or item.protocol != protocol
                or state != (item.context_state or {})
            )
            if not changed:
                model = AgentSessionModel.model_validate(item)
                session.commit()
                return model

            item.model_id = model_id
            item.protocol = protocol
            item.context_state = state
            item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def get_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        with _db_context(db) as session:
            query = session.query(AgentSession).filter(AgentSession.id == session_id)
            if user_id is not None:
                query = query.filter(AgentSession.user_id == user_id)
            item = query.first()
            return AgentSessionModel.model_validate(item) if item else None

    def get_session_by_chat(
        self, chat_id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[AgentSessionModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.chat_id == chat_id, AgentSession.user_id == user_id
                )
                .first()
            )
            return AgentSessionModel.model_validate(item) if item else None

    def get_session_by_harness_id(
        self,
        harness_session_id: str,
        user_id: str,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.harness_session_id == harness_session_id,
                    AgentSession.user_id == user_id,
                )
                .first()
            )
            return AgentSessionModel.model_validate(item) if item else None

    def get_draft_session_by_route_id(
        self,
        route_id: str,
        user_id: str,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Resolve the one unmaterialized session owned by a browser draft route.

        Legacy native cwd changes can leave the session id different from the
        browser route. Folder filing preserves the native identity/cwd; either
        binding must still resolve through the stable draft route.
        """

        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.user_id == user_id,
                    AgentSession.chat_id.is_(None),
                    or_(
                        AgentSession.harness_session_id == route_id,
                        AgentSession.context_state["draft_route_id"].as_string()
                        == route_id,
                    ),
                )
                .order_by(AgentSession.updated_at.desc())
                .first()
            )
            return AgentSessionModel.model_validate(item) if item else None

    def bind_draft_session_to_chat(
        self,
        harness_session_id: str,
        *,
        chat_id: str,
        user_id: str,
        project_id: Optional[int] = None,
        workspace_folder_selected: bool = False,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Attach one runtime-only draft session to its first durable chat row.

        Draft sessions are created with ``chat_id`` set to ``NULL`` so opening
        the blank DSH surface does not create an OpenWebUI sidebar row.  The
        first admitted prompt calls this method exactly once; subsequent
        prompts resolve through the normal chat binding.
        """
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.user_id == user_id,
                    AgentSession.harness_session_id == harness_session_id,
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            if item.chat_id is not None and str(item.chat_id) != str(chat_id):
                raise ValueError("WanglabAI draft session is already bound")
            existing = (
                session.query(AgentSession)
                .filter(
                    AgentSession.user_id == user_id,
                    AgentSession.chat_id == chat_id,
                    AgentSession.id != item.id,
                )
                .first()
            )
            if existing is not None:
                raise ValueError("WanglabAI chat session is already bound")
            item.chat_id = chat_id
            item.project_id = project_id
            state = copy.deepcopy(item.context_state or {})
            state.pop("draft_route_id", None)
            state.pop("workspace_folder_id", None)
            if workspace_folder_selected:
                state["workspace_folder_selected"] = True
            if state != (item.context_state or {}):
                item.context_state = state
                item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def bind_draft_session_to_project(
        self,
        harness_session_id: str,
        *,
        user_id: str,
        project_id: Optional[int],
        folder_id: Optional[str] = None,
        draft_route_id: str,
        next_harness_session_id: str,
        workspace_root: Optional[str] = None,
        workspace_folder_selected: bool = False,
        expected_context_version: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Bind an unmaterialized browser draft to an owned project.

        Workspace selection is runtime state until the first prompt.  Keeping
        this operation on the nullable-chat session avoids creating an empty
        OpenWebUI sidebar row merely because the user opened the drawer.
        """

        with _db_context(db) as session:
            _begin_sqlite_write(session)
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.user_id == user_id,
                    AgentSession.harness_session_id == harness_session_id,
                    AgentSession.chat_id.is_(None),
                )
                .with_for_update()
                .first()
            )
            if item is None:
                item = (
                    session.query(AgentSession)
                    .filter(
                        AgentSession.user_id == user_id,
                        AgentSession.chat_id.is_(None),
                        or_(
                            AgentSession.harness_session_id == draft_route_id,
                            AgentSession.context_state["draft_route_id"].as_string()
                            == draft_route_id,
                        ),
                    )
                    .order_by(AgentSession.updated_at.desc())
                    .with_for_update()
                    .first()
                )
                state = item.context_state if item is not None else None
                if item is not None:
                    if (
                        isinstance(state, dict)
                        and state.get("draft_route_id") == draft_route_id
                        and item.harness_session_id == next_harness_session_id
                        and item.project_id == project_id
                        and (
                            state.get("workspace_folder_id")
                            if isinstance(state, dict)
                            else None
                        )
                        == folder_id
                        and (
                            workspace_root is None
                            or state.get("workspace_root") == workspace_root
                        )
                    ):
                        return AgentSessionModel.model_validate(item)
                    raise AgentRunConflict(
                        "Workspace changed in another browser session",
                        code="workspace-changed",
                    )
            if item is None:
                return None
            if workspace_folder_selected:
                if (
                    session.query(AgentRun.id).filter(AgentRun.session_id == item.id).first()
                    is not None
                ):
                    raise AgentRunConflict("Workspace is locked after the first message", code="workspace-locked")
                if expected_context_version is not None and item.context_version != expected_context_version:
                    raise AgentRunConflict("Workspace changed in another browser session", code="workspace-changed")
            project = self._assert_project_access(
                session, user_id=user_id, project_id=project_id
            )
            if project is not None and project.archived:
                raise ValueError("WanglabAI project is archived")
            item.project_id = project_id
            state = copy.deepcopy(item.context_state or {})
            state["draft_route_id"] = draft_route_id
            if workspace_folder_selected:
                state["workspace_folder_selected"] = True
                if state.get("workspace_folder_id") != folder_id:
                    state.pop("workspace_imported_root", None)
            state["workspace_root"] = conversation_workspace_path(
                project_id, user_id, draft_route_id, workspace_root=workspace_root
            )
            if project is None:
                state.pop("project", None)
            else:
                state["project"] = self._project_context(project)
            if folder_id is None:
                state.pop("workspace_folder_id", None)
            else:
                state["workspace_folder_id"] = folder_id
            if state != (item.context_state or {}):
                item.context_state = state
                item.context_version += 1
            item.harness_session_id = next_harness_session_id
            item.current_run_id = None
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def delete_draft_session(
        self,
        harness_session_id: str,
        *,
        user_id: str,
        db: Optional[Session] = None,
    ) -> bool:
        """Remove one unmaterialized browser draft after a failed admission.

        A draft has no chat row and must never be used as a general-purpose
        session deletion primitive.  The ownership and ``chat_id IS NULL``
        predicates make this safe to call as compensation after a partial
        chat/session materialization.
        """
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.user_id == user_id,
                    AgentSession.harness_session_id == harness_session_id,
                    AgentSession.chat_id.is_(None),
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return False
            # An admitted run can still be waiting for upstream headers or
            # billing. Compensation must not remove its receipt owner.
            if (
                session.query(AgentRun.id)
                .filter(AgentRun.session_id == item.id)
                .first()
                is not None
            ):
                return False
            session.query(AgentProjection).filter(
                AgentProjection.session_id == item.id
            ).delete(synchronize_session=False)
            session.query(AgentJob).filter(AgentJob.session_id == item.id).delete(
                synchronize_session=False
            )
            session.query(AgentEvent).filter(AgentEvent.session_id == item.id).delete(
                synchronize_session=False
            )
            session.delete(item)
            session.commit()
            return True

    def rollback_draft_admission(
        self,
        run_id: str,
        *,
        user_id: str,
        chat_id: str,
        db: Optional[Session] = None,
    ) -> bool:
        """Remove one unqueued first prompt and restore its browser-only draft."""

        if not str(chat_id).startswith("draft-"):
            return False
        # Imported locally to preserve the existing model dependency direction.
        from open_webui.models.chat_messages import ChatMessage
        from open_webui.models.chats import Chat

        with _db_context(db) as session:
            _begin_sqlite_write(session)
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id, AgentRun.user_id == user_id)
                .with_for_update()
                .first()
            )
            if (
                run is None
                or run.chat_id != chat_id
                or run.status != "queued"
                or run.started_at is not None
            ):
                return False
            if (
                session.query(AgentUsage.id)
                .filter(AgentUsage.run_id == run.id)
                .first()
                is not None
            ):
                return False
            item = (
                session.query(AgentSession)
                .filter(
                    AgentSession.id == run.session_id,
                    AgentSession.user_id == user_id,
                    AgentSession.chat_id == chat_id,
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return False
            other_run = (
                session.query(AgentRun.id)
                .filter(AgentRun.session_id == item.id, AgentRun.id != run.id)
                .first()
            )
            if other_run is not None:
                return False

            session.query(AgentUsage).filter(AgentUsage.run_id == run.id).delete(
                synchronize_session=False
            )
            session.query(AgentJob).filter(AgentJob.run_id == run.id).delete(
                synchronize_session=False
            )
            session.query(AgentEvent).filter(AgentEvent.run_id == run.id).delete(
                synchronize_session=False
            )
            session.query(AgentProjection).filter(
                AgentProjection.session_id == item.id
            ).delete(synchronize_session=False)
            session.delete(run)
            item.chat_id = None
            item.current_run_id = None
            item.status = "idle"
            state = copy.deepcopy(item.context_state or {})
            state["draft_route_id"] = chat_id
            item.context_state = state
            item.context_version += 1
            item.updated_at = _now_ms()
            session.query(ChatMessage).filter(ChatMessage.chat_id == chat_id).delete(
                synchronize_session=False
            )
            session.query(Chat).filter(
                Chat.id == chat_id,
                Chat.user_id == user_id,
            ).delete(synchronize_session=False)
            session.commit()
            return True

    def delete_expired_draft_sessions(
        self,
        *,
        before_ms: int,
        limit: int = 128,
        db: Optional[Session] = None,
    ) -> int:
        """Reap browser-only DSH drafts that were never materialized.

        Only the browser-minted ``draft-`` route namespace is eligible. API
        sessions with a null chat binding are intentionally left untouched.
        Active runs are skipped rather than force-removed; a valid prompt
        materializes before a run can be queued.
        """
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            candidates = (
                session.query(AgentSession)
                .filter(
                    AgentSession.chat_id.is_(None),
                    or_(
                        AgentSession.harness_session_id.like("draft-%"),
                        AgentSession.context_state["draft_route_id"]
                        .as_string()
                        .like("draft-%"),
                    ),
                    AgentSession.updated_at < int(before_ms),
                )
                .order_by(AgentSession.updated_at.asc())
                .limit(max(1, int(limit)))
                .all()
            )
            removed = 0
            for item in candidates:
                has_run = (
                    session.query(AgentRun.id)
                    .filter(AgentRun.session_id == item.id)
                    .first()
                    is not None
                )
                if has_run:
                    continue
                session.query(AgentProjection).filter(
                    AgentProjection.session_id == item.id
                ).delete(synchronize_session=False)
                session.query(AgentJob).filter(AgentJob.session_id == item.id).delete(
                    synchronize_session=False
                )
                session.query(AgentEvent).filter(
                    AgentEvent.session_id == item.id
                ).delete(synchronize_session=False)
                session.delete(item)
                removed += 1
            if removed:
                session.commit()
            return removed

    def create_run(
        self,
        *,
        session_id: str,
        user_id: str,
        chat_id: Optional[str],
        message_id: str,
        model_id: str,
        protocol: str,
        request_payload: str,
        config: Optional[dict] = None,
        parent_run_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> tuple[AgentRunModel, bool]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            agent_session = (
                session.query(AgentSession)
                .filter(
                    AgentSession.id == session_id,
                    AgentSession.user_id == user_id,
                )
                .with_for_update()
                .one()
            )
            existing = (
                session.query(AgentRun)
                .filter(AgentRun.user_id == user_id, AgentRun.message_id == message_id)
                .with_for_update()
                .first()
            )
            if existing:
                if existing.status in (*ACTIVE_RUN_STATUSES, "completed"):
                    model = AgentRunModel.model_validate(existing)
                    session.commit()
                    return model, False
                conflict = AgentRunConflict(
                    f"Agent run for this message is already {existing.status}.",
                    code="agent_message_run_terminal",
                    run_id=existing.id,
                    status=existing.status,
                )
                session.rollback()
                raise conflict

            active = (
                session.query(AgentRun)
                .filter(
                    AgentRun.session_id == session_id,
                    AgentRun.status.in_(ACTIVE_RUN_STATUSES),
                )
                .with_for_update()
                .first()
            )
            if active:
                conflict = AgentRunConflict(
                    "This chat already has an active agent run.",
                    code="agent_session_run_active",
                    run_id=active.id,
                    status=active.status,
                )
                session.rollback()
                raise conflict

            now = _now_ms()
            run = AgentRun(
                id=str(uuid.uuid4()),
                session_id=session_id,
                user_id=user_id,
                chat_id=chat_id,
                harness_session_id=agent_session.harness_session_id,
                message_id=message_id,
                parent_run_id=parent_run_id,
                model_id=model_id,
                protocol=protocol,
                status="queued",
                task_id=f"agent:{uuid.uuid4()}",
                current_turn=1,
                current_step=0,
                cancel_requested=False,
                request_payload=request_payload,
                config=config or {},
                created_at=now,
                updated_at=now,
            )
            session.add(run)
            agent_session.current_run_id = run.id
            agent_session.status = "queued"
            agent_session.updated_at = now
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = (
                    session.query(AgentRun)
                    .filter(
                        AgentRun.user_id == user_id, AgentRun.message_id == message_id
                    )
                    .first()
                )
                if existing is None:
                    session.rollback()
                    raise
                if existing.status in (*ACTIVE_RUN_STATUSES, "completed"):
                    model = AgentRunModel.model_validate(existing)
                    session.commit()
                    return model, False
                conflict = AgentRunConflict(
                    f"Agent run for this message is already {existing.status}.",
                    code="agent_message_run_terminal",
                    run_id=existing.id,
                    status=existing.status,
                )
                session.rollback()
                raise conflict
            session.refresh(run)
            return AgentRunModel.model_validate(run), True

    def get_run(
        self,
        run_id: Optional[str] = None,
        *,
        task_id: Optional[str] = None,
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        with _db_context(db) as session:
            query = session.query(AgentRun)
            if run_id is not None:
                query = query.filter(AgentRun.id == run_id)
            elif task_id is not None:
                query = query.filter(AgentRun.task_id == task_id)
            else:
                return None
            if user_id is not None:
                query = query.filter(AgentRun.user_id == user_id)
            item = query.first()
            return AgentRunModel.model_validate(item) if item else None

    def get_run_by_message_id(
        self,
        message_id: str,
        *,
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        """Resolve a public response/message id to its owning Agent run.

        API protocol adapters expose ``AgentRun.message_id`` as the response
        identity.  Keeping this lookup in the model layer lets a later
        ``previous_response_id`` request recover the exact durable WangH/DSH
        session without exposing runs belonging to another user.
        """
        if not isinstance(message_id, str) or not message_id:
            return None
        with _db_context(db) as session:
            query = session.query(AgentRun).filter(AgentRun.message_id == message_id)
            if user_id is not None:
                query = query.filter(AgentRun.user_id == user_id)
            item = query.order_by(AgentRun.created_at.desc()).first()
            return AgentRunModel.model_validate(item) if item else None

    def get_encrypted_payload(
        self, run_id: str, db: Optional[Session] = None
    ) -> Optional[str]:
        with _db_context(db) as session:
            row = (
                session.query(AgentRun.request_payload)
                .filter(AgentRun.id == run_id)
                .first()
            )
            return row[0] if row else None

    def bind_harness_session(
        self,
        run_id: str,
        harness_session_id: str,
        *,
        publish_session: bool = True,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> AgentRunModel:
        if not harness_session_id:
            raise ValueError("Harness session id is required")
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                raise ValueError("Agent run not found")
            now = _now_ms()
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
                now=now,
            )
            agent_session = (
                session.query(AgentSession)
                .filter(AgentSession.id == run.session_id)
                .with_for_update()
                .one()
            )
            run.harness_session_id = harness_session_id
            config = dict(run.config or {})
            harness_plan = config.get("harness_session")
            if isinstance(harness_plan, dict) and harness_plan.get("mode") == "fork":
                config["harness_session"] = {
                    "mode": "continue",
                    "session_id": harness_session_id,
                }
                run.config = config
            run.updated_at = now
            if publish_session:
                agent_session.harness_session_id = harness_session_id
                agent_session.updated_at = now
            session.commit()
            session.refresh(run)
            return AgentRunModel.model_validate(run)

    def list_runs(
        self,
        user_id: str,
        *,
        chat_id: Optional[str] = None,
        limit: int = 50,
        db: Optional[Session] = None,
    ) -> list[AgentRunModel]:
        with _db_context(db) as session:
            query = session.query(AgentRun).filter(AgentRun.user_id == user_id)
            if chat_id:
                query = query.filter(AgentRun.chat_id == chat_id)
            rows = (
                query.order_by(AgentRun.created_at.desc())
                .limit(min(max(limit, 1), 200))
                .all()
            )
            return [AgentRunModel.model_validate(row) for row in rows]

    def has_run_for_chat(
        self, user_id: str, chat_id: str, db: Optional[Session] = None
    ) -> bool:
        with _db_context(db) as session:
            return (
                session.query(AgentRun.id)
                .filter(AgentRun.user_id == user_id, AgentRun.chat_id == chat_id)
                .first()
                is not None
            )

    def get_executing_run_for_user(
        self,
        user_id: str,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentRun)
                .filter(
                    AgentRun.user_id == user_id,
                    AgentRun.status.in_(("leased", "running", "cancelling")),
                )
                .order_by(AgentRun.updated_at.desc())
                .first()
            )
            return AgentRunModel.model_validate(item) if item else None

    def has_active_run_for_chat(
        self, chat_id: str, db: Optional[Session] = None
    ) -> bool:
        with _db_context(db) as session:
            return (
                session.query(AgentRun.id)
                .filter(
                    AgentRun.chat_id == chat_id,
                    AgentRun.status.in_(ACTIVE_RUN_STATUSES),
                )
                .first()
                is not None
            )

    def active_chat_ids(
        self, chat_ids: list[str], db: Optional[Session] = None
    ) -> set[str]:
        if not chat_ids:
            return set()
        with _db_context(db) as session:
            rows = (
                session.query(AgentRun.chat_id)
                .filter(
                    AgentRun.chat_id.in_(chat_ids),
                    AgentRun.status.in_(ACTIVE_RUN_STATUSES),
                )
                .distinct()
                .all()
            )
            return {str(row[0]) for row in rows}

    def claim_run(
        self,
        run_id: str,
        owner: str,
        lease_ms: int,
        max_attempts: int = 3,
        max_concurrent_runs: int = AGENT_MAX_CONCURRENT_RUNS_PER_USER,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            candidate = (
                session.query(AgentRun.user_id).filter(AgentRun.id == run_id).first()
            )
            if candidate is None:
                return None

            # The workspace is unique per user, so locking it serializes claims
            # across every chat and run owned by that user.
            workspace = (
                session.query(AgentWorkspace)
                .filter(AgentWorkspace.user_id == candidate[0])
                .with_for_update()
                .first()
            )
            if workspace is None:
                return None

            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            now = _now_ms()
            if (
                run is None
                or run.cancel_requested
                or run.status in TERMINAL_RUN_STATUSES
            ):
                return None
            if (
                run.lease_owner
                and run.lease_owner != owner
                and (run.lease_expires_at or 0) > now
            ):
                return None
            if (
                run.lease_owner == owner
                and run.status in ("leased", "running", "cancelling")
                and (run.lease_expires_at or 0) > now
            ):
                return AgentRunModel.model_validate(run)

            other_active_count = (
                session.query(func.count(AgentRun.id))
                .filter(
                    AgentRun.user_id == run.user_id,
                    AgentRun.id != run.id,
                    AgentRun.status.in_(("leased", "running", "cancelling")),
                    AgentRun.lease_expires_at.is_not(None),
                    AgentRun.lease_expires_at > now,
                )
                .scalar()
            )
            if int(other_active_count or 0) >= max(1, int(max_concurrent_runs)):
                return None

            config = dict(run.config or {})
            attempt_count = max(0, int(config.get("attempt_count") or 0))
            if attempt_count >= max(1, int(max_attempts)):
                run.status = "failed"
                run.error = {
                    "code": "agent_attempts_exhausted",
                    "message": "Agent recovery attempts were exhausted.",
                }
                run.finished_at = now
                run.lease_owner = None
                run.lease_expires_at = None
                run.updated_at = now
                agent_session = session.get(AgentSession, run.session_id)
                if agent_session and agent_session.current_run_id == run.id:
                    agent_session.status = "failed"
                    agent_session.current_run_id = None
                    agent_session.updated_at = now
                session.commit()
                return None

            config["attempt_count"] = attempt_count + 1
            run.config = config
            run.status = "leased"
            run.lease_owner = owner
            run.lease_generation = int(run.lease_generation or 0) + 1
            run.lease_expires_at = now + max(lease_ms, 5_000)
            run.updated_at = now
            session.commit()
            session.refresh(run)
            return AgentRunModel.model_validate(run)

    def mark_run_running(
        self,
        run_id: str,
        owner: str,
        lease_generation: int,
        lease_ms: int,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        with _db_context(db) as session:
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None or run.cancel_requested:
                return None
            now = _now_ms()
            try:
                _assert_run_lease(
                    run,
                    lease_owner=owner,
                    lease_generation=lease_generation,
                    now=now,
                )
            except AgentLeaseLost:
                return None
            run.status = "running"
            run.started_at = run.started_at or now
            run.lease_expires_at = now + max(lease_ms, 5_000)
            run.updated_at = now
            agent_session = session.get(AgentSession, run.session_id)
            if agent_session:
                agent_session.status = "running"
                agent_session.updated_at = now
            session.commit()
            session.refresh(run)
            return AgentRunModel.model_validate(run)

    def heartbeat_run(
        self,
        run_id: str,
        owner: str,
        lease_generation: int,
        lease_ms: int,
        db: Optional[Session] = None,
    ) -> bool:
        with _db_context(db) as session:
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                return False
            now = _now_ms()
            try:
                _assert_run_lease(
                    run,
                    lease_owner=owner,
                    lease_generation=lease_generation,
                    now=now,
                )
            except AgentLeaseLost:
                return False
            run.lease_expires_at = now + max(lease_ms, 5_000)
            run.updated_at = now
            session.commit()
            return True

    def expire_run_lease(
        self,
        run_id: str,
        owner: str,
        lease_generation: int,
        db: Optional[Session] = None,
    ) -> bool:
        """Make an owned run immediately eligible for normal recovery."""
        with _db_context(db) as session:
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if (
                run is None
                or run.status not in ACTIVE_RUN_STATUSES
                or run.lease_owner != owner
                or int(run.lease_generation or 0) != int(lease_generation)
            ):
                return False
            now = _now_ms()
            # Do not set the run to queued here. The recovery pass must still
            # reject replay when a non-idempotent tool call was interrupted.
            run.lease_expires_at = now - 1
            run.updated_at = now
            session.commit()
            return True

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        error: Optional[dict | str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        event_data: Optional[dict] = None,
        turn: Optional[int] = None,
        step: Optional[int] = None,
        finished_at: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        if status not in TERMINAL_RUN_STATUSES:
            raise ValueError(f"Invalid terminal run status: {status}")
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                return None
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
            )
            if run.status in TERMINAL_RUN_STATUSES:
                return AgentRunModel.model_validate(run)
            now = _now_ms()

            agent_session = (
                session.query(AgentSession)
                .filter(AgentSession.id == run.session_id)
                .with_for_update()
                .one()
            )
            dedupe_key = f"run:{status}"
            existing_event = (
                session.query(AgentEvent.id)
                .filter(
                    AgentEvent.run_id == run.id,
                    AgentEvent.dedupe_key == dedupe_key,
                )
                .first()
            )
            if existing_event is None:
                seq = _allocate_event_seq(session, run.session_id, now)
                if seq is None:
                    raise RuntimeError("Agent session disappeared while finishing run")
                session.add(
                    AgentEvent(
                        id=str(uuid.uuid4()),
                        session_id=run.session_id,
                        run_id=run.id,
                        chat_id=run.chat_id,
                        message_id=run.message_id,
                        seq=seq,
                        version=1,
                        type=f"run.{status}",
                        turn=turn if turn is not None else run.current_turn,
                        step=step if step is not None else run.current_step,
                        dedupe_key=dedupe_key,
                        data=event_data or ({"error": error} if error else {}),
                        replay_state=None,
                        source_event_seqs=[],
                        surface_op=None,
                        ignorable=False,
                        created_at=now,
                    )
                )
            run.status = status
            run.error = error
            run.lease_owner = None
            run.lease_expires_at = None
            # The native turn end is when the reply finished; this write can
            # follow it by the follow-up grace window and bookkeeping.
            run.finished_at = min(int(finished_at), now) if finished_at else now
            run.updated_at = now
            if agent_session and agent_session.current_run_id == run.id:
                agent_session.status = "idle" if status == "completed" else status
                agent_session.current_run_id = None
                agent_session.updated_at = now
            active_jobs = (
                session.query(AgentJob)
                .filter(
                    AgentJob.run_id == run.id,
                    AgentJob.provider_job_id.is_(None),
                    AgentJob.status.in_(("queued", "running", "cancelling")),
                )
                .with_for_update()
                .all()
            )
            job_status = "cancelled" if status == "cancelled" else "interrupted"
            job_error = error or {
                "code": "agent_run_finished",
                "message": f"Agent run finished with status {status}.",
            }
            for job in active_jobs:
                job.status = job_status
                job.error = job_error
                job.heartbeat_at = now
                job.updated_at = now
                job.finished_at = now
            session.commit()
            session.refresh(run)
            return AgentRunModel.model_validate(run)

    def request_cancel(
        self,
        *,
        run_id: Optional[str] = None,
        task_id: Optional[str] = None,
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentRunModel]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            query = session.query(AgentRun)
            query = (
                query.filter(AgentRun.id == run_id)
                if run_id
                else query.filter(AgentRun.task_id == task_id)
            )
            if user_id:
                query = query.filter(AgentRun.user_id == user_id)
            run = query.with_for_update().first()
            if run is None:
                return None
            now = _now_ms()
            run.cancel_requested = True
            if run.status == "queued":
                run.status = "cancelled"
                run.finished_at = now
            elif run.status in {"leased", "running"}:
                run.status = "cancelling"
            run.updated_at = now
            agent_session = (
                session.query(AgentSession)
                .filter(AgentSession.id == run.session_id)
                .with_for_update()
                .first()
            )
            if agent_session and run.status == "cancelled":
                agent_session.status = "cancelled"
                agent_session.current_run_id = None
                agent_session.updated_at = now
                existing_event = (
                    session.query(AgentEvent.id)
                    .filter(
                        AgentEvent.run_id == run.id,
                        AgentEvent.dedupe_key == "run:cancelled",
                    )
                    .first()
                )
                if existing_event is None:
                    seq = _allocate_event_seq(session, run.session_id, now)
                    if seq is None:
                        raise RuntimeError(
                            "Agent session disappeared while cancelling run"
                        )
                    session.add(
                        AgentEvent(
                            id=str(uuid.uuid4()),
                            session_id=run.session_id,
                            run_id=run.id,
                            chat_id=run.chat_id,
                            message_id=run.message_id,
                            seq=seq,
                            version=1,
                            type="run.cancelled",
                            turn=run.current_turn,
                            step=run.current_step,
                            dedupe_key="run:cancelled",
                            data={},
                            replay_state=None,
                            source_event_seqs=[],
                            surface_op=None,
                            ignorable=False,
                            created_at=now,
                        )
                    )
            active_jobs = (
                session.query(AgentJob)
                .filter(
                    AgentJob.run_id == run.id,
                    AgentJob.provider_job_id.is_(None),
                    AgentJob.status.in_(("queued", "running", "cancelling")),
                )
                .with_for_update()
                .all()
            )
            for job in active_jobs:
                job.status = "cancelled" if run.status == "cancelled" else "cancelling"
                job.error = {
                    "code": "agent_cancel_requested",
                    "message": "Cancellation was requested for the agent run.",
                }
                job.heartbeat_at = now
                job.updated_at = now
                if run.status == "cancelled":
                    job.finished_at = now
            session.commit()
            session.refresh(run)
            return AgentRunModel.model_validate(run)

    def recover_expired_runs(
        self,
        max_attempts: int = 3,
        *,
        cursor: Optional[str] = None,
        limit: int = 200,
        db: Optional[Session] = None,
    ) -> tuple[list[str], Optional[str], bool]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            now = _now_ms()
            page_size = min(max(int(limit), 1), 1000)
            candidates = session.query(AgentRun).filter(
                or_(
                    and_(
                        AgentRun.status == "queued",
                        AgentRun.cancel_requested.is_(False),
                    ),
                    and_(
                        AgentRun.status.in_(("leased", "running", "cancelling")),
                        AgentRun.lease_expires_at.is_not(None),
                        AgentRun.lease_expires_at < now,
                    ),
                )
            )
            if cursor:
                candidates = candidates.filter(AgentRun.id > cursor)
            page = (
                candidates.order_by(AgentRun.id.asc())
                .limit(page_size + 1)
                .with_for_update()
                .all()
            )
            has_more = len(page) > page_size
            rows = page[:page_size]
            next_cursor = rows[-1].id if has_more and rows else None
            requeued = []
            for run in rows:
                if run.status == "queued":
                    requeued.append(run.id)
                    continue
                run.lease_owner = None
                run.lease_expires_at = None
                run.updated_at = now
                agent_session = (
                    session.query(AgentSession)
                    .filter(AgentSession.id == run.session_id)
                    .with_for_update()
                    .one()
                )
                event_type = None
                event_data: dict[str, Any] = {}
                event_dedupe_key = None
                if run.cancel_requested:
                    run.status = "cancelled"
                    run.finished_at = now
                    active_jobs = (
                        session.query(AgentJob)
                        .filter(
                            AgentJob.run_id == run.id,
                            AgentJob.provider_job_id.is_(None),
                            AgentJob.status.in_(("queued", "running", "cancelling")),
                        )
                        .with_for_update()
                        .all()
                    )
                    for job in active_jobs:
                        job.status = "cancelled"
                        job.error = {
                            "code": "agent_run_cancelled",
                            "message": "The agent run was cancelled.",
                        }
                        job.heartbeat_at = now
                        job.updated_at = now
                        job.finished_at = now
                    event_type = "run.cancelled"
                    event_dedupe_key = "run:cancelled"
                else:
                    unfinished_jobs = (
                        session.query(AgentJob)
                        .filter(
                            AgentJob.run_id == run.id,
                            AgentJob.provider_job_id.is_(None),
                            AgentJob.status.in_(("queued", "running", "cancelling")),
                        )
                        .with_for_update()
                        .all()
                    )
                    unresolved_jobs = []
                    for job in unfinished_jobs:
                        call_id = str((job.request or {}).get("call_id") or "")
                        completed_event = (
                            session.query(AgentEvent)
                            .filter(
                                AgentEvent.run_id == run.id,
                                AgentEvent.dedupe_key
                                == f"{job.idempotency_key}:completed",
                            )
                            .first()
                            if job.idempotency_key
                            else None
                        )
                        if completed_event is None and call_id:
                            completed_event = (
                                session.query(AgentEvent)
                                .filter(
                                    AgentEvent.run_id == run.id,
                                    AgentEvent.dedupe_key
                                    == f"tool:{call_id}:completed",
                                )
                                .first()
                            )
                        if completed_event is None:
                            unresolved_jobs.append(job)
                            continue

                        completed_data = completed_event.data or {}
                        completed_error = completed_data.get("error")
                        job.status = "failed" if completed_error else "completed"
                        job.result = {
                            "output": completed_data.get("result"),
                            **(
                                {"files": completed_data.get("files")}
                                if isinstance(completed_data.get("files"), list)
                                else {}
                            ),
                            **(
                                {"embeds": completed_data.get("embeds")}
                                if isinstance(completed_data.get("embeds"), list)
                                else {}
                            ),
                        }
                        job.error = (
                            {"message": str(completed_error)}
                            if completed_error
                            else None
                        )
                        job.heartbeat_at = now
                        job.updated_at = now
                        job.finished_at = now
                    unfinished_jobs = unresolved_jobs
                    attempt_count = max(
                        0, int((run.config or {}).get("attempt_count") or 0)
                    )
                    if unfinished_jobs:
                        error = {
                            "code": "agent_tool_interrupted",
                            "message": (
                                "The worker lease expired during a tool call. "
                                "The run was stopped to avoid repeating side effects."
                            ),
                            "job_ids": [job.id for job in unfinished_jobs],
                        }
                        run.status = "failed"
                        run.error = error
                        run.finished_at = now
                        for job in unfinished_jobs:
                            job.status = "interrupted"
                            job.error = error
                            job.heartbeat_at = now
                            job.updated_at = now
                            job.finished_at = now
                        event_type = "run.interrupted"
                        event_data = {"error": error}
                        event_dedupe_key = "run:interrupted"
                    elif attempt_count >= max(1, int(max_attempts)):
                        error = {
                            "code": "agent_attempts_exhausted",
                            "message": "Agent recovery attempts were exhausted.",
                            "attempt_count": attempt_count,
                        }
                        run.status = "failed"
                        run.error = error
                        run.finished_at = now
                        event_type = "run.failed"
                        event_data = {"error": error}
                        event_dedupe_key = "run:failed"
                    else:
                        run.status = "queued"
                        requeued.append(run.id)
                        event_type = "run.recovered"
                        event_data = {"attempt_count": attempt_count}
                        event_dedupe_key = f"run:recovered:{attempt_count}"

                if run.status in TERMINAL_RUN_STATUSES:
                    if agent_session.current_run_id == run.id:
                        agent_session.status = run.status
                        agent_session.current_run_id = None
                        agent_session.updated_at = now
                elif agent_session.current_run_id == run.id:
                    agent_session.status = "queued"
                    agent_session.updated_at = now

                existing_event = (
                    session.query(AgentEvent.id)
                    .filter(
                        AgentEvent.run_id == run.id,
                        AgentEvent.dedupe_key == event_dedupe_key,
                    )
                    .first()
                    if event_dedupe_key
                    else None
                )
                if event_type and existing_event is None:
                    seq = _allocate_event_seq(
                        session,
                        run.session_id,
                        now,
                    )
                    if seq is None:
                        raise RuntimeError("Agent session disappeared during recovery")
                    session.add(
                        AgentEvent(
                            id=str(uuid.uuid4()),
                            session_id=run.session_id,
                            run_id=run.id,
                            chat_id=run.chat_id,
                            message_id=run.message_id,
                            seq=seq,
                            version=1,
                            type=event_type,
                            turn=run.current_turn,
                            step=run.current_step,
                            dedupe_key=event_dedupe_key,
                            data=event_data,
                            replay_state=None,
                            source_event_seqs=[],
                            surface_op=None,
                            ignorable=False,
                            created_at=now,
                        )
                    )
                    agent_session.updated_at = now
            session.commit()
            return list(dict.fromkeys(requeued)), next_cursor, has_more

    def append_event(
        self,
        run_id: str,
        event_type: str,
        data: Any,
        *,
        turn: Optional[int] = None,
        step: Optional[int] = None,
        dedupe_key: Optional[str] = None,
        replay_state: Optional[str] = None,
        source_event_seqs: Optional[list[int]] = None,
        surface_op: Optional[str] = None,
        ignorable: bool = False,
        created_at: Optional[int] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> AgentEventModel:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            now = _now_ms()
            event_created_at = now if created_at is None else max(0, int(created_at))
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                raise ValueError("Agent run not found")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
                now=now,
            )
            if dedupe_key:
                existing = (
                    session.query(AgentEvent)
                    .filter(
                        AgentEvent.run_id == run_id,
                        AgentEvent.dedupe_key == dedupe_key,
                    )
                    .first()
                )
                if existing:
                    model = _event_model(existing)
                    session.rollback()
                    return model

            seq = _allocate_event_seq(session, run.session_id, now)
            if seq is None:
                session.rollback()
                raise ValueError("Agent session not found")

            event = AgentEvent(
                id=str(uuid.uuid4()),
                session_id=run.session_id,
                run_id=run.id,
                chat_id=run.chat_id,
                message_id=run.message_id,
                seq=seq,
                version=1,
                type=event_type,
                turn=turn,
                step=step,
                dedupe_key=dedupe_key,
                data=data,
                replay_state=replay_state,
                source_event_seqs=source_event_seqs or [],
                surface_op=surface_op,
                ignorable=ignorable,
                created_at=event_created_at,
            )
            session.add(event)
            if turn is not None:
                run.current_turn = max(run.current_turn, turn)
            if step is not None:
                run.current_step = max(run.current_step, step)
            run.updated_at = now
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                if dedupe_key:
                    existing = (
                        session.query(AgentEvent)
                        .filter(
                            AgentEvent.run_id == run_id,
                            AgentEvent.dedupe_key == dedupe_key,
                        )
                        .first()
                    )
                    if existing:
                        return _event_model(existing)
                raise
            session.refresh(event)
            return _event_model(event)

    def list_events(
        self,
        session_id: str,
        *,
        user_id: str,
        after_seq: int = -1,
        limit: int = 200,
        db: Optional[Session] = None,
    ) -> tuple[list[AgentEventModel], bool]:
        with _db_context(db) as session:
            owner = (
                session.query(AgentSession.id)
                .filter(AgentSession.id == session_id, AgentSession.user_id == user_id)
                .first()
            )
            if owner is None:
                return [], False
            page_size = min(max(limit, 1), 500)
            rows = (
                session.query(AgentEvent)
                .filter(AgentEvent.session_id == session_id, AgentEvent.seq > after_seq)
                .order_by(AgentEvent.seq.asc())
                .limit(page_size + 1)
                .all()
            )
            return [_event_model(row) for row in rows[:page_size]], len(
                rows
            ) > page_size

    def get_event_by_dedupe_key(
        self,
        run_id: str,
        dedupe_key: str,
        *,
        user_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentEventModel]:
        with _db_context(db) as session:
            query = (
                session.query(AgentEvent)
                .join(AgentRun, AgentRun.id == AgentEvent.run_id)
                .filter(
                    AgentEvent.run_id == run_id,
                    AgentEvent.dedupe_key == dedupe_key,
                )
            )
            if user_id is not None:
                query = query.filter(AgentRun.user_id == user_id)
            event = query.first()
            return _event_model(event) if event else None

    def current_turn_has_ended(
        self,
        run_id: str,
        *,
        user_id: str,
        db: Optional[Session] = None,
    ) -> bool:
        """Check durable turn/end evidence without treating it as run completion."""
        with _db_context(db) as session:
            return session.query(AgentEvent.id).join(
                AgentRun, AgentRun.id == AgentEvent.run_id
            ).filter(
                AgentRun.id == run_id,
                AgentRun.user_id == user_id,
                AgentEvent.turn == AgentRun.current_turn,
                AgentEvent.type == "turn.completed",
            ).first() is not None

    def get_resume_cursor(
        self, run_id: str, db: Optional[Session] = None
    ) -> Optional[dict]:
        """Choose one recovery action from the latest durable execution event."""
        with _db_context(db) as session:
            event = (
                session.query(AgentEvent)
                .filter(
                    AgentEvent.run_id == run_id,
                    AgentEvent.type.in_(
                        (
                            "provider.started",
                            "provider.completed",
                            "provider.failed",
                            "assistant.completed",
                            "context.compaction.started",
                            "context.compaction.completed",
                            "context.compaction.failed",
                        )
                    ),
                )
                .order_by(AgentEvent.seq.desc())
                .first()
            )
            if event is None:
                return None

            data = event.data or {}
            purpose = str(data.get("purpose") or "")
            provider_call_id = str(data.get("provider_call_id") or "")
            if event.type == "provider.completed" and provider_call_id:
                started = (
                    session.query(AgentEvent)
                    .filter(
                        AgentEvent.run_id == run_id,
                        AgentEvent.dedupe_key == f"provider:{provider_call_id}:started",
                    )
                    .first()
                )
                if started:
                    purpose = str((started.data or {}).get("purpose") or "")

            base = {
                "type": event.type,
                "data": data,
                "turn": event.turn,
                "step": event.step,
                "seq": event.seq,
            }
            if (
                event.type
                in {
                    "provider.failed",
                    "context.compaction.started",
                    "context.compaction.completed",
                    "context.compaction.failed",
                }
                or purpose == "context-compaction"
            ):
                return {
                    **base,
                    "kind": "none",
                }

            if not event.replay_state:
                return {**base, "kind": "none"}
            if event.type == "provider.started":
                return {
                    **base,
                    "kind": "request",
                    "provider_call_id": provider_call_id,
                    "purpose": purpose or "chat",
                    "replay_state": event.replay_state,
                }
            return {
                **base,
                "kind": "response",
                "replay_state": event.replay_state,
            }

    def get_latest_replay_state(
        self, run_id: str, db: Optional[Session] = None
    ) -> Optional[dict]:
        cursor = self.get_resume_cursor(run_id, db=db)
        return cursor if cursor and cursor.get("kind") == "response" else None

    def get_pending_provider_request(
        self, run_id: str, db: Optional[Session] = None
    ) -> Optional[dict]:
        cursor = self.get_resume_cursor(run_id, db=db)
        return cursor if cursor and cursor.get("kind") == "request" else None

    def upsert_projection(
        self,
        *,
        session_id: str,
        key: str,
        state: dict,
        state_version: int,
        event_seq: int,
        db: Optional[Session] = None,
    ) -> bool:
        with _db_context(db) as session:
            item = (
                session.query(AgentProjection)
                .filter(
                    AgentProjection.session_id == session_id, AgentProjection.key == key
                )
                .with_for_update()
                .first()
            )
            if item and item.event_seq >= event_seq:
                return False
            now = _now_ms()
            if item is None:
                item = AgentProjection(
                    session_id=session_id,
                    key=key,
                    state=state,
                    state_version=state_version,
                    event_seq=event_seq,
                    updated_at=now,
                )
                session.add(item)
            else:
                item.state = state
                item.state_version = state_version
                item.event_seq = event_seq
                item.updated_at = now
            session.commit()
            return True

    def mark_workspace_imported(
        self, session_id: str, *, user_id: str, folder_id: str, root: str,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        """Record a completed file import without changing native history cwd."""
        from open_webui.models.chats import Chat
        from open_webui.utils.agent_workspace import normalize_workspace_root

        root = normalize_workspace_root(root)
        with _db_context(db) as session:
            item = session.query(AgentSession).filter_by(id=session_id, user_id=user_id).with_for_update().first()
            if item is None:
                return None
            current = session.query(Chat.folder_id).filter_by(id=item.chat_id, user_id=user_id).first()
            if current is None or current.folder_id != folder_id:
                return None
            state = dict(item.context_state or {})
            if state.get("workspace_imported_root") != root:
                state["workspace_imported_root"] = root
                item.context_state = state
                item.context_version += 1
                item.updated_at = _now_ms()
                session.commit()
                session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def update_context(
        self,
        session_id: str,
        *,
        state: dict,
        source_seq: int,
        expected_version: int,
        db: Optional[Session] = None,
    ) -> Optional[AgentSessionModel]:
        with _db_context(db) as session:
            item = (
                session.query(AgentSession)
                .filter(AgentSession.id == session_id)
                .with_for_update()
                .first()
            )
            if item is None or item.context_version != expected_version:
                return None
            item.context_state = state
            item.context_source_seq = source_seq
            item.context_version += 1
            item.updated_at = _now_ms()
            session.commit()
            session.refresh(item)
            return AgentSessionModel.model_validate(item)

    def commit_context_checkpoint(
        self,
        *,
        run_id: str,
        state: dict,
        expected_version: int,
        event_data: dict,
        replay_state: Optional[str] = None,
        source_event_seqs: Optional[list[int]] = None,
        dedupe_key: Optional[str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentEventModel]:
        """Atomically publish a context checkpoint and its current projection."""
        with _db_context(db) as session:
            now = _now_ms()
            run_lock = update(AgentRun).where(AgentRun.id == run_id)
            if lease_owner is not None or lease_generation is not None:
                if not lease_owner or lease_generation is None:
                    raise AgentLeaseLost(f"Agent run lease was lost: {run_id}")
                run_lock = run_lock.where(
                    AgentRun.lease_owner == lease_owner,
                    AgentRun.lease_generation == lease_generation,
                    AgentRun.status.in_(ACTIVE_RUN_STATUSES),
                    AgentRun.lease_expires_at.is_not(None),
                    AgentRun.lease_expires_at > now,
                )
            locked = session.execute(
                run_lock.values(updated_at=AgentRun.updated_at)
                .returning(AgentRun.session_id)
                .execution_options(synchronize_session=False)
            ).first()
            if locked is None:
                if lease_owner is not None or lease_generation is not None:
                    raise AgentLeaseLost(f"Agent run lease was lost: {run_id}")
                return None
            run = session.query(AgentRun).filter(AgentRun.id == run_id).one()
            if dedupe_key:
                existing = (
                    session.query(AgentEvent)
                    .filter(
                        AgentEvent.run_id == run_id,
                        AgentEvent.dedupe_key == dedupe_key,
                    )
                    .first()
                )
                if existing:
                    model = _event_model(existing)
                    session.rollback()
                    return model

            allocation = session.execute(
                update(AgentSession)
                .where(
                    AgentSession.id == run.session_id,
                    AgentSession.context_version == expected_version,
                )
                .values(
                    context_state=state,
                    context_source_seq=AgentSession.last_event_seq + 1,
                    context_version=AgentSession.context_version + 1,
                    last_event_seq=AgentSession.last_event_seq + 1,
                    updated_at=now,
                )
                .returning(
                    AgentSession.id,
                    AgentSession.last_event_seq,
                    AgentSession.context_version,
                )
                .execution_options(synchronize_session=False)
            ).first()
            if allocation is None:
                session.rollback()
                return None
            session_id, seq, next_version = (
                str(allocation[0]),
                int(allocation[1]),
                int(allocation[2]),
            )

            event = AgentEvent(
                id=str(uuid.uuid4()),
                session_id=session_id,
                run_id=run.id,
                chat_id=run.chat_id,
                message_id=run.message_id,
                seq=seq,
                version=1,
                type="context.compaction.completed",
                turn=run.current_turn,
                step=run.current_step,
                dedupe_key=dedupe_key,
                data=event_data,
                replay_state=replay_state,
                source_event_seqs=source_event_seqs or [],
                surface_op="replace",
                ignorable=False,
                created_at=now,
            )
            session.add(event)

            run.updated_at = now

            projection = (
                session.query(AgentProjection)
                .filter(
                    AgentProjection.session_id == session_id,
                    AgentProjection.key == "context",
                )
                .with_for_update()
                .first()
            )
            if projection is None:
                projection = AgentProjection(
                    session_id=session_id,
                    key="context",
                    state=state,
                    state_version=next_version,
                    event_seq=seq,
                    updated_at=now,
                )
                session.add(projection)
            else:
                projection.state = state
                projection.state_version = next_version
                projection.event_seq = seq
                projection.updated_at = now

            session.commit()
            session.refresh(event)
            return _event_model(event)

    def commit_provider_completion(
        self,
        *,
        run_id: str,
        user_id: str,
        provider: str,
        provider_call_id: str,
        turn: int,
        step: int,
        usage: dict,
        idempotency_key: str,
        replay_state: Optional[str] = None,
        provider_response_id: Optional[str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> tuple[AgentEventModel, AgentUsageModel]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            now = _now_ms()
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None or run.user_id != user_id:
                raise ValueError("Agent run not found")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
                now=now,
            )

            event_dedupe_key = f"provider:{provider_call_id}:completed"
            event = (
                session.query(AgentEvent)
                .filter(
                    AgentEvent.run_id == run.id,
                    AgentEvent.dedupe_key == event_dedupe_key,
                )
                .first()
            )
            if event is None:
                seq = _allocate_event_seq(session, run.session_id, now)
                if seq is None:
                    raise ValueError("Agent session not found")
                event = AgentEvent(
                    id=str(uuid.uuid4()),
                    session_id=run.session_id,
                    run_id=run.id,
                    chat_id=run.chat_id,
                    message_id=run.message_id,
                    seq=seq,
                    version=1,
                    type="provider.completed",
                    turn=turn,
                    step=step,
                    dedupe_key=event_dedupe_key,
                    data={
                        "provider_call_id": provider_call_id,
                        "usage": usage,
                        **(
                            {"provider_response_id": provider_response_id}
                            if provider_response_id
                            else {}
                        ),
                    },
                    replay_state=replay_state,
                    source_event_seqs=[],
                    surface_op=None,
                    ignorable=False,
                    created_at=now,
                )
                session.add(event)

            usage_row = (
                session.query(AgentUsage)
                .filter(
                    AgentUsage.run_id == run.id,
                    AgentUsage.idempotency_key == idempotency_key,
                )
                .first()
            )
            if usage_row is None:
                usage_row = AgentUsage(
                    id=str(uuid.uuid4()),
                    run_id=run.id,
                    user_id=user_id,
                    provider=provider,
                    provider_response_id=provider_response_id,
                    step_key=f"{turn}:{step}",
                    idempotency_key=idempotency_key,
                    uncached_input_tokens=int(usage.get("uncached_input_tokens") or 0),
                    cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
                    cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                    reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
                    total_tokens=(
                        int(usage["total_tokens"])
                        if usage.get("total_tokens") is not None
                        else None
                    ),
                    provider_usage=(
                        dict(usage.get("provider_usage"))
                        if isinstance(usage.get("provider_usage"), dict)
                        else {}
                    ),
                    cost={},
                    created_at=now,
                )
                session.add(usage_row)

            run.current_turn = max(run.current_turn, turn)
            run.current_step = max(run.current_step, step)
            run.updated_at = now
            session.commit()
            session.refresh(event)
            session.refresh(usage_row)
            return _event_model(event), AgentUsageModel.model_validate(usage_row)

    def commit_tool_completion(
        self,
        *,
        run_id: str,
        job_id: str,
        call_id: str,
        name: str,
        turn: int,
        step: int,
        result: Any,
        job_result: dict,
        error: Optional[str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> tuple[AgentEventModel, AgentJobModel]:
        """Atomically persist a tool result and close its durable job."""
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            now = _now_ms()
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                raise ValueError("Agent run not found")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
                now=now,
            )

            job = (
                session.query(AgentJob)
                .filter(AgentJob.id == job_id, AgentJob.run_id == run_id)
                .with_for_update()
                .first()
            )
            if job is None:
                raise ValueError("Agent job not found")

            operation_key = job.idempotency_key or f"tool:{call_id}"
            event_dedupe_key = f"{operation_key}:completed"
            event = (
                session.query(AgentEvent)
                .filter(
                    AgentEvent.run_id == run_id,
                    AgentEvent.dedupe_key == event_dedupe_key,
                )
                .first()
            )
            if event is None:
                seq = _allocate_event_seq(session, run.session_id, now)
                if seq is None:
                    raise ValueError("Agent session not found")
                called_event = (
                    session.query(AgentEvent.seq)
                    .filter(
                        AgentEvent.run_id == run_id,
                        AgentEvent.dedupe_key == f"{operation_key}:called",
                    )
                    .first()
                )
                event = AgentEvent(
                    id=str(uuid.uuid4()),
                    session_id=run.session_id,
                    run_id=run.id,
                    chat_id=run.chat_id,
                    message_id=run.message_id,
                    seq=seq,
                    version=1,
                    type="tool.completed",
                    turn=turn,
                    step=step,
                    dedupe_key=event_dedupe_key,
                    data={
                        "call_id": call_id,
                        "name": name,
                        "idempotency_key": operation_key,
                        "call_index": int((job.request or {}).get("call_index") or 0),
                        "result": result,
                        **(
                            {"files": job_result.get("files")}
                            if isinstance(job_result.get("files"), list)
                            else {}
                        ),
                        **(
                            {"embeds": job_result.get("embeds")}
                            if isinstance(job_result.get("embeds"), list)
                            else {}
                        ),
                        **({"error": error} if error else {}),
                    },
                    replay_state=None,
                    source_event_seqs=[int(called_event[0])] if called_event else [],
                    surface_op="append",
                    ignorable=False,
                    created_at=now,
                )
                session.add(event)

            if job.finished_at is None:
                job.status = "failed" if error else "completed"
                job.result = job_result
                job.error = {"message": error} if error else None
                job.heartbeat_at = now
                job.updated_at = now
                job.finished_at = now
            run.current_turn = max(run.current_turn, turn)
            run.current_step = max(run.current_step, step)
            run.updated_at = now
            session.commit()
            session.refresh(event)
            session.refresh(job)
            return _event_model(event), AgentJobModel.model_validate(job)

    def record_usage(
        self,
        *,
        run_id: str,
        user_id: str,
        provider: str,
        step_key: str,
        idempotency_key: str,
        usage: dict,
        provider_response_id: Optional[str] = None,
        provider_usage: Optional[dict] = None,
        cost: Optional[dict] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> tuple[AgentUsageModel, bool]:
        with _db_context(db) as session:

            def merge_existing(existing: AgentUsage) -> AgentUsageModel:
                changed = False
                incoming_provider_usage = provider_usage or {}
                incoming_cost = cost or {}
                incoming_settled = bool(authoritative_new_api_cost(incoming_cost))
                already_settled = bool(authoritative_new_api_cost(existing.cost or {}))
                token_fields = (
                    "uncached_input_tokens",
                    "cache_read_tokens",
                    "cache_write_tokens",
                    "output_tokens",
                    "reasoning_tokens",
                )
                for field in token_fields:
                    incoming = max(0, int(usage.get(field) or 0))
                    current = max(0, int(getattr(existing, field) or 0))
                    if (incoming_settled and incoming != current) or (
                        not already_settled and not incoming_settled and incoming > current
                    ):
                        setattr(existing, field, incoming)
                        changed = True

                if incoming_settled:
                    incoming_total = usage.get("total_tokens")
                    incoming_total = max(0, int(incoming_total)) if incoming_total is not None else None
                    if existing.total_tokens != incoming_total:
                        existing.total_tokens = incoming_total
                        changed = True
                elif not already_settled and usage.get("total_tokens") is not None:
                    incoming_total = max(0, int(usage["total_tokens"]))
                    if existing.total_tokens is None or incoming_total > int(
                        existing.total_tokens
                    ):
                        existing.total_tokens = incoming_total
                        changed = True

                merged_provider_usage = (
                    {**incoming_provider_usage, **(existing.provider_usage or {})}
                    if already_settled and not incoming_settled
                    else {**(existing.provider_usage or {}), **incoming_provider_usage}
                )
                # A late authoritative New API receipt supersedes the
                # provisional marker written when the response arrived before
                # the consume log.  Do not leave stale ``pending`` metadata in
                # the durable receipt after a successful reconciliation.
                if already_settled or incoming_provider_usage.get(
                    "new_api_billing_source"
                ) == "new_api" and not incoming_provider_usage.get(
                    "new_api_billing_pending"
                ):
                    merged_provider_usage.pop("new_api_billing_pending", None)
                if merged_provider_usage != (existing.provider_usage or {}):
                    existing.provider_usage = merged_provider_usage
                    changed = True

                if provider_response_id and not existing.provider_response_id:
                    existing.provider_response_id = provider_response_id
                    changed = True

                # Replayed receipts may enrich counters, but the first settled
                # monetary record must keep matching the immutable credit log.
                merged_cost = (
                    {**incoming_cost, **existing.cost}
                    if already_settled else {**(existing.cost or {}), **incoming_cost}
                )
                if already_settled and "new_api_billing_multiplier" not in existing.cost:
                    merged_cost.pop("new_api_billing_multiplier", None)
                if incoming_cost.get(
                    "new_api_billing_source"
                ) == "new_api" and not incoming_cost.get("new_api_billing_pending"):
                    merged_cost.pop("new_api_billing_pending", None)
                if merged_cost != (existing.cost or {}):
                    existing.cost = merged_cost
                    changed = True

                if (
                    step_key
                    and step_key != existing.step_key
                    and (
                        existing.step_key.startswith("relay:")
                        or not step_key.startswith("relay:")
                    )
                ):
                    existing.step_key = step_key
                    changed = True

                if changed:
                    session.commit()
                    session.refresh(existing)
                return AgentUsageModel.model_validate(existing)

            _begin_sqlite_write(session)
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None:
                raise AgentRunNotFound("Agent run not found")
            if run.user_id != user_id:
                raise ValueError("Agent run not found")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
            )
            request_id = (provider_usage or {}).get("new_api_request_id")
            identities = [AgentUsage.idempotency_key == idempotency_key]
            if request_id:
                identities.append(AgentUsage.provider_usage["new_api_request_id"].as_string() == request_id)
            existing = (
                session.query(AgentUsage)
                .filter(
                    AgentUsage.run_id == run_id,
                    or_(*identities),
                )
                .first()
            )
            if existing:
                return merge_existing(existing), False
            row = AgentUsage(
                id=str(uuid.uuid4()),
                run_id=run_id,
                user_id=user_id,
                provider=provider,
                provider_response_id=provider_response_id,
                step_key=step_key,
                idempotency_key=idempotency_key,
                uncached_input_tokens=int(usage.get("uncached_input_tokens") or 0),
                cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
                cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
                total_tokens=(
                    int(usage["total_tokens"])
                    if usage.get("total_tokens") is not None
                    else None
                ),
                provider_usage=provider_usage or {},
                cost=cost or {},
                created_at=_now_ms(),
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = (
                    session.query(AgentUsage)
                    .filter(
                        AgentUsage.run_id == run_id,
                        AgentUsage.idempotency_key == idempotency_key,
                    )
                    .one()
                )
                return merge_existing(existing), False
            session.refresh(row)
            return AgentUsageModel.model_validate(row), True

    def list_pending_new_api_usage(
        self,
        *,
        limit: int = 100,
        before_ms: Optional[int] = None,
        after: Optional[tuple[int, str]] = None,
        db: Optional[Session] = None,
    ) -> list[tuple[AgentUsageModel, AgentRunModel]]:
        """Page pending receipts so an unavailable old log cannot starve new charges."""
        page_size = min(max(int(limit), 1), 1000)
        with _db_context(db) as session:
            query = (
                session.query(AgentUsage, AgentRun)
                .join(AgentRun, AgentRun.id == AgentUsage.run_id)
                .filter(
                    or_(
                        AgentUsage.provider_usage["new_api_billing_pending"].as_boolean().is_(True),
                        AgentUsage.cost["new_api_billing_pending"].as_boolean().is_(True),
                    )
                )
                .filter(func.coalesce(
                    func.nullif(AgentUsage.provider_usage["new_api_request_id"].as_string(), ""),
                    func.nullif(AgentUsage.cost["new_api_request_id"].as_string(), ""),
                    func.nullif(AgentUsage.provider_response_id, ""),
                ).isnot(None))
                .order_by(AgentUsage.created_at.asc(), AgentUsage.id.asc())
            )
            if before_ms is not None:
                query = query.filter(AgentUsage.created_at <= int(before_ms))
            if after is not None:
                query = query.filter(or_(
                    AgentUsage.created_at > after[0],
                    and_(AgentUsage.created_at == after[0], AgentUsage.id > after[1]),
                ))
            # A malformed/legacy marker without a request id must not starve
            # valid receipts later in the ordered page.
            rows = query.limit(min(page_size * 4, 4000)).all()
            pending: list[tuple[AgentUsageModel, AgentRunModel]] = []
            for usage_row, run_row in rows:
                provider_usage = (
                    usage_row.provider_usage
                    if isinstance(usage_row.provider_usage, dict)
                    else {}
                )
                cost = usage_row.cost if isinstance(usage_row.cost, dict) else {}
                if not (
                    provider_usage.get("new_api_billing_pending") is True
                    or cost.get("new_api_billing_pending") is True
                ):
                    continue
                request_id = (
                    provider_usage.get("new_api_request_id")
                    or cost.get("new_api_request_id")
                    or usage_row.provider_response_id
                )
                if not isinstance(request_id, str) or not request_id.strip():
                    continue
                pending.append(
                    (
                        AgentUsageModel.model_validate(usage_row),
                        AgentRunModel.model_validate(run_row),
                    )
                )
                if len(pending) >= page_size:
                    break
            return pending

    def usage_totals(
        self,
        run_id: str,
        db: Optional[Session] = None,
        *,
        include_metadata: bool = True,
    ) -> dict:
        with _db_context(db) as session:
            items = (
                session.query(AgentUsage)
                .filter(AgentUsage.run_id == run_id)
                .all()
            )
            if not include_metadata:
                items = [item for item in items if (item.provider_usage or {}).get(
                    "wanglab_request_purpose"
                ) not in _METADATA_REQUEST_PURPOSES]
            receipts = {}
            for item in items:
                request_id = (item.provider_usage or {}).get("new_api_request_id") or (item.cost or {}).get("new_api_request_id")
                if request_id:
                    rank = (
                        bool(authoritative_new_api_cost(item.cost or {})),
                        stored_new_api_log(item.provider_usage) is not None,
                        item.total_tokens is not None,
                    )
                    if request_id not in receipts or rank >= receipts[request_id][0]:
                        receipts[request_id] = (rank, item)
            # A relay receipt and its native assistant event represent one call.
            # Until settlement, a cost-only receipt can use the exact native
            # response's counters for presentation. Never use native money or
            # infer a match from ordering/step numbers, and reject ambiguous IDs.
            native_responses: dict[tuple[str, str], list[AgentUsage]] = {}
            receipt_responses: dict[tuple[str, str], list[AgentUsage]] = {}
            for item in items:
                if (
                    item.provider_response_id
                    and not item.step_key.startswith("relay:")
                    and not (item.provider_usage or {}).get("new_api_request_id")
                    and not (item.cost or {}).get("new_api_request_id")
                ):
                    identity = (item.provider, item.provider_response_id)
                    native_responses.setdefault(identity, []).append(item)
            for _, item in receipts.values():
                if item.provider_response_id:
                    identity = (item.provider, item.provider_response_id)
                    receipt_responses.setdefault(identity, []).append(item)
            # Keep the native-only fallback for historical non-relay sessions.
            items = [item for _, item in receipts.values()] if receipts else items
            fields = ("uncached_input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens")
            totals = dict.fromkeys(fields, 0)
            reported_totals = []
            for item in items:
                cost = item.cost or {}
                settled = bool(authoritative_new_api_cost(cost))
                pending = not settled and (
                    (item.provider_usage or {}).get("new_api_billing_pending") is True
                    or cost.get("new_api_billing_pending") is True
                )
                token_source = item
                if pending:
                    totals["new_api_billing_pending"] = True
                    identity = (item.provider, item.provider_response_id)
                    native = native_responses.get(identity, [])
                    if len(native) == 1 and len(receipt_responses.get(identity, [])) == 1:
                        token_source = native[0]
                log = stored_new_api_log(item.provider_usage)
                usage = (
                    new_api_log_usage(log)
                    if isinstance(log, dict) and settled
                    else {field: getattr(token_source, field) for field in (*fields, "total_tokens")}
                )
                for field in fields:
                    totals[field] += int(usage.get(field) or 0)
                if usage.get("total_tokens") is not None:
                    reported_totals.append(int(usage["total_tokens"]))
                for key, value in cost.items():
                    if key not in USAGE_COST_KEYS and key != "new_api_quota":
                        continue
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        totals[key] = totals.get(key, 0) + value
            input_tokens = sum(totals[field] for field in fields[:3])
            totals.update(input_tokens=input_tokens, prompt_tokens=input_tokens, completion_tokens=totals["output_tokens"])
            if items and len(reported_totals) == len(items):
                totals["total_tokens"] = sum(reported_totals)
            return totals

    def billing_summary(
        self,
        session_id: str,
        user_id: str,
        db: Optional[Session] = None,
    ) -> dict:
        """Return confirmed conversation totals and complete visible-turn usage.

        Monetary aliases in a receipt describe the same charge, so each row
        contributes at most one value. Confirmed charges remain visible while
        newer receipts settle; no amount is estimated from tokens. Title
        generation belongs to the conversation bill but not the turn bill.
        Turn tokens include hosted search requests and exclude native mirrors.
        Conversation tokens use the bill's chat/user scope, including stopped
        and replaced runs and metadata requests, excluding inherited branches.
        Model rows reuse those receipts; no charge is reconstructed from the
        visible history, and amounts below display precision are omitted.
        """

        with _db_context(db) as session:
            anchor = (
                session.query(AgentRun)
                .options(load_only(AgentRun.id, AgentRun.chat_id))
                .filter(
                    AgentRun.session_id == session_id,
                    AgentRun.user_id == user_id,
                )
                .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
                .first()
            )
            if anchor is None:
                return {"state": "empty"}

            # Billing only needs the selected options, not each run's full
            # prompt/tool configuration. Project the JSON member in the DB.
            scope = session.query(
                AgentRun.id, AgentRun.model_id, AgentRun.status,
                AgentRun.current_turn,
                AgentRun.config["generation_options"].label("generation_options"),
            ).filter(AgentRun.user_id == user_id)
            scope = (
                scope.filter(AgentRun.chat_id == anchor.chat_id)
                if anchor.chat_id is not None
                else scope.filter(AgentRun.session_id == session_id)
            )
            runs = scope.order_by(AgentRun.created_at.asc(), AgentRun.id.asc()).all()
            latest = runs[-1]
            run_ids = [run.id for run in runs]
            rows = (
                session.query(AgentUsage)
                .options(load_only(
                    AgentUsage.id, AgentUsage.run_id, AgentUsage.step_key,
                    AgentUsage.provider_usage, AgentUsage.cost,
                    AgentUsage.uncached_input_tokens, AgentUsage.cache_read_tokens,
                    AgentUsage.cache_write_tokens, AgentUsage.output_tokens,
                    AgentUsage.total_tokens,
                ))
                .filter(AgentUsage.run_id.in_(run_ids), AgentUsage.user_id == user_id)
                .order_by(AgentUsage.created_at.asc(), AgentUsage.id.asc())
                .all()
            )
            active = latest.status in ACTIVE_RUN_STATUSES
            if not rows:
                if not active:
                    return {"state": "empty"}
                return {
                    "state": "pending",
                    "turn": int(latest.current_turn),
                    "active": True,
                    "turnCost": "0",
                    "turnCosts": {},
                    "conversationCost": "0",
                    "currency": "CNY",
                }

            run_models = {run.id: run.model_id for run in runs}

            def total_for(
                items: list[AgentUsage],
                model_totals: Optional[dict[str, Decimal]] = None,
                tool_totals: Optional[dict[str, dict]] = None,
            ) -> tuple[Optional[Decimal], bool]:
                total = Decimal(0)
                settled = False
                pending = False
                receipts: dict[str, tuple[Optional[Decimal], bool, str]] = {}
                tool_receipts: dict[str, tuple[str, Decimal]] = {}
                for item in items:
                    provider_usage = (
                        item.provider_usage
                        if isinstance(item.provider_usage, dict)
                        else {}
                    )
                    cost = item.cost if isinstance(item.cost, dict) else {}
                    request_id = provider_usage.get("new_api_request_id") or cost.get(
                        "new_api_request_id"
                    )
                    source = provider_usage.get("new_api_billing_source") or cost.get(
                        "new_api_billing_source"
                    )
                    model = (
                        provider_usage.get("wanglab_credit_model_id")
                        or (stored_new_api_log(provider_usage) or {}).get("model_name")
                        or (receipts[request_id][2] if request_id in receipts else None)
                        or run_models[item.run_id]
                    )
                    if provider_usage.get('wanglab_web_tool_state') == 'free':
                        receipts[str(request_id or item.id)] = (Decimal(0), False, model)
                        continue
                    if (
                        provider_usage.get("new_api_billing_pending") is True
                        or cost.get("new_api_billing_pending") is True
                    ):
                        if request_id:
                            receipts.setdefault(request_id, (None, True, model))
                        else:
                            pending = True
                        continue
                    configured_id = provider_usage.get("configured_tool_request_id")
                    if (provider_usage.get("configured_tool_billing_source") == "configured_tool"
                            and configured_id and model == "web_research"):
                        price = Decimal(str(cost.get("total_price", "0")))
                        receipts[configured_id] = (price, False, model)
                        tool_receipts[configured_id] = (model, price)
                        continue
                    if source != "new_api" or not request_id:
                        continue
                    price = _settled_usage_price(cost)
                    if price is None:
                        receipts.setdefault(request_id, (None, True, model))
                        continue
                    receipts[request_id] = (price, False, model)
                    if (model in {'deepseek-search', 'deepseek-fetch', 'web_search', 'web_fetch', 'web_research'}
                            and isinstance(provider_usage.get('wanglab_web_tool'), dict)):
                        tool_receipts[request_id] = (model, price)
                for price, waiting, model in receipts.values():
                    pending = pending or waiting
                    if price is None:
                        continue
                    total += price
                    settled = True
                    if model_totals is not None:
                        model_totals[model] = model_totals.get(model, Decimal(0)) + price
                if tool_totals is not None:
                    for model, price in tool_receipts.values():
                        entry = tool_totals.setdefault(model, {'successfulRequests': 0, 'totalCost': Decimal(0)})
                        entry['successfulRequests'] += 1
                        entry['totalCost'] += price
                return (total if settled else None), pending

            rows_by_run: dict[str, list[AgentUsage]] = {}
            for item in rows:
                if (
                    isinstance(item.provider_usage, dict)
                    and item.provider_usage.get("wanglab_request_purpose")
                    in _METADATA_REQUEST_PURPOSES
                ):
                    continue
                rows_by_run.setdefault(item.run_id, []).append(item)
            # Queued runs still carry create_run's placeholder turn=1. Only
            # admitted turns can replace visible receipts before output arrives.
            without_receipts = [run.id for run in runs if run.id not in rows_by_run]
            admitted_runs = {
                row[0]
                for row in session.query(AgentEvent.run_id).filter(
                    AgentEvent.run_id.in_(without_receipts),
                    AgentEvent.type.in_(("prompt.accepted", "turn.started")),
                    AgentEvent.turn > 0,
                ).distinct()
            } if without_receipts else set()
            visible_runs = {}
            for run in runs:
                if run.id not in rows_by_run and run.id not in admitted_runs:
                    continue
                turn = int(run.current_turn)
                if turn <= 0:
                    continue
                # Editing an earlier turn replaces that suffix, while every
                # receipt still contributes to the whole conversation bill.
                while visible_runs and next(reversed(visible_runs)) >= turn:
                    visible_runs.popitem()
                visible_runs[turn] = run
            turn_costs = {}
            turn_tool_usages = {}
            turn_usages = {}
            turn_options = {}
            turn_cost, turn_pending = total_for(rows_by_run.get(latest.id, []))
            for turn, run in visible_runs.items():
                options = run.generation_options
                if isinstance(options, dict):
                    projected = {"model": run.model_id}
                    effort = options.get("reasoningEffort")
                    if isinstance(effort, str) and effort:
                        projected["reasoningEffort"] = effort
                    image = options.get("imageGeneration")
                    if isinstance(image, dict):
                        from open_webui.utils.image_generation import normalize_image_options

                        try:
                            projected["imageGeneration"] = normalize_image_options(image)
                        except ValueError:
                            pass
                    turn_options[str(turn)] = projected
                turn_rows = rows_by_run.get(run.id, [])
                turn_tools = {}
                cost, _ = total_for(turn_rows, tool_totals=turn_tools)
                if turn_tools:
                    turn_tool_usages[str(turn)] = {model: {**entry, 'totalCost': _decimal_text(entry['totalCost'])}
                                                   for model, entry in turn_tools.items()}
                if cost is not None:
                    turn_costs[str(turn)] = _decimal_text(cost)
                if run.status not in ACTIVE_RUN_STATUSES:
                    usage = _settled_token_usage(turn_rows)
                    if usage is not None:
                        turn_usages[str(turn)] = usage
            model_totals: dict[str, Decimal] = {}
            tool_totals: dict[str, dict] = {}
            conversation_cost, conversation_pending = total_for(rows, model_totals, tool_totals)
            model_costs = {
                model: _decimal_text(cost)
                for model, cost in model_totals.items()
                if cost >= Decimal("0.000001")
            }
            conversation_usage = _settled_token_usage(rows, require_complete=False)
            pending = (
                active
                or turn_pending
                or conversation_pending
                or turn_cost is None
                or conversation_cost is None
            )
            result = {
                "state": "pending" if pending else "settled",
                "turn": int(latest.current_turn),
                **({"active": active} if pending else {}),
                "turnCost": _decimal_text(turn_cost or Decimal(0)),
                "turnCosts": turn_costs,
                **({"turnToolUsage": turn_tool_usages} if turn_tool_usages else {}),
                **({"turnUsages": turn_usages} if turn_usages else {}),
                **({"turnOptions": turn_options} if turn_options else {}),
                "conversationCost": _decimal_text(conversation_cost or Decimal(0)),
                **({"modelCosts": model_costs} if model_costs else {}),
                **({'toolUsage': {model: {**entry, 'totalCost': _decimal_text(entry['totalCost'])}
                                  for model, entry in tool_totals.items()}} if tool_totals else {}),
                **({"conversationUsage": conversation_usage} if conversation_usage is not None else {}),
                "currency": "CNY",
            }
            return result

    def start_job(
        self,
        *,
        run_id: str,
        user_id: str,
        kind: str,
        label: str,
        idempotency_key: str,
        turn: Optional[int] = None,
        step: Optional[int] = None,
        request: Optional[dict] = None,
        resource_limits: Optional[dict] = None,
        parent_job_id: Optional[str] = None,
        provider_job_id: Optional[str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> AgentJobModel:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == run_id)
                .with_for_update()
                .first()
            )
            if run is None or run.user_id != user_id:
                raise ValueError("Agent run not found")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
            )
            run_session_id = run.session_id

            def existing_job() -> Optional[AgentJob]:
                query = session.query(AgentJob).filter(
                    AgentJob.user_id == user_id,
                )
                if provider_job_id:
                    query = query.filter(
                        AgentJob.session_id == run_session_id,
                        AgentJob.provider_job_id == provider_job_id,
                    )
                else:
                    query = query.filter(
                        AgentJob.run_id == run_id,
                        AgentJob.idempotency_key == idempotency_key,
                    )
                return query.with_for_update().first()

            def refresh_existing(existing: AgentJob) -> AgentJobModel:
                now = _now_ms()
                existing.kind = kind
                existing.label = label
                existing.turn = turn if turn is not None else existing.turn
                existing.step = step if step is not None else existing.step
                existing.request = request or existing.request or {}
                existing.resource_limits = (
                    resource_limits or existing.resource_limits or {}
                )
                if existing.status in {"queued", "running", "cancelling"}:
                    existing.heartbeat_at = now
                existing.updated_at = now
                session.commit()
                session.refresh(existing)
                return AgentJobModel.model_validate(existing)

            existing = existing_job()
            if existing:
                return refresh_existing(existing)
            now = _now_ms()
            item = AgentJob(
                id=str(uuid.uuid4()),
                session_id=run.session_id,
                run_id=run_id,
                user_id=user_id,
                parent_job_id=parent_job_id,
                provider_job_id=provider_job_id,
                idempotency_key=idempotency_key,
                kind=kind,
                label=label,
                status="running",
                turn=turn,
                step=step,
                request=request or {},
                resource_limits=resource_limits or {},
                started_at=now,
                heartbeat_at=now,
                updated_at=now,
            )
            session.add(item)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = existing_job()
                if existing is None:
                    raise
                return refresh_existing(existing)
            session.refresh(item)
            return AgentJobModel.model_validate(item)

    def finish_job(
        self,
        job_id: str,
        status: str,
        *,
        result: Optional[Any] = None,
        error: Optional[dict | str] = None,
        acting_run_id: Optional[str] = None,
        lease_owner: Optional[str] = None,
        lease_generation: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> Optional[AgentJobModel]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            job_identity = (
                session.query(
                    AgentJob.run_id,
                    AgentJob.session_id,
                    AgentJob.user_id,
                )
                .filter(AgentJob.id == job_id)
                .first()
            )
            if job_identity is None:
                return None
            run = (
                session.query(AgentRun)
                .filter(AgentRun.id == (acting_run_id or job_identity[0]))
                .with_for_update()
                .first()
            )
            if run is None:
                return None
            if run.user_id != job_identity[2] or run.session_id != job_identity[1]:
                raise ValueError("Acting Agent run does not own this job session")
            _assert_run_lease(
                run,
                lease_owner=lease_owner,
                lease_generation=lease_generation,
            )
            item = (
                session.query(AgentJob)
                .filter(AgentJob.id == job_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            now = _now_ms()
            item.status = status
            item.result = result
            item.error = error
            item.heartbeat_at = now
            item.updated_at = now
            item.finished_at = now
            session.commit()
            session.refresh(item)
            return AgentJobModel.model_validate(item)

    def list_jobs(
        self,
        user_id: str,
        *,
        run_id: Optional[str] = None,
        session_id: Optional[str] = None,
        limit: int = 100,
        db: Optional[Session] = None,
    ) -> list[AgentJobModel]:
        with _db_context(db) as session:
            query = session.query(AgentJob).filter(AgentJob.user_id == user_id)
            if run_id:
                query = query.filter(AgentJob.run_id == run_id)
            if session_id:
                query = query.filter(AgentJob.session_id == session_id)
            rows = (
                query.order_by(
                    case(
                        (
                            AgentJob.status.in_(("queued", "running", "cancelling")),
                            0,
                        ),
                        else_=1,
                    ),
                    AgentJob.finished_at.desc(),
                    AgentJob.started_at.asc(),
                )
                .limit(min(max(limit, 1), 500))
                .all()
            )
            return [AgentJobModel.model_validate(row) for row in rows]

    def has_active_provider_jobs(
        self,
        user_id: str,
        *,
        run_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> bool:
        with _db_context(db) as session:
            query = session.query(AgentJob.id).filter(
                AgentJob.user_id == user_id,
                AgentJob.provider_job_id.isnot(None),
                AgentJob.status.in_(("queued", "running", "cancelling")),
            )
            if run_id is not None:
                query = query.filter(AgentJob.run_id == run_id)
            return query.first() is not None

    def provider_job_relay_state(
        self,
        user_id: str,
        *,
        run_id: str,
        db: Optional[Session] = None,
    ) -> tuple[bool, Optional[int]]:
        with _db_context(db) as session:
            active_count, last_finished_at = (
                session.query(
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    AgentJob.status.in_(
                                        ("queued", "running", "cancelling")
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.max(AgentJob.finished_at),
                )
                .filter(
                    AgentJob.user_id == user_id,
                    AgentJob.run_id == run_id,
                    AgentJob.provider_job_id.isnot(None),
                )
                .one()
            )
            return bool(int(active_count or 0)), (
                int(last_finished_at) if last_finished_at is not None else None
            )

    def list_active_provider_jobs(
        self,
        user_id: str,
        *,
        session_id: str,
        db: Optional[Session] = None,
    ) -> list[AgentJobModel]:
        with _db_context(db) as session:
            rows = (
                session.query(AgentJob)
                .filter(
                    AgentJob.user_id == user_id,
                    AgentJob.session_id == session_id,
                    AgentJob.provider_job_id.isnot(None),
                    AgentJob.status.in_(("queued", "running", "cancelling")),
                )
                .order_by(AgentJob.started_at.asc())
                .all()
            )
            return [AgentJobModel.model_validate(row) for row in rows]

    def list_active_provider_job_resource_holds(
        self,
        *,
        cursor: Optional[str] = None,
        limit: int = 200,
        db: Optional[Session] = None,
    ) -> tuple[list[dict[str, Any]], Optional[str], bool]:
        with _db_context(db) as session:
            page_size = min(max(int(limit), 1), 1000)
            query = (
                session.query(
                    AgentJob.id,
                    AgentJob.run_id,
                    AgentJob.updated_at,
                    AgentSession.workspace_id,
                )
                .join(AgentSession, AgentSession.id == AgentJob.session_id)
                .filter(
                    AgentJob.provider_job_id.isnot(None),
                    AgentJob.status.in_(("queued", "running", "cancelling")),
                    AgentSession.workspace_id.isnot(None),
                )
            )
            if cursor:
                query = query.filter(AgentJob.id > cursor)
            page = query.order_by(AgentJob.id.asc()).limit(page_size + 1).all()
            has_more = len(page) > page_size
            rows = page[:page_size]
            next_cursor = rows[-1].id if has_more and rows else None
            return (
                [
                    {
                        "hold_id": row.id,
                        "run_id": row.run_id,
                        "workspace_id": row.workspace_id,
                        "updated_at": row.updated_at,
                    }
                    for row in rows
                ],
                next_cursor,
                has_more,
            )

    def interrupt_active_provider_jobs(
        self,
        user_id: str,
        *,
        harness_session_id: str,
        error: Optional[dict] = None,
        db: Optional[Session] = None,
    ) -> list[AgentJobModel]:
        with _db_context(db) as session:
            _begin_sqlite_write(session)
            items = (
                session.query(AgentJob)
                .join(AgentSession, AgentSession.id == AgentJob.session_id)
                .filter(
                    AgentJob.user_id == user_id,
                    AgentSession.user_id == user_id,
                    AgentSession.harness_session_id == harness_session_id,
                    AgentJob.provider_job_id.isnot(None),
                    AgentJob.status.in_(("queued", "running", "cancelling")),
                )
                .with_for_update()
                .all()
            )
            if not items:
                session.rollback()
                return []
            now = _now_ms()
            reason = error or {
                "code": "harness_runtime_restarted",
                "message": "The Harness runtime restarted before this background job finished.",
            }
            for item in items:
                item.status = "interrupted"
                item.error = reason
                item.heartbeat_at = now
                item.updated_at = now
                item.finished_at = now
            session.commit()
            for item in items:
                session.refresh(item)
            return [AgentJobModel.model_validate(item) for item in items]


Agents = AgentsTable()
