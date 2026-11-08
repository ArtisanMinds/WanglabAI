"""Deleting a model definition removes only that row and its grants."""

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.internal.db import Base
from open_webui.models.access_grants import AccessGrant
from open_webui.models.agents import AgentRun, AgentSession, AgentUsage, AgentWorkspace
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat
from open_webui.models.credits import CreditLog
from open_webui.models.models import Model, Models

HISTORY = (Chat, ChatMessage, AgentSession, AgentRun, AgentUsage, CreditLog)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # Enforce foreign keys so any cascade from the model table would show up.
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine, tables=[table.__table__ for table in (Model, AccessGrant, AgentWorkspace, *HISTORY)])
    session = Session(engine)
    yield session
    session.close()
    engine.dispose()


def _seed(db, model_id):
    add = lambda row: (db.add(row), db.flush())
    add(Model(id=model_id, user_id="admin", name="Retired", meta={}, params={}, is_active=True,
                 created_at=1, updated_at=1))
    add(Model(id="kept", user_id="admin", name="Kept", meta={}, params={}, is_active=True,
                 created_at=1, updated_at=1))
    for resource_id in (model_id, "kept"):
        add(AccessGrant(id=f"grant-{resource_id}", resource_type="model", resource_id=resource_id,
                           principal_type="user", principal_id="member", permission="read", created_at=1))
    add(Chat(id="chat-a", user_id="member", title="Old chat", created_at=1, updated_at=1,
                chat={"models": [model_id], "history": {"messages": {"m": {"model": model_id}}}}))
    add(ChatMessage(id="message-a", chat_id="chat-a", user_id="member", role="assistant",
                       content="answer", model_id=model_id, created_at=1, updated_at=1))
    add(AgentSession(id="session-a", user_id="member", chat_id="chat-a", harness_session_id="h",
                        model_id=model_id, created_at=1, updated_at=1))
    add(AgentRun(id="run-a", session_id="session-a", user_id="member", chat_id="chat-a",
                    harness_session_id="h", message_id="message-a", model_id=model_id,
                    protocol="openai-completions", task_id="task-a", request_payload=f"{{\"model\": \"{model_id}\"}}",
                    created_at=1, updated_at=1))
    add(AgentUsage(id="usage-a", run_id="run-a", user_id="member", provider="new-api",
                      step_key="1:1", idempotency_key="usage-a", output_tokens=7, created_at=1))
    add(CreditLog(id="credit-a", user_id="member", credit=-1, idempotency_key="credit-a", created_at=1,
                     detail={"usage": {"model_id": model_id}, "api_path": "/api/v1/agents/relay"}))
    db.commit()


def _snapshot(db):
    return {table.__tablename__: [dict(row._mapping) for row in db.execute(
        text(f"SELECT * FROM {table.__tablename__} ORDER BY id"))] for table in HISTORY}


def test_deleting_a_model_keeps_chats_runs_usage_and_credit_logs(db):
    _seed(db, "retired-model")
    before = _snapshot(db)
    assert before["agent_run"][0]["model_id"] == "retired-model"

    assert Models.delete_model_by_id("retired-model", db=db) is True

    assert _snapshot(db) == before
    assert [row.id for row in db.query(Model).all()] == ["kept"]
    assert [row.resource_id for row in db.query(AccessGrant).all()] == ["kept"]
