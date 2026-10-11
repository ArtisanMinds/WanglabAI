"""Async SQLAlchemy engine and session factory."""

import asyncio
import os
import sqlite3
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from terminals.config import settings
from terminals.db.urls import async_database_url

engine = None
async_session = None


async def _sqlite_wal(connection):
    """Allow lifecycle reads during writes, retaining the driver's lock budget."""
    async def pragma(statement):
        async with connection.execute(statement) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None

    busy_ms = await pragma("PRAGMA busy_timeout")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + busy_ms / 1000
    try:
        while True:
            # Separate workers can try to enable WAL on the same file at boot.
            # Bound those initialization retries by the existing SQLite timeout.
            await pragma(f"PRAGMA busy_timeout={max(0, int((deadline - loop.time()) * 1000))}")
            try:
                if await pragma("PRAGMA journal_mode") == "wal":
                    return
                await pragma(f"PRAGMA busy_timeout={max(0, int((deadline - loop.time()) * 1000))}")
                if await pragma("PRAGMA journal_mode=WAL") != "wal":
                    raise RuntimeError("Terminal SQLite database could not enable WAL")
                return
            except sqlite3.OperationalError as error:
                code = getattr(error, "sqlite_errorcode", 0) & 0xFF
                remaining = deadline - loop.time()
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or remaining <= 0:
                    raise
                await asyncio.sleep(min(0.01, remaining))
    finally:
        await pragma(f"PRAGMA busy_timeout={busy_ms}")


def _create_engine(url):
    """Apply SQLite connection setup without changing other database drivers."""
    db_engine = create_async_engine(url, echo=False)
    if (db_engine.url.get_backend_name() == "sqlite"
        and db_engine.url.database not in (None, "", ":memory:")
        and db_engine.url.query.get("mode") != "memory"):
        @event.listens_for(db_engine.sync_engine, "connect")
        def sqlite_connect(connection, _record):
            try:
                connection.run_async(_sqlite_wal)
            except BaseException:
                # A failed pool connect hook has not handed this driver
                # connection to a Session that could close its worker thread.
                connection.run_async(lambda raw: raw.close())
                raise
    return db_engine


_db_url = async_database_url(settings.database_url)
if _db_url:
    # Ensure the directory for the SQLite file exists.
    if _db_url.startswith("sqlite"):
        _db_path = _db_url.split("///", 1)[-1]
        if _db_path:
            os.makedirs(os.path.dirname(_db_path) or ".", exist_ok=True)

    engine = _create_engine(_db_url)
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def init_db():
    """Run Alembic migrations (sync — safe to call from any context)."""
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config()
    ini_path = Path(__file__).resolve().parent.parent / "alembic.ini"
    if ini_path.exists():
        alembic_cfg = Config(str(ini_path))

    migrations_dir = Path(__file__).resolve().parent.parent / "migrations"
    alembic_cfg.set_main_option("script_location", str(migrations_dir))

    command.upgrade(alembic_cfg, "head")


async def close_db():
    """Dispose of the engine's connection pool."""
    if engine is not None:
        await engine.dispose()
