import os

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")
os.environ.setdefault("DATABASE_ENABLE_SESSION_SHARING", "True")

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
import open_webui.internal.db as db_module

from open_webui.models.agents import (
    AgentRun, AgentRunConflict, AgentSession, AgentWorkspace, Agents,
)
from open_webui.models.chats import Chat, ChatImportForm, Chats
from open_webui.models.projects import Project, ProjectForm, ProjectUpdateForm, ProjectsTable


@pytest.fixture()
def db(monkeypatch):
    # Existing agent-model tests import the DB module before this module and
    # intentionally leave session sharing disabled. Project tests pass an
    # isolated SQLAlchemy session, so make the shared-session switch explicit
    # for this fixture and restore it via monkeypatch afterwards.
    monkeypatch.setattr(db_module, "DATABASE_ENABLE_SESSION_SHARING", True)
    engine = create_engine("sqlite://")
    # AgentSession references Chat and project bindings are checked against
    # Project, so create the small durable graph used by these tests.
    Chat.__table__.create(engine)
    Project.__table__.create(engine)
    AgentWorkspace.__table__.create(engine)
    AgentSession.__table__.create(engine)
    AgentRun.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session


def test_project_api_rejects_legacy_runtime_location_fields():
    for field in ("root_path", "default_profile", "terminal_context_id", "type"):
        with pytest.raises(ValidationError, match=field):
            ProjectForm.model_validate({"name": "Project", field: "legacy"})


def test_project_crud_archive_delete_restore_and_slug_conflicts(db):
    projects = ProjectsTable()
    first = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    second = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    other = projects.create_project("user-b", ProjectForm(name="Research Lab"), db=db)

    assert first.slug == "research-lab"
    assert second.slug == "research-lab-2"
    assert projects.get_project_by_id(first.id, "user-b", db=db) is None
    assert projects.get_projects_by_user_id("user-a", db=db)

    archived = projects.archive_project_by_id(first.id, "user-a", db=db)
    assert archived is not None and archived.archived is True
    assert projects.get_projects_by_user_id(
        "user-a", db=db, include_archived=False
    ) == [second]

    assert projects.delete_project_by_id(first.id, "user-a", db=db) is True
    assert projects.get_project_by_id(first.id, "user-a", db=db) is None
    assert projects.get_project_by_id(
        first.id, "user-a", db=db, include_deleted=True
    ).deleted_at is not None
    assert all(item.id != first.id for item in projects.get_projects_by_user_id("user-a", db=db))

    restored = projects.restore_project_by_id(first.id, "user-a", db=db)
    assert restored is not None
    assert restored.deleted_at is None
    assert restored.archived is False
    assert projects.get_project_by_id(other.id, "user-a", db=db) is None


def test_project_update_rejects_blank_name_and_deleted_rows(db):
    projects = ProjectsTable()
    item = projects.create_project("user-a", ProjectForm(name="Notebook"), db=db)
    with pytest.raises(ValueError, match="name"):
        projects.update_project_by_id(
            item.id, "user-a", ProjectUpdateForm(name="   "), db=db
        )

    assert projects.delete_project_by_id(item.id, "user-a", db=db)
    assert (
        projects.update_project_by_id(
            item.id, "user-a", ProjectUpdateForm(name="Renamed"), db=db
        )
        is None
    )


def test_session_project_binding_is_owned_and_persists_project_context(db):
    projects = ProjectsTable()
    project = projects.create_project(
        "user-a",
        ProjectForm(name="Runtime"),
        db=db,
    )
    chat = Chat(
        id="chat-a",
        user_id="user-a",
        title="Runtime",
        chat={},
        created_at=1,
        updated_at=1,
    )
    db.add(chat)
    db.commit()

    workspace = Agents.get_or_create_workspace(
        workspace_id="workspace-a",
        user_id="user-a",
        quota_bytes=2 * 1024**3,
        cpu_limit="4",
        memory_limit="4GiB",
        db=db,
    )
    session = Agents.get_or_create_session(
        user_id="user-a",
        chat_id=chat.id,
        model_id="model",
        protocol="openai-completions",
        workspace_id=workspace.id,
        project_id=project.id,
        db=db,
    )
    assert session.project_id == project.id
    assert session.context_state["project"] == {"project_id": project.id}

    with pytest.raises(ValueError, match="project|session"):
        Agents.bind_session_to_project(
            session.id, user_id="user-b", project_id=project.id, db=db
        )
    with pytest.raises(ValueError, match="project"):
        Agents.bind_session_to_project(
            session.id, user_id="user-a", project_id=99999, db=db
        )

    unbound = Agents.bind_session_to_project(
        session.id, user_id="user-a", project_id=None, db=db
    )
    assert unbound is not None
    assert unbound.project_id is None
    assert "project" not in unbound.context_state


def test_imported_chat_keeps_project_binding(db):
    projects = ProjectsTable()
    project = projects.create_project("user-a", ProjectForm(name="Imported"), db=db)
    imported = Chats.import_chats(
        "user-a",
        [
            ChatImportForm(
                chat={"title": "Imported", "history": {"messages": {}}},
                project_id=project.id,
            )
        ],
        db=db,
    )
    assert len(imported) == 1
    assert imported[0].project_id == project.id


def test_empty_chat_workspace_binding_is_atomic_and_locks_after_first_run(db):
    projects = ProjectsTable()
    first = projects.create_project("user-a", ProjectForm(name="First"), db=db)
    second = projects.create_project("user-a", ProjectForm(name="Second"), db=db)
    chat = Chat(
        id="chat-bind",
        user_id="user-a",
        title="Binding",
        chat={},
        project_id=first.id,
        created_at=1,
        updated_at=1,
    )
    db.add(chat)
    db.commit()
    workspace = Agents.get_or_create_workspace(
        workspace_id="workspace-bind",
        user_id="user-a",
        quota_bytes=2 * 1024**3,
        cpu_limit="4",
        memory_limit="4GiB",
        db=db,
    )
    original = Agents.get_or_create_session(
        user_id="user-a",
        chat_id=chat.id,
        model_id="model",
        protocol="openai-responses",
        workspace_id=workspace.id,
        project_id=first.id,
        db=db,
    )

    rebound = Agents.bind_empty_chat_workspace(
        chat.id,
        user_id="user-a",
        project_id=second.id,
        harness_session_id="dsh-second",
        db=db,
    )

    assert rebound.id == original.id
    assert rebound.project_id == second.id
    assert rebound.harness_session_id == "dsh-second"
    assert rebound.context_state["project"]["project_id"] == second.id
    assert db.get(Chat, chat.id).project_id == second.id

    repeated = Agents.bind_empty_chat_workspace(
        chat.id,
        user_id="user-a",
        project_id=second.id,
        harness_session_id="dsh-second",
        expected_harness_session_id=original.harness_session_id,
        db=db,
    )
    assert repeated.harness_session_id == "dsh-second"

    with pytest.raises(AgentRunConflict, match="another browser") as raced:
        Agents.bind_empty_chat_workspace(
            chat.id,
            user_id="user-a",
            project_id=first.id,
            harness_session_id="dsh-competing",
            expected_harness_session_id=original.harness_session_id,
            db=db,
        )
    assert raced.value.code == "workspace-changed"

    Agents.create_run(
        session_id=rebound.id,
        user_id="user-a",
        chat_id=chat.id,
        message_id="message-1",
        model_id="model",
        protocol="openai-responses",
        request_payload="encrypted",
        db=db,
    )
    with pytest.raises(AgentRunConflict, match="locked") as error:
        Agents.bind_empty_chat_workspace(
            chat.id,
            user_id="user-a",
            project_id=first.id,
            harness_session_id="dsh-first",
            db=db,
        )
    assert error.value.code == "workspace-locked"
    assert db.get(Chat, chat.id).project_id == second.id
    assert db.get(AgentSession, rebound.id).harness_session_id == "dsh-second"
