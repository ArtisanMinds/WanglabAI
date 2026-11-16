import logging
import time
import uuid
import posixpath
from dataclasses import dataclass
from typing import Optional
import re


from pydantic import BaseModel, ConfigDict
from sqlalchemy import BigInteger, Column, Text, JSON, Boolean, func
from sqlalchemy.orm import Session

from open_webui.internal.db import Base, JSONField, get_db, get_db_context
from open_webui.utils.agent_workspace import (
    AGENT_WORKSPACE_ROOT,
    normalize_workspace_root,
    project_workspace_path,
)

log = logging.getLogger(__name__)


####################
# Folder DB Schema
####################


class Folder(Base):
    __tablename__ = "folder"
    id = Column(Text, primary_key=True, unique=True)
    parent_id = Column(Text, nullable=True)
    user_id = Column(Text)
    name = Column(Text)
    items = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=True)
    data = Column(JSON, nullable=True)
    is_expanded = Column(Boolean, default=False)
    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)


class FolderModel(BaseModel):
    id: str
    parent_id: Optional[str] = None
    user_id: str
    name: str
    items: Optional[dict] = None
    meta: Optional[dict] = None
    data: Optional[dict] = None
    is_expanded: bool = False
    created_at: int
    updated_at: int

    model_config = ConfigDict(from_attributes=True)


class FolderMetadataResponse(BaseModel):
    icon: Optional[str] = None
    system: Optional[str] = None
    workspace_root: Optional[str] = None
    workspace_label: Optional[str] = None
    workspace_project_id: Optional[int] = None


class FolderNameIdResponse(BaseModel):
    id: str
    name: str
    meta: Optional[FolderMetadataResponse] = None
    parent_id: Optional[str] = None
    is_expanded: bool = False
    # Visible (unarchived, unpinned) conversations directly in this folder.
    chat_count: int = 0
    created_at: int
    updated_at: int


####################
# Forms
####################


class FolderForm(BaseModel):
    name: str
    data: Optional[dict] = None
    meta: Optional[dict] = None
    parent_id: Optional[str] = None
    model_config = ConfigDict(extra="allow")


class FolderUpdateForm(BaseModel):
    name: Optional[str] = None
    data: Optional[dict] = None
    meta: Optional[dict] = None
    model_config = ConfigDict(extra="allow")


@dataclass(frozen=True)
class FolderWorkspace:
    root: str
    label: str
    project_id: Optional[int] = None

    def metadata(self) -> dict:
        return {
            "workspace_root": self.root,
            "workspace_label": self.label,
            "workspace_project_id": self.project_id,
        }


def folder_workspace_bindings(folders: list[FolderModel]) -> dict[str, FolderWorkspace]:
    """Resolve each project folder's workspace, preserving legacy storage paths."""
    by_id = {folder.id: folder for folder in folders}
    bindings: dict[str, FolderWorkspace] = {}
    visiting: set[str] = set()

    def resolve(folder: FolderModel) -> FolderWorkspace:
        if folder.id in bindings:
            return bindings[folder.id]
        if folder.id in visiting:
            raise ValueError("Folder cannot contain itself")
        visiting.add(folder.id)
        meta = folder.meta or {}
        project_id = meta.get("workspace_project_id", meta.get("wanglab_project_id"))
        project_id = int(project_id) if project_id is not None else None
        if project_id is not None and project_id <= 0:
            raise ValueError("Invalid workspace project")
        root = meta.get("workspace_root")
        label = folder.name
        if root is not None:
            root = normalize_workspace_root(root)
        elif project_id is not None:
            root = project_workspace_path(project_id)
        elif folder.parent_id in by_id:
            parent = resolve(by_id[folder.parent_id])
            # Virtual Folder names were not restricted to filesystem names.
            # Such groups retain an independent directory keyed by their id.
            name = folder.name
            if name not in {"", ".", ".."} and not any(c in name for c in "/\\\x00"):
                root = posixpath.join(parent.root, name)
                project_id = parent.project_id
            else:
                root = f"{AGENT_WORKSPACE_ROOT}/.folders/{folder.id}"
        else:
            root = f"{AGENT_WORKSPACE_ROOT}/.folders/{folder.id}"
        root = normalize_workspace_root(root)
        if project_id is not None:
            project_root = project_workspace_path(project_id)
            if root != project_root and not root.startswith(f"{project_root}/"):
                raise ValueError("Workspace directory does not belong to this project")
        binding = FolderWorkspace(root=root, label=label, project_id=project_id)
        bindings[folder.id] = binding
        visiting.remove(folder.id)
        return binding

    for folder in folders:
        resolve(folder)
    return bindings


class FolderTable:
    def relocate_workspace_directories(self, user_id: str, source: str, destination: str, *, db: Session) -> list[tuple[str, str]]:
        """Keep directory catalog bindings aligned with a physical rename or move."""
        owned = db.query(Folder).filter_by(user_id=user_id).with_for_update().all()
        bindings = folder_workspace_bindings(owned)
        target_parent = next((folder for folder in owned
            if bindings[folder.id].root == posixpath.dirname(destination)), None)
        moved = []
        for folder in owned:
            binding = bindings[folder.id]
            if binding.root != source and not binding.root.startswith(source + "/"):
                continue
            root = destination + binding.root[len(source):]
            project = re.match(re.escape(AGENT_WORKSPACE_ROOT) + r"/\.projects/(\d+)(?:/|$)", root)
            if binding.root == source:
                folder.parent_id = target_parent.id if target_parent else None
                folder.name = posixpath.basename(destination)
            folder.meta = {**(folder.meta or {}), "workspace_root": root, "workspace_label": folder.name,
                           "workspace_project_id": int(project[1]) if project else None}
            folder.updated_at = int(time.time())
            moved.append((binding.root, root))
        return moved

    def register_workspace_directories(self, user_id: str, root: str, directories: list[str],
                                       project_id: Optional[int] = None) -> bool:
        """Index existing user directories in the native folder tree without moving bytes."""
        from open_webui.models.users import User

        with get_db() as db:
            requested = {posixpath.join(root, directory) for directory in directories}
            existing = {row[0] for row in db.query(Folder.meta["workspace_root"].as_string()).filter(
                Folder.user_id == user_id, Folder.meta["workspace_root"].as_string().in_(requested)).all()}
            if requested.issubset(existing):
                return False
            # Parallel files from one folder upload must create one catalog entry.
            db.query(User.id).filter_by(id=user_id).with_for_update().first()
            owned = db.query(Folder).filter_by(user_id=user_id).all()
            bindings = folder_workspace_bindings(owned)
            by_root = {bindings[folder.id].root: folder for folder in owned}
            changed = False
            for directory in sorted(set(directories)):
                parent = by_root.get(root)
                path = root
                for name in directory.split("/"):
                    if name in {"", ".", ".."} or name.startswith(".") or "\\" in name:
                        break
                    path = posixpath.join(path, name)
                    current = by_root.get(path)
                    if current is None:
                        now = int(time.time())
                        parent_id = parent.id if parent else None
                        names = {folder.name for folder in by_root.values() if folder.parent_id == parent_id}
                        label, suffix = name, 2
                        while label in names:
                            label = f"{name} ({suffix})"
                            suffix += 1
                        current = Folder(id=str(uuid.uuid4()), user_id=user_id, name=label,
                            parent_id=parent_id,
                            meta=FolderWorkspace(path, label, project_id).metadata(),
                            created_at=now, updated_at=now, is_expanded=False)
                        db.add(current)
                        by_root[path] = current
                        changed = True
                    parent = current
            db.commit()
            return changed

    def insert_new_folder(
        self,
        user_id: str,
        form_data: FolderForm,
        parent_id: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[FolderModel]:
        with get_db_context(db) as db:
            if (
                parent_id is not None
                and not db.query(Folder.id)
                .filter_by(id=parent_id, user_id=user_id)
                .first()
            ):
                raise ValueError("Parent folder not found")
            id = str(uuid.uuid4())
            folder = FolderModel(
                id=id,
                user_id=user_id,
                name=form_data.name,
                data=form_data.data,
                meta=form_data.meta,
                parent_id=parent_id,
                created_at=int(time.time()),
                updated_at=int(time.time()),
            )
            owned = self.get_folders_by_user_id(user_id, db=db) if parent_id else []
            bindings = folder_workspace_bindings([*owned, folder])
            binding = bindings[id]
            # Moved and renamed folders keep their old directory. A new folder
            # whose name now derives the same path must not share their files.
            used = {item.root for key, item in bindings.items() if key != id}
            if binding.root in used and not (folder.meta or {}).get("workspace_root"):
                suffix = 2
                while f"{binding.root} ({suffix})" in used:
                    suffix += 1
                binding = FolderWorkspace(f"{binding.root} ({suffix})", binding.label, binding.project_id)
            folder.meta = {**(folder.meta or {}), **binding.metadata()}
            try:
                result = Folder(**folder.model_dump())
                db.add(result)
                db.commit()
                db.refresh(result)
                if result:
                    return FolderModel.model_validate(result)
                else:
                    return None
            except Exception as e:
                log.exception(f"Error inserting a new folder: {e}")
                return None

    def get_folder_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[FolderModel]:
        try:
            with get_db_context(db) as db:
                folder = db.query(Folder).filter_by(id=id, user_id=user_id).first()

                if not folder:
                    return None

                return FolderModel.model_validate(folder)
        except Exception:
            return None

    def get_children_folders_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> Optional[list[FolderModel]]:
        try:
            with get_db_context(db) as db:
                folders = []

                def get_children(folder):
                    children = self.get_folders_by_parent_id_and_user_id(
                        folder.id, user_id, db=db
                    )
                    for child in children:
                        get_children(child)
                        folders.append(child)

                folder = db.query(Folder).filter_by(id=id, user_id=user_id).first()
                if not folder:
                    return None

                get_children(folder)
                return folders
        except Exception:
            return None

    def get_folders_by_user_id(
        self, user_id: str, db: Optional[Session] = None
    ) -> list[FolderModel]:
        with get_db_context(db) as db:
            return [
                FolderModel.model_validate(folder)
                for folder in db.query(Folder).filter_by(user_id=user_id).all()
            ]

    def get_folder_by_parent_id_and_user_id_and_name(
        self,
        parent_id: Optional[str],
        user_id: str,
        name: str,
        db: Optional[Session] = None,
    ) -> Optional[FolderModel]:
        try:
            with get_db_context(db) as db:
                # Check if folder exists
                folder = (
                    db.query(Folder)
                    .filter_by(parent_id=parent_id, user_id=user_id)
                    .filter(Folder.name.ilike(name))
                    .first()
                )

                if not folder:
                    return None

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"get_folder_by_parent_id_and_user_id_and_name: {e}")
            return None

    def get_folders_by_parent_id_and_user_id(
        self, parent_id: Optional[str], user_id: str, db: Optional[Session] = None
    ) -> list[FolderModel]:
        with get_db_context(db) as db:
            return [
                FolderModel.model_validate(folder)
                for folder in db.query(Folder)
                .filter_by(parent_id=parent_id, user_id=user_id)
                .all()
            ]

    def update_folder_parent_id_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        parent_id: Optional[str],
        db: Optional[Session] = None,
    ) -> Optional[FolderModel]:
        try:
            with get_db_context(db) as db:
                # Serialize reparenting within one owner's tree so concurrent
                # moves cannot create a cycle between two folders.
                folders = {
                    item.id: item
                    for item in db.query(Folder)
                    .filter_by(user_id=user_id)
                    .order_by(Folder.id)
                    .with_for_update()
                    .all()
                }
                folder = folders.get(id)

                if not folder:
                    return None

                ancestor_id = parent_id
                visited = {id}
                while ancestor_id is not None:
                    if ancestor_id in visited:
                        raise ValueError("Folder cannot contain itself")
                    ancestor = folders.get(ancestor_id)
                    if ancestor is None:
                        raise ValueError("Parent folder not found")
                    visited.add(ancestor_id)
                    ancestor_id = ancestor.parent_id

                binding = folder_workspace_bindings(list(folders.values()))[id]
                folder.meta = {**(folder.meta or {}), **binding.metadata()}
                folder.parent_id = parent_id
                folder.updated_at = int(time.time())

                db.commit()

                return FolderModel.model_validate(folder)
        except ValueError:
            raise
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def update_folder_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        form_data: FolderUpdateForm,
        db: Optional[Session] = None,
    ) -> Optional[FolderModel]:
        try:
            with get_db_context(db) as db:
                folder = db.query(Folder).filter_by(id=id, user_id=user_id).first()

                if not folder:
                    return None

                form_data = form_data.model_dump(exclude_unset=True)

                existing_folder = (
                    db.query(Folder)
                    .filter_by(
                        name=form_data.get("name"),
                        parent_id=folder.parent_id,
                        user_id=user_id,
                    )
                    .first()
                )

                if existing_folder and existing_folder.id != id:
                    return None

                if "name" in form_data and not (folder.meta or {}).get(
                    "workspace_root"
                ):
                    binding = folder_workspace_bindings(
                        self.get_folders_by_user_id(user_id, db=db)
                    )[id]
                    folder.meta = {**(folder.meta or {}), **binding.metadata()}
                folder.name = form_data.get("name", folder.name)
                if "data" in form_data:
                    folder.data = {
                        **(folder.data or {}),
                        **form_data["data"],
                    }

                if "meta" in form_data:
                    folder.meta = {
                        **(folder.meta or {}),
                        **form_data["meta"],
                    }

                folder.meta = {**(folder.meta or {}), "workspace_label": folder.name}

                folder.updated_at = int(time.time())
                db.commit()

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def update_folder_is_expanded_by_id_and_user_id(
        self, id: str, user_id: str, is_expanded: bool, db: Optional[Session] = None
    ) -> Optional[FolderModel]:
        try:
            with get_db_context(db) as db:
                folder = db.query(Folder).filter_by(id=id, user_id=user_id).first()

                if not folder:
                    return None

                folder.is_expanded = is_expanded
                folder.updated_at = int(time.time())

                db.commit()

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def delete_folder_by_id_and_user_id(
        self, id: str, user_id: str, db: Optional[Session] = None
    ) -> list[str]:
        try:
            with get_db_context(db) as db:
                owned = (
                    db.query(Folder)
                    .filter_by(user_id=user_id)
                    .order_by(Folder.id)
                    .with_for_update()
                    .all()
                )
                folder = next((item for item in owned if item.id == id), None)
                if not folder:
                    return []
                bindings = folder_workspace_bindings(owned)
                for child in owned:
                    if child.parent_id == id:
                        # Subfolders move up one level; their pinned root keeps
                        # their files where they are.
                        child.meta = {
                            **(child.meta or {}),
                            **bindings[child.id].metadata(),
                        }
                        child.parent_id = folder.parent_id
                db.delete(folder)
                db.commit()
                return [id]
        except Exception as e:
            log.error(f"delete_folder: {e}")
            return []

    def normalize_folder_name(self, name: str) -> str:
        # Replace _ and space with a single space, lower case, collapse multiple spaces
        name = re.sub(r"[\s_]+", " ", name)
        return name.strip().lower()

    def search_folders_by_names(
        self, user_id: str, queries: list[str], db: Optional[Session] = None
    ) -> list[FolderModel]:
        """
        Search for folders for a user where the name matches any of the queries, treating _ and space as equivalent, case-insensitive.
        """
        normalized_queries = [self.normalize_folder_name(q) for q in queries]
        if not normalized_queries:
            return []

        results = {}
        with get_db_context(db) as db:
            folders = db.query(Folder).filter_by(user_id=user_id).all()
            for folder in folders:
                if self.normalize_folder_name(folder.name) in normalized_queries:
                    results[folder.id] = FolderModel.model_validate(folder)

        # Return the results as a list
        if not results:
            return []
        else:
            results = list(results.values())
            return results

    def search_folders_by_name_contains(
        self, user_id: str, query: str, db: Optional[Session] = None
    ) -> list[FolderModel]:
        """
        Partial match: normalized name contains (as substring) the normalized query.
        """
        normalized_query = self.normalize_folder_name(query)
        results = []
        with get_db_context(db) as db:
            folders = db.query(Folder).filter_by(user_id=user_id).all()
            for folder in folders:
                norm_name = self.normalize_folder_name(folder.name)
                if normalized_query in norm_name:
                    results.append(FolderModel.model_validate(folder))
        return results


Folders = FolderTable()
