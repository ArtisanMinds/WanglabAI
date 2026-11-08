"""Expose legacy projects through the shared workspace folder directory.

Revision ID: e0f1a2b3c4d5
Revises: d9e0f1a2b3c4

Only metadata changes: existing executor paths, private copies, project IDs,
storage objects and billing receipts remain in place.
"""

import json
import posixpath
import uuid

from alembic import op
import sqlalchemy as sa

revision = "e0f1a2b3c4d5"
down_revision = "d9e0f1a2b3c4"
branch_labels = None
depends_on = None

WORKSPACE_ROOT = "/home/user/workspace"


def _mapping(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return dict(value) if isinstance(value, dict) else None


def _project_id(meta):
    value = meta.get("workspace_project_id", meta.get("wanglab_project_id"))
    if isinstance(value, bool):
        return None
    try:
        return int(value) if int(value) > 0 else None
    except (TypeError, ValueError):
        return None


def _root(value):
    if not isinstance(value, str) or "\\" in value or "\x00" in value:
        return None
    value = posixpath.normpath(value)
    return value if value.startswith(WORKSPACE_ROOT + "/") else None


def _freeze_folder_roots(connection, table, rows):
    """Persist the old ancestry-derived address before changing any grouping."""
    by_owner = {(row["user_id"], row["id"]): row for row in rows}
    resolved = {}
    visiting = set()

    def resolve(row):
        key = (row["user_id"], row["id"])
        if key in resolved:
            return resolved[key]
        if key in visiting:
            return None
        visiting.add(key)
        meta = _mapping(row["meta"])
        if meta is None and row["meta"] is not None:
            visiting.remove(key)
            return None  # Never overwrite unreadable metadata.
        meta = meta or {}
        project_id = _project_id(meta)
        root = _root(meta.get("workspace_root"))
        if meta.get("workspace_root") is not None and root is None:
            visiting.remove(key)
            return None
        if root is None and project_id is not None:
            root = f"{WORKSPACE_ROOT}/.projects/{project_id}"
        if root is None:
            parent = by_owner.get((row["user_id"], row["parent_id"]))
            inherited = resolve(parent) if parent is not None else None
            name = row["name"] or ""
            if inherited is not None and name not in {"", ".", ".."} and not any(c in name for c in "/\\\x00"):
                root = posixpath.join(inherited[0], name)
                project_id = inherited[1]
            else:
                root = f"{WORKSPACE_ROOT}/.folders/{row['id']}"
        visiting.remove(key)
        resolved[key] = (root, project_id)
        metadata = {**meta, "workspace_root": root,
                    "workspace_label": row["name"], "workspace_project_id": project_id}
        if metadata != meta:
            connection.execute(table.update().where(table.c.id == row["id"])
                               .values(meta=metadata))
        row["meta"] = metadata
        return resolved[key]

    for row in rows:
        resolve(row)


def upgrade() -> None:
    connection = op.get_bind()
    names = set(sa.inspect(connection).get_table_names())
    if not {"folder", "project"} <= names:
        return
    metadata = sa.MetaData()
    folder = sa.Table("folder", metadata, autoload_with=connection)
    project = sa.Table("project", metadata, autoload_with=connection)
    folders = [dict(row) for row in connection.execute(sa.select(folder)).mappings()]
    _freeze_folder_roots(connection, folder, folders)
    projects = connection.execute(sa.select(project).where(project.c.deleted_at.is_(None))).mappings().all()
    roots = {}
    for item in projects:
        owner, project_id = item["user_id"], item["id"]
        project_root = f"{WORKSPACE_ROOT}/.projects/{project_id}"
        existing = next((row for row in folders if row["user_id"] == owner
            and _project_id(_mapping(row["meta"]) or {}) == project_id
            and (_mapping(row["meta"]) or {}).get("workspace_root") == project_root), None)
        if existing is None:
            used_names = {(row["name"] or "").casefold() for row in folders if row["user_id"] == owner}
            base = str(item["name"] or "Workspace").strip() or "Workspace"
            name = base
            suffix = 1
            while name.casefold() in used_names:
                name = f"{base} (workspace{'' if suffix == 1 else ' ' + str(suffix)})"
                suffix += 1
            folder_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:project-folder:{owner}:{project_id}"))
            existing = {"id": folder_id, "user_id": owner, "parent_id": None,
                "name": name, "items": None, "data": None, "is_expanded": False,
                "created_at": item["created_at"], "updated_at": item["updated_at"],
                "meta": {"wanglab_project_id": project_id, "workspace_project_id": project_id,
                    "workspace_root": project_root, "workspace_label": name}}
            connection.execute(folder.insert().values(**existing))
            folders.append(existing)
        elif (existing["meta"] or {}).get("wanglab_project_id") != project_id:
            existing["meta"] = {**existing["meta"], "wanglab_project_id": project_id}
            connection.execute(folder.update().where(folder.c.id == existing["id"])
                               .values(meta=existing["meta"]))
        roots[(owner, project_id)] = existing["id"]

    if "chat" not in names:
        return
    chat = sa.Table("chat", metadata, autoload_with=connection)
    session = sa.Table("agent_session", metadata, autoload_with=connection) if "agent_session" in names else None
    sessions = {} if session is None else {
        (row["user_id"], row["chat_id"]): dict(row)
        for row in connection.execute(sa.select(session.c.id, session.c.user_id,
            session.c.chat_id, session.c.context_state, session.c.context_version)).mappings()
    }
    chats = connection.execute(sa.select(chat.c.id, chat.c.user_id, chat.c.project_id, chat.c.folder_id,
        *([chat.c.archived] if "archived" in chat.c else []),
    ).where(chat.c.project_id.is_not(None))).mappings().all()
    for row in chats:
        target = roots.get((row["user_id"], row["project_id"]))
        if target is None or row["folder_id"] is not None:
            continue
        # Archived chats stay outside folders, so a folder delete cannot
        # remove a conversation the sidebar does not show in it.
        if row.get("archived"):
            continue
        runtime = sessions.get((row["user_id"], row["id"]))
        state = _mapping(runtime["context_state"]) if runtime else {}
        # An explicit move out or independent branch must stay independent.
        if state is None or state.get("workspace_folder_selected") is True:
            continue
        connection.execute(chat.update().where(chat.c.id == row["id"])
                           .values(folder_id=target))
        if runtime is not None:
            state = {**state, "workspace_folder_id": target, "workspace_folder_selected": True}
            connection.execute(session.update().where(session.c.id == runtime["id"])
                .values(context_state=state, context_version=(runtime["context_version"] or 0) + 1))
            runtime.update(context_state=state, context_version=(runtime["context_version"] or 0) + 1)
    _release_stale_folder_sessions(connection, chat, session, sessions, folders)


def _release_stale_folder_sessions(connection, chat, session, sessions, folders):
    """Detach sessions whose chat left its folder without the session following.

    Archiving used to clear only ``chat.folder_id``. Such a chat kept running
    in, and showing as its own, the folder's shared root. Release it as a move
    out does: private cwd, old roots kept read-only, no files touched.
    """
    if session is None or not sessions:
        return
    unfiled = {(row.user_id, row.id) for row in connection.execute(
        sa.select(chat.c.user_id, chat.c.id).where(chat.c.folder_id.is_(None))).all()}
    folder_roots = {(row["user_id"], row["id"]): _root((_mapping(row["meta"]) or {}).get("workspace_root"))
                    for row in folders}
    for key, runtime in sessions.items():
        if key not in unfiled:
            continue
        state = _mapping(runtime["context_state"])
        if not state or not state.get("workspace_folder_id"):
            continue
        previous = state.get("workspace_roots")
        roots = [root for root in (previous if isinstance(previous, list) else []) if _root(root)]
        for root in (state.get("workspace_root"), folder_roots.get((key[0], state["workspace_folder_id"]))):
            if _root(root):
                roots.append(_root(root))
        state = {**state, "workspace_roots": list(dict.fromkeys(roots)), "workspace_folder_selected": True}
        state.pop("workspace_folder_id", None)
        state.pop("workspace_imported_root", None)
        connection.execute(session.update().where(session.c.id == runtime["id"])
            .values(context_state=state, context_version=(runtime["context_version"] or 0) + 1))


def downgrade() -> None:
    # The folders may have since been renamed or used for new conversations.
    # Keep valid ownership metadata and paths when rolling back application code.
    pass
