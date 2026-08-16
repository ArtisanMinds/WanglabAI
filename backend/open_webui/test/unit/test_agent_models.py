import os
from concurrent.futures import ThreadPoolExecutor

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
    Agents,
)
from open_webui.models.chats import Chat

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


def test_claims_are_serial_per_user_and_parallel_across_users():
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
        run_a = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        run_b = _run(session, user_id="user-a", chat_id="chat-b", message_id="msg-b")
        run_c = _run(session, user_id="user-b", chat_id="chat-c", message_id="msg-c")

        assert Agents.claim_run(run_a.id, "worker-a", 90_000, db=session)
        assert Agents.claim_run(run_b.id, "worker-b", 90_000, db=session) is None
        assert Agents.claim_run(run_c.id, "worker-c", 90_000, db=session)

        Agents.finish_run(run_a.id, "completed", db=session)
        assert Agents.claim_run(run_b.id, "worker-b", 90_000, db=session)


def test_sqlite_concurrent_claims_allow_one_active_run_per_user(tmp_path):
    engine = _concurrent_database(tmp_path / "agent-claims.db")
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([_chat("chat-a", "user-a"), _chat("chat-b", "user-a")])
        session.commit()
        run_a = _run(session, user_id="user-a", chat_id="chat-a", message_id="msg-a")
        run_b = _run(session, user_id="user-a", chat_id="chat-b", message_id="msg-b")

    def claim(item):
        run_id, owner = item
        with Session(engine, expire_on_commit=False) as session:
            return Agents.claim_run(run_id, owner, 90_000, db=session)

    with ThreadPoolExecutor(max_workers=2) as executor:
        claims = list(
            executor.map(claim, [(run_a.id, "worker-a"), (run_b.id, "worker-b")])
        )

    assert sum(item is not None for item in claims) == 1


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
        assert Agents.usage_totals(run.id, db=session) == {
            **usage,
            "input_tokens": 35,
            "prompt_tokens": 35,
            "completion_tokens": 7,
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


def test_provider_completion_persists_cost_once_with_usage():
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
        assert first_usage.cost == {
            "total_price": 0.0125,
            "cost_in_usd_ticks": 125,
        }
        totals = Agents.usage_totals(run.id, db=session)
        assert totals["reasoning_tokens"] == 3
        assert totals["total_price"] == 0.0125
        assert totals["cost_in_usd_ticks"] == 125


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
