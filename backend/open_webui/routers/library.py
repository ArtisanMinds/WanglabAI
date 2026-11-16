"""Private Library HTTP API; reading does not provision a chat or workspace."""

import asyncio
import json
import math
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func

from open_webui.internal.db import get_db
from open_webui.models.files import Files
from open_webui.models.library import (
    LibraryAnnotation, LibraryArtifact, LibraryBlock, LibraryDocument,
    LibraryJob, LibraryNote, LibraryPaper, LibrarySetting,
)
from open_webui.routers.dsh_attachments import _composer_upload
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import service, storage, workspace
from open_webui.utils.opened_file_response import OpenedFileResponse
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES, UPLOAD_TOO_LARGE

router = APIRouter()


class PaperUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=1000)
    tags: list[str] | None = Field(None, max_length=50)
    favorite: bool | None = None
    read_progress: dict | None = None
    metadata: dict | None = None
    folder_id: str | None = Field(None, max_length=200)


    @field_validator("tags")
    @classmethod
    def validate_tags(cls, tags):
        if tags is None:
            return None
        if any(not tag.strip() or len(tag) > 100 for tag in tags):
            raise ValueError("Tags must contain 1–100 characters")
        return list(dict.fromkeys(tag.strip() for tag in tags))

    @field_validator("metadata", "read_progress")
    @classmethod
    def validate_json(cls, value):
        if value is not None and len(json.dumps(value)) > 32_768:
            raise ValueError("Metadata is too large")
        return value


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: str | None = Field(None, max_length=200)


class FolderUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    parent_id: str | None = Field(None, max_length=200)


class FileImport(BaseModel):
    file_id: str = Field(min_length=1, max_length=200)
    folder_id: str | None = Field(None, max_length=200)


class WorkspaceImport(BaseModel):
    chat_id: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=4096)
    folder_id: str | None = Field(None, max_length=200)


class SearchForm(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    paper_ids: list[str] | None = Field(None, max_length=100)
    limit: int = Field(8, ge=1, le=20)


class ConversationCreate(BaseModel):
    model_id: str | None = Field(None, max_length=300)


class NoteCreate(BaseModel):
    title: str = Field("", max_length=1000)
    content: str = Field("", max_length=1_000_000)


class NoteUpdate(BaseModel):
    title: str | None = Field(None, max_length=1000)
    content: str | None = Field(None, max_length=1_000_000)
    revision: int = Field(ge=1)


class AnnotationCreate(BaseModel):
    page_index: int = Field(ge=0)
    kind: Literal["highlight", "note"] = "highlight"
    anchor: dict
    content: str = Field("", max_length=50_000)
    color: Literal["yellow", "green", "blue", "pink", "purple"] = "yellow"

    @field_validator("anchor")
    @classmethod
    def validate_anchor(cls, value):
        if len(json.dumps(value)) > 65_536:
            raise ValueError("Annotation anchor is too large")
        if not isinstance(value.get("quote", ""), str):
            raise ValueError("Annotation quote must be text")
        rects = value.get("rects", [])
        if not isinstance(rects, list) or len(rects) > 500:
            raise ValueError("Invalid annotation rectangles")
        for rect in rects:
            if not isinstance(rect, dict) or not isinstance(rect.get("page"), int) or rect["page"] < 1:
                raise ValueError("Invalid annotation page")
            for name in ("x", "y", "width", "height"):
                coordinate = rect.get(name)
                if not isinstance(coordinate, (int, float)) or not math.isfinite(coordinate) or not 0 <= coordinate <= 1:
                    raise ValueError("Annotation coordinates must be normalized")
            if rect["x"] + rect["width"] > 1.001 or rect["y"] + rect["height"] > 1.001:
                raise ValueError("Annotation rectangle extends beyond the page")
        return value


class AnnotationUpdate(BaseModel):
    content: str | None = Field(None, max_length=50_000)
    color: Literal["yellow", "green", "blue", "pink", "purple"] | None = None
    revision: int = Field(ge=1)


class TranslationUpdate(BaseModel):
    translation: str = Field(min_length=1, max_length=1_000_000)
    revision: int = Field(ge=1)

    @field_validator("translation")
    @classmethod
    def validate_translation(cls, value):
        if not value.strip():
            raise ValueError("Translation must contain text")
        return value


class JobCreate(BaseModel):
    kind: Literal["parse", "layout", "recognize", "translate", "index", "embed", "render"]
    model_id: str | None = Field(None, max_length=300)
    options: dict = Field(default_factory=dict)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)

    @field_validator("options")
    @classmethod
    def validate_options(cls, value):
        if len(json.dumps(value)) > 1_048_576:
            raise ValueError("Task options are too large")
        return value


class SettingsUpdate(BaseModel):
    enabled: bool | None = None
    translation_model_id: str | None = Field(None, max_length=300)
    index_model_id: str | None = Field(None, max_length=300)
    recognition_model_id: str | None = Field(None, max_length=300)
    auto_recognize: bool = False
    target_language: str = Field("zh-CN", min_length=2, max_length=40)
    glossary: dict[str, str] = Field(default_factory=dict)

    @field_validator("glossary")
    @classmethod
    def validate_glossary(cls, value):
        if len(value) > 300 or any(not key.strip() or len(key) > 200 or len(item) > 500
                                   for key, item in value.items()):
            raise ValueError("Glossary exceeds the supported size")
        return value


def _schedule(background_tasks, request, user, job):
    if job["status"] == "queued":
        dispatcher = getattr(request.app.state, "library_dispatcher", None)
        if dispatcher is not None:
            dispatcher.notify()
            return
        from open_webui.utils.library.jobs import run_job
        background_tasks.add_task(run_job, request, user, job["id"])


def _retain(stored, user_id, *, source=None, folder_id=None):
    try:
        with get_db() as db:
            paper, document, reused = service.create_paper(db, user_id, stored, source=source, folder_id=folder_id)
            job = None
            if document.status == "uploaded":
                existing = db.query(LibraryJob).filter(
                    LibraryJob.user_id == user_id, LibraryJob.paper_id == paper.id,
                    LibraryJob.kind == "parse", LibraryJob.status.in_(("queued", "running")),
                ).first()
                job = existing or service.enqueue_job(db, user_id, paper.id, "parse")
            result = {**service.paper_dict(paper, document), "duplicate": reused,
                      "job": service.record_dict(job) if job is not None else None}
            db.commit()
            return result
    except BaseException:
        # A failed transaction must not leave its unreferenced original behind.
        # A reused document has a different key, so this cannot remove that PDF.
        storage.discard_staged_pdf(stored)
        raise


@router.get("/papers")
def list_papers(page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100),
                query: str | None = Query(None, max_length=500), favorite: bool | None = None,
                folder_id: str | None = Query(None, max_length=200),
                user=Depends(get_verified_user)):
    with get_db() as db:
        return service.list_papers(db, str(user.id), page=page, page_size=page_size,
                                    query=query, favorite=favorite, folder_id=folder_id)


@router.get("/folders")
async def list_library_folders(request: Request, user=Depends(get_verified_user)):
    with get_db() as db:
        result = workspace.list_folders(db, str(user.id))
        db.commit()
    if result["items"]:
        await workspace.prepare_folder(request, user, result["root_id"])
    return result


@router.post("/folders")
async def create_library_folder(request: Request, form: FolderCreate, user=Depends(get_verified_user)):
    return await workspace.create_folder(request, user, form.name, form.parent_id)


@router.patch("/folders/{folder_id}")
async def update_library_folder(request: Request, folder_id: str, form: FolderUpdate, user=Depends(get_verified_user)):
    return await workspace.update_folder(request, user, folder_id, form.model_dump(exclude_unset=True, exclude_none=True))


@router.delete("/folders/{folder_id}")
async def delete_library_folder(request: Request, folder_id: str, user=Depends(get_verified_user)):
    return await workspace.delete_folder(request, user, folder_id)


@router.post("/papers")
async def upload_paper(request: Request, background_tasks: BackgroundTasks,
                       file: UploadFile = Depends(_composer_upload),
                       folder_id: str | None = Query(None, max_length=200), user=Depends(get_verified_user)):
    stored = await asyncio.to_thread(storage.store_pdf, file.file, file.filename)
    result = await asyncio.to_thread(_retain, stored, str(user.id), folder_id=folder_id)
    result.update(await workspace.publish_pdf(request, user, result["id"]))
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.post("/papers/import-file")
async def import_paper(request: Request, form: FileImport, background_tasks: BackgroundTasks,
                       user=Depends(get_verified_user)):
    def retain_owned_file():
        file = Files.get_file_by_id_and_user_id(form.file_id, str(user.id))
        if file is None or not file.path:
            raise HTTPException(404, "File not found")
        # This copy is intentionally independent of chat/attachment cleanup.
        from open_webui.storage.provider import Storage
        path = Storage.get_file(file.path)
        try:
            with open(path, "rb") as source:
                stored = storage.store_pdf(source, file.filename)
        except FileNotFoundError as error:
            raise HTTPException(404, "File not found") from error
        return _retain(stored, str(user.id), source={"kind": "file", "file_id": file.id}, folder_id=form.folder_id)

    result = await asyncio.to_thread(retain_owned_file)
    result.update(await workspace.publish_pdf(request, user, result["id"]))
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.get("/papers/{paper_id}")
def get_paper(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        return service.paper_dict(paper, service.require_document(db, paper))


@router.post("/papers/import-workspace")
async def import_workspace_paper(request: Request, form: WorkspaceImport, background_tasks: BackgroundTasks,
                                 user=Depends(get_verified_user)):
    from open_webui.routers.dsh_web import (
        _resolve_scoped_surface_context, _current_draft_workspace_context,
        _current_folder_file_scope, _resolved_folder_resource_path, _open_scoped_workspace_download,
    )
    context = await _resolve_scoped_surface_context(request, user, form.chat_id)
    context = await _current_draft_workspace_context(user, context)
    scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, scope, form.path)
    if resource is None:
        raise HTTPException(403, "File path is outside this workspace")
    filename = Path(resource.path).name
    if Path(filename).suffix.lower() != ".pdf":
        raise HTTPException(415, "Choose a PDF file")
    upstream = await _open_scoped_workspace_download(request, user, context, resource.path,
        workspace_root=resource.scope.root, max_bytes=MAX_UPLOAD_BYTES)
    try:
        if upstream.status != 200:
            raise HTTPException(upstream.status if upstream.status in {400, 403, 404, 413} else 502,
                                "Workspace file could not be read")
        staging = storage.library_root() / "staging"
        await asyncio.to_thread(staging.mkdir, parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryFile(dir=staging) as temporary:
            size = 0
            async for chunk in upstream.content.iter_chunked(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, UPLOAD_TOO_LARGE)
                await asyncio.to_thread(temporary.write, chunk)
            await asyncio.to_thread(temporary.seek, 0)
            stored = await asyncio.to_thread(storage.store_pdf, temporary, filename)
        result = await asyncio.to_thread(_retain, stored, str(user.id),
            source={"kind": "workspace", "chat_id": form.chat_id, "path": resource.view_path}, folder_id=form.folder_id)
    finally:
        upstream.release()
    if form.folder_id is None:
        await asyncio.to_thread(workspace.bind_existing_pdf, str(user.id), result["id"], resource.path)
    result.update(await workspace.publish_pdf(request, user, result["id"]))
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.patch("/papers/{paper_id}")
async def update_paper(request: Request, paper_id: str, form: PaperUpdate, user=Depends(get_verified_user)):
    if "folder_id" in form.model_fields_set:
        await workspace.move_paper(request, user, paper_id, form.folder_id or workspace.library_folder_id(str(user.id)))
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        document = service.require_document(db, paper)
        for name, value in form.model_dump(exclude_unset=True, exclude_none=True).items():
            if name == "folder_id":
                continue
            if name == "read_progress":
                page = value.get("page")
                if page is not None and (not isinstance(page, int) or page < 1 or
                                         (document.page_count and page > document.page_count)):
                    raise HTTPException(422, "Invalid reading page")
                scale = value.get("scale")
                if scale not in (None, "page-width") and (isinstance(scale, bool) or not isinstance(scale, (int, float))
                                                          or not math.isfinite(scale) or scale <= 0):
                    raise HTTPException(422, "Invalid reading scale")
                for coordinate in ("left", "top"):
                    item = value.get(coordinate)
                    if item is not None and (isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item)):
                        raise HTTPException(422, "Invalid reading position")
            if name == "metadata":
                reserved = {"library_chat_id", "library_chat_model_id", "workspace"}
                if reserved.intersection(value):
                    raise HTTPException(422, "Conversation links are managed by the Library")
                value = {**value, **{key: item for key, item in (paper.metadata_json or {}).items() if key in reserved}}
            setattr(paper, "metadata_json" if name == "metadata" else name, value)
        paper.updated_at = int(time.time())
        db.commit()
        return service.paper_dict(paper, document)


@router.delete("/papers/{paper_id}")
def delete_paper(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.delete_paper(db, str(user.id), paper_id)
        db.commit()
    return {"deleted": True}


@router.post("/papers/{paper_id}/conversation")
def paper_conversation(request: Request, paper_id: str, form: ConversationCreate,
                       user=Depends(get_verified_user)):
    from open_webui.models.agents import AgentRun, AgentSession
    from open_webui.models.chats import Chat
    from open_webui.models.storage import _begin_sqlite_write
    from open_webui.routers.dsh_web import _authorized_model_catalog, _initial_authorized_model_id, _is_dsh_draft_id

    # Use the ordinary chat catalog and defaults, independently of the user's
    # batch-translation/index model. Opening a paper never calls this endpoint.
    authorized = _authorized_model_catalog(request, user, include_images=False)
    if form.model_id and form.model_id not in authorized:
        raise HTTPException(404, "Conversation model not found")
    with get_db() as db:
        _begin_sqlite_write(db)
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        metadata = dict(paper.metadata_json or {})
        linked_id = metadata.get("library_chat_id")
        linked = db.query(Chat.id, Chat.folder_id).filter_by(id=linked_id, user_id=str(user.id)).first() if linked_id else None
        # Earlier preview builds inserted a Chat before creating its native
        # session. Only replace that empty association; admitted chats retain
        # their original identity and history.
        if linked and not _is_dsh_draft_id(linked_id):
            admitted = db.query(AgentRun.id).filter_by(user_id=str(user.id), chat_id=linked_id).first()
            if admitted is None:
                linked = None
                linked_id = None
        if linked or _is_dsh_draft_id(linked_id):
            # Inspect only association/model fields, never transcript contents.
            session_model = db.query(AgentSession.model_id).filter_by(
                user_id=str(user.id), chat_id=linked_id,
            ).first()
            candidate = (session_model[0] if session_model else None) or metadata.get("library_chat_model_id")
            model_id = _initial_authorized_model_id(request, authorized, candidate or "")
            if not model_id:
                model_id = _initial_authorized_model_id(request, authorized, form.model_id or "")
            return {"chat_id": linked_id, "model_id": model_id or None,
                    "folder_id": linked.folder_id if linked else paper.folder_id or workspace.library_folder_id(str(user.id))}
        model_id = _initial_authorized_model_id(request, authorized, form.model_id or "")
        if not model_id:
            raise HTTPException(409, "No conversation model is available")
        folder = workspace.ensure_library_folder(db, str(user.id))
        # The ordinary DSH draft owns native creation and first-message
        # admission. Its route ID stays unchanged when it becomes a Chat.
        chat_id = f"draft-{uuid.uuid4().hex}"
        paper.metadata_json = {**metadata, "library_chat_id": chat_id, "library_chat_model_id": model_id}
        paper.updated_at = int(time.time())
        db.commit()
        return {"chat_id": chat_id, "model_id": model_id, "folder_id": paper.folder_id or folder.id}


@router.api_route("/papers/{paper_id}/content", methods=["GET", "HEAD"])
def paper_content(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        try:
            source = open(storage.get_document_path(document), "rb")
        except FileNotFoundError as error:
            raise HTTPException(404, "Document file not found") from error
        try:
            return OpenedFileResponse(source, media_type="application/pdf", filename=document.filename,
                content_disposition_type="inline",
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
        except BaseException:
            source.close()
            raise


@router.get("/papers/{paper_id}/blocks")
def list_blocks(paper_id: str, page_index: int | None = Query(None, ge=0),
                 offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500),
                 user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        rows = db.query(LibraryBlock).filter_by(user_id=str(user.id), document_id=document.id,
                                               parse_version=document.parse_version)
        if page_index is not None:
            rows = rows.filter_by(page_index=page_index)
        total = rows.count()
        items = rows.order_by(LibraryBlock.page_index, LibraryBlock.block_index).offset(offset).limit(limit).all()
        return {"items": [service.block_dict(row, paper_id=paper_id) for row in items], "total": total,
                "offset": offset, "limit": limit, "parse_version": document.parse_version}


@router.get("/papers/{paper_id}/notes")
def list_notes(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.require_paper(db, str(user.id), paper_id)
        rows = db.query(LibraryNote).filter_by(user_id=str(user.id), paper_id=paper_id).order_by(LibraryNote.updated_at.desc())
        return {"items": [service.record_dict(row) for row in rows]}


@router.post("/papers/{paper_id}/notes")
def create_note(paper_id: str, form: NoteCreate, user=Depends(get_verified_user)):
    with get_db() as db:
        service.require_paper(db, str(user.id), paper_id)
        now = int(time.time())
        row = LibraryNote(id=str(uuid.uuid4()), paper_id=paper_id, user_id=str(user.id),
                          **form.model_dump(), revision=1, created_at=now, updated_at=now)
        db.add(row)
        db.commit()
        return service.record_dict(row)


def _owned_child(db, model, user_id, child_id):
    row = db.query(model).filter_by(id=child_id, user_id=user_id).first()
    if row is None:
        raise HTTPException(404, "Record not found")
    service.require_paper(db, user_id, row.paper_id)
    return row


def _update_child(model, record_id, form, user):
    with get_db() as db:
        row = _owned_child(db, model, str(user.id), record_id)
        fields = form.model_dump(exclude_unset=True, exclude_none=True)
        expected = fields.pop("revision")
        fields.update(revision=expected + 1, updated_at=int(time.time()))
        count = db.query(model).filter_by(id=record_id, user_id=str(user.id), revision=expected).update(
            fields, synchronize_session=False)
        if count != 1:
            raise HTTPException(409, "This record changed in another tab. Reload before saving")
        db.commit()
        db.refresh(row)
        return service.record_dict(row)


@router.patch("/notes/{note_id}")
def update_note(note_id: str, form: NoteUpdate, user=Depends(get_verified_user)):
    return _update_child(LibraryNote, note_id, form, user)


@router.delete("/notes/{note_id}")
def delete_note(note_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        db.delete(_owned_child(db, LibraryNote, str(user.id), note_id))
        db.commit()
    return {"deleted": True}


@router.get("/papers/{paper_id}/annotations")
def list_annotations(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.require_paper(db, str(user.id), paper_id)
        rows = db.query(LibraryAnnotation).filter_by(user_id=str(user.id), paper_id=paper_id).order_by(
            LibraryAnnotation.page_index, LibraryAnnotation.created_at)
        return {"items": [service.record_dict(row) for row in rows]}


@router.post("/papers/{paper_id}/annotations")
def create_annotation(paper_id: str, form: AnnotationCreate, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        if document.page_count is not None and form.page_index >= document.page_count:
            raise HTTPException(422, "Invalid annotation page")
        if document.page_count is not None and any(
                rect["page"] > document.page_count for rect in form.anchor.get("rects", [])):
            raise HTTPException(422, "Invalid annotation page")
        now = int(time.time())
        data = form.model_dump()
        data["anchor"] = {**data["anchor"], "source_revision": document.sha256}
        row = LibraryAnnotation(id=str(uuid.uuid4()), paper_id=paper_id, document_id=document.id,
            user_id=str(user.id), **data, revision=1, created_at=now, updated_at=now)
        db.add(row)
        db.commit()
        return service.record_dict(row)


@router.patch("/annotations/{annotation_id}")
def update_annotation(annotation_id: str, form: AnnotationUpdate, user=Depends(get_verified_user)):
    return _update_child(LibraryAnnotation, annotation_id, form, user)


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        db.delete(_owned_child(db, LibraryAnnotation, str(user.id), annotation_id))
        db.commit()
    return {"deleted": True}


@router.get("/papers/{paper_id}/artifacts")
def list_artifacts(paper_id: str, kind: str | None = Query(None, max_length=40),
                    page_index: int | None = Query(None, ge=0), offset: int = Query(0, ge=0),
                    current_translation: bool = False,
                    limit: int = Query(100, ge=1, le=500), user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        rows = db.query(LibraryArtifact).filter_by(user_id=str(user.id), paper_id=paper_id,
            source_version=f"{document.sha256}:{document.parse_version}")
        if kind:
            rows = rows.filter_by(kind=kind)
        rows = rows.filter(LibraryArtifact.data["translation_stale"].as_boolean().is_not(True))
        if page_index is not None:
            rows = rows.filter(LibraryArtifact.data["page_index"].as_integer() == page_index)
        if current_translation:
            from open_webui.utils.library.model_gateway import cache_key, TRANSLATION_VERSION
            settings = service.settings_dict(db, str(user.id))
            rows = rows.filter(
                LibraryArtifact.kind == ("pdf_export" if kind == "pdf_export" else "translation"),
                LibraryArtifact.model_id == settings["translation_model_id"],
                LibraryArtifact.data["target_language"].as_string() == settings["target_language"],
                LibraryArtifact.data["glossary_hash"].as_string() == cache_key(settings["glossary"]),
                LibraryArtifact.data["translation_version" if kind == "pdf_export" else "version"].as_string() == TRANSLATION_VERSION,
            )
        total = rows.count()
        rows = rows.order_by(LibraryArtifact.created_at.desc(), LibraryArtifact.id).offset(offset).limit(limit)
        return {"items": [service.record_dict(row) for row in rows], "total": total,
                "offset": offset, "limit": limit}


@router.patch("/papers/{paper_id}/artifacts/{artifact_id}")
def update_translation(paper_id: str, artifact_id: str, form: TranslationUpdate,
                       user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        document = service.require_document(db, paper)
        rows = db.query(LibraryArtifact).filter_by(
            id=artifact_id, paper_id=paper_id, user_id=str(user.id), kind="translation",
            document_id=document.id, source_version=f"{document.sha256}:{document.parse_version}",
        )
        artifact = rows.first()
        if artifact is None:
            raise HTTPException(404, "Translation not found")
        data = {**artifact.data, "translation": form.translation, "revision": form.revision + 1,
                "manually_edited": True, "updated_at": int(time.time())}
        # Compare in the UPDATE itself so simultaneous editors cannot lose changes.
        changed = rows.filter(func.coalesce(LibraryArtifact.data["revision"].as_integer(), 1)
                              == form.revision).update({LibraryArtifact.data: data}, synchronize_session=False)
        if not changed:
            raise HTTPException(409, "Translation changed; reload the latest translation before saving")
        exports = db.query(LibraryArtifact).filter_by(
            user_id=str(user.id), paper_id=paper_id, kind="pdf_export",
        ).all()
        for export in exports:
            if artifact_id in (export.data or {}).get("translation_artifact_ids", []):
                export.data = {**export.data, "translation_stale": True}
        db.commit()
        db.refresh(artifact)
        return service.record_dict(artifact)


@router.api_route("/papers/{paper_id}/artifacts/{artifact_id}/pdf", methods=["GET", "HEAD"])
def artifact_pdf(paper_id: str, artifact_id: str, mode: Literal["mono", "dual"] = "dual",
                   user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        artifact = db.query(LibraryArtifact).filter_by(
            id=artifact_id, paper_id=paper_id, user_id=str(user.id), kind="pdf_export",
            document_id=document.id, source_version=f"{document.sha256}:{document.parse_version}",
        ).first()
        if artifact is None or (artifact.data or {}).get("translation_stale"):
            raise HTTPException(404, "PDF export not found")
        key = (artifact.data or {}).get(f"{mode}_key")
        if not isinstance(key, str):
            raise HTTPException(404, "PDF export not found")
        try:
            source = open(storage.artifact_path(key), "rb")
        except (ValueError, FileNotFoundError) as error:
            raise HTTPException(404, "PDF export not found") from error
        try:
            return OpenedFileResponse(source, media_type="application/pdf",
                filename=f"{Path(document.filename).stem}-{mode}.pdf", content_disposition_type="inline",
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
        except BaseException:
            source.close()
            raise


@router.post("/papers/{paper_id}/jobs")
async def create_job(request: Request, paper_id: str, form: JobCreate, background_tasks: BackgroundTasks,
                      user=Depends(get_verified_user)):
    def enqueue():
        with get_db() as db:
            job = service.enqueue_job(db, str(user.id), paper_id, **form.model_dump())
            db.commit()
            return service.record_dict(job)
    result = await asyncio.to_thread(enqueue)
    _schedule(background_tasks, request, user, result)
    return result


@router.get("/papers/{paper_id}/jobs")
def list_jobs(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.require_paper(db, str(user.id), paper_id)
        service.recover_interrupted_jobs(db, str(user.id), paper_id=paper_id)
        db.commit()
        rows = db.query(LibraryJob).filter_by(user_id=str(user.id), paper_id=paper_id).order_by(
            LibraryJob.created_at.desc(), LibraryJob.id).limit(50)
        return {"items": [service.record_dict(row) for row in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.recover_interrupted_jobs(db, str(user.id))
        db.commit()
        return service.record_dict(service.require_job(db, str(user.id), job_id))


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        job = service.cancel_job(db, str(user.id), job_id)
        db.commit()
        return service.record_dict(job)


@router.get("/settings")
def get_settings(user=Depends(get_verified_user)):
    with get_db() as db:
        return service.settings_dict(db, str(user.id))


@router.put("/settings")
async def put_settings(request: Request, form: SettingsUpdate, user=Depends(get_verified_user)):
    with get_db() as db:
        record = db.get(LibrarySetting, str(user.id))
        if record is None:
            record = LibrarySetting(user_id=str(user.id))
            db.add(record)
        changes = form.model_dump(exclude_unset=True)
        if changes.get("enabled", True) is None:
            changes.pop("enabled")
        record.data = {**(record.data or {}), **changes}
        record.updated_at = int(time.time())
        if form.enabled is True:
            workspace.ensure_library_folder(db, str(user.id))
        db.commit()
        result = service.settings_dict(db, str(user.id))
    if form.enabled is True:
        await workspace.prepare_folder(request, user, result["folder_id"])
    return result


@router.post("/search")
def search_papers(form: SearchForm, user=Depends(get_verified_user)):
    with get_db() as db:
        return service.search(db, str(user.id), **form.model_dump())


class ResearchCreate(BaseModel):
    paper_ids: list[str] = Field(min_length=1, max_length=10)
    question: str = Field("", max_length=4000)
    kind: Literal["report", "compare"] = "report"
    model_id: str | None = Field(None, max_length=300)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)


@router.post("/research")
async def create_research(request: Request, form: ResearchCreate, background_tasks: BackgroundTasks,
                          user=Depends(get_verified_user)):
    from open_webui.routers.dsh_web import _authorized_model_catalog
    from open_webui.utils.library.research import research_job_dict

    authorized = await asyncio.to_thread(_authorized_model_catalog, request, user, include_images=False)
    with get_db() as db:
        model_id = form.model_id or service.settings_dict(db, str(user.id))["index_model_id"]
        if not model_id or model_id not in authorized:
            raise HTTPException(422, "Choose an available model for this task")
        paper_ids = list(dict.fromkeys(form.paper_ids))
        if form.kind == "compare" and len(paper_ids) < 2:
            raise HTTPException(422, "Choose at least two papers to compare")
        job = service.enqueue_job(db, str(user.id), paper_ids[0], "research", model_id=model_id,
            options={"paper_ids": paper_ids, "question": form.question.strip(), "research_kind": form.kind},
            idempotency_key=form.idempotency_key)
        db.commit()
        result = research_job_dict(job)
    _schedule(background_tasks, request, user, result)
    return result


@router.get("/research")
def list_research(paper_id: str | None = None, limit: int = Query(20, ge=1, le=100),
                  user=Depends(get_verified_user)):
    from open_webui.utils.library.research import research_job_dict, research_visible

    with get_db() as db:
        if paper_id:
            service.require_paper(db, str(user.id), paper_id)
        rows = db.query(LibraryJob).filter_by(user_id=str(user.id), kind="research").order_by(
            LibraryJob.created_at.desc(), LibraryJob.id.desc()).limit(200).all()
        return {"items": [research_job_dict(row) for row in rows
                          if (not paper_id or paper_id in (row.options or {}).get("paper_ids", []))
                          and research_visible(db, str(user.id), row.options)][:limit]}


@router.get("/research/{job_id}")
def get_research(job_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.research import research_job_dict

    with get_db() as db:
        service.recover_interrupted_jobs(db, str(user.id))
        db.commit()
        job = service.require_job(db, str(user.id), job_id)
        if job.kind != "research":
            raise HTTPException(404, "Research report not found")
        return research_job_dict(job)


@router.get("/papers/{paper_id}/evidence/{block_id}")
def get_evidence(paper_id: str, block_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.research import citation

    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        block = db.query(LibraryBlock).filter_by(id=block_id, user_id=str(user.id),
            document_id=document.id, parse_version=document.parse_version).first()
        if block is None:
            raise HTTPException(404, "Source passage not found")
        return citation({**service.block_dict(block, paper_id=paper_id), "title": paper.title})


@router.get("/papers/{paper_id}/graph")
def get_paper_graph(paper_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.research import graph_evidence

    with get_db() as db:
        service.require_paper(db, str(user.id), paper_id)
        return graph_evidence(db, str(user.id), [paper_id])
