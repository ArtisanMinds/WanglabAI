import time
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy.orm import Session

from open_webui.models.agents import (
    AgentEvent,
    AgentJob,
    AgentProjection,
    AgentRun,
    AgentSession,
    AgentUsage,
    AgentWorkspace,
    AgentLeaseLost,
    AgentRunConflict,
    AgentRunNotFound,
    Agents,
)
from open_webui.models.chats import Chat
from open_webui.models.chats import Chats
from open_webui.models.chats import ChatFile
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.cleanup import CleanupJob
from open_webui.models.files import File
from open_webui.models.tags import Tag
from open_webui.models.users import User, Users

AGENT_TABLES = (
    AgentWorkspace.__table__,
    AgentSession.__table__,
    AgentRun.__table__,
    AgentEvent.__table__,
    AgentProjection.__table__,
    AgentUsage.__table__,
    AgentJob.__table__,
)


def _database():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    Tag.__table__.create(engine)
    for table in AGENT_TABLES:
        table.create(engine)
    return engine


def _concurrent_database(path):
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(connection, _record):
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=30000")

    Chat.__table__.create(engine)
    Tag.__table__.create(engine)
    for table in AGENT_TABLES:
        table.create(engine)
    return engine


def _chat(chat_id: str, user_id: str) -> Chat:
    return Chat(
        id=chat_id,
        user_id=user_id,
        title=chat_id,
        chat={},
        created_at=1,
        updated_at=1,
    )


def test_chat_deletion_removes_only_owned_file_links(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    User.__table__.create(engine)
    ChatFile.__table__.create(engine)
    ChatMessage.__table__.create(engine)
    CleanupJob.__table__.create(engine)
    File.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([_chat("delete-chat", "owner"), _chat("keep-chat", "owner")])
        session.add(File(id="shared-file", user_id="owner", filename="shared.txt", meta={}))
        session.add_all([
            ChatFile(id="link-delete", user_id="owner", chat_id="delete-chat", file_id="shared-file", created_at=1, updated_at=1),
            ChatFile(id="link-keep", user_id="owner", chat_id="keep-chat", file_id="shared-file", created_at=1, updated_at=1),
        ])
        session.commit()
        assert not Chats.delete_chat_by_id_and_user_id("delete-chat", "other", db=session)
        assert session.query(ChatFile).count() == 2
        assert Chats.delete_chat_by_id_and_user_id("delete-chat", "owner", db=session)
        assert [row.id for row in session.query(ChatFile)] == ["link-keep"]
        assert session.get(Chat, "keep-chat") is not None


def _run(session: Session, *, user_id: str, chat_id: str, message_id: str):
    workspace = Agents.get_or_create_workspace(
        workspace_id=f"workspace-{user_id}",
        user_id=user_id,
        terminal_id=None,
        policy_id="default",
        quota_bytes=5 * 1024**3,
        cpu_limit="4",
        memory_limit="4294967296",
        db=session,
    )
    agent_session = Agents.get_or_create_session(
        user_id=user_id,
        chat_id=chat_id,
        model_id="model",
        protocol="openai-completions",
        workspace_id=workspace.id,
        db=session,
    )
    run, created = Agents.create_run(
        session_id=agent_session.id,
        user_id=user_id,
        chat_id=chat_id,
        message_id=message_id,
        model_id="model",
        protocol="openai-completions",
        request_payload="encrypted",
        db=session,
    )
    assert created
    return run


def test_chat_history_check_is_owned_and_does_not_load_run_payloads():
    engine = _database()
    with Session(engine) as session:
        session.add(_chat("chat", "owner"))
        session.commit()
        run = _run(session, user_id="owner", chat_id="chat", message_id="message")
        session.query(AgentRun).filter_by(id=run.id).update({"status": "completed"})
        session.commit()
        statements = []

        @event.listens_for(engine, "before_cursor_execute")
        def record_query(_connection, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        assert Agents.has_run_for_chat("owner", "chat", db=session)
        assert not Agents.has_run_for_chat("other", "chat", db=session)
        assert not Agents.has_run_for_chat("owner", "empty-chat", db=session)
        assert all("request_payload" not in statement.lower() for statement in statements)
    engine.dispose()


def test_selected_directory_survives_draft_materialization_and_model_updates():
    engine = _database()
    root = "/home/user/workspace/app/src"
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-src", "user-a"))
        session.commit()
        draft = Agents.get_or_create_session(
            user_id="user-a",
            chat_id=None,
            harness_session_id="draft-src",
            model_id="model-a",
            protocol="openai-responses",
            workspace_id=None,
            workspace_root=root,
            db=session,
        )
        bound = Agents.bind_draft_session_to_chat(
            "draft-src",
            chat_id="chat-src",
            user_id="user-a",
            project_id=None,
            db=session,
        )
        assert bound.id == draft.id
        assert bound.context_state["workspace_root"] == root
        updated = Agents.get_or_create_session(
            user_id="user-a",
            chat_id="chat-src",
            model_id="model-b",
            protocol="anthropic-messages",
            workspace_id=None,
            workspace_root="/home/user/workspace/app",
            db=session,
        )
        assert updated.id == draft.id
        assert updated.context_state["workspace_root"] == root
        assert updated.harness_session_id == "draft-src"
        assert updated.model_id == "model-b"


def test_workspace_rebinding_checks_owner_before_changing_selected_directory():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-src", "user-a"))
        session.commit()
        item = Agents.get_or_create_session(
            user_id="user-a",
            chat_id="chat-src",
            model_id="model-a",
            protocol="openai-responses",
            workspace_id=None,
            workspace_root="/home/user/workspace/app/src",
            db=session,
        )
        with pytest.raises(ValueError, match="not found"):
            Agents.bind_empty_chat_workspace(
                "chat-src",
                user_id="user-b",
                project_id=None,
                harness_session_id="unowned",
                workspace_root="/home/user/workspace/other",
                db=session,
            )
        current = Agents.get_session(item.id, user_id="user-a", db=session)
        assert current.context_state["workspace_root"] == "/home/user/workspace/app/src"


def test_claims_enforce_per_user_limit_and_keep_users_independent():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        user_a_chats = [f"chat-a-{index}" for index in range(5)]
        session.add_all([_chat(chat_id, "user-a") for chat_id in user_a_chats])
        session.add(_chat("chat-b", "user-b"))
        session.commit()
        user_a_runs = [
            _run(
                session,
                user_id="user-a",
                chat_id=chat_id,
                message_id=f"msg-a-{index}",
            )
            for index, chat_id in enumerate(user_a_chats)
        ]
        user_b_run = _run(
            session,
            user_id="user-b",
            chat_id="chat-b",
            message_id="msg-b",
        )

        claimed = [
            Agents.claim_run(
                run.id,
                f"worker-a-{index}",
                90_000,
                max_concurrent_runs=4,
                db=session,
            )
            for index, run in enumerate(user_a_runs[:4])
        ]
        assert all(claimed)

        first = claimed[0]
        retried = Agents.claim_run(
            user_a_runs[0].id,
            "worker-a-0",
            90_000,
            max_concurrent_runs=4,
            db=session,
        )
        assert retried is not None
        assert retried.lease_generation == first.lease_generation
        assert retried.lease_expires_at == first.lease_expires_at
        assert retried.config["attempt_count"] == first.config["attempt_count"] == 1

        executing = Agents.get_executing_run_for_user("user-a", db=session)
        assert executing is not None and executing.id in {
            run.id for run in user_a_runs[:4]
        }
        assert Agents.get_executing_run_for_user("missing", db=session) is None
        assert (
            Agents.claim_run(
                user_a_runs[4].id,
                "worker-a-4",
                90_000,
                max_concurrent_runs=4,
                db=session,
            )
            is None
        )
        assert Agents.claim_run(
            user_b_run.id,
            "worker-b",
            90_000,
            max_concurrent_runs=4,
            db=session,
        )

        Agents.finish_run(user_a_runs[0].id, "completed", db=session)
        assert Agents.claim_run(
            user_a_runs[4].id,
            "worker-a-4",
            90_000,
            max_concurrent_runs=4,
            db=session,
        )


def test_pending_new_api_usage_is_discoverable_after_restart():
    """The reconciliation worker can recover a pending row from the DB."""
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-billing", "user-billing"))
        session.commit()
        run = _run(
            session,
            user_id="user-billing",
            chat_id="chat-billing",
            message_id="message-billing",
        )
        Agents.record_usage(
            run_id=run.id,
            user_id=run.user_id,
            provider="wanglab-run-" + run.id,
            provider_response_id=None,
            step_key="relay:req-billing",
            idempotency_key="usage:req-billing",
            usage={},
            provider_usage={
                "new_api_billing_pending": True,
                "new_api_request_id": "req-billing",
                "new_api_base_url": "http://new-api/v1",
            },
            cost={"new_api_billing_pending": True},
            db=session,
        )

        pending = Agents.list_pending_new_api_usage(db=session)

        assert len(pending) == 1
        receipt = pending[0][0]
        assert Agents.list_pending_new_api_usage(db=session, after=(receipt.created_at, receipt.id)) == []
        usage, recovered_run = pending[0]
        assert usage.idempotency_key == "usage:req-billing"
        assert usage.provider_usage["new_api_request_id"] == "req-billing"
        assert recovered_run.id == run.id


def test_sqlite_concurrent_claims_atomically_enforce_per_user_limit(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-claims.db")
    with Session(engine, expire_on_commit=False) as session:
        user_a_chats = [f"chat-a-{index}" for index in range(5)]
        session.add_all([_chat(chat_id, "user-a") for chat_id in user_a_chats])
        session.add(_chat("chat-b", "user-b"))
        session.commit()
        user_a_runs = [
            _run(
                session,
                user_id="user-a",
                chat_id=chat_id,
                message_id=f"msg-a-{index}",
            )
            for index, chat_id in enumerate(user_a_chats)
        ]
        user_b_run = _run(
            session,
            user_id="user-b",
            chat_id="chat-b",
            message_id="msg-b",
        )

    def claim(item):
        run_id, owner = item
        with Session(engine, expire_on_commit=False) as session:
            return Agents.claim_run(
                run_id,
                owner,
                90_000,
                max_concurrent_runs=4,
                db=session,
            )

    claims_to_make = [
        (run.id, f"worker-a-{index}") for index, run in enumerate(user_a_runs)
    ] + [(user_b_run.id, "worker-b")]
    with ThreadPoolExecutor(max_workers=len(claims_to_make)) as executor:
        claims = list(executor.map(claim, claims_to_make))

    assert sum(item is not None for item in claims[:5]) == 4
    assert claims[5] is not None


def test_recovery_requeues_before_tools_but_interrupts_unfinished_tool_calls():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        claimed = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert claimed is not None
        Agents.mark_run_running(
            run.id,
            "worker-a",
            claimed.lease_generation,
            90_000,
            db=session,
        )
        stored = session.get(AgentRun, run.id)
        stored.lease_expires_at = 1
        session.commit()

        recovered_ids, next_cursor, has_more = Agents.recover_expired_runs(
            3, db=session
        )
        assert recovered_ids == [run.id]
        assert next_cursor is None
        assert has_more is False
        recovered = Agents.get_run(run.id, db=session)
        assert recovered is not None and recovered.status == "queued"

        claimed = Agents.claim_run(run.id, "worker-b", 90_000, db=session)
        assert claimed is not None
        Agents.mark_run_running(
            run.id,
            "worker-b",
            claimed.lease_generation,
            90_000,
            db=session,
        )
        job = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="terminal",
            label="run_command",
            idempotency_key="tool:call-1",
            request={"command": "touch side-effect"},
            lease_owner="worker-b",
            lease_generation=claimed.lease_generation,
            db=session,
        )
        stored = session.get(AgentRun, run.id)
        stored.lease_expires_at = 1
        session.commit()

        recovered_ids, next_cursor, has_more = Agents.recover_expired_runs(
            3, db=session
        )
        assert recovered_ids == []
        assert next_cursor is None
        assert has_more is False
        interrupted = Agents.get_run(run.id, db=session)
        assert interrupted is not None and interrupted.status == "failed"
        assert interrupted.error["code"] == "agent_tool_interrupted"
        stored_job = session.get(AgentJob, job.id)
        assert stored_job.status == "interrupted"

        events, _ = Agents.list_events(
            run.session_id,
            user_id="user-a",
            after_seq=-1,
            db=session,
        )
        assert [event.type for event in events] == ["run.recovered", "run.interrupted"]


def test_current_turn_end_evidence_is_scoped_to_owner_run_and_current_turn():
    engine = _database()
    with Session(engine) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.append_event(first.id, "turn.completed", {}, turn=1, db=session)
        assert Agents.current_turn_has_ended(first.id, user_id="user-a", db=session)
        assert not Agents.current_turn_has_ended(first.id, user_id="other", db=session)
        Agents.append_event(first.id, "turn.started", {}, turn=2, db=session)
        assert not Agents.current_turn_has_ended(first.id, user_id="user-a", db=session)
        Agents.append_event(first.id, "step.completed", {}, turn=2, db=session)
        assert not Agents.current_turn_has_ended(first.id, user_id="user-a", db=session)
        Agents.append_event(first.id, "turn.completed", {}, turn=2, db=session)
        assert Agents.current_turn_has_ended(first.id, user_id="user-a", db=session)
        Agents.finish_run(first.id, "completed", db=session)
        second = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-b")
        assert not Agents.current_turn_has_ended(second.id, user_id="user-a", db=session)


def test_late_usage_after_chat_cascade_does_not_recreate_deleted_rows():
    engine = _database()
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
    try:
        with Session(engine, expire_on_commit=False) as session:
            session.add(_chat("deleted-chat", "owner"))
            session.commit()
            run = _run(session, user_id="owner", chat_id="deleted-chat", message_id="message")
            receipt = dict(
                run_id=run.id,
                user_id="owner",
                provider="provider",
                step_key="relay:receipt",
                idempotency_key="receipt",
                usage={"output_tokens": 7},
                db=session,
            )
            Agents.record_usage(**receipt)
            assert session.query(AgentUsage).count() == 1
            session.query(Chat).filter_by(id="deleted-chat").delete(synchronize_session=False)
            session.commit()
            session.expunge_all()

            for model in (Chat, AgentSession, AgentRun, AgentUsage):
                assert session.query(model).count() == 0
            with pytest.raises(AgentRunNotFound, match="Agent run not found"):
                Agents.record_usage(**receipt)
            for model in (Chat, AgentSession, AgentRun, AgentUsage):
                assert session.query(model).count() == 0
    finally:
        engine.dispose()


def test_usage_wrong_owner_remains_distinct_from_removed_run():
    engine = _database()
    try:
        with Session(engine, expire_on_commit=False) as session:
            session.add(_chat("owned-chat", "owner"))
            session.commit()
            run = _run(session, user_id="owner", chat_id="owned-chat", message_id="message")
            with pytest.raises(ValueError, match="Agent run not found") as raised:
                Agents.record_usage(
                    run_id=run.id, user_id="other", provider="provider",
                    step_key="step", idempotency_key="receipt", usage={}, db=session,
                )
            assert not isinstance(raised.value, AgentRunNotFound)
            assert session.query(AgentUsage).count() == 0
    finally:
        engine.dispose()


def test_cancelled_existing_run_still_records_its_final_usage():
    engine = _database()
    try:
        with Session(engine, expire_on_commit=False) as session:
            session.add(_chat("cancelled-chat", "owner"))
            session.commit()
            run = _run(session, user_id="owner", chat_id="cancelled-chat", message_id="message")
            Agents.finish_run(run.id, "cancelled", db=session)
            receipt, created = Agents.record_usage(
                run_id=run.id, user_id="owner", provider="provider",
                step_key="step", idempotency_key="receipt", usage={"output_tokens": 7}, db=session,
            )
            assert created
            assert receipt.output_tokens == 7
            assert session.get(AgentRun, run.id).status == "cancelled"
            assert session.query(AgentUsage).count() == 1
    finally:
        engine.dispose()


def test_usage_is_idempotent_and_events_are_owner_scoped():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.append_event(run.id, "run.queued", {}, db=session)

        usage = {
            "uncached_input_tokens": 10,
            "cache_read_tokens": 20,
            "cache_write_tokens": 5,
            "output_tokens": 7,
            "reasoning_tokens": 3,
            "total_tokens": 42,
        }
        first, created = Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="openai",
            step_key="1:1",
            idempotency_key="provider-response-1",
            usage=usage,
            db=session,
        )
        duplicate, duplicate_created = Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="openai",
            step_key="1:1",
            idempotency_key="provider-response-1",
            usage=usage,
            db=session,
        )
        assert created is True
        assert duplicate_created is False
        assert duplicate.id == first.id

        enriched, enriched_created = Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="openai",
            provider_response_id="provider-response-1",
            step_key="relay:provider-response-1",
            idempotency_key="provider-response-1",
            usage={**usage, "output_tokens": 8, "total_tokens": 43},
            cost={"total_price": 0.01},
            db=session,
        )
        assert enriched_created is False
        assert enriched.id == first.id
        assert enriched.provider_response_id == "provider-response-1"
        assert enriched.step_key == "1:1"
        assert enriched.output_tokens == 8
        assert enriched.total_tokens == 43
        assert enriched.cost == {"total_price": 0.01}
        assert Agents.usage_totals(run.id, db=session) == {
            **usage,
            "output_tokens": 8,
            "total_tokens": 43,
            "input_tokens": 35,
            "prompt_tokens": 35,
            "completion_tokens": 8,
            "total_price": 0.01,
        }

        own_events, _ = Agents.list_events(
            run.session_id,
            user_id="user-a",
            after_seq=-1,
            db=session,
        )
        other_events, _ = Agents.list_events(
            run.session_id,
            user_id="user-b",
            after_seq=-1,
            db=session,
        )
        assert [event.seq for event in own_events] == [0]
        assert other_events == []


def test_delete_user_data_removes_all_agent_rows_without_foreign_key_cascades():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.append_event(run.id, "run.queued", {}, db=session)
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="deepseek",
            step_key="1:1",
            idempotency_key="provider-a",
            usage={"total_tokens": 1},
            db=session,
        )

        assert Agents.delete_user_data("user-a", db=session) is True
        assert session.query(AgentWorkspace).count() == 0
        assert session.query(AgentSession).count() == 0
        assert session.query(AgentRun).count() == 0
        assert session.query(AgentEvent).count() == 0
        assert session.query(AgentProjection).count() == 0
        assert session.query(AgentUsage).count() == 0
        assert session.query(AgentJob).count() == 0


def test_unmaterialized_dsh_drafts_are_reaped_but_api_sessions_are_preserved():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-drafts",
            user_id="user-drafts",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        stale = Agents.get_or_create_session(
            user_id="user-drafts",
            chat_id=None,
            harness_session_id="draft-" + "a" * 32,
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )
        stale_row = session.get(AgentSession, stale.id)
        assert stale_row is not None
        stale_row.updated_at = 1
        api_session = Agents.get_or_create_session(
            user_id="user-drafts",
            chat_id=None,
            harness_session_id="api-persistent",
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )
        session.get(AgentSession, api_session.id).updated_at = 1
        session.commit()

        assert Agents.delete_expired_draft_sessions(before_ms=2, db=session) == 1
        assert session.get(AgentSession, stale.id) is None
        assert session.get(AgentSession, api_session.id) is not None


@pytest.mark.parametrize("run_status", [None, "queued", "running", "completed"])
def test_draft_folder_selection_preserves_native_state_and_rejects_admitted_runs(run_status):
    engine = _database()
    route_id = "draft-" + "a" * 32
    native_root = "/home/user/workspace/.folders/original"
    with Session(engine, expire_on_commit=False) as session:
        row = AgentSession(id="folder-draft", user_id="owner", chat_id=None,
            harness_session_id="native-draft", created_at=1, updated_at=2,
            context_version=4, context_state={"workspace_root": native_root,
                "workspace_folder_id": "folder-a", "workspace_imported_root": native_root,
                "private_history": {"messages": ["keep"]}, "agent_mode": "standard"})
        session.add(row)
        if run_status:
            session.add(AgentRun(id="admitted", session_id=row.id,
                harness_session_id=row.harness_session_id, user_id="owner", chat_id=None,
                message_id="message", model_id="model", protocol="responses", status=run_status,
                task_id="task", request_payload="encrypted", config={}, created_at=1, updated_at=2))
        session.commit()
        original = dict(row.context_state)
        values = dict(user_id="owner", project_id=None, folder_id="folder-b",
            draft_route_id=route_id, next_harness_session_id="native-draft",
            workspace_root=native_root, workspace_folder_selected=True,
            expected_context_version=4, db=session)
        assert Agents.bind_draft_session_to_project("native-draft", **{**values, "user_id": "other"}) is None
        if run_status:
            with pytest.raises(AgentRunConflict, match="first message"):
                Agents.bind_draft_session_to_project("native-draft", **values)
            assert row.context_state == original and row.context_version == 4
            return
        with pytest.raises(AgentRunConflict, match="another browser"):
            Agents.bind_draft_session_to_project("native-draft", **{**values, "expected_context_version": 3})
        bound = Agents.bind_draft_session_to_project("native-draft", **values)
        assert bound.harness_session_id == "native-draft"
        assert bound.context_state["workspace_root"] == native_root
        assert bound.context_state["workspace_folder_id"] == "folder-b"
        assert bound.context_state["workspace_folder_selected"] is True
        assert "workspace_imported_root" not in bound.context_state
        assert bound.context_state["private_history"] == original["private_history"]
        assert bound.context_state["agent_mode"] == "standard"
        bound = Agents.bind_draft_session_to_project("native-draft", **{**values,
            "folder_id": None, "expected_context_version": bound.context_version})
        assert "workspace_folder_id" not in bound.context_state
        materialized = Agents.bind_draft_session_to_chat("native-draft", chat_id=route_id,
            user_id="owner", workspace_folder_selected=True, db=session)
        assert materialized.context_state["workspace_folder_selected"] is True
        assert materialized.context_state["workspace_root"] == native_root
        assert materialized.harness_session_id == "native-draft"


def test_draft_workspace_rotation_keeps_route_lookup_and_cleanup():
    engine = _database()
    route_id = "draft-" + "c" * 32
    with Session(engine, expire_on_commit=False) as session:
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-rotation",
            user_id="user-rotation",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        draft = Agents.get_or_create_session(
            user_id="user-rotation",
            chat_id=None,
            harness_session_id=route_id,
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )

        rotated = Agents.bind_draft_session_to_project(
            draft.harness_session_id,
            user_id="user-rotation",
            project_id=None,
            draft_route_id=route_id,
            next_harness_session_id="workspace-session",
            db=session,
        )

        assert rotated is not None
        assert rotated.harness_session_id == "workspace-session"
        assert rotated.context_state["draft_route_id"] == route_id
        repeated = Agents.bind_draft_session_to_project(
            draft.harness_session_id,
            user_id="user-rotation",
            project_id=None,
            draft_route_id=route_id,
            next_harness_session_id="workspace-session",
            db=session,
        )
        assert repeated is not None and repeated.id == draft.id
        with pytest.raises(AgentRunConflict, match="another browser") as raced:
            Agents.bind_draft_session_to_project(
                draft.harness_session_id,
                user_id="user-rotation",
                project_id=None,
                draft_route_id=route_id,
                next_harness_session_id="competing-workspace-session",
                db=session,
            )
        assert raced.value.code == "workspace-changed"
        found = Agents.get_draft_session_by_route_id(
            route_id, "user-rotation", db=session
        )
        assert found is not None and found.id == draft.id
        row = session.get(AgentSession, draft.id)
        assert row is not None
        row.updated_at = 1
        session.commit()
        assert Agents.delete_expired_draft_sessions(before_ms=2, db=session) == 1
        assert session.get(AgentSession, draft.id) is None


@pytest.mark.parametrize("run_status", [None, "queued", "running", "completed", "failed"])
def test_draft_session_compensation_is_tenant_scoped_and_only_unadmitted(run_status):
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-compensation",
            user_id="user-compensation",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        draft = Agents.get_or_create_session(
            user_id="user-compensation",
            chat_id=None,
            harness_session_id="draft-" + "b" * 32,
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )
        if run_status is not None:
            session.add(
                AgentRun(
                    id="retained-run",
                    session_id=draft.id,
                    harness_session_id=draft.harness_session_id,
                    user_id="user-compensation",
                    chat_id=None,
                    message_id="message",
                    model_id="model",
                    protocol="openai-completions",
                    status=run_status,
                    task_id="retained-task",
                    request_payload="encrypted",
                    config={},
                    created_at=1,
                    updated_at=1,
                )
            )
            session.commit()
        assert (
            Agents.delete_draft_session(
                draft.harness_session_id,
                user_id="other-user",
                db=session,
            )
            is False
        )
        assert (
            Agents.delete_draft_session(
                draft.harness_session_id,
                user_id="user-compensation",
                db=session,
            )
            is (run_status is None)
        )
        assert (session.get(AgentSession, draft.id) is None) is (run_status is None)
        if run_status is not None:
            assert session.get(AgentRun, "retained-run") is not None


@pytest.mark.parametrize("issued", [None, "started", "receipt"])
def test_first_prompt_rollback_removes_only_unissued_work(issued):
    engine = _database()
    ChatMessage.__table__.create(engine)
    route_id = "draft-" + "e" * 32
    with Session(engine, expire_on_commit=False) as session:
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-admission",
            user_id="user-admission",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        draft = Agents.get_or_create_session(
            user_id="user-admission",
            chat_id=None,
            harness_session_id=route_id,
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )
        session.add(_chat(route_id, "user-admission"))
        session.commit()
        bound = Agents.bind_draft_session_to_chat(
            route_id,
            chat_id=route_id,
            user_id="user-admission",
            db=session,
        )
        run, created = Agents.create_run(
            session_id=bound.id,
            user_id="user-admission",
            chat_id=route_id,
            message_id="message-admission",
            model_id="model",
            protocol="openai-completions",
            request_payload="encrypted",
            db=session,
        )
        assert created is True

        if issued == "started":
            session.get(AgentRun, run.id).started_at = 1
            session.commit()
        elif issued == "receipt":
            Agents.record_usage(
                run_id=run.id, user_id="user-admission", provider="new-api", step_key="relay:request",
                idempotency_key="request", usage={},
                provider_usage={"new_api_request_id": "request", "new_api_billing_pending": True}, db=session,
            )

        if issued is not None:
            assert not Agents.rollback_draft_admission(
                run.id, user_id="user-admission", chat_id=route_id, db=session,
            )
            assert session.get(AgentRun, run.id) is not None
            assert session.get(Chat, route_id) is not None
            return

        assert (
            Agents.rollback_draft_admission(
                run.id,
                user_id="user-admission",
                chat_id=route_id,
                db=session,
            )
            is True
        )

        restored = session.get(AgentSession, draft.id)
        assert restored is not None
        assert restored.chat_id is None
        assert restored.current_run_id is None
        assert restored.context_state["draft_route_id"] == route_id
        assert session.get(AgentRun, run.id) is None
        assert session.get(Chat, route_id) is None


def test_reasoning_preferences_preserve_other_models_and_user_settings(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    User.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add(
            User(
                id="user-effort",
                email="effort@example.invalid",
                role="user",
                name="Effort User",
                profile_image_url="/user.png",
                settings={"appearance": {"theme": "dark"}},
                last_active_at=1,
                updated_at=1,
                created_at=1,
            )
        )
        session.commit()

        Users.update_wangh_reasoning_effort_by_id(
            "user-effort", "model-a", "high", db=session
        )
        Users.update_wangh_reasoning_effort_by_id(
            "user-effort", "model-b", "low", db=session
        )
        updated = Users.update_wangh_reasoning_effort_by_id(
            "user-effort", "model-a", None, db=session
        )

        assert updated is not None
        assert updated.settings.model_dump()["appearance"] == {"theme": "dark"}
        assert updated.settings.model_dump()["wangh"]["reasoning_efforts"] == {
            "model-b": "low"
        }


def test_custom_modes_preserve_settings_and_other_users(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    User.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(
            [
                User(
                    id="user-modes-a",
                    email="modes-a@example.invalid",
                    role="user",
                    name="Modes A",
                    profile_image_url="/user.png",
                    settings={"appearance": {"theme": "dark"}},
                    last_active_at=1,
                    updated_at=1,
                    created_at=1,
                ),
                User(
                    id="user-modes-b",
                    email="modes-b@example.invalid",
                    role="user",
                    name="Modes B",
                    profile_image_url="/user.png",
                    settings={"appearance": {"theme": "light"}},
                    last_active_at=1,
                    updated_at=1,
                    created_at=1,
                ),
            ]
        )
        session.commit()

        updated = Users.update_wangh_agent_modes_by_id(
            "user-modes-a",
            lambda _document: {
                "default": "research",
                "items": {
                    "research": {
                        "name": "Research",
                        "base": "minimal",
                        "skills": ["pdf-reader"],
                    }
                },
            },
            db=session,
        )

        assert updated == {
            "default": "research",
            "items": {
                "research": {
                    "name": "Research",
                    "base": "minimal",
                    "skills": ["pdf-reader"],
                }
            },
        }
        user_a = session.get(User, "user-modes-a")
        user_b = session.get(User, "user-modes-b")
        assert user_a.settings["appearance"] == {"theme": "dark"}
        assert user_a.settings["wangh"]["agent_modes"] == updated
        assert user_b.settings == {"appearance": {"theme": "light"}}


def test_unchanged_reasoning_preference_reads_current_locked_settings_without_writing(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    User.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add(User(
            id="unchanged-effort", email="unchanged@example.invalid", role="user",
            name="Effort User", profile_image_url="/user.png",
            settings={"wangh": {"reasoning_efforts": {"model-a": "high", "model-b": "low"}}},
            last_active_at=1, updated_at=1, created_at=1,
        ))
        session.commit()
    writes = []

    @event.listens_for(engine, "before_cursor_execute")
    def record_write(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("UPDATE"):
            writes.append(statement)

    with Session(engine, expire_on_commit=False) as session:
        monkeypatch.setattr(session, "commit", lambda: pytest.fail("unchanged preference must not commit"))
        monkeypatch.setattr(session, "refresh", lambda *_args: pytest.fail("unchanged preference must not refresh"))
        saved = Users.update_wangh_reasoning_effort_by_id("unchanged-effort", "model-a", "high", db=session)
        assert saved.settings.wangh["reasoning_efforts"] == {"model-a": "high", "model-b": "low"}
        assert saved.updated_at == 1
    assert writes == []
    with Session(engine, expire_on_commit=False) as session:
        changed = Users.update_wangh_reasoning_effort_by_id("unchanged-effort", "model-a", "max", db=session)
        assert changed.settings.wangh["reasoning_efforts"] == {"model-a": "max", "model-b": "low"}
    assert len(writes) == 1


def test_concurrent_reasoning_preferences_do_not_drop_other_models(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _concurrent_database(tmp_path / "user-reasoning.db")
    User.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add(
            User(
                id="user-effort",
                email="effort@example.invalid",
                role="user",
                name="Effort User",
                profile_image_url="/user.png",
                settings={"appearance": {"theme": "dark"}},
                last_active_at=1,
                updated_at=1,
                created_at=1,
            )
        )
        session.commit()

    barrier = Barrier(2)

    def update(preference: tuple[str, str]) -> None:
        barrier.wait()
        with Session(engine, expire_on_commit=False) as session:
            Users.update_wangh_reasoning_effort_by_id(
                "user-effort", preference[0], preference[1], db=session
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(update, [("model-a", "high"), ("model-b", "low")]))

    with Session(engine, expire_on_commit=False) as session:
        stored = session.get(User, "user-effort")
        assert stored.settings["appearance"] == {"theme": "dark"}
        assert stored.settings["wangh"]["reasoning_efforts"] == {
            "model-a": "high",
            "model-b": "low",
        }


def test_automatic_title_updates_only_an_unchanged_placeholder(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        placeholder = _chat("chat-placeholder", "user-title")
        placeholder.title = "New Chat"
        placeholder.chat = {"title": "New Chat", "keep": "value"}
        renamed = _chat("chat-renamed", "user-title")
        renamed.title = "My own title"
        renamed.chat = {"title": "My own title", "keep": "value"}
        session.add_all([placeholder, renamed])
        session.commit()

        updated = Chats.update_chat_title_if_current_in(
            "chat-placeholder",
            "Generated title",
            {"New Chat"},
            db=session,
        )
        refused = Chats.update_chat_title_if_current_in(
            "chat-renamed",
            "Late generated title",
            {"New Chat"},
            db=session,
        )

        assert updated is not None and updated.title == "Generated title"
        assert updated.chat == {"title": "Generated title", "keep": "value"}
        assert refused is None
        stored = session.get(Chat, "chat-renamed")
        assert stored.title == "My own title"
        assert stored.chat == {"title": "My own title", "keep": "value"}


def test_automatic_tags_write_once_without_overwriting_user_tags(monkeypatch):
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", True)
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        empty = _chat("chat-empty-tags", "user-tags")
        empty.meta = {}
        tagged = _chat("chat-user-tags", "user-tags")
        tagged.meta = {"tags": ["manual"]}
        session.add_all(
            [empty, tagged, Tag(id="manual", name="Manual", user_id="user-tags")]
        )
        session.commit()

        updated = Chats.update_chat_tags_if_empty(
            empty.id,
            ["模型 搜索", "兼容性", "模型 搜索"],
            "user-tags",
            db=session,
        )
        refused = Chats.update_chat_tags_if_empty(
            tagged.id,
            ["Late tag"],
            "user-tags",
            db=session,
        )
        foreign = Chats.update_chat_tags_if_empty(
            empty.id,
            ["Foreign tag"],
            "other-user",
            db=session,
        )

        assert updated is not None
        assert updated.meta["tags"] == ["模型_搜索", "兼容性"]
        assert refused is None
        assert foreign is None
        assert session.get(Chat, tagged.id).meta == {"tags": ["manual"]}
        assert {
            (row.id, row.name)
            for row in session.query(Tag).filter(Tag.user_id == "user-tags")
        } == {
            ("manual", "Manual"),
            ("模型_搜索", "模型 搜索"),
            ("兼容性", "兼容性"),
        }


@pytest.mark.parametrize("publish_session", [False, True])
def test_binding_forked_harness_session_makes_worker_retry_continue(publish_session):
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        original = _run(session, user_id="user-a", chat_id="chat-a", message_id="original")
        session.get(AgentRun, original.id).status = "completed"
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        stored = session.get(AgentRun, run.id)
        stored.config = {
            "harness_session": {
                "mode": "fork",
                "source_session_id": "dsh-parent",
                "at_seq": 42,
            }
        }
        session.commit()

        rebound = Agents.bind_harness_session(
            run.id,
            "dsh-child",
            publish_session=publish_session,
            db=session,
        )

        assert rebound.harness_session_id == "dsh-child"
        assert rebound.config["harness_session"] == {
            "mode": "continue",
            "session_id": "dsh-child",
        }
        agent_session = session.get(AgentSession, run.session_id)
        assert agent_session.harness_session_id == ("dsh-child" if publish_session else original.harness_session_id)
        Agents.bind_harness_session(run.id, "dsh-child", db=session)
        assert agent_session.harness_session_id == "dsh-child"
        assert agent_session.chat_id == "chat-a"
        assert session.query(Chat).count() == 1
        assert session.get(Chat, "chat-a").title == "chat-a"
        assert session.get(AgentRun, original.id).harness_session_id == original.harness_session_id


def test_dsh_agent_preset_is_a_durable_session_projection():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-preset", "user-preset"))
        session.commit()
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-preset",
            user_id="user-preset",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        agent_session = Agents.get_or_create_session(
            user_id="user-preset",
            chat_id="chat-preset",
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            agent_preset="minimal",
            db=session,
        )

        assert agent_session.context_state["agent_preset"] == "minimal"
        updated = Agents.set_session_agent_preset(
            agent_session.id,
            user_id="user-preset",
            agent_preset="standard",
            db=session,
        )

        assert updated is not None
        assert updated.context_state["agent_preset"] == "standard"
        assert updated.context_version == 1
        assert (
            Agents.set_session_agent_preset(
                agent_session.id,
                user_id="other-user",
                agent_preset="minimal",
                db=session,
            )
            is None
        )


def test_dsh_worker_assignment_is_pinned_on_first_session_admission():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-worker", "user-worker"))
        session.commit()
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-worker",
            user_id="user-worker",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        created = Agents.get_or_create_session(
            user_id="user-worker",
            chat_id="chat-worker",
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            harness_worker_url="http://dsh-worker-2:8000",
            db=session,
        )
        assert created.context_state["harness"]["worker_url"] == (
            "http://dsh-worker-2:8000"
        )

        adopted = Agents.get_or_create_session(
            user_id="user-worker",
            chat_id="chat-worker",
            model_id="model",
            protocol="openai-completions",
            workspace_id=workspace.id,
            harness_worker_url="http://dsh-worker-4:8000",
            db=session,
        )
        assert adopted.context_state["harness"]["worker_url"] == (
            "http://dsh-worker-2:8000"
        )


def test_dsh_model_selection_is_tenant_scoped_and_durable():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-model", "user-model"))
        session.commit()
        workspace = Agents.get_or_create_workspace(
            workspace_id="workspace-model",
            user_id="user-model",
            terminal_id=None,
            policy_id="default",
            quota_bytes=1024,
            cpu_limit="4",
            memory_limit="4294967296",
            db=session,
        )
        agent_session = Agents.get_or_create_session(
            user_id="user-model",
            chat_id="chat-model",
            model_id="model-old",
            protocol="openai-completions",
            workspace_id=workspace.id,
            db=session,
        )

        updated = Agents.set_session_model(
            agent_session.id,
            user_id="user-model",
            model_id="model-new",
            protocol="openai-responses",
            db=session,
        )

        assert updated is not None
        assert updated.model_id == "model-new"
        assert updated.protocol == "openai-responses"
        assert "reasoning_effort" not in updated.context_state
        assert updated.context_version == 1
        assert (
            Agents.set_session_model(
                agent_session.id,
                user_id="other-user",
                model_id="stolen-model",
                protocol="anthropic-messages",
                db=session,
            )
            is None
        )

        cleared = Agents.set_session_model(
            agent_session.id,
            user_id="user-model",
            model_id="model-new",
            protocol="openai-responses",
            db=session,
        )
        assert cleared is not None
        assert "reasoning_effort" not in cleared.context_state
        assert cleared.context_version == 1


def test_provider_completion_discards_non_new_api_cost():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        usage = {
            "uncached_input_tokens": 11,
            "cache_read_tokens": 7,
            "cache_write_tokens": 0,
            "output_tokens": 5,
            "reasoning_tokens": 3,
            "total_tokens": 23,
            "total_price": 0.0125,
            "cost_in_usd_ticks": 125,
        }

        first_event, first_usage = Agents.commit_provider_completion(
            run_id=run.id,
            user_id="user-a",
            provider="deepseek",
            provider_call_id="provider-a",
            turn=1,
            step=1,
            usage=usage,
            idempotency_key="provider-response-a",
            db=session,
        )
        duplicate_event, duplicate_usage = Agents.commit_provider_completion(
            run_id=run.id,
            user_id="user-a",
            provider="deepseek",
            provider_call_id="provider-a",
            turn=1,
            step=1,
            usage={**usage, "total_price": 999},
            idempotency_key="provider-response-a",
            db=session,
        )

        assert duplicate_event.event_id == first_event.event_id
        assert duplicate_usage.id == first_usage.id
        assert first_usage.cost == {}
        totals = Agents.usage_totals(run.id, db=session)
        assert totals["reasoning_tokens"] == 3
        assert "total_price" not in totals
        assert "cost_in_usd_ticks" not in totals


def test_usage_totals_excludes_new_api_conversion_metadata():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-run-a",
            step_key="relay:req-a",
            idempotency_key="usage:req-a",
            usage={"output_tokens": 2},
            cost={
                "new_api_quota": 232988,
                "new_api_quota_per_unit": 500000,
                "total_price": 232988 / 500000,
                "new_api_request_id": "req-a",
            },
            db=session,
        )

        totals = Agents.usage_totals(run.id, db=session)
        assert totals["new_api_quota"] == 232988
        assert totals["total_price"] == 232988 / 500000
        assert "new_api_quota_per_unit" not in totals


def test_usage_totals_can_exclude_metadata_cost_from_turn_usage():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-run-a",
            step_key="relay:main",
            idempotency_key="usage:main",
            usage={"output_tokens": 5},
            provider_usage={"wanglab_request_purpose": "chat"},
            cost={"new_api_quota": 100, "total_price": 0.0002},
            db=session,
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-run-a",
            step_key="relay:tags",
            idempotency_key="usage:tags",
            usage={},
            provider_usage={"wanglab_request_purpose": "chat-tags"},
            cost={"new_api_quota": 25, "total_price": 0.00005},
            db=session,
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-run-a",
            step_key="relay:title",
            idempotency_key="usage:title",
            usage={},
            provider_usage={"wanglab_request_purpose": "session-title"},
            cost={"new_api_quota": 50, "total_price": 0.0001},
            db=session,
        )

        all_totals = Agents.usage_totals(run.id, db=session)
        turn_totals = Agents.usage_totals(
            run.id,
            db=session,
            include_metadata=False,
        )

        assert all_totals["new_api_quota"] == 175
        assert all_totals["total_price"] == pytest.approx(0.00035)
        assert turn_totals["new_api_quota"] == 100
        assert turn_totals["total_price"] == pytest.approx(0.0002)


def test_usage_totals_uses_exact_native_tokens_until_receipt_settles():
    from open_webui.utils.new_api_billing import authoritative_new_api_cost, new_api_log_usage

    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        _record_token_receipt(session, run, "earlier-request", (10, 90, 5))
        native, _ = Agents.record_usage(
            run_id=run.id, user_id=run.user_id, provider="relay",
            provider_response_id="response-final", step_key="9:13",
            idempotency_key="usage:response-final",
            usage={
                "uncached_input_tokens": 4621, "cache_read_tokens": 114352,
                "output_tokens": 2330, "reasoning_tokens": 12, "total_tokens": 121303,
            },
            cost={"total_price": 99}, db=session,
        )
        receipt, _ = Agents.record_usage(
            run_id=run.id, user_id=run.user_id, provider="relay",
            provider_response_id="response-final", step_key="relay:response-final",
            idempotency_key="usage:request-final", usage={},
            provider_usage={
                "new_api_request_id": "request-final", "new_api_billing_pending": True,
            }, db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        pending = Agents.usage_totals(run.id, db=session)
        assert pending["uncached_input_tokens"] == 4631
        assert pending["cache_read_tokens"] == 114442
        assert pending["output_tokens"] == 2335
        assert pending["reasoning_tokens"] == 12
        assert pending["new_api_billing_pending"] is True
        assert "total_price" not in pending
        assert pending["new_api_quota"] == 5000
        assert session.get(AgentUsage, receipt.id).output_tokens == 0
        assert session.query(AgentUsage).count() == 3
        bill = Agents.billing_summary(run.session_id, run.user_id, db=session)
        assert bill["state"] == "pending"
        assert bill["conversationCost"] == "0.01"
        assert "turnUsages" not in bill

        log = {
            "request_id": "request-final", "prompt_tokens": 118973,
            "completion_tokens": 2331, "total_tokens": 121304, "quota": 10000,
            "prompt_tokens_details": {"cached_tokens": 114352},
        }
        usage = new_api_log_usage(log)
        settled, created = Agents.record_usage(
            run_id=run.id, user_id=run.user_id, provider="relay",
            provider_response_id="response-final", step_key="relay:response-final",
            idempotency_key="usage:request-final", usage=usage,
            provider_usage={**usage["provider_usage"], "new_api_request_id": "request-final",
                            "new_api_billing_source": "new_api"},
            cost=authoritative_new_api_cost(usage), db=session,
        )
        assert not created and settled.id == receipt.id

        totals = Agents.usage_totals(run.id, db=session)
        assert totals["output_tokens"] == 2336
        assert totals["uncached_input_tokens"] == pending["uncached_input_tokens"]
        assert totals["cache_read_tokens"] == pending["cache_read_tokens"]
        assert totals["reasoning_tokens"] == 0
        assert "new_api_billing_pending" not in totals
        assert totals["total_price"] == pytest.approx(0.02)
        assert totals["new_api_quota"] == 15000
        assert session.get(AgentUsage, native.id).output_tokens == 2330
        assert session.query(AgentUsage).count() == 3
        bill = Agents.billing_summary(run.session_id, run.user_id, db=session)
        assert bill["state"] == "settled"
        assert bill["conversationCost"] == "0.03"
        assert bill["turnUsages"]["1"]["outputTokens"] == 2336


@pytest.mark.parametrize("case", [
    "missing", "different-response", "different-provider", "duplicate-native", "duplicate-receipt",
])
def test_pending_usage_does_not_guess_native_receipt_matches(case):
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        for index in range(2 if case == "duplicate-native" else 1):
            Agents.record_usage(
                run_id=run.id, user_id=run.user_id,
                provider="other-provider" if case == "different-provider" else "relay",
                provider_response_id=(
                    None if case == "missing" else
                    "other-response" if case == "different-response" else "response-final"
                ),
                step_key=f"1:{index + 1}", idempotency_key=f"native:{index}",
                usage={"output_tokens": 2330}, cost={"total_price": 99}, db=session,
            )
        for index in range(2 if case == "duplicate-receipt" else 1):
            Agents.record_usage(
                run_id=run.id, user_id=run.user_id, provider="relay",
                provider_response_id="response-final", step_key=f"relay:{index}",
                idempotency_key=f"receipt:{index}", usage={},
                provider_usage={"new_api_request_id": f"request:{index}",
                                "new_api_billing_pending": True}, db=session,
            )

        totals = Agents.usage_totals(run.id, db=session)

        assert totals["output_tokens"] == 0
        assert totals["new_api_billing_pending"] is True
        assert "total_price" not in totals


def test_billing_summary_uses_one_settled_price_alias_per_receipt():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.record_usage(
            run_id=first.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="1:1",
            idempotency_key="usage:first-main",
            usage={"output_tokens": 5},
            provider_usage={
                "wanglab_request_purpose": "chat",
                "new_api_request_id": "req-first-main",
                "new_api_billing_source": "new_api",
            },
            cost={
                "total_price": 0.2,
                "total_cost": 0.2,
                "cost": 0.2,
                "new_api_quota": 100000,
                "new_api_request_id": "req-first-main",
                "new_api_billing_source": "new_api",
            },
            db=session,
        )
        Agents.record_usage(
            run_id=first.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="relay:title",
            idempotency_key="usage:first-title",
            usage={"output_tokens": 1},
            provider_usage={
                "wanglab_request_purpose": "session-title",
                "new_api_request_id": "req-first-title",
                "new_api_billing_source": "new_api",
                "wanglab_credit_model_id": "title-model",
            },
            cost={
                "total_price": 0.05,
                "new_api_quota": 25000,
                "new_api_request_id": "req-first-title",
                "new_api_billing_source": "new_api",
            },
            db=session,
        )
        Agents.finish_run(first.id, "completed", db=session)

        second = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-b",
        )
        session.get(AgentRun, first.id).created_at = 1
        session.get(AgentRun, second.id).created_at = 2
        session.commit()
        Agents.record_usage(
            run_id=second.id,
            user_id="user-a",
            provider="wanglab-run-b",
            step_key="2:1",
            idempotency_key="usage:second-main",
            usage={"output_tokens": 7},
            provider_usage={
                "wanglab_request_purpose": "chat",
                "new_api_request_id": "req-second-main",
                "new_api_billing_source": "new_api",
            },
            cost={
                "total_price": 0.3,
                "new_api_quota": 150000,
                "new_api_request_id": "req-second-main",
                "new_api_billing_source": "new_api",
            },
            db=session,
        )

        assert Agents.billing_summary(second.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": second.current_turn,
            "active": True,
            "turnCost": "0.3",
            "turnCosts": {"1": "0.3"},
            "conversationCost": "0.55",
            "modelCosts": {"model": "0.5", "title-model": "0.05"},
            "currency": "CNY",
        }

        Agents.finish_run(second.id, "completed", db=session)

        assert Agents.billing_summary(second.session_id, "user-a", db=session) == {
            "state": "settled",
            "turn": second.current_turn,
            "turnCost": "0.3",
            "turnCosts": {"1": "0.3"},
            "conversationCost": "0.55",
            "modelCosts": {"model": "0.5", "title-model": "0.05"},
            "currency": "CNY",
        }


def test_billing_summary_never_turns_a_pending_receipt_into_zero():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="1:1",
            idempotency_key="usage:pending",
            usage={"output_tokens": 5},
            provider_usage={"new_api_billing_pending": True},
            cost={"new_api_billing_pending": True},
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        assert Agents.billing_summary(run.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": run.current_turn,
            "active": False,
            "turnCost": "0",
            "turnCosts": {},
            "conversationCost": "0",
            "currency": "CNY",
        }


def test_billing_summary_exposes_zero_cost_while_first_turn_is_active():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )

        assert Agents.billing_summary(run.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": run.current_turn,
            "active": True,
            "turnCost": "0",
            "turnCosts": {},
            "conversationCost": "0",
            "currency": "CNY",
        }


def test_billing_summary_keeps_previous_turn_total_before_next_receipt():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.record_usage(
            run_id=first.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="relay:first",
            idempotency_key="usage:first",
            usage={},
            provider_usage={
                "new_api_request_id": "req-first",
                "new_api_billing_source": "new_api",
            },
            cost={
                "new_api_request_id": "req-first",
                "new_api_billing_source": "new_api",
                "total_price": 0.55,
                "new_api_quota": 275000,
            },
            db=session,
        )
        Agents.finish_run(first.id, "completed", db=session)
        second = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-b",
        )
        session.get(AgentRun, first.id).created_at = 1
        session.get(AgentRun, second.id).created_at = 2
        session.commit()

        assert Agents.billing_summary(second.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": second.current_turn,
            "active": True,
            "turnCost": "0",
            "turnCosts": {"1": "0.55"},
            "conversationCost": "0.55",
            "modelCosts": {"model": "0.55"},
            "currency": "CNY",
        }

        Agents.append_event(second.id, "prompt.accepted", {}, turn=2, db=session)
        admitted = Agents.billing_summary(second.session_id, "user-a", db=session)
        assert admitted["turn"] == 2
        assert admitted["turnCosts"] == {"1": "0.55"}
        assert admitted["conversationCost"] == "0.55"


def test_billing_summary_includes_same_chat_runs_from_other_dsh_sessions():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        first_session = session.get(AgentSession, first.session_id)
        fork_session = Agents.get_or_create_session(
            user_id="user-a",
            chat_id=None,
            model_id="model",
            protocol="openai-completions",
            workspace_id=first_session.workspace_id,
            harness_session_id="fork-session",
            db=session,
        )
        fork, created = Agents.create_run(
            session_id=fork_session.id,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-fork",
            model_id="model",
            protocol="openai-completions",
            request_payload="encrypted",
            parent_run_id=first.id,
            db=session,
        )
        assert created
        session.get(AgentRun, first.id).created_at = 1
        session.get(AgentRun, fork.id).created_at = 2
        session.commit()
        for run, request_id, price in (
            (first, "req-first", 0.1),
            (fork, "req-fork", 0.2),
        ):
            Agents.record_usage(
                run_id=run.id,
                user_id="user-a",
                provider="wanglab-run-a",
                step_key=f"relay:{request_id}",
                idempotency_key=f"usage:{request_id}",
                usage={},
                provider_usage={
                    "new_api_request_id": request_id,
                    "new_api_billing_source": "new_api",
                },
                cost={
                    "new_api_request_id": request_id,
                    "new_api_billing_source": "new_api",
                    "total_price": price,
                    "new_api_quota": int(price * 500000),
                },
                db=session,
            )
            Agents.finish_run(run.id, "completed", db=session)

        assert Agents.billing_summary(fork.session_id, "user-a", db=session) == {
            "state": "settled",
            "turn": fork.current_turn,
            "turnCost": "0.2",
            "turnCosts": {"1": "0.2"},
            "conversationCost": "0.3",
            "modelCosts": {"model": "0.3"},
            "currency": "CNY",
        }


def test_billing_summary_ignores_dsh_token_mirrors_without_hiding_new_api_cost():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        for index in range(2):
            Agents.record_usage(
                run_id=run.id,
                user_id="user-a",
                provider="wanglab-run-a",
                provider_response_id=f"response-{index}",
                step_key=f"1:{index + 1}",
                idempotency_key=f"usage:response-{index}",
                usage={"output_tokens": index + 1},
                provider_usage={},
                cost={"total_price": 99},
                db=session,
            )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="relay:main",
            idempotency_key="relay-cost:main",
            usage={},
            provider_usage={
                "wanglab_request_purpose": "chat",
                "new_api_request_id": "req-main",
                "new_api_billing_source": "new_api",
            },
            cost={
                "new_api_request_id": "req-main",
                "new_api_billing_source": "new_api",
                "total_price": 0.043730,
                "new_api_quota": 21865,
            },
            db=session,
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="relay:title",
            idempotency_key="relay-cost:title",
            usage={},
            provider_usage={
                "wanglab_request_purpose": "session-title",
                "new_api_request_id": "req-title",
                "new_api_billing_source": "new_api",
            },
            cost={
                "new_api_request_id": "req-title",
                "new_api_billing_source": "new_api",
                "total_price": 0.000088,
                "new_api_quota": 44,
            },
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        assert Agents.billing_summary(run.session_id, "user-a", db=session) == {
            "state": "settled",
            "turn": run.current_turn,
            "turnCost": "0.04373",
            "turnCosts": {"1": "0.04373"},
            "conversationCost": "0.043818",
            "modelCosts": {"model": "0.043818"},
            "currency": "CNY",
        }


def test_billing_summary_keeps_identified_receipt_without_price_pending():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="relay:main",
            idempotency_key="relay-cost:main",
            usage={},
            provider_usage={"new_api_request_id": "req-main"},
            cost={"new_api_request_id": "req-main"},
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        assert Agents.billing_summary(run.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": run.current_turn,
            "active": False,
            "turnCost": "0",
            "turnCosts": {},
            "conversationCost": "0",
            "currency": "CNY",
        }


def test_billing_summary_keeps_token_mirror_without_receipt_pending():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.record_usage(
            run_id=run.id,
            user_id="user-a",
            provider="wanglab-run-a",
            step_key="1:1",
            idempotency_key="usage:1:1",
            usage={"output_tokens": 5},
            provider_usage={},
            cost={},
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        assert Agents.billing_summary(run.session_id, "user-a", db=session) == {
            "state": "pending",
            "turn": run.current_turn,
            "active": False,
            "turnCost": "0",
            "turnCosts": {},
            "conversationCost": "0",
            "currency": "CNY",
        }


def _record_token_receipt(session, run, request_id, counts, *, pending=False, purpose=None):
    uncached, cached, output = counts
    provider_usage = {
        "new_api_request_id": request_id,
        "new_api_billing_source": "new_api",
    }
    if pending:
        provider_usage["new_api_billing_pending"] = True
    else:
        provider_usage["new_api_log"] = {
            "request_id": request_id,
            "prompt_tokens": uncached + cached,
            "completion_tokens": output,
            "other": {"cache_tokens": cached},
        }
    if purpose:
        provider_usage["wanglab_request_purpose"] = purpose
    return Agents.record_usage(
        run_id=run.id, user_id=run.user_id, provider="relay",
        step_key=f"relay:{request_id}", idempotency_key=f"receipt:{request_id}",
        usage={
            "uncached_input_tokens": uncached,
            "cache_read_tokens": cached,
            "output_tokens": output,
        },
        provider_usage=provider_usage,
        cost={
            "new_api_request_id": request_id,
            "new_api_billing_source": "new_api",
            "new_api_quota": 5000,
        } if not pending else {},
        db=session,
    )


@pytest.mark.parametrize("model,expected", [("gpt-6-sol", "1.05"), ("gpt-6.1-sol", "1.05"), ("gpt-image-2.5", "1")])
def test_billing_summary_matches_the_settled_receipt(model, expected):
    from open_webui.utils.billing_settings import BillingSettings
    from open_webui.utils.new_api_billing import authoritative_new_api_cost, new_api_log_usage

    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        receipt = new_api_log_usage({
            "request_id": "settled", "model_name": model, "quota": 500_000,
            "prompt_tokens": 100, "completion_tokens": 10,
        }, settings=BillingSettings(default_multiplier="1.05"))
        Agents.record_usage(
            run_id=run.id, user_id="user-a", provider="relay",
            step_key="relay:settled", idempotency_key="receipt:settled",
            usage=receipt, provider_usage=receipt, cost=authoritative_new_api_cost(receipt),
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)

        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["state"] == "settled"
        assert summary["turnCost"] == summary["conversationCost"] == expected
        assert summary["turnCosts"] == {"1": expected}


@pytest.mark.parametrize("second_reasoning", [None, 0, 2, 20])
def test_billing_turn_tokens_preserve_complete_receipt_reasoning_without_double_count(second_reasoning):
    from open_webui.utils.new_api_billing import authoritative_new_api_cost, new_api_log_usage

    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        for index, (prompt, cached, output, reasoning) in enumerate([(100, 20, 10, 4), (50, 10, 6, second_reasoning)]):
            log = {"request_id": f"reasoning-{index}", "prompt_tokens": prompt,
                   "completion_tokens": output, "total_tokens": prompt + output, "quota": 5000,
                   "prompt_tokens_details": {"cached_tokens": cached}}
            if reasoning is not None:
                log["completion_tokens_details"] = {"reasoning_tokens": reasoning}
            usage = new_api_log_usage(log)
            Agents.record_usage(run_id=run.id, user_id="user-a", provider="relay",
                                step_key=f"relay:reasoning-{index}", idempotency_key=f"receipt:reasoning-{index}",
                                usage=usage, provider_usage=usage, cost=authoritative_new_api_cost(usage), db=session)
        Agents.finish_run(run.id, "completed", db=session)
        expected = {"uncachedInputTokens": 120, "cacheReadTokens": 30, "cacheWriteTokens": 0,
                    "outputTokens": 16, "totalTokens": 166}
        if second_reasoning is not None and second_reasoning <= 6:
            expected["reasoningTokens"] = 4 + second_reasoning
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["turnUsages"] == {"1": expected}
        assert summary["conversationUsage"] == expected


def test_billing_turn_tokens_include_search_without_native_mirrors_or_titles():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        # Recorded Astra turn: two main calls and four hosted-search calls.
        counts = [
            (4227, 0, 225), (10274, 0, 3031),
            (33136, 3968, 1580), (9016, 3584, 1686),
            (16876, 3968, 1097), (8501, 3968, 595),
        ]
        for index, value in enumerate(counts):
            _record_token_receipt(session, run, f"request-{index}", value)
        for step, (uncached, cached, output) in enumerate(counts[:2], 1):
            Agents.record_usage(
                run_id=run.id, user_id="user-a", provider="native",
                step_key=f"1:{step}", idempotency_key=f"usage:1:{step}",
                usage={"uncached_input_tokens": uncached, "cache_read_tokens": cached, "output_tokens": output},
                db=session,
            )
        _record_token_receipt(session, run, "title", (247, 0, 10), purpose="session-title")
        Agents.finish_run(run.id, "completed", db=session)

        expected = {
            "uncachedInputTokens": 82030, "cacheReadTokens": 15488,
            "cacheWriteTokens": 0, "outputTokens": 8214, "totalTokens": 105732,
        }
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["turnUsages"] == {"1": expected}
        assert summary["turnCost"] == "0.06"
        assert summary["conversationCost"] == "0.07"
        assert summary["conversationUsage"] == {
            **expected, "uncachedInputTokens": 82277,
            "outputTokens": 8224, "totalTokens": 105989,
        }
        assert round(expected["cacheReadTokens"] / (expected["totalTokens"] - expected["outputTokens"]) * 100, 1) == 15.9

        # A second row with the same request id cannot replace or add to its receipt.
        Agents.record_usage(
            run_id=run.id, user_id="user-a", provider="native",
            step_key="1:duplicate", idempotency_key="usage:duplicate",
            usage={"uncached_input_tokens": 999999, "total_tokens": 999999},
            provider_usage={"new_api_request_id": "request-0", "new_api_billing_source": "new_api"},
            db=session,
        )
        assert Agents.billing_summary(run.session_id, "user-a", db=session)["turnUsages"] == {"1": expected}
        assert Agents.billing_summary(run.session_id, "user-a", db=session)["conversationUsage"] == summary["conversationUsage"]


def test_billing_turn_tokens_wait_for_receipts_and_use_authoritative_counters():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        _record_token_receipt(session, run, "main", (10, 90, 5))
        partial = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert "turnUsages" not in partial
        assert partial["conversationUsage"]["totalTokens"] == 105
        _record_token_receipt(session, run, "search", (900, 900, 900), pending=True)
        Agents.finish_run(run.id, "completed", db=session)
        partial = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert "turnUsages" not in partial
        assert partial["conversationUsage"]["totalTokens"] == 105

        _record_token_receipt(session, run, "search", (20, 80, 10))
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["turnUsages"] == {"1": {
            "uncachedInputTokens": 30, "cacheReadTokens": 170,
            "cacheWriteTokens": 0, "outputTokens": 15, "totalTokens": 215,
        }}
        assert summary["state"] == "settled"
        assert summary["conversationUsage"] == summary["turnUsages"]["1"]


def test_billing_turn_tokens_reread_anthropic_cache_buckets_from_stored_json():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        Agents.record_usage(
            run_id=run.id, user_id="user-a", provider="relay",
            step_key="relay:anthropic", idempotency_key="receipt:anthropic",
            usage={"uncached_input_tokens": 0, "cache_read_tokens": 201873, "output_tokens": 72},
            provider_usage={
                "new_api_request_id": "req-anthropic",
                "new_api_billing_source": "new_api",
                "new_api_log": {
                    "request_id": "req-anthropic", "prompt_tokens": 2, "completion_tokens": 72,
                    "other": {
                        "usage_semantic": "anthropic", "cache_tokens": 201873,
                        "cache_write_tokens": 5160, "cache_creation_tokens": 5160,
                    },
                },
            },
            cost={
                "new_api_request_id": "req-anthropic",
                "new_api_billing_source": "new_api",
                "new_api_quota": 5000,
            }, db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["turnUsages"] == {"1": {
            "uncachedInputTokens": 2, "cacheReadTokens": 201873, "cacheWriteTokens": 5160,
            "outputTokens": 72, "totalTokens": 207107,
        }}
        assert summary["turnCost"] == "0.01"
        assert summary["conversationUsage"] == summary["turnUsages"]["1"]


def test_billing_turn_tokens_do_not_include_other_users_or_chats():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([_chat("chat-a", "user-a"), _chat("chat-b", "user-a"), _chat("chat-c", "user-b")])
        session.commit()
        owner = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        _record_token_receipt(session, owner, "owned", (10, 90, 5))
        Agents.finish_run(owner.id, "completed", db=session)
        for user_id, chat_id in (("user-a", "chat-b"), ("user-b", "chat-c")):
            run = _run(session, user_id=user_id, chat_id=chat_id, message_id="other")
            _record_token_receipt(session, run, "unrelated", (10000, 90000, 5000))
            Agents.finish_run(run.id, "completed", db=session)
        assert Agents.billing_summary(owner.session_id, "user-a", db=session)["turnUsages"]["1"]["totalTokens"] == 105
        assert Agents.billing_summary(owner.session_id, "user-a", db=session)["conversationUsage"]["totalTokens"] == 105
        assert Agents.billing_summary(owner.session_id, "user-b", db=session) == {"state": "empty"}


def test_conversation_totals_read_nested_historical_title_receipts():
    from open_webui.utils.new_api_billing import new_api_log_usage

    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="main")
        _record_token_receipt(session, run, "answer", (20, 80, 5))
        title = new_api_log_usage({
            "request_id": "title", "model_name": "gpt-6-sol", "quota": 50,
            "prompt_tokens": 10, "completion_tokens": 2, "other": {"cache_tokens": 4},
        })
        Agents.record_usage(
            run_id=run.id, user_id="user-a", provider="new-api:title", step_key="title:title",
            idempotency_key="title:title", usage=title,
            provider_usage={**title, "wanglab_request_purpose": "session-title"},
            cost={"new_api_request_id": "title", "new_api_billing_source": "new_api", "new_api_quota": 50},
            db=session,
        )
        Agents.finish_run(run.id, "completed", db=session)
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["conversationUsage"] == {
            "uncachedInputTokens": 26, "cacheReadTokens": 84, "cacheWriteTokens": 0,
            "outputTokens": 7, "totalTokens": 117,
        }
        assert summary["turnUsages"]["1"]["totalTokens"] == 105
        assert summary["conversationCost"] == "0.0101"


def test_billing_summary_restores_turns_and_replaces_an_edited_suffix():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        for index, (turn, price) in enumerate(((1, 0.1), (2, 0.2), (3, 0.3), (2, 0.4)), 1):
            run = _run(session, user_id="user-a", chat_id="chat-a", message_id=f"message-{index}")
            row = session.get(AgentRun, run.id)
            row.created_at = index
            row.current_turn = turn
            session.commit()
            Agents.record_usage(
                run_id=run.id, user_id="user-a", provider="relay",
                step_key=f"relay:{index}", idempotency_key=f"receipt:{index}",
                usage={"uncached_input_tokens": index, "output_tokens": 1, "total_tokens": index + 1},
                provider_usage={"new_api_request_id": f"request-{index}", "new_api_billing_source": "new_api"},
                cost={
                    "new_api_request_id": f"request-{index}",
                    "new_api_billing_source": "new_api",
                    "total_price": price,
                    "new_api_quota": int(price * 500_000),
                }, db=session,
            )
            Agents.finish_run(run.id, "completed", db=session)
            if index == 3:
                summary = Agents.billing_summary(run.session_id, "user-a", db=session)
                assert summary["turnCosts"] == {"1": "0.1", "2": "0.2", "3": "0.3"}
                assert {key: value["totalTokens"] for key, value in summary["turnUsages"].items()} == {"1": 2, "2": 3, "3": 4}
        summary = Agents.billing_summary(run.session_id, "user-a", db=session)
        assert summary["turnCosts"] == {"1": "0.1", "2": "0.4"}
        assert {key: value["totalTokens"] for key, value in summary["turnUsages"].items()} == {"1": 2, "2": 5}
        assert summary["conversationCost"] == "1"
        assert summary["modelCosts"] == {"model": "1"}
        assert summary["conversationUsage"] == {
            "uncachedInputTokens": 10, "cacheReadTokens": 0, "cacheWriteTokens": 0,
            "outputTokens": 4, "totalTokens": 14,
        }
        assert Agents.billing_summary(run.session_id, "user-b", db=session) == {"state": "empty"}


def test_conversation_usage_retains_stopped_requests_across_model_sessions_and_excludes_branch_history():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([_chat("chat-a", "user-a"), _chat("branch", "user-a")])
        session.commit()
        first = _run(session, user_id="user-a", chat_id="chat-a", message_id="first")
        _record_token_receipt(session, first, "stopped", (20, 80, 7), pending=True)
        Agents.finish_run(first.id, "cancelled", db=session)
        pending = Agents.billing_summary(first.session_id, "user-a", db=session)
        assert "conversationUsage" not in pending

        _record_token_receipt(session, first, "stopped", (20, 80, 7))
        switched_session = Agents.get_or_create_session(
            user_id="user-a", chat_id="chat-a", model_id="second-model",
            protocol="anthropic", workspace_id="workspace-user-a", db=session,
        )
        second, created = Agents.create_run(
            session_id=switched_session.id, user_id="user-a", chat_id="chat-a",
            message_id="second", model_id="second-model", protocol="anthropic",
            request_payload="encrypted", db=session,
        )
        assert created
        _record_token_receipt(session, second, "after-switch", (40, 160, 13))
        Agents.finish_run(second.id, "completed", db=session)
        summary = Agents.billing_summary(second.session_id, "user-a", db=session)
        assert summary["conversationUsage"] == {
            "uncachedInputTokens": 60, "cacheReadTokens": 240,
            "cacheWriteTokens": 0, "outputTokens": 20, "totalTokens": 320,
        }
        assert summary["conversationCost"] == "0.02"
        assert summary["modelCosts"] == {"model": "0.01", "second-model": "0.01"}

        branch = _run(session, user_id="user-a", chat_id="branch", message_id="branch-message")
        _record_token_receipt(session, branch, "branch-only", (3, 17, 2))
        Agents.finish_run(branch.id, "completed", db=session)
        fork_summary = Agents.billing_summary(branch.session_id, "user-a", db=session)
        assert fork_summary["conversationCost"] == "0.01"
        assert fork_summary["modelCosts"] == {"model": "0.01"}
        assert fork_summary["conversationUsage"]["totalTokens"] == 22
        assert Agents.billing_summary(first.session_id, "user-a", db=session)["conversationUsage"] == summary["conversationUsage"]


def test_billing_edit_removes_stale_turn_receipts_before_new_output_arrives():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(session, user_id="user-a", chat_id="chat-a", message_id="first")
        _record_token_receipt(session, first, "original", (20, 80, 5))
        Agents.finish_run(first.id, "completed", db=session)
        edited = _run(session, user_id="user-a", chat_id="chat-a", message_id="edited")
        row = session.get(AgentRun, edited.id)
        row.current_turn = 1
        row.created_at = first.created_at + 1
        session.commit()
        Agents.append_event(edited.id, "prompt.accepted", {}, turn=1, db=session)
        summary = Agents.billing_summary(edited.session_id, "user-a", db=session)
        assert summary["state"] == "pending"
        assert summary["turnCosts"] == {}
        assert "turnUsages" not in summary
        assert summary["conversationCost"] == "0.01"
        assert summary["conversationUsage"]["totalTokens"] == 105


def test_image_turn_options_restore_actual_settings_and_replace_an_edited_turn():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        for index, (turn, resolution, aspect) in enumerate(((1, "2K", "16:9"), (2, "1K", "auto"), (1, "1K", "1:1")), 1):
            run = _run(session, user_id="user-a", chat_id="chat-a", message_id=f"image-{index}")
            row = session.get(AgentRun, run.id)
            row.created_at = index
            row.current_turn = turn
            row.config = {**row.config, "generation_options": {"model": "untrusted-alias", "imageGeneration": {"resolution": resolution, "aspectRatio": aspect}}}
            session.commit()
            _record_token_receipt(session, run, f"image-receipt-{index}", (10, 0, 5))
            Agents.finish_run(run.id, "completed", db=session)
            summary = Agents.billing_summary(run.session_id, "user-a", db=session)
            assert summary["turnOptions"][str(turn)] == {"model": run.model_id, "imageGeneration": {"resolution": resolution, "aspectRatio": aspect}}
        assert list(summary["turnOptions"]) == ["1"]
        assert Agents.billing_summary(run.session_id, "user-b", db=session) == {"state": "empty"}


def test_sqlite_concurrent_event_sequences_are_atomic(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-events.db")
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")

    def append(index: int) -> int:
        with Session(engine, expire_on_commit=False) as session:
            return Agents.append_event(
                run.id,
                "test.concurrent",
                {"index": index},
                db=session,
            ).seq

    with ThreadPoolExecutor(max_workers=16) as executor:
        sequences = list(executor.map(append, range(100)))

    assert sorted(sequences) == list(range(100))


def test_sqlite_concurrent_dedupe_does_not_consume_sequences(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-dedupe.db")
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")

    def append(_index: int) -> tuple[str, int]:
        with Session(engine, expire_on_commit=False) as session:
            event = Agents.append_event(
                run.id,
                "test.deduplicated",
                {},
                dedupe_key="same-event",
                db=session,
            )
            return event.event_id, event.seq

    with ThreadPoolExecutor(max_workers=16) as executor:
        results = list(executor.map(append, range(50)))

    assert len({event_id for event_id, _seq in results}) == 1
    assert {seq for _event_id, seq in results} == {0}
    with Session(engine, expire_on_commit=False) as session:
        agent_session = session.get(AgentSession, run.session_id)
        assert agent_session is not None and agent_session.last_event_seq == 0


def test_sqlite_finish_and_event_append_keep_contiguous_sequences(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-finish.db")
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        claimed = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert claimed is not None

    def append(index: int):
        with Session(engine, expire_on_commit=False) as session:
            try:
                return Agents.append_event(
                    run.id,
                    "test.concurrent",
                    {"index": index},
                    lease_owner="worker-a",
                    lease_generation=claimed.lease_generation,
                    db=session,
                )
            except AgentLeaseLost:
                return None

    def finish():
        with Session(engine, expire_on_commit=False) as session:
            return Agents.finish_run(
                run.id,
                "completed",
                lease_owner="worker-a",
                lease_generation=claimed.lease_generation,
                db=session,
            )

    with ThreadPoolExecutor(max_workers=16) as executor:
        futures = [executor.submit(append, index) for index in range(50)]
        futures.append(executor.submit(finish))
        results = [future.result() for future in futures]

    assert results[-1] is not None and results[-1].status == "completed"
    with Session(engine, expire_on_commit=False) as session:
        events, _ = Agents.list_events(
            run.session_id,
            user_id="user-a",
            after_seq=-1,
            limit=100,
            db=session,
        )
        assert [event.seq for event in events] == list(range(len(events)))
        assert events[-1].type == "run.completed"
        agent_session = session.get(AgentSession, run.session_id)
        assert agent_session is not None
        assert agent_session.last_event_seq == len(events) - 1


def test_sqlite_concurrent_context_checkpoint_has_one_winner(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-context.db")
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")

    def checkpoint(index: int):
        with Session(engine, expire_on_commit=False) as session:
            return Agents.commit_context_checkpoint(
                run_id=run.id,
                state={"summary": f"summary-{index}"},
                expected_version=0,
                event_data={"index": index},
                dedupe_key=f"checkpoint-{index}",
                db=session,
            )

    with ThreadPoolExecutor(max_workers=16) as executor:
        results = list(executor.map(checkpoint, range(20)))

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert winners[0].seq == 0
    with Session(engine, expire_on_commit=False) as session:
        agent_session = session.get(AgentSession, run.session_id)
        assert agent_session is not None
        assert agent_session.context_version == 1
        assert agent_session.context_source_seq == 0
        assert agent_session.last_event_seq == 0
        projection = session.get(AgentProjection, (run.session_id, "context"))
        assert projection is not None and projection.event_seq == 0


def test_lease_generation_fences_replaced_worker_writes():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        first = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert first is not None
        assert Agents.mark_run_running(
            run.id,
            "worker-a",
            first.lease_generation,
            90_000,
            db=session,
        )

        stored = session.get(AgentRun, run.id)
        stored.lease_expires_at = 1
        session.commit()
        assert (
            Agents.heartbeat_run(
                run.id,
                "worker-a",
                first.lease_generation,
                90_000,
                db=session,
            )
            is False
        )
        recovered_ids, next_cursor, has_more = Agents.recover_expired_runs(
            3, db=session
        )
        assert recovered_ids == [run.id]
        assert next_cursor is None
        assert has_more is False

        second = Agents.claim_run(run.id, "worker-b", 90_000, db=session)
        assert second is not None
        assert second.lease_generation > first.lease_generation

        with pytest.raises(AgentLeaseLost):
            Agents.append_event(
                run.id,
                "stale.write",
                {},
                lease_owner="worker-a",
                lease_generation=first.lease_generation,
                db=session,
            )
        with pytest.raises(AgentLeaseLost):
            Agents.finish_run(
                run.id,
                "completed",
                lease_owner="worker-a",
                lease_generation=first.lease_generation,
                db=session,
            )

        event = Agents.append_event(
            run.id,
            "current.write",
            {},
            lease_owner="worker-b",
            lease_generation=second.lease_generation,
            db=session,
        )
        assert event.type == "current.write"


def test_expire_run_lease_hands_owned_run_to_recovery():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        claimed = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert claimed is not None
        assert Agents.mark_run_running(
            run.id,
            "worker-a",
            claimed.lease_generation,
            90_000,
            db=session,
        )

        assert Agents.expire_run_lease(
            run.id,
            "worker-a",
            claimed.lease_generation,
            db=session,
        )
        assert not Agents.expire_run_lease(
            run.id,
            "stale-worker",
            claimed.lease_generation,
            db=session,
        )
        recovered_ids, _cursor, _has_more = Agents.recover_expired_runs(3, db=session)
        assert recovered_ids == [run.id]
        recovered = Agents.get_run(run.id, db=session)
        assert recovered is not None and recovered.status == "queued"


def test_recovery_returns_database_queued_runs_missing_from_redis():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([_chat("chat-a", "user-a"), _chat("chat-b", "user-b")])
        session.commit()
        run_a = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        run_b = _run(session, user_id="user-b", chat_id="chat-b", message_id="msg-b")

        recovered_ids, next_cursor, has_more = Agents.recover_expired_runs(
            3, db=session
        )
        assert set(recovered_ids) == {run_a.id, run_b.id}
        assert next_cursor is None
        assert has_more is False


def test_recovery_pages_all_database_queued_runs():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        expected_ids = set()
        for index in range(5):
            chat_id = f"chat-{index}"
            user_id = f"user-{index}"
            session.add(_chat(chat_id, user_id))
            session.commit()
            expected_ids.add(
                _run(
                    session,
                    user_id=user_id,
                    chat_id=chat_id,
                    message_id=f"msg-{index}",
                ).id
            )

        recovered_ids = []
        cursor = None
        while True:
            page_ids, cursor, has_more = Agents.recover_expired_runs(
                3,
                cursor=cursor,
                limit=2,
                db=session,
            )
            recovered_ids.extend(page_ids)
            if not has_more:
                assert cursor is None
                break
            assert cursor is not None

        assert set(recovered_ids) == expected_ids
        assert len(recovered_ids) == len(expected_ids)


def test_create_run_reuses_message_and_rejects_parallel_session_run():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )

        duplicate, created = Agents.create_run(
            session_id=first.session_id,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
            model_id="model",
            protocol="openai-completions",
            request_payload="encrypted",
            db=session,
        )
        assert created is False
        assert duplicate.id == first.id

        with pytest.raises(AgentRunConflict) as error:
            Agents.create_run(
                session_id=first.session_id,
                user_id="user-a",
                chat_id="chat-a",
                message_id="msg-b",
                model_id="model",
                protocol="openai-completions",
                request_payload="encrypted",
                db=session,
            )
        assert error.value.code == "agent_session_run_active"
        assert error.value.run_id == first.id

        Agents.finish_run(first.id, "completed", db=session)
        completed, created = Agents.create_run(
            session_id=first.session_id,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
            model_id="model",
            protocol="openai-completions",
            request_payload="encrypted",
            db=session,
        )
        assert created is False
        assert completed.id == first.id
        assert completed.status == "completed"


def test_resume_cursor_does_not_replay_provider_across_compaction_checkpoint():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        Agents.append_event(
            run.id,
            "provider.completed",
            {"provider_call_id": "provider-a"},
            turn=1,
            step=1,
            replay_state="encrypted-provider-response",
            db=session,
        )
        assert Agents.get_resume_cursor(run.id, db=session)["kind"] == "response"

        Agents.append_event(
            run.id,
            "context.compaction.started",
            {"provider_call_id": "compaction-a", "purpose": "context-compaction"},
            turn=1,
            step=2,
            replay_state="encrypted-compaction-request",
            db=session,
        )
        cursor = Agents.get_resume_cursor(run.id, db=session)
        assert cursor["type"] == "context.compaction.started"
        assert cursor["kind"] == "none"

        Agents.append_event(
            run.id,
            "provider.started",
            {"provider_call_id": "compaction-a", "purpose": "context-compaction"},
            turn=1,
            step=3,
            replay_state="encrypted-compaction-provider-request",
            db=session,
        )
        cursor = Agents.get_resume_cursor(run.id, db=session)
        assert cursor["type"] == "provider.started"
        assert cursor["kind"] == "none"


def test_failed_message_run_is_a_terminal_idempotency_conflict():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        Agents.finish_run(run.id, "failed", error={"message": "upstream"}, db=session)

        with pytest.raises(AgentRunConflict) as error:
            Agents.create_run(
                session_id=run.session_id,
                user_id="user-a",
                chat_id="chat-a",
                message_id="msg-a",
                model_id="model",
                protocol="openai-completions",
                request_payload="encrypted",
                db=session,
            )

        assert error.value.code == "agent_message_run_terminal"
        assert error.value.status == "failed"


def test_tool_completion_uses_the_durable_job_idempotency_key():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        operation_key = "tool:1:2:0:canonical-arguments"
        job = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="terminal",
            label="run_command",
            idempotency_key=operation_key,
            turn=1,
            step=2,
            request={"call_id": "provider-call-a", "call_index": 0},
            db=session,
        )
        called = Agents.append_event(
            run.id,
            "tool.called",
            {"call_id": "provider-call-a"},
            turn=1,
            step=2,
            dedupe_key=f"{operation_key}:called",
            db=session,
        )

        first_event, first_job = Agents.commit_tool_completion(
            run_id=run.id,
            job_id=job.id,
            call_id="provider-call-a",
            name="run_command",
            turn=1,
            step=2,
            result="ok",
            job_result={"output": "ok"},
            db=session,
        )
        duplicate_event, duplicate_job = Agents.commit_tool_completion(
            run_id=run.id,
            job_id=job.id,
            call_id="provider-call-b",
            name="run_command",
            turn=1,
            step=2,
            result="must-not-replace",
            job_result={"output": "must-not-replace"},
            db=session,
        )

        assert duplicate_event.event_id == first_event.event_id
        assert duplicate_job.id == first_job.id
        assert first_event.data["idempotency_key"] == operation_key
        assert first_event.data["result"] == "ok"
        assert first_event.source_event_seqs == [called.seq]
        assert first_job.result == {"output": "ok"}
        assert session.query(AgentEvent).filter_by(run_id=run.id).count() == 2


def test_cancellation_and_run_finish_close_active_jobs():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        claimed = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert claimed is not None
        assert Agents.mark_run_running(
            run.id,
            "worker-a",
            claimed.lease_generation,
            90_000,
            db=session,
        )
        job = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="terminal",
            label="run_command",
            idempotency_key="tool:call-1",
            lease_owner="worker-a",
            lease_generation=claimed.lease_generation,
            db=session,
        )

        cancelling = Agents.request_cancel(run_id=run.id, user_id="user-a", db=session)
        assert cancelling is not None and cancelling.status == "cancelling"
        assert session.get(AgentJob, job.id).status == "cancelling"

        finished = Agents.finish_run(
            run.id,
            "cancelled",
            lease_owner="worker-a",
            lease_generation=claimed.lease_generation,
            db=session,
        )
        assert finished is not None and finished.status == "cancelled"
        assert session.get(AgentJob, job.id).status == "cancelled"


def test_provider_job_survives_run_boundary_and_finishes_from_next_run():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        first_run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        job = Agents.start_job(
            run_id=first_run.id,
            user_id="user-a",
            kind="subagent",
            label="background research",
            idempotency_key="dsh-job:chat-a:job-1",
            provider_job_id="job-1",
            request={"dsh_job": {"id": "job-1", "status": "running"}},
            db=session,
        )
        assert Agents.has_active_provider_jobs("user-a", db=session)
        assert Agents.has_active_provider_jobs(
            "user-a", run_id=first_run.id, db=session
        )

        Agents.finish_run(first_run.id, "completed", db=session)
        assert session.get(AgentJob, job.id).status == "running"

        second_run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-b",
        )
        claimed = Agents.claim_run(second_run.id, "worker-b", 90_000, db=session)
        assert claimed is not None
        Agents.mark_run_running(
            second_run.id,
            "worker-b",
            claimed.lease_generation,
            90_000,
            db=session,
        )
        reused = Agents.start_job(
            run_id=second_run.id,
            user_id="user-a",
            kind="subagent",
            label="background research",
            idempotency_key="dsh-job:chat-a:job-1",
            provider_job_id="job-1",
            request={"dsh_job": {"id": "job-1", "status": "completed"}},
            lease_owner="worker-b",
            lease_generation=claimed.lease_generation,
            db=session,
        )
        assert reused.id == job.id
        assert reused.run_id == first_run.id

        completed = Agents.finish_job(
            job.id,
            "completed",
            acting_run_id=second_run.id,
            result={"dsh_job": {"id": "job-1", "status": "completed"}},
            lease_owner="worker-b",
            lease_generation=claimed.lease_generation,
            db=session,
        )
        assert completed is not None and completed.status == "completed"
        assert not Agents.has_active_provider_jobs("user-a", db=session)
        listed = Agents.list_jobs(
            "user-a",
            session_id=second_run.session_id,
            db=session,
        )
        assert [item.id for item in listed] == [job.id]


def test_list_jobs_applies_live_first_order_before_limit():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        live = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="bash",
            label="old live",
            idempotency_key="job:live",
            db=session,
        )
        older_done = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="bash",
            label="older done",
            idempotency_key="job:older-done",
            db=session,
        )
        Agents.finish_job(older_done.id, "completed", db=session)
        newer_done = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="bash",
            label="newer done",
            idempotency_key="job:newer-done",
            db=session,
        )
        Agents.finish_job(newer_done.id, "completed", db=session)

        session.get(AgentJob, live.id).started_at = 100
        session.get(AgentJob, older_done.id).started_at = 200
        session.get(AgentJob, older_done.id).finished_at = 300
        session.get(AgentJob, newer_done.id).started_at = 400
        session.get(AgentJob, newer_done.id).finished_at = 500
        session.commit()

        listed = Agents.list_jobs(
            "user-a",
            session_id=run.session_id,
            limit=2,
            db=session,
        )

        assert [item.id for item in listed] == [live.id, newer_done.id]


def test_list_active_provider_jobs_is_scoped_to_user_and_session():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(
            [
                _chat("chat-a", "user-a"),
                _chat("chat-b", "user-a"),
                _chat("chat-c", "user-b"),
            ]
        )
        session.commit()
        matching_run = _run(
            session, user_id="user-a", chat_id="chat-a", message_id="msg-a"
        )
        other_session_run = _run(
            session, user_id="user-a", chat_id="chat-b", message_id="msg-b"
        )
        other_user_run = _run(
            session, user_id="user-b", chat_id="chat-c", message_id="msg-c"
        )
        matching = Agents.start_job(
            run_id=matching_run.id,
            user_id="user-a",
            kind="subagent",
            label="matching",
            idempotency_key="provider:matching",
            provider_job_id="provider-matching",
            db=session,
        )
        completed = Agents.start_job(
            run_id=matching_run.id,
            user_id="user-a",
            kind="subagent",
            label="completed",
            idempotency_key="provider:completed",
            provider_job_id="provider-completed",
            db=session,
        )
        Agents.finish_job(completed.id, "completed", db=session)
        Agents.start_job(
            run_id=matching_run.id,
            user_id="user-a",
            kind="terminal",
            label="ordinary",
            idempotency_key="tool:ordinary",
            db=session,
        )
        Agents.start_job(
            run_id=other_session_run.id,
            user_id="user-a",
            kind="subagent",
            label="other session",
            idempotency_key="provider:other-session",
            provider_job_id="provider-other-session",
            db=session,
        )
        Agents.start_job(
            run_id=other_user_run.id,
            user_id="user-b",
            kind="subagent",
            label="other user",
            idempotency_key="provider:other-user",
            provider_job_id="provider-other-user",
            db=session,
        )

        active = Agents.list_active_provider_jobs(
            "user-a", session_id=matching_run.session_id, db=session
        )

        assert [job.id for job in active] == [matching.id]


def test_durable_provider_settlement_only_finishes_matching_active_job_on_ended_run():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        job = Agents.start_job(
            run_id=run.id,
            user_id=run.user_id,
            kind="bash",
            label="background",
            idempotency_key=f"dsh-job:{run.harness_session_id}:bash-a",
            provider_job_id="bash-a",
            db=session,
        )
        settlement = {
            "jobId": "bash-a",
            "owner": run.harness_session_id,
            "status": "killed",
            "finishedAt": job.started_at + 1,
        }
        assert not Agents.finish_settled_provider_job(run, job.id, settlement, db=session)
        run = Agents.finish_run(run.id, "cancelled", db=session)
        assert not Agents.finish_settled_provider_job(
            run, job.id, {**settlement, "owner": "copied-history"}, db=session
        )
        assert not Agents.finish_settled_provider_job(
            run.model_copy(update={"user_id": "other-user"}), job.id, settlement, db=session
        )
        assert not Agents.finish_settled_provider_job(
            run, job.id, {**settlement, "jobId": "another-job"}, db=session
        )
        assert Agents.has_active_provider_jobs(run.user_id, run_id=run.id, db=session)
        assert Agents.finish_settled_provider_job(run, job.id, settlement, db=session)
        assert not Agents.finish_settled_provider_job(
            run, job.id, {**settlement, "status": "completed"}, db=session
        )
        assert not Agents.has_active_provider_jobs(run.user_id, run_id=run.id, db=session)
        saved = Agents.list_jobs(run.user_id, run_id=run.id, db=session)[0]
        assert saved.status == "cancelled"
        assert saved.finished_at == settlement["finishedAt"]
        assert saved.result["dsh_job"]["id"] == "bash-a"


def test_active_provider_job_resource_holds_are_paginated_and_workspace_scoped():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([_chat("chat-a", "user-a"), _chat("chat-b", "user-b")])
        session.commit()
        run_a = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        run_b = _run(session, user_id="user-b", chat_id="chat-b", message_id="msg-b")
        active_a = Agents.start_job(
            run_id=run_a.id,
            user_id="user-a",
            kind="subagent",
            label="active a",
            idempotency_key="provider:active-a",
            provider_job_id="provider-active-a",
            db=session,
        )
        active_b = Agents.start_job(
            run_id=run_b.id,
            user_id="user-b",
            kind="subagent",
            label="active b",
            idempotency_key="provider:active-b",
            provider_job_id="provider-active-b",
            db=session,
        )
        completed = Agents.start_job(
            run_id=run_a.id,
            user_id="user-a",
            kind="subagent",
            label="completed",
            idempotency_key="provider:completed-hold",
            provider_job_id="provider-completed-hold",
            db=session,
        )
        Agents.finish_job(completed.id, "completed", db=session)
        Agents.start_job(
            run_id=run_a.id,
            user_id="user-a",
            kind="terminal",
            label="ordinary",
            idempotency_key="tool:ordinary-hold",
            db=session,
        )

        first, cursor, has_more = Agents.list_active_provider_job_resource_holds(
            limit=1, db=session
        )
        assert has_more is True and cursor == first[0]["hold_id"]
        second, next_cursor, has_more = Agents.list_active_provider_job_resource_holds(
            cursor=cursor, limit=1, db=session
        )

        assert has_more is False and next_cursor is None
        holds = {item["hold_id"]: item for item in [*first, *second]}
        assert set(holds) == {active_a.id, active_b.id}
        assert holds[active_a.id]["workspace_id"] == "workspace-user-a"
        assert holds[active_b.id]["workspace_id"] == "workspace-user-b"


def test_provider_job_relay_state_tracks_activity_and_last_finish():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        provider_job = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="subagent",
            label="background",
            idempotency_key="provider:background",
            provider_job_id="subagent-1",
            db=session,
        )
        Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="terminal",
            label="ordinary",
            idempotency_key="tool:ordinary",
            db=session,
        )

        assert Agents.provider_job_relay_state("user-a", run_id=run.id, db=session) == (
            True,
            None,
        )

        finished = Agents.finish_job(provider_job.id, "completed", db=session)
        assert finished is not None and finished.finished_at is not None
        assert Agents.provider_job_relay_state("user-a", run_id=run.id, db=session) == (
            False,
            finished.finished_at,
        )
        assert Agents.provider_job_relay_state(
            "other-user", run_id=run.id, db=session
        ) == (False, None)


def test_recovery_and_cancel_leave_provider_jobs_owned_by_the_harness_session():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-a", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        claimed = Agents.claim_run(run.id, "worker-a", 90_000, db=session)
        assert claimed is not None
        Agents.mark_run_running(
            run.id,
            "worker-a",
            claimed.lease_generation,
            90_000,
            db=session,
        )
        job = Agents.start_job(
            run_id=run.id,
            user_id="user-a",
            kind="subagent",
            label="background research",
            idempotency_key="dsh-job:chat-a:job-1",
            provider_job_id="job-1",
            lease_owner="worker-a",
            lease_generation=claimed.lease_generation,
            db=session,
        )
        stored = session.get(AgentRun, run.id)
        stored.lease_expires_at = 1
        session.commit()

        recovered, _cursor, _has_more = Agents.recover_expired_runs(3, db=session)
        assert recovered == [run.id]
        assert session.get(AgentJob, job.id).status == "running"

        cancelled = Agents.request_cancel(
            run_id=run.id,
            user_id="user-a",
            db=session,
        )
        assert cancelled is not None and cancelled.status == "cancelled"
        assert session.get(AgentJob, job.id).status == "running"


def test_runtime_restart_interrupts_only_matching_session_provider_jobs():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(
            [
                _chat("chat-a", "user-a"),
                _chat("chat-b", "user-a"),
                _chat("chat-c", "user-b"),
            ]
        )
        session.commit()
        origin_run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-a",
        )
        matching = Agents.start_job(
            run_id=origin_run.id,
            user_id="user-a",
            kind="subagent",
            label="matching",
            idempotency_key="provider:matching",
            provider_job_id="provider-matching",
            db=session,
        )
        Agents.finish_run(origin_run.id, "completed", db=session)
        current_run = _run(
            session,
            user_id="user-a",
            chat_id="chat-a",
            message_id="msg-b",
        )
        other_session_run = _run(
            session,
            user_id="user-a",
            chat_id="chat-b",
            message_id="msg-c",
        )
        other_user_run = _run(
            session,
            user_id="user-b",
            chat_id="chat-c",
            message_id="msg-d",
        )

        current = Agents.start_job(
            run_id=current_run.id,
            user_id="user-a",
            kind="subagent",
            label="current",
            idempotency_key="provider:current",
            provider_job_id="provider-current",
            db=session,
        )
        other_session = Agents.start_job(
            run_id=other_session_run.id,
            user_id="user-a",
            kind="subagent",
            label="other session",
            idempotency_key="provider:other-session",
            provider_job_id="provider-other-session",
            db=session,
        )
        other_user = Agents.start_job(
            run_id=other_user_run.id,
            user_id="user-b",
            kind="subagent",
            label="other user",
            idempotency_key="provider:other-user",
            provider_job_id="provider-other-user",
            db=session,
        )
        ordinary = Agents.start_job(
            run_id=origin_run.id,
            user_id="user-a",
            kind="terminal",
            label="ordinary tool",
            idempotency_key="tool:ordinary",
            db=session,
        )

        interrupted = Agents.interrupt_active_provider_jobs(
            "user-a",
            harness_session_id=origin_run.harness_session_id,
            db=session,
        )

        assert {item.id for item in interrupted} == {matching.id, current.id}
        for job in (matching, current):
            stored = session.get(AgentJob, job.id)
            assert stored.status == "interrupted"
            assert stored.error["code"] == "harness_runtime_restarted"
            assert stored.finished_at is not None
        for job in (other_session, other_user, ordinary):
            assert session.get(AgentJob, job.id).status == "running"


def test_finished_run_records_the_native_turn_end_not_the_write_time():
    engine = _database()
    with Session(engine, expire_on_commit=False) as session:
        session.add(_chat("chat-end", "user-a"))
        session.commit()
        run = _run(session, user_id="user-a", chat_id="chat-end", message_id="main")
        # DSH closed the turn just after the run began; the write comes later.
        turn_end = int(run.created_at)
        time.sleep(0.01)
        finished = Agents.finish_run(run.id, "completed", finished_at=turn_end, db=session)
        assert finished.finished_at == turn_end
        assert finished.updated_at > turn_end

        # A turn end can never be later than the write that records it.
        other = _run(session, user_id="user-a", chat_id="chat-end", message_id="other")
        finished = Agents.finish_run(other.id, "completed", finished_at=10**15, db=session)
        assert finished.finished_at == finished.updated_at
