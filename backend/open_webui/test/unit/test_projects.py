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
from open_webui.models.folders import Folder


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
    Folder.__table__.create(engine)
    AgentWorkspace.__table__.create(engine)
    AgentSession.__table__.create(engine)
    AgentRun.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session


def test_project_api_rejects_legacy_runtime_location_fields():
    for field in ("root_path", "default_profile", "terminal_context_id", "type"):
        with pytest.raises(ValidationError, match=field):
            ProjectForm.model_validate({"name": "Project", field: "legacy"})


def test_project_creation_publishes_owned_sidebar_folder_with_unique_name(db):
    import uuid
    from open_webui.utils.agent_workspace import project_workspace_path

    db.add(Folder(id="existing", user_id="user-a", name="research lab",
                  meta={}, is_expanded=False, created_at=1, updated_at=1))
    db.commit()
    projects = ProjectsTable()
    first = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    second = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    other = projects.create_project("user-b", ProjectForm(name="Research Lab"), db=db)

    for project, owner, label in (
        (first, "user-a", "Research Lab (workspace)"),
        (second, "user-a", "Research Lab (workspace 2)"),
        (other, "user-b", "Research Lab"),
    ):
        folder_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:project-folder:{owner}:{project.id}"))
        folder = db.get(Folder, folder_id)
        assert folder.user_id == owner
        assert folder.name == label
        assert folder.meta == {
            "wanglab_project_id": project.id, "workspace_project_id": project.id,
            "workspace_root": project_workspace_path(project.id), "workspace_label": label,
        }


def test_project_crud_archive_delete_restore_and_slug_conflicts(db):
    projects = ProjectsTable()
    first = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    second = projects.create_project("user-a", ProjectForm(name="Research Lab"), db=db)
    other = projects.create_project("user-b", ProjectForm(name="Research Lab"), db=db)

    assert first.slug == "research-lab"
    assert first.quota_bytes == 4 * 1024**3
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


def test_deleting_a_project_withdraws_only_its_empty_sidebar_folder(db):
    import uuid

    projects = ProjectsTable()
    empty = projects.create_project("user-a", ProjectForm(name="Empty"), db=db)
    filed = projects.create_project("user-a", ProjectForm(name="Filed"), db=db)
    folder_of = lambda item: str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:project-folder:user-a:{item.id}"))
    db.add(Chat(id="kept", user_id="user-a", title="Kept", chat={}, folder_id=folder_of(filed),
                created_at=1, updated_at=1))
    db.commit()

    assert projects.archive_project_by_id(empty.id, "user-a", db=db).archived is True
    assert db.get(Folder, folder_of(empty)) is not None  # Archived projects keep their files.
    assert projects.delete_project_by_id(empty.id, "user-a", db=db)
    assert projects.delete_project_by_id(filed.id, "user-a", db=db)
    db.expire_all()
    # A dead folder would fail every file request; a filed chat must still
    # be able to move out, so a folder holding chats stays.
    assert db.get(Folder, folder_of(empty)) is None
    assert db.get(Folder, folder_of(filed)) is not None
    assert db.get(Chat, "kept").folder_id == folder_of(filed)

    projects.restore_project_by_id(empty.id, "user-a", db=db)
    projects.restore_project_by_id(filed.id, "user-a", db=db)
    projects.restore_project_by_id(filed.id, "user-a", db=db)
    assert db.get(Folder, folder_of(empty)).meta["workspace_root"] == "/home/user/workspace/.projects/" + str(empty.id)
    assert db.query(Folder).filter_by(user_id="user-a").count() == 2


def test_new_subfolder_never_reuses_a_moved_siblings_directory(db, monkeypatch):
    from contextlib import nullcontext
    from open_webui.models import folders as folder_models
    from open_webui.models.folders import FolderForm, Folders, folder_workspace_bindings

    monkeypatch.setattr(folder_models, "get_db_context", lambda _db=None: nullcontext(db))
    parent = Folders.insert_new_folder("user-a", FolderForm(name="Parent"), db=db)
    first = Folders.insert_new_folder("user-a", FolderForm(name="Docs"), parent.id, db=db)
    # Moving keeps the old directory, so the parent no longer lists "Docs".
    Folders.update_folder_parent_id_by_id_and_user_id(first.id, "user-a", None, db=db)
    second = Folders.insert_new_folder("user-a", FolderForm(name="Docs"), parent.id, db=db)
    third = Folders.insert_new_folder("user-a", FolderForm(name="Docs"), second.id, db=db)
    roots = {key: item.root for key, item in folder_workspace_bindings(Folders.get_folders_by_user_id("user-a", db=db)).items()}
    assert roots[first.id] == roots[parent.id] + "/Docs"
    assert roots[second.id] == roots[parent.id] + "/Docs (2)"
    assert roots[third.id] == roots[second.id] + "/Docs"
    assert len(set(roots.values())) == 4
    other = Folders.insert_new_folder("user-b", FolderForm(name="Docs"), None, db=db)
    assert other.meta["workspace_root"] == f"/home/user/workspace/.folders/{other.id}"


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
