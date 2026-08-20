import logging
import re
import time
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
    quota_bytes = Column(BigInteger, nullable=False, default=2 * 1024**3)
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
    type: str = "workspace"
    root_path: Optional[str] = None
    default_profile: Optional[str] = None
    terminal_context_id: Optional[str] = None
    quota_bytes: int = 2 * 1024**3
    meta: dict = Field(default_factory=dict)
    archived: bool = False
    created_at: int
    updated_at: int
    deleted_at: Optional[int] = None


class ProjectForm(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    type: str = "workspace"
    root_path: Optional[str] = None
    default_profile: Optional[str] = None
    terminal_context_id: Optional[str] = None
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
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    type: Optional[str] = None
    root_path: Optional[str] = None
    default_profile: Optional[str] = None
    terminal_context_id: Optional[str] = None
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
            else 2 * 1024**3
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
                type=form_data.type,
                root_path=form_data.root_path,
                default_profile=form_data.default_profile,
                terminal_context_id=form_data.terminal_context_id,
                quota_bytes=quota_bytes,
                meta=form_data.meta or {},
                archived=False,
                created_at=now,
                updated_at=now,
            )
            db.add(item)
            db.commit()
            db.refresh(item)
            return ProjectModel.model_validate(item)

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
            for key in ("description", "type", "root_path", "default_profile", "terminal_context_id", "quota_bytes", "archived"):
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
                db.commit()
            return True
