"""Real SQLite connections exercise lifecycle reads, writer contention and cleanup."""

import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import event, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from terminals.backends.base import Backend
from terminals.db.session import _create_engine
from terminals.models.base import Base
from terminals.models.policy import PolicyLifecycle, PolicyLifecycleState
from terminals.utils import policy_lifecycle


class LifecycleBackend(Backend):
    async def provision(self, user_id, policy_id="default", context_id="default", spec=None):
        return {"instance_id": user_id, "instance_name": user_id,
            "api_key": "test-key", "host": "127.0.0.1", "port": 8000}

    async def start(self, instance_id):
        return True

    async def teardown(self, instance_id):
        raise AssertionError("A policy without a reset must not destroy a terminal")

    async def status(self, instance_id):
        return "running"

    async def close(self):
        return None


async def seed(engine):
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(PolicyLifecycle(id="test-policy", policy_id="test-policy", data={}))
        session.add(PolicyLifecycleState(id="user:test-policy:default", user_id="user",
            policy_id="test-policy", context_id="default", data={"reset": {"marker": "retained"}}))
        await session.commit()
    return factory


@pytest.mark.asyncio
@pytest.mark.parametrize("wal", [False, True])
async def test_lifecycle_and_provision_reads_while_an_independent_writer_holds_the_file(tmp_path, monkeypatch, wal):
    url = f"sqlite+aiosqlite:///{tmp_path / 'terminals.db'}?timeout=0.05"
    engine = _create_engine(url) if wal else create_async_engine(url)
    try:
        factory = await seed(engine)
        monkeypatch.setattr(policy_lifecycle, "async_session", factory)
        async with engine.connect() as writer:
            await writer.exec_driver_sql("BEGIN EXCLUSIVE")
            await writer.execute(update(PolicyLifecycle).values(data={"uncommitted": True}))
            try:
                if not wal:
                    # This is the SELECT and exception recorded in the production logs.
                    with pytest.raises(OperationalError, match="database is locked"):
                        await policy_lifecycle.reset_due_for("user", "test-policy")
                else:
                    assert await policy_lifecycle.reset_due_for("user", "test-policy") is False
                    backend = LifecycleBackend()
                    instance = await asyncio.wait_for(backend.ensure_terminal("user", "test-policy"), 1)
                    assert instance["instance_id"] == "user"
                    await asyncio.wait_for(backend._reap_idle(), 1)
                    assert backend._instances[backend._key("user", "test-policy")] is instance
            finally:
                await writer.rollback()
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def database(tmp_path, monkeypatch):
    engine = _create_engine(f"sqlite+aiosqlite:///{tmp_path / 'terminals.db'}?timeout=0.15")
    factory = await seed(engine)
    monkeypatch.setattr(policy_lifecycle, "async_session", factory)
    try:
        yield engine, factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_contended_heartbeat_waits_or_cancels_without_losing_the_pool_or_reset_state(database, cancel):
    engine, factory = database
    writing = asyncio.Event()

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def heartbeat_update(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("UPDATE policy_lifecycle_states"):
            writing.set()

    async with engine.connect() as writer:
        await writer.exec_driver_sql("BEGIN IMMEDIATE")
        await writer.execute(update(PolicyLifecycle).values(data={"writer": True}))
        heartbeat = asyncio.create_task(policy_lifecycle.mark_terminal_active("user", "test-policy"))
        try:
            await asyncio.wait_for(writing.wait(), 1)
            assert not heartbeat.done()
            if cancel:
                heartbeat.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(heartbeat, 1)
                await writer.rollback()
            else:
                await writer.commit()
                await asyncio.wait_for(heartbeat, 1)
        finally:
            if not heartbeat.done():
                heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            await writer.rollback()

    async with factory() as session:
        state = (await session.execute(select(PolicyLifecycleState))).scalar_one()
        assert state.data["reset"] == {"marker": "retained"}
        assert ("activity" in state.data) is (not cancel)
    # A cancelled blocked operation must release its connection and leave later writes usable.
    await asyncio.wait_for(policy_lifecycle.mark_terminal_active("user", "test-policy"), 1)
    assert await policy_lifecycle.terminal_last_active_at("user", "test-policy") is not None


@pytest.mark.asyncio
async def test_independent_engines_initialize_the_same_sqlite_file_concurrently(tmp_path):
    engines = [_create_engine(f"sqlite+aiosqlite:///{tmp_path / 'shared.db'}?timeout=0.5") for _ in range(8)]

    async def connect(engine):
        async with engine.connect() as connection:
            assert (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one() == 500
            assert (await connection.exec_driver_sql("SELECT 1")).scalar_one() == 1

    try:
        await asyncio.gather(*(connect(engine) for engine in engines))
    finally:
        await asyncio.gather(*(engine.dispose() for engine in engines))


@pytest.mark.asyncio
async def test_failed_journal_initialization_keeps_the_driver_budget_and_recovers_after_unlock(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'locked.db'}?timeout=0.05"
    old_engine = create_async_engine(url)
    engine = _create_engine(url)
    try:
        await seed(old_engine)
        async with old_engine.connect() as writer:
            await writer.exec_driver_sql("BEGIN EXCLUSIVE")
            try:
                with pytest.raises(OperationalError, match="database is locked"):
                    async with asyncio.timeout(0.5):
                        async with engine.connect():
                            raise AssertionError("An exclusively locked rollback journal cannot switch to WAL")
            finally:
                await writer.rollback()
        async with engine.connect() as connection:
            assert (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one() == 50
            assert (await connection.exec_driver_sql("SELECT COUNT(*) FROM policy_lifecycles")).scalar_one() == 1
    finally:
        await engine.dispose()
        await old_engine.dispose()
