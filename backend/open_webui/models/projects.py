import logging
import re
import time
import uuid
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Session

from open_webui.internal.db import Base, get_db_context

log = logging.getLogger(__name__)


class Project(Base):
    __tablename__ = "project"

    # SQLite only auto-increments a column declared exactly INTEGER PRIMARY
    # KEY. The variant keeps local/unit databases useful while PostgreSQL
    # retains the intended BIGINT identity.
    id = Column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    user_id = Column(String, nullable=False, index=True)
    name = Column(Text, nullable=False)
    slug = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    type = Column(Text, nullable=False, default="workspace")
    root_path = Column(Text, nullable=True)
    default_profile = Column(Text, nullable=True)
    terminal_context_id = Column(Text, nullable=True)
    quota_bytes = Column(BigInteger, nullable=False, default=4 * 1024**3)
    meta = Column(JSON, nullable=False, default=dict)
    archived = Column(Boolean, nullable=False, default=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    deleted_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "slug", name="uq_project_user_slug"),
        Index("ix_project_user_updated", "user_id", "updated_at"),
    )


class ProjectModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: str
    name: str
    slug: str
    description: Optional[str] = None
    quota_bytes: int = 4 * 1024**3
    meta: dict = Field(default_factory=dict)
    archived: bool = False
    created_at: int
    updated_at: int
    deleted_at: Optional[int] = None


class ProjectForm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    quota_bytes: Optional[int] = Field(default=None, gt=0)
    meta: dict = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Project name is required")
        return value


class ProjectUpdateForm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    quota_bytes: Optional[int] = Field(default=None, gt=0)
    meta: Optional[dict] = None
    archived: Optional[bool] = None


class ProjectListResponse(BaseModel):
    items: list[ProjectModel]
    total: int


class ProjectsTable:
    def _slugify(self, value: str) -> str:
        value = value.strip().lower()
        value = re.sub(r"[^a-z0-9]+", "-", value)
        return re.sub(r"-+", "-", value).strip("-") or "project"

    def _ensure_slug(self, db: Session, user_id: str, name: str, project_id: Optional[int] = None) -> str:
        base = self._slugify(name)
        slug = base
        suffix = 2
        while True:
            query = db.query(Project.id).filter(Project.user_id == user_id, Project.slug == slug)
            if project_id is not None:
                query = query.filter(Project.id != project_id)
            if query.first() is None:
                return slug
            slug = f"{base}-{suffix}"
            suffix += 1

    def create_project(
        self, user_id: str, form_data: ProjectForm, db: Optional[Session] = None
    ) -> ProjectModel:
        if not str(user_id).strip():
            raise ValueError("Project owner is required")
        # Pydantic validates API input, but callers in the runtime also use
        # this table directly. Keep the ownership and quota invariants here.
        name = form_data.name.strip()
        if not name:
            raise ValueError("Project name is required")
        quota_bytes = (
            int(form_data.quota_bytes)
            if form_data.quota_bytes is not None
            else 4 * 1024**3
        )
        if quota_bytes <= 0:
            raise ValueError("Project quota must be positive")
        with get_db_context(db) as db:
            now = int(time.time())
            item = Project(
                user_id=user_id,
                name=name,
                slug=self._ensure_slug(db, user_id, name),
                description=form_data.description,
                quota_bytes=quota_bytes,
                meta=form_data.meta or {},
                archived=False,
                created_at=now,
                updated_at=now,
            )
            db.add(item)
            db.flush()
            # Legacy callers still create Projects directly. Publish their
            # sidebar Folder in the same transaction, as the migration does.
            self._publish_project_folder(db, item, now)
            db.commit()
            db.refresh(item)
            return ProjectModel.model_validate(item)

    @staticmethod
    def _project_folder_id(user_id: str, project_id: int) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:project-folder:{user_id}:{project_id}"))

    def _publish_project_folder(self, db: Session, item: Project, now: int) -> None:
        from open_webui.models.folders import Folder
        from open_webui.utils.agent_workspace import project_workspace_path

        folder_id = self._project_folder_id(item.user_id, item.id)
        if db.get(Folder, folder_id) is not None:
            return
        names = {value.casefold() for (value,) in db.query(Folder.name).filter_by(user_id=item.user_id)
                 if isinstance(value, str)}
        folder_name = item.name
        suffix = 1
        while folder_name.casefold() in names:
            folder_name = f"{item.name} (workspace{'' if suffix == 1 else ' ' + str(suffix)})"
            suffix += 1
        db.add(Folder(
            id=folder_id, user_id=item.user_id, name=folder_name,
            meta={"wanglab_project_id": item.id, "workspace_project_id": item.id,
                "workspace_root": project_workspace_path(item.id), "workspace_label": folder_name},
            is_expanded=False, created_at=now, updated_at=now,
        ))

    def _withdraw_project_folder(self, db: Session, item: Project) -> None:
        """Remove the published sidebar Folder of a deleted project if it is empty.

        Every file request in a deleted project's folder fails, so an empty
        folder would only be a dead entry. A folder still holding chats or
        subfolders stays, so its chats can be moved out; the project's files
        stay on disk for restore either way.
        """
        from open_webui.models.chats import Chat
        from open_webui.models.folders import Folder

        folder = db.query(Folder).filter_by(
            id=self._project_folder_id(item.user_id, item.id), user_id=item.user_id,
        ).with_for_update().first()
        if folder is None or (folder.meta or {}).get("wanglab_project_id") != item.id:
            return
        if db.query(Chat.id).filter_by(user_id=item.user_id, folder_id=folder.id).first():
            return
        if db.query(Folder.id).filter_by(user_id=item.user_id, parent_id=folder.id).first():
            return
        db.delete(folder)

    def get_project_by_id(
        self,
        project_id: int,
        user_id: str,
        db: Optional[Session] = None,
        *,
        include_deleted: bool = False,
    ) -> Optional[ProjectModel]:
        with get_db_context(db) as db:
            query = db.query(Project).filter(
                Project.id == project_id, Project.user_id == user_id
            )
            if not include_deleted:
                query = query.filter(Project.deleted_at.is_(None))
            item = query.first()
            return ProjectModel.model_validate(item) if item else None

    def get_projects_by_user_id(
        self,
        user_id: str,
        db: Optional[Session] = None,
        *,
        include_archived: bool = True,
        include_deleted: bool = False,
    ) -> list[ProjectModel]:
        with get_db_context(db) as db:
            query = db.query(Project).filter(Project.user_id == user_id)
            if not include_deleted:
                query = query.filter(Project.deleted_at.is_(None))
            if not include_archived:
                query = query.filter(Project.archived.is_(False))
            rows = query.order_by(
                Project.archived.asc(), Project.updated_at.desc(), Project.id.desc()
            ).all()
            return [ProjectModel.model_validate(item) for item in rows]

    def update_project_by_id(
        self,
        project_id: int,
        user_id: str,
        form_data: ProjectUpdateForm,
        db: Optional[Session] = None,
    ) -> Optional[ProjectModel]:
        with get_db_context(db) as db:
            item = (
                db.query(Project)
                .filter(
                    Project.id == project_id,
                    Project.user_id == user_id,
                    Project.deleted_at.is_(None),
                )
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            payload = form_data.model_dump(exclude_unset=True)
            if "name" in payload:
                name = str(payload["name"] or "").strip()
                if not name:
                    raise ValueError("Project name is required")
                item.name = name
                item.slug = self._ensure_slug(db, user_id, item.name, project_id=project_id)
            for key in ("description", "quota_bytes", "archived"):
                if key in payload and payload[key] is not None:
                    setattr(item, key, payload[key])
            if "meta" in payload and payload["meta"] is not None:
                item.meta = payload["meta"]
            item.updated_at = int(time.time())
            db.commit()
            db.refresh(item)
            return ProjectModel.model_validate(item)

    def archive_project_by_id(
        self, project_id: int, user_id: str, db: Optional[Session] = None
    ) -> Optional[ProjectModel]:
        return self.update_project_by_id(
            project_id,
            user_id,
            ProjectUpdateForm(archived=True),
            db=db,
        )

    def restore_project_by_id(
        self, project_id: int, user_id: str, db: Optional[Session] = None
    ) -> Optional[ProjectModel]:
        with get_db_context(db) as db:
            item = (
                db.query(Project)
                .filter(Project.id == project_id, Project.user_id == user_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return None
            if item.deleted_at is not None:
                self._publish_project_folder(db, item, int(time.time()))
            item.deleted_at = None
            item.archived = False
            item.updated_at = int(time.time())
            db.commit()
            db.refresh(item)
            return ProjectModel.model_validate(item)

    def delete_project_by_id(
        self, project_id: int, user_id: str, db: Optional[Session] = None
    ) -> bool:
        with get_db_context(db) as db:
            item = (
                db.query(Project)
                .filter(Project.id == project_id, Project.user_id == user_id)
                .with_for_update()
                .first()
            )
            if item is None:
                return False
            if item.deleted_at is None:
                item.deleted_at = int(time.time())
                item.updated_at = item.deleted_at
                self._withdraw_project_folder(db, item)
                db.commit()
            return True
