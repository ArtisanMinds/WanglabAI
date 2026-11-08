"""Isolate unit-test imports from the developer's OpenWebUI data directory.

Several unit modules import ``open_webui.config`` while pytest is collecting
tests.  The config module reads the database at import time, so a fixture that
only sets ``DATA_DIR`` during a test is too late.  This conftest establishes a
throw-away SQLite database before collection and creates the one schema needed
by that import.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

_OWNED_DATA_DIR: Path | None = None


def _prepare_isolated_database() -> Path:
    """Set test-only environment values and create the config table early."""

    global _OWNED_DATA_DIR
    configured = os.environ.get("DATA_DIR")
    if configured:
        data_dir = Path(configured).expanduser().resolve()
    else:
        data_dir = Path(tempfile.mkdtemp(prefix="open-webui-unit-"))
        _OWNED_DATA_DIR = data_dir
        os.environ["DATA_DIR"] = str(data_dir)

    data_dir.mkdir(parents=True, exist_ok=True)
    # Unit tests must not inherit a PostgreSQL URL from a developer shell or a
    # candidate compose environment.  Keep the override scoped to this pytest
    # process; it cannot affect a running application process.
    for variable in (
        "DATABASE_URL",
        "DATABASE_TYPE",
        "DATABASE_USER",
        "DATABASE_PASSWORD",
        "DATABASE_HOST",
        "DATABASE_PORT",
        "DATABASE_NAME",
        "DATABASE_SCHEMA",
    ):
        os.environ.pop(variable, None)
    os.environ["DATABASE_URL"] = f"sqlite:///{data_dir / 'webui.db'}"
    # Unit tests must never run the application's migration bootstrap against
    # a developer or candidate database.
    os.environ["ENABLE_DB_MIGRATIONS"] = "False"

    database_path = data_dir / "webui.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS config (
                id INTEGER PRIMARY KEY,
                data JSON NOT NULL,
                version INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME
            )
            """
        )
        connection.commit()
    return data_dir


# pytest imports conftest modules before collecting test modules, which is the
# important ordering guarantee for ``open_webui.config``.
_prepare_isolated_database()


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    """Remove only the temporary directory created by this test process."""

    if _OWNED_DATA_DIR is not None:
        shutil.rmtree(_OWNED_DATA_DIR, ignore_errors=True)


@pytest.fixture(scope="session")
def isolated_data_dir() -> Path:
    """Return the temporary data root used by this unit-test process."""

    data_dir = os.environ.get("DATA_DIR")
    assert data_dir, "unit-test DATA_DIR was not initialized"
    return Path(data_dir)


def pytest_configure(config):  # noqa: ARG001
    """Expose the isolated path for tests that need to inspect persistence."""

    data_dir = os.environ.get("DATA_DIR")
    if data_dir:
        config._wanglab_test_data_dir = Path(data_dir)


@pytest.fixture(autouse=True)
def _no_background_folder_file_migration(monkeypatch):
    """Keep the production-only background migration out of executor mocks.

    Tests of the legacy folder file migration call it directly.
    """
    from open_webui.utils import conversation_file_move

    monkeypatch.setattr(conversation_file_move, "schedule_folder_file_migration", lambda *_args, **_kwargs: None)
