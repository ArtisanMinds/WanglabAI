from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def test_project_folders_migrate_once_without_moving_paths_or_rebilling():
    migration = import_module("open_webui.migrations.versions.e0f1a2b3c4d5_unify_project_workspace_folders")
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    project = sa.Table("project", metadata,
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("name", sa.Text()), sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()), sa.Column("deleted_at", sa.BigInteger()))
    folder = sa.Table("folder", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("parent_id", sa.Text()), sa.Column("name", sa.Text()),
        sa.Column("meta", sa.JSON()), sa.Column("data", sa.JSON()), sa.Column("items", sa.JSON()),
        sa.Column("is_expanded", sa.Boolean()), sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()))
    chat = sa.Table("chat", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("project_id", sa.Integer()), sa.Column("folder_id", sa.Text()))
    session = sa.Table("agent_session", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("chat_id", sa.Text()), sa.Column("context_state", sa.JSON()),
        sa.Column("context_version", sa.BigInteger()))
    ledger = sa.Table("storage_ledger", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("amount", sa.BigInteger()))
    metadata.create_all(engine)
    native = "/home/user/workspace/.projects/7/native"
    private = "/home/user/workspace/.wangh/chats/independent"
    with engine.begin() as connection:
        connection.execute(project.insert(), [
            {"id": i, "user_id": owner, "name": "Research", "created_at": 10,
             "updated_at": 20, "deleted_at": deleted}
            for i, owner, deleted in [(7, "owner", None), (8, "owner", 30),
                                      (9, "other", None), (11, "owner", None)]])
        connection.execute(folder.insert(), [
            {"id": i, "user_id": "owner", "parent_id": parent, "name": name,
             "meta": meta, "data": {"system_prompt": "keep"}, "created_at": 1, "updated_at": 2}
            for i, parent, name, meta in [
                ("user-folder", None, "Research", {}),
                ("existing-root", None, "Already filed", {"workspace_project_id": 11, "icon": "keep"}),
                ("nested", "existing-root", "docs", {}),
            ]])
        connection.execute(chat.insert(), [
            {"id": i, "user_id": owner, "project_id": p, "folder_id": f}
            for i, owner, p, f in [
                ("legacy", "owner", 7, None), ("independent", "owner", 7, None),
                ("filed", "owner", 7, "user-folder"), ("deleted", "owner", 8, None),
                ("foreign", "other", 7, None), ("other-chat", "other", 9, None),
            ]])
        states = {
            "legacy": {"workspace_root": native, "unknown": ["preserve"]},
            "independent": {"workspace_root": native, "workspace_private_root": private,
                            "workspace_folder_selected": True},
            "filed": {"workspace_root": native, "workspace_folder_id": "user-folder"},
        }
        connection.execute(session.insert(), [{"id": i, "chat_id": i, "user_id": "owner",
            "context_state": state, "context_version": 4} for i, state in states.items()])
        connection.execute(ledger.insert().values(id="receipt", amount=123))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        rows = {r["id"]: dict(r) for r in connection.execute(sa.select(folder)).mappings()}
        root = next(r for r in rows.values() if r["user_id"] == "owner"
                    and (r["meta"] or {}).get("wanglab_project_id") == 7)
        assert root["name"] == "Research (workspace)"
        assert rows["user-folder"]["name"] == "Research"
        assert root["meta"]["workspace_root"] == "/home/user/workspace/.projects/7"
        assert rows["nested"]["meta"]["workspace_root"] == "/home/user/workspace/.projects/11/docs"
        assert rows["nested"]["parent_id"] == "existing-root"
        assert rows["existing-root"]["meta"]["icon"] == "keep"
        assert rows["existing-root"]["meta"]["wanglab_project_id"] == 11
        assert rows["nested"]["data"] == {"system_prompt": "keep"}
        assert len(rows) == 5
        bindings = dict(connection.execute(sa.select(chat.c.id, chat.c.folder_id)).all())
        assert bindings["legacy"] == root["id"]
        assert bindings["filed"] == "user-folder"
        assert all(bindings[i] is None for i in ("independent", "deleted", "foreign"))
        state_rows = {r.chat_id: r for r in connection.execute(sa.select(session))}
        assert state_rows["legacy"].context_state == {**states["legacy"],
            "workspace_folder_id": root["id"], "workspace_folder_selected": True}
        assert state_rows["legacy"].context_version == 5
        assert state_rows["independent"].context_state == states["independent"]
        assert state_rows["independent"].context_version == 4
        snapshot = {t.name: connection.execute(sa.select(t)).all()
                    for t in (project, folder, chat, session, ledger)}
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.downgrade()
        assert {t.name: connection.execute(sa.select(t)).all()
                for t in (project, folder, chat, session, ledger)} == snapshot


def test_migration_keeps_archived_chats_unfiled_and_releases_stale_folder_sessions():
    migration = import_module("open_webui.migrations.versions.e0f1a2b3c4d5_unify_project_workspace_folders")
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    project = sa.Table("project", metadata,
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("name", sa.Text()), sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()), sa.Column("deleted_at", sa.BigInteger()))
    folder = sa.Table("folder", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("parent_id", sa.Text()), sa.Column("name", sa.Text()),
        sa.Column("meta", sa.JSON()), sa.Column("data", sa.JSON()), sa.Column("items", sa.JSON()),
        sa.Column("is_expanded", sa.Boolean()), sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()))
    chat = sa.Table("chat", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("project_id", sa.Integer()), sa.Column("folder_id", sa.Text()),
        sa.Column("archived", sa.Boolean()))
    session = sa.Table("agent_session", metadata,
        sa.Column("id", sa.Text(), primary_key=True), sa.Column("user_id", sa.Text()),
        sa.Column("chat_id", sa.Text()), sa.Column("context_state", sa.JSON()),
        sa.Column("context_version", sa.BigInteger()))
    metadata.create_all(engine)
    shared = "/home/user/workspace/.folders/papers"
    native = "/home/user/workspace/.wangh/chats/native"
    with engine.begin() as connection:
        connection.execute(project.insert().values(id=7, user_id="owner", name="Research",
            created_at=1, updated_at=1, deleted_at=None))
        connection.execute(folder.insert().values(id="papers", user_id="owner", name="Papers",
            meta={"workspace_root": shared}, created_at=1, updated_at=1))
        connection.execute(chat.insert(), [
            {"id": "archived-project", "user_id": "owner", "project_id": 7, "folder_id": None, "archived": True},
            {"id": "archived-folder", "user_id": "owner", "project_id": None, "folder_id": None, "archived": True},
            {"id": "filed", "user_id": "owner", "project_id": None, "folder_id": "papers", "archived": False},
        ])
        connection.execute(session.insert(), [
            {"id": "s1", "user_id": "owner", "chat_id": "archived-project",
             "context_state": {"workspace_root": "/home/user/workspace/.projects/7"}, "context_version": 1},
            # Archived before archiving released the session: still bound to Papers.
            {"id": "s2", "user_id": "owner", "chat_id": "archived-folder", "context_version": 3,
             "context_state": {"workspace_root": native, "workspace_folder_id": "papers",
                               "workspace_folder_selected": True, "workspace_roots": ["../bad", native]}},
            {"id": "s3", "user_id": "owner", "chat_id": "filed", "context_version": 1,
             "context_state": {"workspace_root": shared, "workspace_folder_id": "papers"}},
            {"id": "draft", "user_id": "owner", "chat_id": None, "context_version": 1,
             "context_state": {"workspace_folder_id": "papers"}},
        ])
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        chats = dict(connection.execute(sa.select(chat.c.id, chat.c.folder_id)).all())
        assert chats == {"archived-project": None, "archived-folder": None, "filed": "papers"}
        states = {row.id: row for row in connection.execute(sa.select(session))}
        assert states["s1"].context_version == 1
        released = states["s2"].context_state
        assert "workspace_folder_id" not in released and released["workspace_folder_selected"] is True
        assert released["workspace_roots"] == [native, shared]
        assert states["s2"].context_version == 4
        assert states["s3"].context_state["workspace_folder_id"] == "papers"
        assert states["draft"].context_state == {"workspace_folder_id": "papers"}
        snapshot = connection.execute(sa.select(session)).all()
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        assert connection.execute(sa.select(session)).all() == snapshot
