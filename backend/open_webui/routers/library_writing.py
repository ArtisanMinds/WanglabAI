"""Library writing projects in personal and research-group spaces."""

import binascii
import codecs
import errno
import json
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import zlib
from base64 import urlsafe_b64decode, urlsafe_b64encode
from contextlib import asynccontextmanager, contextmanager
from difflib import unified_diff
from functools import partial
from io import BytesIO
from itertools import chain, islice, takewhile
from pathlib import Path, PurePosixPath
from typing import Annotated
from urllib.parse import quote, urlencode
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as MultipartFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect
from starlette.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, literal, or_, select, tuple_, union_all

from open_webui.env import DATA_DIR
from open_webui.internal.db import get_db
from open_webui.models.access_grants import AccessGrant
from open_webui.models.library_writing import iter_writing_blob
from open_webui.models.groups import Group, GroupMember
from open_webui.models.library_writing import (
    LEGACY_DICTIONARY_PATH,
    WritingAnnotation, WritingBlob, WritingBlobChunk, WritingChange, WritingFile, WritingMember, WritingProject, WritingRevision,
    WritingViewer,
    lock_writing_blob, personal_quota, personal_writing_bytes, store_writing_blob, writing_blob_digest,
    writing_blob_scope, writing_content, writing_contents,
)
from open_webui.models.storage import _begin_sqlite_write
from open_webui.models.users import User
from open_webui.routers.agent_files import MAX_WORKSPACE_ARCHIVE_ENTRIES, MAX_WORKSPACE_EDIT_BYTES, TemporaryWorkspaceArchiveResponse, WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE
from open_webui.socket.main import emit_to_users
from open_webui.utils.auth import VERIFIED_USER_ROLES, get_verified_user
from open_webui.utils.chat_titles import numbered_branch_title
from open_webui.utils.library import groups, writing_sharing
from open_webui.utils.library.writing_retention import collect_writing_blobs, plan_file_history, thin_file_history
from open_webui.utils.upload_limits import MAX_WORKSPACE_UPLOAD_BYTES

router = APIRouter(prefix="/tex/projects")
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "utils" / "library" / "tex_templates"
def _template_catalog():
    catalog = {}
    for manifest in [TEMPLATE_DIR / "catalog.json", *sorted(TEMPLATE_DIR.glob("*/manifest.json"))]:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for item in (data if isinstance(data, list) else [data]):
            key = item["id"]
            if key in catalog:
                raise ValueError(f"Duplicate writing template: {key}")
            catalog[key] = {**item, "files": {path: manifest.parent / source for path, source in item["files"].items()}}
    return catalog


TEMPLATES = _template_catalog()
TEX_PROOFREAD_BYTES = 2 * 1024**2
DICTIONARY_PATH = ".writing-dictionary.txt"
DICTIONARY_PATHS = (DICTIONARY_PATH, LEGACY_DICTIONARY_PATH)
PATH_LIMIT = 240
HISTORY_EDIT_IDLE_SECONDS = 120
HISTORY_EDIT_SPAN_SECONDS = 300
SOURCE_ZIP_COMMENT = b"WanglabAI writing project sources"
# Standard editable types from the local Overleaf import, plus existing writing data formats.
SOURCE_EXTENSIONS = frozenset({
    ".asy", ".bbl", ".bbx", ".bib", ".bibtex", ".bst", ".cbx", ".cfg", ".clo", ".cls", ".csv",
    ".dat", ".def", ".dtx", ".gv", ".inc", ".ins", ".ist", ".latex", ".lbx", ".lco", ".ldf", ".lhs",
    ".ltx", ".lua", ".m", ".md", ".mf", ".mk", ".mtx", ".rmd", ".rnw", ".rtex", ".rtx", ".sty",
    ".tex", ".tikz", ".txt", ".xmpdata", ".yaml", ".yml",
})
SOURCE_NAMES = frozenset({"authors", "changelog", "copying", "gnumakefile", "install", "latexmkrc", "license", "makefile", "news", "readme"})
FIGURE_HEADERS = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".pdf": b"%PDF-"}
RASTER_HEADERS = (FIGURE_HEADERS[".png"], FIGURE_HEADERS[".jpg"])
SYSTEM_FILES = {"__macosx", ".ds_store", "thumbs.db", "desktop.ini"}
SYSTEM_FILE_PREFIX = "._"
BUILD_SUFFIXES = (".aux", ".log", ".out", ".toc", ".lof", ".lot", ".fls", ".fdb_latexmk", ".synctex", ".synctex.gz",
                  ".blg", ".bcf", ".run.xml", ".xdv", ".dvi", ".nav", ".snm", ".vrb")


def _writing_limit(kind, limit, actual, path=None):
    return HTTPException(413, {"code": "writing_limit", "kind": kind, "limit": limit, "actual": actual,
                               **({"path": path} if path else {})})


def _writing_file_error(kind, path):
    return HTTPException(422, {"code": "writing_file_error", "kind": kind, "path": path})


def relative_path(path):
    return all(re.fullmatch(r"[\w][\w .-]*", part) and not part.endswith((" ", ".")) for part in path.split("/"))


def is_text_source(path):
    name = PurePosixPath(path).name.lower()
    return PurePosixPath(name).suffix in SOURCE_EXTENSIONS or name in SOURCE_NAMES


def _download_only(path, size):
    return PurePosixPath(path).suffix.lower() not in FIGURE_HEADERS and (
        not is_text_source(path) or size > MAX_WORKSPACE_EDIT_BYTES
    )


class ProjectTitle(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def title_required(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("Project title is required")
        return value.strip()


class ProjectDestination(ProjectTitle):
    group_id: str | None = Field(default=None, min_length=1, max_length=200)


class CreateProject(ProjectDestination):
    template_id: str = Field(default="blank", max_length=64)

    @field_validator("template_id")
    @classmethod
    def known_template(cls, value):
        if value not in TEMPLATES:
            raise ValueError("Choose an available writing template")
        return value


class SourceRevision(BaseModel):
    path: str = Field(max_length=PATH_LIMIT, min_length=1)
    revision: int = Field(ge=0)

    @field_validator("path")
    @classmethod
    def source_path(cls, path):
        if not relative_path(path) or not is_text_source(path):
            raise ValueError("Choose a relative source file path")
        return path


class SaveFile(SourceRevision):
    content: str

    @field_validator("content")
    @classmethod
    def text_source(cls, value):
        if "\x00" in value:
            raise ValueError("Choose a text source file")
        return value


class ProjectPath(BaseModel):
    path: str = Field(max_length=PATH_LIMIT, min_length=1)

    @field_validator("path")
    @classmethod
    def validate_path(cls, path):
        if not relative_path(path):
            raise ValueError("Choose a relative project path")
        return path


class DeleteProjectPath(ProjectPath):
    revisions: dict[str, Annotated[int, Field(gt=0, strict=True)]] = Field(max_length=MAX_WORKSPACE_ARCHIVE_ENTRIES)


class RenameProjectPath(DeleteProjectPath):
    new_path: str = Field(max_length=PATH_LIMIT, min_length=1)

    @field_validator("new_path")
    @classmethod
    def validate_new_path(cls, path):
        return cls.validate_path(path)


class CreateWritingAnnotation(SourceRevision):
    revision: int = Field(gt=0)
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)
    content: str = Field(min_length=1, max_length=50_000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("Annotation text is required")
        return value.strip()


class RevisionTag(BaseModel):
    path: str = Field(max_length=PATH_LIMIT, min_length=1)
    tag: str = Field(max_length=40)


class ProjectMembers(BaseModel):
    user_ids: list[str] = Field(max_length=500)
    viewer_ids: list[str] | None = Field(default=None, max_length=500)


class MoveProject(BaseModel):
    group_id: str = Field(min_length=1, max_length=200)


def _project_permissions(db, project, user_ids):
    """Map current readers to their edit permission. Missing users have no access."""
    grants = writing_sharing.accepted_grants(db, project).with_entities(AccessGrant.principal_id).subquery()
    readers = db.query(User.id, grants.c.principal_id, WritingViewer.user_id).select_from(User).outerjoin(
        grants, grants.c.principal_id == User.id,
    ).outerjoin(WritingViewer, (WritingViewer.project_id == project.id) & (WritingViewer.user_id == User.id)).filter(
        User.id.in_(user_ids), User.role.in_(VERIFIED_USER_ROLES),
    )
    pi = None
    if project.group_id:
        group = db.get(Group, project.group_id)
        if not group or not groups.library_enabled(group) or not groups.managed_group_ids(db, [project.group_id]):
            return {}
        readers = readers.join(GroupMember, GroupMember.user_id == User.id).filter(GroupMember.group_id == group.id)
        pi = groups.main_manager_id(db, group.id)
    else:
        readers = readers.filter(or_(User.id == project.owner_id, grants.c.principal_id.is_not(None)))
    return {uid: uid in (project.owner_id, pi) or (grant is not None and viewer is None)
            for uid, grant, viewer in readers}


def _can_edit(db, project, user_id):
    return _project_permissions(db, project, [user_id]).get(user_id, False)


def _project(db, user_id, project_id, *, write=False, owner=False, trashed=False):
    query = db.query(WritingProject).filter_by(id=project_id)
    if write:
        _begin_sqlite_write(db)
        query = query.with_for_update()
    else:
        # Keep membership, aggregate bytes and file revisions together while copying this snapshot.
        query = query.with_for_update(read=True)
    project = query.one_or_none()
    if not project:
        raise HTTPException(404, "Writing project not found")
    if (project.deleted_at is not None) != trashed or (trashed and project.owner_id != user_id):
        raise HTTPException(404, "Writing project not found")
    can_edit = _project_permissions(db, project, [user_id]).get(user_id)
    if can_edit is None:
        raise HTTPException(404, "Writing project not found")
    if owner and project.owner_id != user_id:
        raise HTTPException(403, "Only the project owner can do this")
    if write and not can_edit:
        raise HTTPException(403, "You have read-only access to this project")
    return project


def _summary(row, owner_name, shared_with):
    return {"id": row.id, "title": row.title, "owner_id": row.owner_id, "owner_name": owner_name,
            "group_id": row.group_id, "size_bytes": row.size_bytes, "updated_at": row.updated_at,
            "shared": bool(shared_with), "shared_with": shared_with}


def _member_ids(db, project):
    return [uid for uid, in writing_sharing.accepted_grants(db, project).with_entities(
        AccessGrant.principal_id,
    ).order_by(AccessGrant.principal_id)]


def _shared_users(query):
    return query.with_entities(AccessGrant.resource_id, User.id, User.name).order_by(
        func.lower(func.coalesce(User.name, "")), User.id,
    )


def _main_source(files):
    candidates = []
    for file in files:
        path = file["path"]
        if Path(path).suffix.lower() != ".tex":
            continue
        source = re.sub(r"(\\.)|%[^\r\n]*", lambda match: match[1] or "", file.get("content") or "")
        declares_document = bool(re.search(r"(?<!\\)\\documentclass(?=\s*[\[{])", source))
        begins_document = bool(re.search(r"(?<!\\)\\begin\s*\{document\}", source))
        candidates.append((not declares_document, not begins_document, path.count("/"), Path(path).name.lower() != "main.tex", path))
    return min(candidates)[-1] if candidates else None


def _folder_paths(db, project_id):
    return db.query(WritingFile.path).filter_by(project_id=project_id, revision=0).filter(
        WritingFile.path.not_in([path + "/" for path in DICTIONARY_PATHS])).order_by(WritingFile.path)


def _snapshot(db, project, user_id, *, contents=True):
    rows = db.query(WritingFile.path, WritingFile.revision, WritingBlob.size_bytes, WritingBlob.digest).join(
        WritingBlob, WritingBlob.digest == WritingFile.blob_hash,
    ).filter(WritingFile.project_id == project.id, WritingFile.path.not_in(DICTIONARY_PATHS)).order_by(WritingFile.path)
    files, figures, loaded = [], [], []
    remaining = MAX_WORKSPACE_EDIT_BYTES
    for path, revision, size, digest in rows:
        download_only = _download_only(path, size)
        if download_only or Path(path).suffix.lower() in FIGURE_HEADERS:
            figures.append({"path": path, "revision": revision, "size_bytes": size,
                            **({"download_only": True} if download_only else {})})
        else:
            if size <= remaining:
                remaining -= size
                # Without contents, only the TeX sources that choose the entry file are read.
                if contents or Path(path).suffix.lower() == ".tex":
                    loaded.append((len(files), digest))
            files.append({"path": path, "revision": revision, "content": None, "size_bytes": size})
    texts = writing_contents(db, {digest for _, digest in loaded})
    for index, digest in loaded:
        files[index]["content"] = texts[digest]
    entry = _main_source(chain(files, figures))
    if not contents:
        for file in files:
            file["content"] = None
    owner_name = db.query(User.name).filter(User.id == project.owner_id).scalar()
    shared_with = [{"user_id": uid, "name": name} for _, uid, name in _shared_users(writing_sharing.accepted_grants(db, project))]
    annotation_counts = dict(db.query(WritingAnnotation.path, func.count(WritingAnnotation.id))
                             .filter_by(project_id=project.id).filter(WritingAnnotation.path.not_in(DICTIONARY_PATHS))
                             .group_by(WritingAnnotation.path).all())
    return {**_summary(project, owner_name, shared_with), "members": sorted(item["user_id"] for item in shared_with),
            "annotation_counts": annotation_counts,
            "editable": _can_edit(db, project, user_id),
            "files": files, "figures": figures, "entry": entry,
            "folders": [path.removesuffix("/") for path, in _folder_paths(db, project.id)]}


def tool_source_rows(db, user_id, project_id, entry, revisions, *, whole_project=False, require_edit=False):
    project = _project(db, user_id, project_id)
    if require_edit and not _can_edit(db, project, user_id):
        raise HTTPException(403, "You have read-only access to this project")
    if not entry.lower().endswith(".tex"):
        raise HTTPException(422, "Choose a TeX source file")
    query = db.query(WritingFile.path, WritingFile.revision, WritingFile.blob_hash, WritingBlob.size_bytes).join(
        WritingBlob, WritingBlob.digest == WritingFile.blob_hash,
    ).filter(WritingFile.project_id == project_id, WritingFile.revision > 0)
    rows = (query.filter(WritingFile.path.not_in(DICTIONARY_PATHS)) if whole_project else query.filter(WritingFile.path == entry)).all()
    if not any(row.path == entry for row in rows):
        raise HTTPException(422, "Choose a TeX source file")
    if revisions is not None and ((whole_project and len(revisions) != len(rows))
                                  or any(revisions.get(row.path) != row.revision for row in rows)):
        raise HTTPException(409, "The source changed. Select the text again.")
    return rows


def proofreading_source(db, user_id, project_id, entry, revisions, *, load=False, require_edit=False):
    row, = tool_source_rows(db, user_id, project_id, entry, revisions, require_edit=require_edit)
    if row.size_bytes > TEX_PROOFREAD_BYTES:
        raise _writing_limit("lint_bytes", TEX_PROOFREAD_BYTES, row.size_bytes, entry)
    return (row.revision, writing_content(db, row.blob_hash)) if load else row.revision


def _dictionary_content(db, project_id):
    row = db.get(WritingFile, (project_id, DICTIONARY_PATH))
    return writing_content(db, row.blob_hash) if row and row.revision > 0 else ""


def _dictionary_words(lines):
    words = {}
    for line in lines:
        if word := line.strip():
            words.setdefault(word.casefold(), word)
    return words


def proofreading_words(project_id):
    with get_db() as db:
        return set(_dictionary_words(_dictionary_content(db, project_id).splitlines()))


def dictionary_words(request, user, project_id, *, word=None, remove=False):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=word is not None)
        words = _dictionary_words(_dictionary_content(db, project_id).splitlines())
        changed = word is not None and ((word.casefold() in words) == remove)
        if changed:
            if remove:
                del words[word.casefold()]
            else:
                words[word.casefold()] = word
            _save_project_dictionary(db, project, request, user, words.values())
        return {"words": list(words.values()), "editable": _can_edit(db, project, str(user.id))}, changed


def _save_project_dictionary(db, project, request, user, words):
    data = "".join(word + "\n" for word in words).encode()
    if len(data) > MAX_WORKSPACE_EDIT_BYTES:
        raise _writing_limit("edit_bytes", MAX_WORKSPACE_EDIT_BYTES, len(data), DICTIONARY_PATH)
    current = db.get(WritingFile, (project.id, DICTIONARY_PATH))
    revision = current.revision if current and current.revision > 0 else 0
    _save_locked_file(db, project, request, user, DICTIONARY_PATH, revision, partial(BytesIO, data), len(data))


def add_dictionary_word(request, user, project_id, form, items):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True)
        source = db.get(WritingFile, (project_id, form.path))
        if not source or source.revision <= 0 or source.revision != form.revision:
            raise HTTPException(409, "The source changed. Select the text again.")
        selection = next((item for item in (items or []) if item["span"] == form.span.model_dump()
                          and item["rule"] == form.rule), None)
        if selection is None:
            raise HTTPException(409, "Run proofreading for this revision")
        word = selection.get("matched_text", "").strip()
        if selection["kind"] != "Spelling" or not word or len(word.splitlines()) != 1:
            raise HTTPException(422, "Choose a spelling suggestion")
        content = _dictionary_content(db, project_id)
        words = _dictionary_words(content.splitlines())
        if word.casefold() not in words:
            words[word.casefold()] = word
            _save_project_dictionary(db, project, request, user, words.values())
        return word


def _personal_storage(db, request, user, *, service_auth=False):
    from open_webui.routers.agent_files import workspace_storage_batch

    storage_batch = partial(workspace_storage_batch, service_auth=True) if service_auth else workspace_storage_batch
    physical = from_thread.run(storage_batch, request, user, [])
    sources = personal_writing_bytes(db, str(user.id))
    quota = personal_quota(physical, sources)
    return {"source_bytes": sources, "used_bytes": quota["quota_used_bytes"], "quota_bytes": quota["quota_bytes"]}


def _lock_storage(db, user, group_id):
    if group_id:
        db.query(Group.id).filter_by(id=group_id).with_for_update().one()
    else:
        db.query(User.id).filter_by(id=str(user.id)).with_for_update().one()


def _writing_storage(db, request, user, group_id, *, service_auth=False):
    return groups.writing_storage(db, group_id) if group_id else _personal_storage(db, request, user, service_auth=service_auth)


def _reserve_blobs(db, request, user, group_id, digests, *, sizes=None, storage=None, service_auth=False):
    represented = writing_blob_scope(db, str(user.id), group_id)
    if sizes is None:
        growth = db.query(func.coalesce(func.sum(WritingBlob.size_bytes), 0)).filter(
            WritingBlob.digest.in_(digests), WritingBlob.digest.not_in(represented),
        ).scalar()
    else:
        present = {digest for (digest,) in represented.filter(WritingRevision.blob_hash.in_(digests)).distinct()}
        growth = sum(sizes[digest] for digest in sizes.keys() - present)
    if growth == 0:
        return
    if storage is None:
        storage = _writing_storage(db, request, user, group_id, service_auth=service_auth)
    if storage["quota_bytes"]:
        available = max(0, storage["quota_bytes"] - storage["used_bytes"])
        if growth > available:
            raise _writing_limit("group_space" if group_id else "personal_space", available, growth)


@router.get("")
def list_projects(request: Request, group_id: str | None = None, include_storage: bool = True,
                  trashed: bool = False, user=Depends(get_verified_user)):
    uid = str(user.id)
    with get_db() as db:
        rows = db.query(WritingProject).filter(
            WritingProject.deleted_at.is_not(None) if trashed else WritingProject.deleted_at.is_(None),
        )
        if group_id:
            groups.require_member(db, uid, group_id)
        if trashed:
            rows = rows.filter_by(owner_id=uid, group_id=group_id)
        elif group_id:
            rows = rows.filter_by(group_id=group_id)
        else:
            invited = writing_sharing.accepted_grants(db).filter(
                AccessGrant.principal_id == uid, WritingProject.group_id.is_(None)
            ).exists()
            rows = rows.filter(or_((WritingProject.group_id.is_(None) & (WritingProject.owner_id == uid)), invited))
        rows = rows.outerjoin(User, User.id == WritingProject.owner_id).add_columns(User.name)
        order = WritingProject.deleted_at if trashed else WritingProject.updated_at
        projects = rows.order_by(order.desc(), WritingProject.id).all()
        collaborators = {}
        if projects and not trashed:
            grants = writing_sharing.accepted_grants(db).join(WritingProject, WritingProject.id == AccessGrant.resource_id).filter(
                AccessGrant.resource_id.in_([project.id for project, _ in projects]),
            )
            for project_id, user_id, name in _shared_users(grants):
                collaborators.setdefault(project_id, []).append({"user_id": user_id, "name": name})
        result = {
            "items": [
                {**_summary(row, name, collaborators.get(row.id, [])), "deleted_at": row.deleted_at}
                for row, name in projects
            ],
            "limits": {"upload_bytes": MAX_WORKSPACE_UPLOAD_BYTES, "edit_bytes": MAX_WORKSPACE_EDIT_BYTES},
        }
        if include_storage:
            result["storage"] = groups.writing_storage(db, group_id) if group_id else _personal_storage(db, request, user)
        return result


@router.get("/templates")
def list_templates(user=Depends(get_verified_user)):
    return {"items": [{k: v for k, v in item.items() if k != "files"} for item in TEMPLATES.values()]}


def _template(template_id: str):
    if template_id not in TEMPLATES:
        raise HTTPException(404, "Template not found")
    return TEMPLATES[template_id]


@router.get("/templates/{template_id}/preview")
def preview_template(template_id: str, user=Depends(get_verified_user)):
    path = "main.tex"
    return {"path": path, "content": _template(template_id)["files"][path].read_text(encoding="utf-8")}


@router.get("/templates/{template_id}/source.zip")
def export_template(template_id: str, user=Depends(get_verified_user)):
    template = _template(template_id)
    return _source_archive(template["name"], ((path, source.read_bytes()) for path, source in template["files"].items()))


@router.get("/invitations")
def read_invitations(user=Depends(get_verified_user)):
    with get_db() as db:
        return {"items": writing_sharing.pending_invitations(db, str(user.id))}


def _notify_invitations(recipients, *, invitation_id=None):
    if recipients:
        data = {"invitation_id": invitation_id} if invitation_id else {}
        from_thread.run(emit_to_users, "writing-invitations", data, sorted(recipients))


def _sharing_changed(project_id, recipients):
    from open_webui.routers.library_tex_collaboration import revalidate_project
    from_thread.run(revalidate_project, project_id)
    _notify_invitations(recipients)


def _respond_to_invitation(invitation_id, user, *, accept):
    with get_db() as db:
        _begin_sqlite_write(db)
        result = writing_sharing.respond_to_invitation(db, str(user.id), invitation_id, accept)
        project = db.get(WritingProject, result["project_id"])
        decision = {**result, "project_title": project.title, "name": user.name}
        owner = project.owner_id
        db.commit()
    _notify_invitations({str(user.id)}, invitation_id=invitation_id)
    # The owner refreshes the project list and open share dialog, and sees who answered.
    from_thread.run(emit_to_users, "writing-invitations", {"invitation_id": invitation_id, "decision": decision}, [owner])
    return result


@router.post("/invitations/{invitation_id}/accept")
def accept_invitation(invitation_id: str, user=Depends(get_verified_user)):
    return _respond_to_invitation(invitation_id, user, accept=True)


@router.post("/invitations/{invitation_id}/reject")
def reject_invitation(invitation_id: str, user=Depends(get_verified_user)):
    return _respond_to_invitation(invitation_id, user, accept=False)


@router.post("")
def create_project(request: Request, form: CreateProject, user=Depends(get_verified_user)):
    contents = [(path, filename.stat().st_size, partial(filename.open, "rb"))
                for path, filename in TEMPLATES[form.template_id]["files"].items()]
    return _create_project(request, user, form, contents)


def _validate_source(path, size, open_source):
    suffix = PurePosixPath(path).suffix.lower()
    if path != DICTIONARY_PATH and _download_only(path, size):
        return
    with open_source() as source:
        if suffix in FIGURE_HEADERS:
            headers = (FIGURE_HEADERS[".pdf"],) if suffix == ".pdf" else RASTER_HEADERS
            if not source.read(8).startswith(headers):
                raise _writing_file_error("figure_format", path)
            return
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            while chunk := source.read(1024**2):
                if b"\x00" in chunk:
                    raise _writing_file_error("source_encoding", path)
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            raise _writing_file_error("source_encoding", path) from exc


def _create_project(request, user, form, contents, *, folders=(), archive_import=False):
    uid = str(user.id)
    project_id = str(uuid.uuid4())
    with get_db() as db:
        _begin_sqlite_write(db)
        if form.group_id:
            groups.require_member(db, uid, form.group_id)
        _lock_storage(db, user, form.group_id)
        storage = _writing_storage(db, request, user, form.group_id) if archive_import else None
        size = sum(source_size for _, source_size, _ in contents)
        if archive_import:
            expansion_limit = max(MAX_WORKSPACE_UPLOAD_BYTES, storage["quota_bytes"])
            if size > expansion_limit:
                raise _writing_limit("archive_expansion", expansion_limit, size)
        files = []
        blobs = {}
        for path, source_size, open_source in contents:
            if path == DICTIONARY_PATH and source_size > MAX_WORKSPACE_EDIT_BYTES:
                raise _writing_limit("edit_bytes", MAX_WORKSPACE_EDIT_BYTES, source_size, path)
            _validate_source(path, source_size, open_source)
            digest = writing_blob_digest(open_source, source_size)
            blobs[digest] = (open_source, source_size)
            files.append((path, digest, source_size))
        _reserve_blobs(db, request, user, form.group_id, set(blobs),
                       sizes={digest: size for digest, (_, size) in blobs.items()}, storage=storage)
        # Imports and purges acquire content locks in the same order.
        for digest in sorted(blobs):
            store_writing_blob(db, *blobs[digest], digest)
        now = int(time.time())
        project = WritingProject(id=project_id, owner_id=uid, group_id=form.group_id, title=form.title,
                                 size_bytes=size, updated_at=now)
        db.add(project)
        db.flush()
        db.add_all(WritingFile(project_id=project_id, path=path, revision=1, blob_hash=digest) for path, digest, _ in files)
        db.add_all(WritingFile(project_id=project_id, path=path, revision=0) for path in folders)
        _record_initial_sources(db, project, user, "project_created", files, folders)
        db.flush()
        result = _snapshot(db, project, uid)
        db.commit()
        return result


def _ignored_import_path(path, *, preserve_paths=False):
    if path.rpartition("/")[2] == LEGACY_DICTIONARY_PATH:
        return True
    return not preserve_paths and (
        path.lower().endswith(BUILD_SUFFIXES)
        or any(part.lower() in SYSTEM_FILES or part.startswith(SYSTEM_FILE_PREFIX) for part in path.split("/"))
    )


def _archive_path(path):
    if (any(part in {"", ".", ".."} for part in path.split("/")) or re.search(r"[\\:\x00-\x1f\x7f]", path)):
        raise HTTPException(422, "ZIP archive contains an invalid relative path")


def _project_members(members, *, preserve_paths=False):
    files = {path: entry for path, entry in members.items() if entry is not None}
    if any(str(parent) in files for path in members for parent in PurePosixPath(path).parents):
        raise HTTPException(422, "A source file and a directory cannot have the same path")
    roots = {path.partition("/")[0] for path in files}
    root = next(iter(roots)) if len(roots) == 1 else None
    if root and root not in files and not preserve_paths:
        files = {path.partition("/")[2]: entry for path, entry in files.items()}
    if not preserve_paths and not any(Path(path).suffix.lower() == ".tex" for path in files):
        raise HTTPException(422, "Project must contain a TeX source file")
    for path in files:
        if len(path) > PATH_LIMIT or (path != DICTIONARY_PATH and not relative_path(path)):
            raise HTTPException(422, "Choose a relative source file path")
    return files.items()


@contextmanager
def _zip_contents(file):
    try:
        with ZipFile(file) as archive:
            preserve_paths = archive.comment == SOURCE_ZIP_COMMENT
            entries = archive.infolist()
            if len(entries) > MAX_WORKSPACE_ARCHIVE_ENTRIES:
                raise _writing_limit("zip_entries", MAX_WORKSPACE_ARCHIVE_ENTRIES, len(entries))
            members = {}
            for entry in entries:
                path = entry.orig_filename.removesuffix("/")
                _archive_path(path)
                mode = stat.S_IFMT(entry.external_attr >> 16) if entry.create_system == 3 else 0
                if mode not in {0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG}:
                    raise HTTPException(422, "ZIP archive must contain regular files and directories")
                if not (preserve_paths and entry.is_dir()) and _ignored_import_path(path, preserve_paths=preserve_paths):
                    continue
                if path in members:
                    raise HTTPException(422, "ZIP archive contains duplicate paths")
                members[path] = None if entry.is_dir() else entry
            contents = []
            for path, entry in _project_members(members, preserve_paths=preserve_paths):
                if entry.file_size > MAX_WORKSPACE_UPLOAD_BYTES:
                    raise _writing_limit("upload_bytes", MAX_WORKSPACE_UPLOAD_BYTES, entry.file_size, path)
                if entry.flag_bits & 1 or entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                    raise HTTPException(422, "Choose an unencrypted ZIP archive with standard ZIP compression")
                contents.append((path, entry.file_size, partial(archive.open, entry)))
            folders = []
            if preserve_paths:
                for path, entry in members.items():
                    if entry is None:
                        if len(path) > PATH_LIMIT or not relative_path(path):
                            raise HTTPException(422, "Choose a relative project path")
                        folders.append(path + "/")
            yield contents, folders
    except (BadZipFile, EOFError, UnicodeDecodeError, NotImplementedError, zlib.error) as exc:
        raise HTTPException(422, "Choose a valid ZIP archive") from exc


class WritingUpload(MultipartFile):
    def __init__(self, part, path):
        self.filename = part.filename
        self.size = 0
        self.path = path
        self.path.touch()

    async def write(self, data):
        def append():
            with self.path.open("ab") as stream:
                stream.write(data)

        await run_in_threadpool(append)
        self.size += len(data)

    async def seek(self, offset):
        # Starlette rewinds completed parts. Each reader opens a fresh staged file.
        assert offset == 0

    def open(self):
        return self.path.open("rb")


class WritingUploadParser(MultiPartParser):
    def __init__(self, request, directory, capacity, *, max_files, max_fields):
        self.directory = directory
        self.complete = False
        super().__init__(request.headers, self.bounded_stream(request, capacity), max_files=max_files,
                         max_fields=max_fields, max_part_size=1024)

    @staticmethod
    async def bounded_stream(request, capacity):
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > capacity:
                raise HTTPException(507, "Insufficient temporary storage for this upload")
            yield chunk

    def on_headers_finished(self):
        super().on_headers_finished()
        part = self._current_part.file
        if part is not None:
            self._files_to_close_on_error.pop().close()
            self._current_part.file = WritingUpload(part, self.directory / str(self._current_files))
        self.part_bytes = 0

    def on_part_data(self, data, start, end):
        file = self._current_part.file
        if file is not None:
            self.part_bytes += end - start
            if self.part_bytes > MAX_WORKSPACE_UPLOAD_BYTES:
                raise _writing_limit("upload_bytes", MAX_WORKSPACE_UPLOAD_BYTES, self.part_bytes, file.filename)
        super().on_part_data(data, start, end)

    def on_end(self):
        self.complete = True


@asynccontextmanager
async def _writing_upload(request, *, max_files, max_fields):
    parent = Path(DATA_DIR)
    parent.mkdir(parents=True, exist_ok=True)
    capacity = (await run_in_threadpool(shutil.disk_usage, parent)).free - WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE
    length = request.headers.get("content-length")
    if capacity <= 0 or (length and length.isdecimal() and int(length) > capacity):
        raise HTTPException(507, "Insufficient temporary storage for this upload")
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data;"):
        raise HTTPException(422, "Choose a ZIP archive, a TeX source file, or a folder")
    try:
        with tempfile.TemporaryDirectory(prefix="writing-upload-", dir=parent) as temporary:
            parser = WritingUploadParser(request, Path(temporary), capacity, max_files=max_files, max_fields=max_fields)
            payload = await parser.parse()
            if not parser.complete:
                raise HTTPException(400, "Incomplete writing upload")
            yield payload
    except ClientDisconnect as exc:
        raise HTTPException(400, "Upload cancelled") from exc
    except MultiPartException as exc:
        raise HTTPException(400, "Invalid writing upload") from exc
    except OSError as exc:
        if exc.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(507, "Insufficient temporary storage for this upload") from exc
        raise


@router.post("/import")
async def import_project(request: Request, user=Depends(get_verified_user)):
    async with _writing_upload(request, max_files=MAX_WORKSPACE_ARCHIVE_ENTRIES, max_fields=2) as payload:
        files = payload.getlist("file")
        folder = payload.getlist("folder_files")
        if len(files) == 1 and isinstance(files[0], WritingUpload) and not folder:
            selected = files
        elif not files and folder and all(isinstance(item, WritingUpload) for item in folder):
            selected = folder
        else:
            raise HTTPException(422, "Choose a ZIP archive, a TeX source file, or a folder")
        return await run_in_threadpool(_import_project, request, user, selected, bool(folder),
                                       payload.get("title"), payload.get("group_id"))


def _import_project(request, user, files, folder, title, group_id):
    if folder:
        members = {}
        for file in files:
            path = file.filename
            _archive_path(path)
            if _ignored_import_path(path):
                continue
            if path in members:
                raise HTTPException(422, "Folder contains duplicate paths")
            members[path] = file
        root = files[0].filename.partition("/")[0]
        try:
            form = ProjectDestination(title=root[:200] if title is None else title, group_id=group_id)
        except ValidationError as exc:
            raise HTTPException(422, "Project title is required") from exc
        contents = [(path, file.size, file.open) for path, file in _project_members(members)]
        return _create_project(request, user, form, contents)

    file = files[0]
    filename = Path(file.filename or "")
    suffix = filename.suffix.lower()
    if suffix not in {".zip", ".tex"}:
        raise HTTPException(422, "Choose a ZIP archive or a TeX source file")
    try:
        form = ProjectDestination(title=filename.stem[:200] if title is None else title, group_id=group_id)
    except ValidationError as exc:
        raise HTTPException(422, "Project title is required") from exc
    if suffix == ".zip":
        with file.open() as archive, _zip_contents(archive) as (contents, folders):
            return _create_project(request, user, form, contents, folders=folders, archive_import=True)
    else:
        if filename.name != file.filename or len(filename.name) > PATH_LIMIT or not relative_path(filename.name):
            raise HTTPException(422, "Choose a relative source file path")
        contents = [(filename.name, file.size, file.open)]
    return _create_project(request, user, form, contents)


@router.get("/{project_id}")
def read_project(project_id: str, contents: bool = True, user=Depends(get_verified_user)):
    user_id = str(user.id)
    with get_db() as db:
        return _snapshot(db, _project(db, user_id, project_id), user_id, contents=contents)


@router.post("/{project_id}/clone")
def clone_project(project_id: str, request: Request, user=Depends(get_verified_user)):
    user_id = str(user.id)
    with get_db() as db:
        source = _project(db, user_id, project_id, write=True)
        if source.group_id:
            groups.require_member(db, user_id, source.group_id)
        _lock_storage(db, user, source.group_id)
        titles = db.query(WritingProject.title).filter_by(owner_id=user_id, group_id=source.group_id)
        title = numbered_branch_title(source.title, (name for (name,) in titles), source_is_branch=True)
        files = db.query(WritingFile.path, WritingFile.blob_hash, WritingBlob.size_bytes).join(
            WritingBlob, WritingFile.blob_hash == WritingBlob.digest,
        ).filter(
            WritingFile.project_id == source.id, WritingFile.revision > 0, WritingFile.path != LEGACY_DICTIONARY_PATH,
        ).all()
        _reserve_blobs(db, request, user, source.group_id, {digest for _, digest, _ in files})
        now = int(time.time())
        project = WritingProject(id=str(uuid.uuid4()), owner_id=user_id, group_id=source.group_id,
                                 title=title, size_bytes=sum(size for _, _, size in files), updated_at=now)
        db.add(project)
        db.flush()
        db.add_all(WritingFile(project_id=project.id, path=path, revision=1, blob_hash=digest)
                   for path, digest, _ in files)
        folders = [path for path, in _folder_paths(db, source.id)]
        db.add_all(WritingFile(project_id=project.id, path=path, revision=0) for path in folders)
        _record_initial_sources(db, project, user, "project_cloned", files, folders)
        owner_name = db.query(User.name).filter(User.id == user_id).scalar()
        result = _summary(project, owner_name, [])
        db.commit()
        return result


@router.patch("/{project_id}/group")
def move_project(project_id: str, form: MoveProject, request: Request, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True)
        groups.require_member(db, str(user.id), form.group_id)
        if project.group_id == form.group_id:
            return {"id": project.id, "group_id": project.group_id}
        if project.group_id is not None:
            raise HTTPException(409, "Only personal projects can be moved")
        _lock_storage(db, user, form.group_id)
        revisions = db.query(WritingRevision.blob_hash).filter_by(project_id=project.id)
        _reserve_blobs(db, request, user, form.group_id, revisions)
        recipients = writing_sharing.pending_recipients(db, project)
        project.group_id = form.group_id
        project.updated_at = int(time.time())
        _record_change(db, project, user, "project_moved", context={"group_id": project.group_id})
        db.commit()
    _sharing_changed(project_id, recipients)
    return {"id": project_id, "group_id": form.group_id}


@router.patch("/{project_id}")
def rename_project(project_id: str, form: ProjectTitle, user=Depends(get_verified_user)):
    recipients = set()
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True)
        if project.title != form.title:
            recipients = writing_sharing.pending_recipients(db, project)
            previous_title = project.title
            project.title = form.title
            project.updated_at = int(time.time())
            _record_change(db, project, user, "project_renamed", context={"previous_title": previous_title, "title": project.title})
        result = {"title": project.title, "updated_at": project.updated_at}
        db.commit()
    _notify_invitations(recipients)
    return result


@router.get("/{project_id}/source.zip")
def export_sources(project_id: str, user=Depends(get_verified_user), path: str | None = Query(default=None, min_length=1, max_length=PATH_LIMIT)):
    with get_db() as db:
        title = _project(db, str(user.id), project_id).title
        files = db.query(WritingFile.path, WritingFile.blob_hash).filter(
            WritingFile.project_id == project_id, WritingFile.revision > 0, WritingFile.path.not_in(DICTIONARY_PATHS)
        ).order_by(WritingFile.path)
        folders = _folder_paths(db, project_id)
        prefix, offset = "", 0
        if path is not None:
            if not relative_path(path):
                raise HTTPException(422, "Choose a relative project path")
            title = PurePosixPath(path).name
            prefix = path + "/"
            offset = len(path) - len(title)
            files = files.filter(func.substr(WritingFile.path, 1, len(prefix)) == prefix)
            folders = folders.filter(func.substr(WritingFile.path, 1, len(prefix)) == prefix)
        files, folders = files.all(), folders.all()
        if prefix and not files and not folders:
            raise HTTPException(404, "Writing path not found")
        dictionary = {} if prefix else _dictionary_words(_dictionary_content(db, project_id).splitlines())
        archive_dir = Path(DATA_DIR)
        archive_dir.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(archive_dir).free < WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE:
            raise HTTPException(507, "Not enough temporary storage to create this download")
        descriptor, temporary = tempfile.mkstemp(prefix="writing-", suffix=".zip", dir=archive_dir)
        os.close(descriptor)
        try:
            written = 0
            with ZipFile(temporary, "w") as archive:
                archive.comment = SOURCE_ZIP_COMMENT
                if prefix:
                    archive.writestr(title + "/", b"")
                for path, in folders:
                    if path != prefix:
                        archive.writestr(path[offset:], b"")
                if dictionary:
                    archive.writestr(DICTIONARY_PATH, "".join(word + "\n" for word in dictionary.values()), compress_type=ZIP_DEFLATED)
                for path, digest in files:
                    info = ZipInfo(path[offset:])
                    info.compress_type = ZIP_STORED if Path(path).suffix.lower() in FIGURE_HEADERS else ZIP_DEFLATED
                    info._compresslevel = 1
                    with archive.open(info, "w", force_zip64=True) as target:
                        for chunk in iter_writing_blob(db, digest):
                            written += target.write(chunk)
                            if written % (16 * 1024**2) < len(chunk) and shutil.disk_usage(archive_dir).free < WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE:
                                raise HTTPException(507, "Temporary storage is full while creating this download")
            return TemporaryWorkspaceArchiveResponse(temporary, media_type="application/zip", headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(title, safe='')}.zip",
                "Cache-Control": "private, no-store",
            })
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def _source_archive(title, files):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.comment = SOURCE_ZIP_COMMENT  # Keep deliberately nested project roots on reimport.
        for path, content in files:
            if Path(path).suffix.lower() in FIGURE_HEADERS:
                archive.writestr(path, content, compress_type=ZIP_STORED)
            else:
                archive.writestr(path, content, compress_type=ZIP_DEFLATED, compresslevel=1)
    return Response(output.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(title, safe='')}.zip",
        "Cache-Control": "private, no-store",
    })


def _source_payload(db, path, revision, digest):
    size = db.get(WritingBlob, digest).size_bytes
    if size > MAX_WORKSPACE_EDIT_BYTES:
        raise _writing_limit("edit_bytes", MAX_WORKSPACE_EDIT_BYTES, size, path)
    return {"path": path, "revision": revision, "content": writing_content(db, digest), "size_bytes": size}


@router.get("/{project_id}/files")
def read_source(project_id: str, path: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        row = db.get(WritingFile, (project_id, path))
        if path in DICTIONARY_PATHS or not row or row.revision <= 0 or not is_text_source(path):
            raise HTTPException(404, "Writing source not found")
        return _source_payload(db, path, row.revision, row.blob_hash)


def _change_file(path, *, previous_path=None, before=None, after=None, size=0):
    directory = path.endswith("/")
    return {"path": path, "previous_path": previous_path, "before_key": before, "after_key": after,
            "binary": not directory and (not is_text_source(path) or size > MAX_WORKSPACE_EDIT_BYTES),
            "directory": directory}


def _record_change(db, project, user, action, files=(), *, participants=None, context=None, created_at=None):
    actor_ids = participants if participants is not None else {str(user.id)}
    names = dict(db.query(User.id, User.name).filter(User.id.in_(actor_ids)).all())
    db.add(WritingChange(project_id=project.id, created_at=project.updated_at if created_at is None else created_at, action=action,
                         actors=[{"id": uid, "name": names.get(uid)} for uid in sorted(actor_ids)],
                         files=sorted(files, key=lambda file: file["path"]), context=context))


def _record_initial_sources(db, project, user, action, files, folders):
    entries = [_change_file(path) for path in folders]
    for path, digest, size in files:
        recorded = path not in DICTIONARY_PATHS
        key = uuid.uuid4().hex
        db.add(WritingRevision(project_id=project.id, path=path, revision=1, blob_hash=digest,
                               created_at=project.updated_at, history_key=key, recorded=recorded))
        if recorded:
            entries.append(_change_file(path, after=key, size=size))
    _record_change(db, project, user, action, entries)


def _current_history_key(db, row):
    return db.get(WritingRevision, (row.project_id, row.path, row.revision)).history_key if row.revision > 0 else None


@router.put("/{project_id}/files")
def save_source(request: Request, project_id: str, form: SaveFile, brief: bool = False, user=Depends(get_verified_user)):
    return save_source_content(request, project_id, form, brief, user)


def save_source_content(request, project_id, form, brief, user, *, participants=None, context=None):
    data = form.content.encode()
    if len(data) > MAX_WORKSPACE_EDIT_BYTES:
        raise _writing_limit("edit_bytes", MAX_WORKSPACE_EDIT_BYTES, len(data), form.path)
    result = _save_file(request, user, project_id, form.path, form.revision, partial(BytesIO, data), len(data),
                        participants=participants, context=context)
    if not brief:
        result["content"] = form.content
    return result


def _active_project_paths(db, project_id):
    rows = db.query(WritingFile.path).filter_by(project_id=project_id).filter(WritingFile.revision >= 0)
    return {path for path, in rows}


def _check_path_available(path, active_paths):
    if (path in active_paths or any(name.startswith(path + "/") for name in active_paths)
            or any(str(parent) in active_paths for parent in PurePosixPath(path).parents)):
        raise HTTPException(409, "A file or folder already occupies this path")


def _check_project_entries(count):
    if count > MAX_WORKSPACE_ARCHIVE_ENTRIES:
        raise _writing_limit("project_files", MAX_WORKSPACE_ARCHIVE_ENTRIES, count)


def _affected_paths(db, project_id, form):
    prefix = form.path + "/"
    rows = db.query(WritingFile, WritingBlob.size_bytes).outerjoin(
        WritingBlob, WritingBlob.digest == WritingFile.blob_hash,
    ).filter(WritingFile.project_id == project_id, WritingFile.revision >= 0).filter(or_(
        WritingFile.path == form.path, func.substr(WritingFile.path, 1, len(prefix)) == prefix,
    )).all()
    if {row.path: row.revision for row, _ in rows if row.revision > 0} != form.revisions:
        raise HTTPException(409, "The file or folder was updated")
    if not rows:
        raise HTTPException(404, "Writing path not found")
    return rows


def _preserve_parent_folder(db, project_id, path, remaining_paths):
    parent, _, _ = path.rpartition("/")
    if parent:
        marker = parent + "/"
        if not any(name.startswith(marker) for name in remaining_paths):
            _check_project_entries(len(remaining_paths) + 1)
            db.add(WritingFile(project_id=project_id, path=marker, revision=0))


def _commit_project_paths(db, project, user, action, files):
    project.updated_at = int(time.time())
    _record_change(db, project, user, action, files)
    db.flush()
    result = _snapshot(db, project, str(user.id))
    db.commit()
    return result


@router.post("/{project_id}/folders")
def create_folder(project_id: str, form: ProjectPath, user=Depends(get_verified_user)):
    user_id = str(user.id)
    with get_db() as db:
        project = _project(db, user_id, project_id, write=True)
        active_paths = _active_project_paths(db, project.id)
        _check_path_available(form.path, active_paths)
        _check_project_entries(len(active_paths) + 1)
        db.add(WritingFile(project_id=project.id, path=form.path + "/", revision=0))
        return _commit_project_paths(db, project, user, "add", [_change_file(form.path + "/")])


def _move_writing_file(db, row, path):
    destination = db.get(WritingFile, (row.project_id, path))
    if destination is None:
        destination = WritingFile(project_id=row.project_id, path=path, revision=0)
        db.add(destination)
    # A reused destination keeps all earlier revisions and remains distinct from stale clients.
    revision_offset = abs(destination.revision)
    destination.blob_hash = row.blob_hash
    destination.revision = row.revision + revision_offset
    for model in (WritingRevision, WritingAnnotation):
        db.query(model).filter_by(project_id=row.project_id, path=row.path).update(
            {model.path: path, model.revision: model.revision + revision_offset}, synchronize_session=False,
        )
    row.blob_hash, row.revision = None, -row.revision


@router.patch("/{project_id}/files")
def rename_file_or_folder(project_id: str, form: RenameProjectPath, user=Depends(get_verified_user)):
    user_id = str(user.id)
    with get_db() as db:
        project = _project(db, user_id, project_id, write=True)
        affected = _affected_paths(db, project.id, form)
        if form.path == form.new_path:
            return _snapshot(db, project, user_id)
        if form.new_path.startswith(form.path + "/"):
            raise HTTPException(409, "A folder cannot be moved into itself")
        active_paths = _active_project_paths(db, project.id)
        _check_path_available(form.new_path, active_paths)
        changes = []
        for row, size in affected:
            new_path = form.new_path + row.path[len(form.path):]
            if len(new_path.removesuffix("/")) > PATH_LIMIT:
                raise _writing_file_error("unsupported_file", new_path)
            if row.path == form.path:
                old_suffix = Path(row.path).suffix.lower()
                new_suffix = Path(new_path).suffix.lower()
                if old_suffix in FIGURE_HEADERS:
                    if new_suffix not in FIGURE_HEADERS or (old_suffix == ".pdf") != (new_suffix == ".pdf"):
                        raise _writing_file_error("figure_format", new_path)
                elif new_suffix in FIGURE_HEADERS or is_text_source(row.path) != is_text_source(new_path):
                    raise _writing_file_error("unsupported_file", new_path)
            active_paths.remove(row.path)
            active_paths.add(new_path)
            key = _current_history_key(db, row)
            changes.append(_change_file(new_path, previous_path=row.path, before=key, after=key, size=size))
            if row.revision == 0:
                row.path = new_path
            else:
                _move_writing_file(db, row, new_path)
        _preserve_parent_folder(db, project.id, form.path, active_paths)
        return _commit_project_paths(db, project, user, "rename", changes)


@router.delete("/{project_id}/files")
def delete_file_or_folder(project_id: str, form: DeleteProjectPath, user=Depends(get_verified_user)):
    user_id = str(user.id)
    with get_db() as db:
        project = _project(db, user_id, project_id, write=True)
        affected = _affected_paths(db, project.id, form)
        active_paths = _active_project_paths(db, project.id)
        changes = []
        for row, size in affected:
            changes.append(_change_file(row.path, before=_current_history_key(db, row), size=size))
            active_paths.remove(row.path)
            if row.revision == 0:
                db.delete(row)
            else:
                project.size_bytes -= size
                row.blob_hash, row.revision = None, -row.revision
        _preserve_parent_folder(db, project.id, form.path, active_paths)
        return _commit_project_paths(db, project, user, "delete", changes)


def _annotation_payload(annotation, author_name):
    return {"id": annotation.id, "path": annotation.path, "revision": annotation.revision,
            "start": annotation.start_offset, "end": annotation.end_offset, "quote": annotation.quote,
            "content": annotation.content, "user_id": annotation.user_id, "user_name": author_name,
            "created_at": annotation.created_at}


@router.get("/{project_id}/annotations")
def list_annotations(project_id: str, path: str | None = None, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        rows = db.query(WritingAnnotation, User.name).outerjoin(User, User.id == WritingAnnotation.user_id).filter(
            WritingAnnotation.project_id == project_id, WritingAnnotation.path.not_in(DICTIONARY_PATHS))
        if path is not None:
            rows = rows.filter(WritingAnnotation.path == path)
        rows = rows.order_by(WritingAnnotation.created_at, WritingAnnotation.id)
        return {"items": [_annotation_payload(annotation, name) for annotation, name in rows]}


@router.post("/{project_id}/annotations")
def create_annotation(project_id: str, form: CreateWritingAnnotation, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id, write=True)
        source = db.get(WritingFile, (project_id, form.path))
        if source is None or source.revision <= 0:
            raise HTTPException(404, "Writing source not found")
        if source.revision != form.revision:
            raise HTTPException(409, "The source changed. Select the text again.")
        content = _source_payload(db, source.path, source.revision, source.blob_hash)["content"].encode("utf-16-le")
        if not form.start < form.end <= len(content) // 2:
            raise HTTPException(422, "Invalid source selection")
        try:
            selected_text = content[form.start * 2:form.end * 2].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise HTTPException(422, "Invalid source selection") from exc
        annotation = WritingAnnotation(id=str(uuid.uuid4()), project_id=project_id, path=source.path,
                                       revision=source.revision, start_offset=form.start, end_offset=form.end,
                                       quote=selected_text, content=form.content, user_id=str(user.id),
                                       created_at=int(time.time()))
        db.add(annotation)
        name = db.query(User.name).filter(User.id == annotation.user_id).scalar()
        result = _annotation_payload(annotation, name)
        db.commit()
        return result


@router.delete("/{project_id}/annotations/{annotation_id}")
def delete_annotation(project_id: str, annotation_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id, write=True)
        annotation = db.get(WritingAnnotation, annotation_id)
        if annotation is None or annotation.project_id != project_id:
            raise HTTPException(404, "Writing annotation not found")
        if annotation.user_id != str(user.id):
            raise HTTPException(403, "Only the annotation author can delete this annotation")
        db.delete(annotation)
        db.commit()
        return {"deleted": True}


def _figure_db():
    with get_db() as db:
        yield db


def writing_figure_redirect(request: Request, user, project_id: str, workspace_root: str) -> RedirectResponse:
    """Route a DSH image reference to the figure reader of its bound writing project."""
    path = request.query_params.get("path", "")
    if path.startswith("/"):
        prefix = f"{workspace_root.rstrip('/')}/"
        if not path.startswith(prefix):
            raise HTTPException(404, "Writing figure not found")
        path = path[len(prefix):]
    while path.startswith("./"):
        path = path[2:]
    if (len(path) > PATH_LIMIT or not relative_path(path)
        or Path(path).suffix.lower() not in FIGURE_HEADERS or path in DICTIONARY_PATHS):
        raise HTTPException(404, "Writing figure not found")
    with get_db() as db:
        _project(db, str(user.id), project_id)
        file = db.get(WritingFile, (project_id, path))
        if file is None or file.revision <= 0:
            raise HTTPException(404, "Writing figure not found")
        query = urlencode({"path": path, "revision": file.revision})
    target = request.url_for("read_figure", project_id=project_id).path
    return RedirectResponse(f"{target}?{query}", headers={"Cache-Control": "private, no-store"})


@router.get("/{project_id}/figures")
def read_figure(project_id: str, path: str, revision: int, user=Depends(get_verified_user), db=Depends(_figure_db)):
    _project(db, str(user.id), project_id)
    suffix = Path(path).suffix.lower()
    media_type = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".pdf": "application/pdf"}.get(suffix)
    row = db.get(WritingFile, (project_id, path))
    if path in DICTIONARY_PATHS or not row or row.revision <= 0:
        raise HTTPException(404, "Writing figure not found")
    blob = db.get(WritingBlob, row.blob_hash)
    download_only = _download_only(path, blob.size_bytes)
    if not media_type and not download_only:
        raise HTTPException(404, "Writing figure not found")
    if row.revision != revision:
        raise HTTPException(409, "The figure was updated")
    chunks = iter_writing_blob(db, blob.digest)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
               "Content-Length": str(blob.size_bytes)}
    if download_only:
        media_type = "application/octet-stream"
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(PurePosixPath(path).name, safe='')}"
    elif suffix != ".pdf":
        first = next(chunks)
        chunks = chain((first,), chunks)
        media_type = "image/png" if first.startswith(FIGURE_HEADERS[".png"]) else "image/jpeg"
    return StreamingResponse(chunks, media_type=media_type, headers=headers)


@router.put("/{project_id}/files/upload")
async def upload_project_file(request: Request, project_id: str, user=Depends(get_verified_user)):
    async with _writing_upload(request, max_files=1, max_fields=2) as payload:
        file, path, revision = (payload.get(key) for key in ("file", "path", "revision"))
        if not isinstance(file, WritingUpload) or not isinstance(path, str) or not isinstance(revision, str) or not revision.isdecimal():
            raise HTTPException(422, "Choose a project file")
        result = await run_in_threadpool(_upload_project_file, request, user, project_id, path, int(revision), file)
    if result["file"]["revision"] != int(revision):
        from open_webui.routers.library_tex_collaboration import revalidate_project

        await revalidate_project(project_id)
    return result


def _upload_project_file(request, user, project_id, path, revision, file):
    if len(path) > PATH_LIMIT or not relative_path(path):
        raise HTTPException(422, "Choose a relative project path")
    _validate_source(path, file.size, file.open)
    result = _save_file(request, user, project_id, path, revision, file.open, file.size)
    current = {"path": path, "revision": result["revision"], "size_bytes": file.size}
    if _download_only(path, file.size):
        current["download_only"] = True
    elif is_text_source(path):
        with file.open() as source:
            current["content"] = source.read().decode()
    return {"file": current, "size_bytes": result["size_bytes"], "updated_at": result["updated_at"]}


@router.put("/{project_id}/figures")
async def upload_figure(request: Request, project_id: str, user=Depends(get_verified_user)):
    async with _writing_upload(request, max_files=1, max_fields=2) as payload:
        file, path, revision = (payload.get(key) for key in ("file", "path", "revision"))
        if not isinstance(file, WritingUpload) or not isinstance(path, str) or not isinstance(revision, str) or not revision.isdecimal():
            raise HTTPException(422, "Choose a PNG, JPEG or PDF file")
        return await run_in_threadpool(_upload_figure, request, user, project_id, path, int(revision), file)


def _upload_figure(request, user, project_id, path, revision, file):
    header = FIGURE_HEADERS.get(Path(path).suffix.lower())
    if not header or len(path) > PATH_LIMIT or not relative_path(path):
        raise HTTPException(422, "Choose a PNG, JPEG or PDF file")
    _validate_source(path, file.size, file.open)
    return _save_file(request, user, project_id, path, revision, file.open, file.size)


@router.delete("/{project_id}/figures")
def remove_figure(project_id: str, path: str, revision: int, user=Depends(get_verified_user)):
    if Path(path).suffix.lower() not in FIGURE_HEADERS:
        raise HTTPException(422, "Choose a figure")
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True)
        row = db.get(WritingFile, (project_id, path))
        if not row or revision <= 0 or row.revision != revision:
            raise HTTPException(409, "The figure was updated")
        project.size_bytes -= db.get(WritingBlob, row.blob_hash).size_bytes
        project.updated_at = int(time.time())
        _record_change(db, project, user, "delete", [_change_file(path, before=_current_history_key(db, row))])
        # Keep the generation so an old editor cannot replace a later upload at the same path.
        row.blob_hash, row.revision = None, -row.revision
        result = {"size_bytes": project.size_bytes, "updated_at": project.updated_at}
        db.commit()
        return result


def _save_file(request, user, project_id, path, revision, source, size, *, restore=None, participants=None, context=None):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True)
        return _save_locked_file(db, project, request, user, path, revision, source, size,
                                 restore=restore, participants=participants, context=context)


def _save_locked_file(db, project, request, user, path, revision, source, size, *, restore=None, participants=None,
                      context=None):
    project_id = project.id
    row = db.get(WritingFile, (project_id, path))
    previous_revision = row.revision if row else 0
    if revision != max(previous_revision, 0):
        raise HTTPException(409, "This file has a newer revision")
    if previous_revision <= 0:
        paths = _active_project_paths(db, project_id)
        _check_project_entries(len(paths) + 1)
        _check_path_available(path, paths)
        if row is None:
            row = WritingFile(project_id=project_id, path=path)
    payer = user if project.group_id or project.owner_id == str(user.id) else db.get(User, project.owner_id)
    _lock_storage(db, payer, project.group_id)
    if restore is None:
        digest = writing_blob_digest(source, size)
        _reserve_blobs(db, request, payer, project.group_id, {digest}, sizes={digest: size}, service_auth=payer is not user)
        store_writing_blob(db, source, size, digest)
    else:
        old = db.get(WritingRevision, (project_id, path, restore))
        if not old:
            raise HTTPException(404, "Writing revision not found")
        digest = old.blob_hash
        size = db.get(WritingBlob, digest).size_bytes
    if row.blob_hash == digest:
        return {"path": path, "revision": row.revision, "size_bytes": project.size_bytes,
                "updated_at": project.updated_at}
    previous_size = db.get(WritingBlob, row.blob_hash).size_bytes if row.blob_hash else 0
    recorded = path not in DICTIONARY_PATHS
    before = _current_history_key(db, row) if recorded and previous_revision > 0 else None
    row.blob_hash, row.revision = digest, abs(previous_revision) + 1
    db.add(row)
    project.size_bytes += size - previous_size
    project.updated_at = int(time.time())
    key = uuid.uuid4().hex
    db.add(WritingRevision(project_id=project_id, path=path, revision=row.revision,
                           blob_hash=digest, created_at=project.updated_at, history_key=key, recorded=recorded))
    if recorded:
        action = "restore" if restore is not None else "edit" if previous_revision > 0 else "add"
        _record_change(db, project, user, action, [_change_file(path, before=before, after=key, size=size)], participants=participants,
                       context=context)
        collect_writing_blobs(db, thin_file_history(db, project_id, path, project.updated_at))
    result = {"path": row.path, "revision": row.revision, "size_bytes": project.size_bytes,
              "updated_at": project.updated_at}
    db.commit()
    return result


@router.get("/{project_id}/history")
def list_source_history(project_id: str, path: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        if path in DICTIONARY_PATHS:
            raise HTTPException(404, "Writing revision not found")
        rows = db.query(WritingRevision.revision, WritingRevision.created_at, WritingBlob.size_bytes, WritingRevision.tag).join(
            WritingBlob, WritingRevision.blob_hash == WritingBlob.digest,
        ).filter(WritingRevision.project_id == project_id, WritingRevision.path == path).order_by(WritingRevision.revision.desc())
        return {"items": [{"revision": number, "created_at": created_at, "size_bytes": size, "tag": tag}
                          for number, created_at, size, tag in rows]}


@router.get("/{project_id}/history/compare")
def compare_source_history(project_id: str, path: str, base: int, target: int | None = None,
                           user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        if target is None:
            current = db.get(WritingFile, (project_id, path))
            target = current.revision if current else 0
        old = db.get(WritingRevision, (project_id, path, base))
        new = db.get(WritingRevision, (project_id, path, target))
        if not old or not new or path in DICTIONARY_PATHS or not is_text_source(path):
            raise HTTPException(404, "Writing revision not found")
        return _text_diff(db, old.blob_hash, new.blob_hash, path, path)


@router.get("/{project_id}/history/{revision}")
def read_source_history(project_id: str, revision: int, path: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        if path in DICTIONARY_PATHS:
            raise HTTPException(404, "Writing revision not found")
        row = db.get(WritingRevision, (project_id, path, revision))
        if not row or not is_text_source(path):
            raise HTTPException(404, "Writing revision not found")
        return _source_payload(db, path, revision, row.blob_hash)


@router.put("/{project_id}/history/{revision}/tag")
def tag_source_history(project_id: str, revision: int, form: RevisionTag, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id, write=True)
        row = db.get(WritingRevision, (project_id, form.path, revision))
        if not row or form.path in DICTIONARY_PATHS:
            raise HTTPException(404, "Writing revision not found")
        row.tag = form.tag.strip() or None
        db.commit()
        return {"path": row.path, "revision": row.revision, "tag": row.tag}


@router.post("/{project_id}/history/{revision}/restore")
def restore_source_history(request: Request, project_id: str, revision: int, form: SourceRevision,
                           user=Depends(get_verified_user)):
    return _save_file(request, user, project_id, form.path, form.revision, None, None, restore=revision)


def _encode_history_key(value):
    return urlsafe_b64encode(value.encode()).decode().rstrip("=")


def _decode_history_key(value):
    return urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()


def _timeline_cursor(value):
    try:
        timestamp, kind, number, key = json.loads(_decode_history_key(value))
        if (type(timestamp) is int and -1 <= timestamp < 2**63 and type(kind) is int and kind in (0, 1)
                and type(number) is int and 0 <= number < 2**63 and isinstance(key, str)):
            return timestamp, kind, number, key
    except (binascii.Error, ValueError, TypeError):
        pass
    raise HTTPException(422, "Invalid writing history cursor")


def _project_timeline(db, project_id, cursor, limit):
    changes = select(WritingChange.created_at.label("stamp"), literal(1).label("kind"),
                     WritingChange.id.label("number"), literal("").label("key")).where(WritingChange.project_id == project_id)
    older = select(func.coalesce(WritingRevision.created_at, -1), literal(0), literal(0), WritingRevision.history_key).where(
        WritingRevision.project_id == project_id, WritingRevision.recorded.is_(False),
        WritingRevision.path.not_in(DICTIONARY_PATHS),
    )
    combined = union_all(changes, older).subquery()
    columns = (combined.c.stamp, combined.c.kind, combined.c.number, combined.c.key)
    page = select(*columns).order_by(*(column.desc() for column in columns)).limit(limit)
    if cursor is not None:
        page = page.where(tuple_(*columns) < cursor)
    return db.execute(page).all()


def _legacy_entry(row, *, before=None):
    original_path = row.history_key.rpartition(":")[0] or row.path
    return {"id": "legacy-" + _encode_history_key(row.history_key), "created_at": row.created_at,
            "action": "legacy", "actors": [], "context": None,
            "files": [_change_file(original_path, before=before, after=row.history_key)]}


def _recorded_entry(row):
    return {"id": str(row.id), "created_at": row.created_at, "action": row.action, "actors": row.actors,
            "context": row.context, "files": row.files}


def _history_revisions(db, project_id, keys):
    keys = list(keys)
    revisions = {}
    for offset in range(0, len(keys), 500):
        rows = db.query(WritingRevision).filter(WritingRevision.project_id == project_id,
                                               WritingRevision.history_key.in_(keys[offset:offset + 500]))
        revisions.update((row.history_key, row) for row in rows)
    return revisions


def _public_history_entry(entry, revisions):
    files = []
    for file in entry["files"]:
        revision = revisions.get(file["after_key"] or file["before_key"])
        restorable = revision is not None and not file["binary"] and revision.path not in DICTIONARY_PATHS
        files.append({name: file[name] for name in ("path", "previous_path", "binary", "directory")} | {
            "restore_path": revision.path if restorable else None,
            "revision": revision.revision if restorable else None,
            "tag": revision.tag if restorable else None,
        })
    return {**entry, "files": files}


def _text_diff(db, old_hash, new_hash, old_path, new_path):
    too_large = any(db.get(WritingBlob, digest).size_bytes > MAX_WORKSPACE_EDIT_BYTES for digest in (old_hash, new_hash) if digest)
    before = after = None
    if not too_large:
        before = writing_content(db, old_hash) if old_hash else None
        after = before if new_hash and new_hash == old_hash else writing_content(db, new_hash) if new_hash else None
    diff = list(unified_diff((before or "").splitlines(), (after or "").splitlines(),
                             fromfile=old_path if before is not None else "/dev/null",
                             tofile=new_path if after is not None else "/dev/null", lineterm=""))
    return {"before": before, "after": after, "diff": diff, "too_large": too_large}


def _history_entry_revisions(db, project_id, entries):
    return _history_revisions(db, project_id, {
        file[key] for entry in entries for file in entry["files"] for key in ("before_key", "after_key") if file[key]
    })


def _timeline_entries(db, project_id, cursor):
    batch_size = 100
    while True:
        rows = _project_timeline(db, project_id, cursor, batch_size)
        if not rows:
            return
        older = _history_revisions(db, project_id, {key for _, kind, _, key in rows if kind == 0})
        recorded = {row.id: row for row in db.query(WritingChange).filter(
            WritingChange.project_id == project_id, WritingChange.id.in_([number for _, kind, number, _ in rows if kind]),
        )}
        entries = [_recorded_entry(recorded[number]) if kind else _legacy_entry(older[key]) for _, kind, number, key in rows]
        revisions = _history_entry_revisions(db, project_id, entries)
        for key, entry in zip(rows, entries):
            yield tuple(key), entry, _timeline_edit(entry, revisions)
        if len(rows) < batch_size:
            return
        cursor = tuple(rows[-1])


def _timeline_edit(entry, revisions):
    if entry["action"] == "edit" and not entry["context"] and len(entry["actors"]) == len(entry["files"]) == 1:
        file = entry["files"][0]
        revision = revisions.get(file["after_key"])
        if not file["binary"] and not file["directory"] and file["before_key"] and revision and not revision.tag:
            return entry["actors"][0]["id"], file["path"]
    return None


def _grouped_timeline_entry(newest, oldest):
    if newest["id"] == oldest["id"]:
        return newest
    file = newest["files"][0] | {"before_key": oldest["files"][0]["before_key"]}
    return newest | {"id": f"edit-{newest['id']}-{oldest['id']}", "files": [file]}


def _timeline_groups(entries):
    newest = oldest = last_key = last_edit = None
    for key, entry, edit in entries:
        if newest is not None:
            if (edit is not None and edit == last_edit
                    and oldest["created_at"] - entry["created_at"] <= HISTORY_EDIT_IDLE_SECONDS
                    and newest["created_at"] - entry["created_at"] <= HISTORY_EDIT_SPAN_SECONDS
                    and oldest["files"][0]["before_key"] == entry["files"][0]["after_key"]):
                last_key, oldest = key, entry
                continue
            yield last_key, _grouped_timeline_entry(newest, oldest)
        newest = oldest = entry
        last_key, last_edit = key, edit
    if newest is not None:
        yield last_key, _grouped_timeline_entry(newest, oldest)


@router.get("/{project_id}/changes")
def list_project_changes(project_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                         cursor: Annotated[str | None, Query(max_length=2048)] = None, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        entries = _timeline_entries(db, project_id, _timeline_cursor(cursor) if cursor is not None else None)
        page = list(islice(_timeline_groups(entries), limit + 1))
        entries = [entry for _, entry in page[:limit]]
        revisions = _history_entry_revisions(db, project_id, entries)
        return {"items": [_public_history_entry(entry, revisions) for entry in entries],
                "next_cursor": _encode_history_key(json.dumps(page[limit - 1][0])) if len(page) > limit else None}


def _read_grouped_edit(db, project_id, first_id, last_id):
    first_id, last_id = int(first_id), int(last_id)
    if not 0 < last_id < first_id < 2**63:
        return None
    endpoints = {row.id: row for row in db.query(WritingChange).filter_by(project_id=project_id).filter(
        WritingChange.id.in_((first_id, last_id)), WritingChange.action == "edit",
    )}
    if len(endpoints) != 2:
        return None
    first, last = endpoints[first_id], endpoints[last_id]
    if not 0 <= first.created_at - last.created_at <= HISTORY_EDIT_SPAN_SECONDS:
        return None
    first_key, last_key = (first.created_at, 1, first.id, ""), (last.created_at, 1, last.id, "")
    first_entry = _recorded_entry(first)
    revisions = _history_entry_revisions(db, project_id, [first_entry])
    entries = chain([(first_key, first_entry, _timeline_edit(first_entry, revisions))],
                    takewhile(lambda item: item[0] >= last_key, _timeline_entries(db, project_id, first_key)))
    key, entry = next(_timeline_groups(entries))
    return entry if key == last_key else None


def _read_history_entry(db, project_id, change_id):
    if change_id.startswith("legacy-"):
        try:
            key = _decode_history_key(change_id.removeprefix("legacy-"))
        except (binascii.Error, ValueError):
            key = None
        row = db.query(WritingRevision).filter_by(project_id=project_id, history_key=key, recorded=False).filter(
            WritingRevision.path.not_in(DICTIONARY_PATHS),
        ).one_or_none() if key else None
        if row is not None:
            origin_prefix = row.history_key.rsplit(":", 1)[0] + ":"
            before = db.query(WritingRevision.history_key).filter_by(project_id=project_id, path=row.path, recorded=False).filter(
                WritingRevision.revision < row.revision,
                func.substr(WritingRevision.history_key, 1, len(origin_prefix)) == origin_prefix,
            ).order_by(WritingRevision.revision.desc()).limit(1).scalar()
            return _legacy_entry(row, before=before)
    elif group := re.fullmatch(r"edit-([0-9]{1,19})-([0-9]{1,19})", change_id):
        if entry := _read_grouped_edit(db, project_id, *group.groups()):
            return entry
    elif re.fullmatch(r"[0-9]{1,19}", change_id) and (number := int(change_id)) < 2**63:
        row = db.query(WritingChange).filter_by(project_id=project_id, id=number).one_or_none()
        if row is not None:
            return _recorded_entry(row)
    raise HTTPException(404, "Writing change not found")


@router.get("/{project_id}/changes/{change_id}")
def read_project_change(project_id: str, change_id: str, path: Annotated[str | None, Query(max_length=PATH_LIMIT + 1)] = None,
                        user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
        entry = _read_history_entry(db, project_id, change_id)
        revisions = _history_entry_revisions(db, project_id, [entry])
        public = _public_history_entry(entry, revisions)
        index = next((i for i, file in enumerate(entry["files"]) if path is None or file["path"] == path), None)
        if index is None:
            if path is not None:
                raise HTTPException(404, "Writing change does not include this file")
            return {**public, "selected": None}
        file = entry["files"][index]
        old = new = None
        if not file["binary"] and not file["directory"]:
            old = revisions.get(file["before_key"])
            new = revisions.get(file["after_key"])
        texts = _text_diff(db, old and old.blob_hash, new and new.blob_hash, file["previous_path"] or file["path"], file["path"])
    return {**public, "selected": {**public["files"][index], **texts}}


@router.get("/{project_id}/sharing")
def read_sharing(project_id: str, query: str = Query("", max_length=200), offset: int = Query(0, ge=0),
                 limit: int = Query(30, ge=1, le=100), user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, owner=True)
        selected = writing_sharing.selected_users(db, project)
        candidates = writing_sharing.candidate_users(db, project)
        if term := query.strip().lower():
            candidates = candidates.filter(or_(func.lower(User.name).contains(term, autoescape=True),
                                               func.lower(User.email).contains(term, autoescape=True)))
        total = candidates.count()
        page = candidates.order_by(func.lower(func.coalesce(User.name, "")), User.id).offset(offset).limit(limit)
        return {"members": [item["user_id"] for item in selected], "selected": selected,
                "candidates": [{"user_id": uid, "name": name or "", "email": email or ""} for uid, name, email in page],
                "total": total}


@router.put("/{project_id}/sharing")
def set_sharing(project_id: str, form: ProjectMembers, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True)
        members, recipients = writing_sharing.update_sharing(db, project, form.user_ids, form.viewer_ids)
        db.commit()
    _sharing_changed(project_id, recipients)
    return {"members": members}


@router.get("/{project_id}/members")
def read_members(project_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, owner=True)
        if not project.group_id:
            raise HTTPException(422, "Choose a group project to invite collaborators")
        roster = writing_sharing.candidate_users(db, project).order_by(func.lower(func.coalesce(User.name, "")), User.id)
        return {"members": [item["user_id"] for item in writing_sharing.selected_users(db, project)],
                "candidates": [{"user_id": uid, "name": name} for uid, name, _ in roster]}


@router.put("/{project_id}/members")
def set_members(project_id: str, form: ProjectMembers, brief: bool = False, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True)
        if not project.group_id:
            raise HTTPException(422, "Choose a group project to invite collaborators")
        members, recipients = writing_sharing.update_sharing(db, project, form.user_ids, form.viewer_ids)
        db.flush()
        result = {"members": members} if brief else {**_snapshot(db, project, str(user.id)), "members": members}
        db.commit()
    _sharing_changed(project_id, recipients)
    return result


@router.delete("/{project_id}")
def delete_project(project_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True)
        recipients = writing_sharing.pending_recipients(db, project) | {
            grant.principal_id for grant in writing_sharing.accepted_grants(db, project)}
        project.deleted_at = int(time.time())
        _record_change(db, project, user, "project_trashed", created_at=project.deleted_at)
        writing_sharing.clear_project_grants(db, project)
        db.query(WritingMember).filter_by(project_id=project.id).delete(synchronize_session=False)
        db.commit()
    _sharing_changed(project_id, recipients)
    return {"deleted": True}


@router.post("/{project_id}/restore")
def restore_project(project_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True, trashed=True)
        project.deleted_at = None
        _record_change(db, project, user, "project_restored", created_at=int(time.time()))
        db.commit()
        return {"restored": True}


@router.delete("/{project_id}/trash")
def purge_project(project_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        project = _project(db, str(user.id), project_id, write=True, owner=True, trashed=True)
        digests = [digest for (digest,) in db.query(WritingRevision.blob_hash).filter_by(
            project_id=project.id,
        ).distinct().order_by(WritingRevision.blob_hash)]
        for digest in digests:
            lock_writing_blob(db, digest)
        db.query(WritingMember).filter_by(project_id=project.id).delete(synchronize_session=False)
        writing_sharing.clear_project_grants(db, project)
        db.query(WritingAnnotation).filter_by(project_id=project.id).delete(synchronize_session=False)
        db.query(WritingFile).filter_by(project_id=project.id).delete(synchronize_session=False)
        db.query(WritingChange).filter_by(project_id=project.id).delete(synchronize_session=False)
        db.query(WritingRevision).filter_by(project_id=project.id).delete(synchronize_session=False)
        db.delete(project)
        unreferenced = db.query(WritingBlob.digest).filter(
            WritingBlob.digest.in_(digests), ~db.query(WritingRevision).filter(WritingRevision.blob_hash == WritingBlob.digest).exists(),
        )
        db.query(WritingBlobChunk).filter(WritingBlobChunk.blob_hash.in_(unreferenced)).delete(synchronize_session=False)
        db.query(WritingBlob).filter(WritingBlob.digest.in_(unreferenced)).delete(synchronize_session=False)
        db.commit()
        return {"deleted": True}


def _history_paths(db, project_id):
    return [path for path, in db.query(WritingRevision.path).filter_by(project_id=project_id).filter(
        WritingRevision.path.not_in(DICTIONARY_PATHS)).distinct().order_by(WritingRevision.path)]


def plan_project_history(project_id, now):
    """Revisions, removals and freed bytes if the retention policy ran on every source of a project now."""
    with get_db() as db:
        total, removed = 0, []
        for path in _history_paths(db, project_id):
            revisions, keys = plan_file_history(db, project_id, path, now)
            total += len(revisions)
            removed += [item for item in revisions if item.history_key in keys]
        gone = {(item.path, item.revision) for item in removed}
        digests = {item.blob_hash for item in removed}
        referenced = {digest for digest, owner, path, revision in db.query(
            WritingRevision.blob_hash, WritingRevision.project_id, WritingRevision.path, WritingRevision.revision,
        ).filter(WritingRevision.blob_hash.in_(digests)) if owner != project_id or (path, revision) not in gone}
        freed = db.query(func.coalesce(func.sum(WritingBlob.size_bytes), 0)).filter(
            WritingBlob.digest.in_(digests - referenced)).scalar()
        return {"revisions": total, "removed": len(removed), "freed_bytes": freed}


def thin_project_history(project_id, now):
    """Apply the retention policy to every source of a project; returns the bytes freed."""
    with get_db() as db:
        _begin_sqlite_write(db)
        project = db.query(WritingProject).filter_by(id=project_id).with_for_update().one()
        _lock_storage(db, db.get(User, project.owner_id), project.group_id)
        digests = set()
        for path in _history_paths(db, project_id):
            digests |= thin_file_history(db, project_id, path, now)
        freed = collect_writing_blobs(db, digests)
        db.commit()
        return freed
