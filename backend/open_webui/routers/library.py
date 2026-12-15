"""Private Library HTTP API; reading does not provision a chat or workspace."""

import asyncio
import json
import logging
import math
import tempfile
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal
from functools import partial

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator
from sqlalchemy import func

from open_webui.internal.db import get_db
from open_webui.models.files import Files
from open_webui.models.folders import Folder, folder_workspace_bindings
from open_webui.models.library import (
    LibraryAnnotation, LibraryArtifact, LibraryBlock, LibraryDocument,
    LibraryJob, LibraryNote, LibraryPaper, LibrarySetting, WRITING_DICTIONARY_KEY,
)
from open_webui.models.storage import _begin_sqlite_write
from open_webui.models.users import User
from open_webui.routers.dsh_attachments import _composer_upload
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import bibliography, metadata, reader_notes, service, storage, supplements, workspace
from open_webui.utils.library.metadata import KeywordFilter
from open_webui.utils.model_reasoning import REASONING_LEVELS
from open_webui.utils.opened_file_response import OpenedFileResponse
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES, UPLOAD_TOO_LARGE

log = logging.getLogger(__name__)

router = APIRouter()
MAX_FILTER_TAGS = 1000
PAPER_SORT_PATTERN = r"^(updated|added|title|year|journal|impact)(:(asc|desc))?$"

from open_webui.routers.library_mcp import router as _mcp_router
router.include_router(_mcp_router)


class PaperUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=1000)
    tags: list[str] | None = Field(None, max_length=100)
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
    article_type: bibliography.ArticleType | None = None
    folder_id: str | None = Field(None, max_length=200)
    duplicate_policy: Literal["reuse", "confirm", "add"] = "reuse"


class WorkspaceImport(BaseModel):
    chat_id: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=4096)
    folder_id: str | None = Field(None, max_length=200)
    duplicate_policy: Literal["reuse", "confirm", "add"] = "reuse"


class PaperFilters(BaseModel):
    folder_id: str | None = Field(None, max_length=200)
    article_type: bibliography.ArticleType | None = None
    tags: list[str] | None = Field(None, max_length=MAX_FILTER_TAGS)
    favorite: bool | None = None

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, tags):
        return PaperUpdate.validate_tags(tags)


class CatalogFilters(PaperFilters):
    tag: str | None = Field(None, max_length=100)


class SearchForm(CatalogFilters):
    keyword_filter: KeywordFilter | None = None
    query: str = Field(min_length=1, max_length=2000)
    paper_ids: list[str] | None = Field(None, max_length=100)
    limit: int = Field(8, ge=1, le=20)


class PaperListForm(CatalogFilters):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(1, ge=1)
    page_size: int = Field(30, ge=1, le=100)
    timeline: bool = False
    query: str | None = Field(None, max_length=500)
    sort: str = Field("updated", pattern=PAPER_SORT_PATTERN)


class ConversationCreate(BaseModel):
    model_id: str | None = Field(None, max_length=300)
    new: bool = False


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
    kind: Literal["parse", "layout", "recognize", "translate", "index", "embed", "render", "metadata", "guide"]
    model_id: str | None = Field(None, max_length=300)
    options: dict = Field(default_factory=dict)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value):
        if value and value.startswith((service.GUIDE_RETRY_KEY, service.LEGACY_GUIDE_RETRY_KEY)):
            raise ValueError("This task identifier is reserved for guide retries")
        return value

    @field_validator("options")
    @classmethod
    def validate_options(cls, value):
        if len(json.dumps(value)) > 1_048_576:
            raise ValueError("Task options are too large")
        if "rerecognize_source" in value:
            raise ValueError("Use the guide retry endpoint to recover untranslated blocks")
        if value.get("reasoning_effort") is not None and value["reasoning_effort"] not in REASONING_LEVELS:
            raise ValueError("Unsupported reasoning effort")
        # One AI guide run may choose its term tables; the terms themselves stay on the server.
        tables = value.get("glossary_tables_off")
        if tables is not None and (not isinstance(tables, list) or len(tables) > 400 or any(
                not isinstance(item, str) or len(item) > 140 or ":" not in item for item in tables)):
            raise ValueError("Unknown term table")
        if not isinstance(value.get("personal_glossary", True), bool):
            raise ValueError("Unsupported glossary choice")
        return value


class SettingsUpdate(BaseModel):
    enabled: bool | None = None
    # A hidden Library folder keeps its files but no longer counts toward the workspace quota.
    folder_visible: bool | None = None
    translation_model_id: str | None = Field(None, max_length=300)
    guide_reasoning_effort: str | None = Field(None, max_length=16)
    conversation_model_id: str | None = Field(None, max_length=300)
    index_model_id: str | None = Field(None, max_length=300)
    recognition_model_id: str | None = Field(None, max_length=300)
    auto_recognize: bool = False
    target_language: str = Field("zh-CN", min_length=2, max_length=40)
    glossary: dict[str, str] = Field(default_factory=dict)
    translation_instructions: str | None = Field(None, max_length=4000)
    # Group term tables ("group_id:table_id") this user leaves out; new tables apply until turned off.
    glossary_tables_off: list[str] | None = Field(None, max_length=400)
    # Whether my own glossary applies to my translations (group tables are chosen above).
    personal_glossary: bool | None = None

    @field_validator("glossary_tables_off")
    @classmethod
    def validate_tables_off(cls, value):
        if value is not None and any(len(item) > 140 or ":" not in item for item in value):
            raise ValueError("Unknown term table")
        return value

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


def _parse_job(db, user_id, paper, document, *, group_id=None):
    """The parse task for a new PDF; one already running for the same document is reused."""
    if document.status != "uploaded":
        return None
    existing = db.query(LibraryJob).filter(
        LibraryJob.user_id == user_id, LibraryJob.paper_id.in_(db.query(LibraryPaper.id).filter_by(
            user_id=user_id, document_id=document.id, deleted_at=None)),
        LibraryJob.kind == "parse", LibraryJob.status.in_(("queued", "running")),
    ).first()
    return existing or service.enqueue_job(db, user_id, paper.id, "parse", guide_group_id=group_id)


def _page_count(document) -> int | None:
    import pymupdf

    try:
        with pymupdf.open(storage.get_document_path(document)) as pdf:
            return pdf.page_count
    except RuntimeError:
        return None  # Parsing reports the damage; the estimate then covers the paper call only.


def _auto_guide_model(request, user, db):
    from open_webui.utils.library.model_gateway import DEFAULT_MODEL_TASKS, default_library_model, library_model_catalog

    settings = service.settings_dict(db, str(user.id))
    catalog = library_model_catalog(request, user)
    return settings.get(DEFAULT_MODEL_TASKS["guide"]) or default_library_model(catalog, "guide"), settings, catalog


def _auto_guide(request, user, db, paper, document, *, uploader=None, group_id: str | None = None,
                share_group_id: str | None = None, payer=None, citation_repair_model_id=None,
                citation_repair_budget=None) -> dict:
    """Ask for the user's AI guide on a new paper, started once its text is ready (service.start_auto_guides).

    Uses the AI guide model from the payer's Library settings, and is skipped, like the reader's guide
    start, without a model or when the balance is below the estimate's upper bound. Language and terms are
    the uploader's defaults, fixed now: a direct upload to a group (`group_id`) is paid by the group's
    main manager but uses the uploader's own terms and the uploader's chosen tables of that group.
    `payer` (a group PI) pays for a member's own paper shared to the group; the job stays the member's.
    """
    from open_webui.routers.library_metadata import _estimate
    from open_webui.utils.library.group_analysis import balance, over_budget
    from open_webui.utils.library.model_gateway import guide_reasoning_selection

    if ((paper.metadata_json or {}).get("guide") or {}).get("sections"):
        return {"guide": "ready"}
    user_id = str(user.id)
    model_id, settings, catalog = _auto_guide_model(request, user, db)
    if not model_id:
        return {"guide": "skipped", "guide_reason": "no_model"}
    effort, cache_effort = guide_reasoning_selection(catalog, settings, model_id)
    from open_webui.utils.library.groups import effective_translation
    reader = str((uploader or user).id)
    language = service.settings_dict(db, reader).get("target_language") or "zh-CN"
    terms = effective_translation(db, reader, None if group_id else paper.id, group_id=group_id)
    cost = _estimate(db, paper, document, model_id, language, pages=document.page_count or _page_count(document),
                     terms=terms, reasoning_effort=cache_effort, group_id=share_group_id,
                     citation_repair_limit=citation_repair_budget if citation_repair_model_id == model_id else None)
    credit = balance(str(payer.id) if payer else user_id)
    if over_budget(cost, credit):
        if str((payer or user).id) != reader:
            return {"guide": "skipped", "guide_reason": "group_funding_required"}
        return {"guide": "skipped", "guide_reason": "insufficient_balance", "estimate": cost, "balance": credit}
    paper.metadata_json = {**(paper.metadata_json or {}), "auto_guide": {
        "model_id": model_id, "target_language": language, "mode": "parallel",
        "glossary": terms["glossary"], "instructions": terms["instructions"],
        **({"citation_repair_budget": cost["citation_repair_cost"]} if "citation_repair_cost" in cost else {}),
        **({"payer_id": str(payer.id)} if payer else {}),
        **({"share_group_id": share_group_id or group_id} if share_group_id or group_id else {}),
        "reasoning_effort": effort, "guide_cache_effort": cache_effort}}
    return {"guide": "started"}


def _retain(stored, user_id, *, source=None, folder_id=None, duplicate_policy="reuse", workspace_path=None,
            prepare_guide=None, article_type=None):
    try:
        with get_db() as db:
            paper, document, reused = service.create_paper(db, user_id, stored, source=source, folder_id=folder_id,
                                                          duplicate_policy=duplicate_policy, workspace_path=workspace_path)
            if article_type is not None:
                current = (paper.metadata_json or {}).get("bib") or {}
                bib = metadata.user_edit(current, {**current, "article_type": article_type})
                bib["edited"] = sorted(set(bib.get("edited") or []) | {"article_type"})
                paper.metadata_json = {**(paper.metadata_json or {}), "bib": bib}
            job = _parse_job(db, user_id, paper, document)
            guide = prepare_guide(db, paper, document) if prepare_guide else {}
            result = {**service.paper_dict(paper, document), **guide, "duplicate": reused,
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
                timeline: bool = False,
                query: str | None = Query(None, max_length=500), favorite: bool | None = None,
                folder_id: str | None = Query(None, max_length=200),
                tag: str | None = Query(None, max_length=100),
                tags: list[str] | None = Query(None, max_length=MAX_FILTER_TAGS),
                article_type: bibliography.ArticleType | None = None,
                sort: str = Query("updated", pattern=PAPER_SORT_PATTERN),
                user=Depends(get_verified_user)):
    try:
        tags = PaperUpdate.validate_tags(tags)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return _list_papers(str(user.id), page=page, page_size=page_size, query=query, favorite=favorite,
                        folder_id=folder_id, tag=tag, tags=tags, article_type=article_type, sort=sort, timeline=timeline)


@router.post("/papers/search")
def find_papers(form: PaperListForm, user=Depends(get_verified_user)):
    return _list_papers(str(user.id), **form.model_dump())


@router.get("/processing")
def library_processing(group_id: str | None = Query(None, min_length=1, max_length=200), user=Depends(get_verified_user)):
    from open_webui.models.library import LibraryGroupShare
    from open_webui.utils.library import groups

    user_id = str(user.id)
    with get_db() as db:
        if group_id:
            groups.require_member(db, user_id, group_id)
            catalog = db.query(func.count(), func.max(LibraryGroupShare.updated_at)).filter(
                LibraryGroupShare.group_id == group_id, LibraryGroupShare.revoked_at.is_(None))
        else:
            catalog = db.query(func.count(), func.max(LibraryPaper.created_at)).filter(
                LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), *service.personal_papers())
        count, newest = catalog.one()
        result = {"revision": f"{count}:{newest or 0}", "items": groups.active_work(db, user_id=user_id, group_id=group_id)}
        if not group_id:
            # The task badge counts every running or queued task, as the task list shows them.
            result["active_tasks"] = db.query(func.count(LibraryJob.id)).join(
                LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
                LibraryJob.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryJob.kind != "research",
                LibraryJob.status.in_(("queued", "running"))).scalar()
        return result


def _list_papers(user_id, **filters):
    from open_webui.utils.library.groups import own_shared_groups, processing_state, translation_progress

    with get_db() as db:
        result = service.list_papers(db, user_id, **filters)
        pairs = result["items"]
        progress = translation_progress(db, user_id, pairs,
                                        target_language=service.settings_dict(db, user_id)["target_language"])
        shared = own_shared_groups(db, user_id, [document.id for _, document in pairs])
        result["items"] = []
        for paper, document in pairs:
            item = service.paper_dict(paper, document, catalog=True)
            metadata = item["metadata"]
            item["translation"] = progress.get(item["id"])
            item["processing"] = processing_state(metadata.get("guide"), item["translation"], item["source_version"])
            item["shared_group_ids"] = shared.get(item["document_id"], [])
            item["supplement_summary"] = supplements.composition(metadata.pop("supplements", []))
            metadata.pop("supplement_sequences", None)
            if isinstance(metadata.get("guide"), dict):
                # Guide sections stay on the paper record; catalog rows carry only the guide state.
                metadata["guide"] = {key: value for key, value in metadata["guide"].items()
                                     if key in {"status", "complete", "source_version", "parse_version"}}
            result["items"].append(item)
        return result


@router.get("/tags")
def list_library_tags(folder_id: str | None = Query(None, max_length=200), user=Depends(get_verified_user)):
    with get_db() as db:
        return service.list_tags(db, str(user.id), folder_id=folder_id)


@router.get("/folders")
async def list_library_folders(request: Request, user=Depends(get_verified_user)):
    def folders():
        with get_db() as db:
            result = workspace.list_folders(db, str(user.id))
            db.commit()
            return result

    result = await asyncio.to_thread(folders)
    if result["items"]:
        await workspace.prepare_folder(request, user, result["root_id"])
    return result


@router.get("/storage")
async def library_storage(request: Request, group_id: str | None = Query(None, min_length=1, max_length=200),
                          user=Depends(get_verified_user)):
    from open_webui.routers.agent_files import read_workspace_storage
    from open_webui.utils.library import groups

    user_id = str(user.id)
    if group_id:
        def group_usage():
            with get_db() as db:
                groups.require_member(db, user_id, group_id)
                return groups.writing_storage(db, group_id)

        shared = await asyncio.to_thread(group_usage)
        return {"library_bytes": shared["used_bytes"] - shared["source_bytes"], "library_counted": True,
                "other_bytes": 0, "writing_bytes": shared["source_bytes"], "quota_used_bytes": shared["used_bytes"],
                "quota_bytes": shared["quota_bytes"], "available_bytes": max(0, shared["quota_bytes"] - shared["used_bytes"])}

    def personal_usage():
        with get_db() as db:
            folder = db.get(Folder, workspace.library_folder_id(user_id))
            root = folder_workspace_bindings([folder])[folder.id].root if folder and workspace.is_library_folder(folder) else None
            return root, service.folder_visible(user_id, db)

    root, counted = await asyncio.to_thread(personal_usage)
    roots = [root] if root else []
    physical, quota, writing_bytes = await read_workspace_storage(request, user, roots)
    exempt = physical["exempt_roots"]
    if root and counted == (root in exempt) and await _apply_folder_quota(request, user, counted=counted, current=exempt):
        physical, quota, writing_bytes = await read_workspace_storage(request, user, roots)
    library_counted = root not in physical["exempt_roots"]
    library_scope = physical["scopes"][root] if root else {}
    # Running executors can predate per-directory quota accounting.
    library_quota_bytes = library_scope.get("quota_used_bytes") if root and library_counted else 0
    return {**quota, "available_bytes": quota["available_bytes"] if quota["quota_bytes"] else None,
            "library_bytes": library_scope["used_bytes"] if root else 0,
            "library_counted": library_counted, "writing_bytes": writing_bytes,
            "other_bytes": None if library_quota_bytes is None else physical["quota_used_bytes"] - library_quota_bytes}


@router.post("/folders")
async def create_library_folder(request: Request, form: FolderCreate, user=Depends(get_verified_user)):
    return await workspace.create_folder(request, user, form.name, form.parent_id)


@router.patch("/folders/{folder_id}")
async def update_library_folder(request: Request, folder_id: str, form: FolderUpdate, user=Depends(get_verified_user)):
    return await workspace.update_folder(request, user, folder_id, form.model_dump(exclude_unset=True, exclude_none=True))


@router.delete("/folders/{folder_id}")
async def delete_library_folder(request: Request, folder_id: str, user=Depends(get_verified_user)):
    return await workspace.delete_folder(request, user, folder_id)


async def _mirror(request: Request, user, paper_id: str) -> dict:
    """Mirror the PDF into the workspace folder; if the workspace is offline, moving the paper retries it."""
    try:
        return await workspace.publish_pdf(request, user, paper_id)
    except HTTPException as error:
        if error.status_code < 500:
            raise
        log.warning("Library paper %s not mirrored to the workspace yet: %s", paper_id, error.detail)
        return {"workspace_pending": True}


class UploadGuideEstimate(BaseModel):
    pages: list[PositiveInt]
    group_id: str | None = Field(None, min_length=1, max_length=200)


@router.post("/papers/upload-estimate")
def estimate_upload(request: Request, form: UploadGuideEstimate, user=Depends(get_verified_user)):
    from open_webui.routers.library_groups import _payer
    from open_webui.routers.library_metadata import _guide_cost_estimates
    from open_webui.utils.library.guide_citation_repair import quote
    from open_webui.utils.library.groups import require_member

    with get_db() as db:
        payer = user
        if form.group_id:
            require_member(db, str(user.id), form.group_id)
            payer = _payer(db, form.group_id, user)
        model_id, _, catalog = _auto_guide_model(request, payer, db)
        estimate = {"pages": sum(form.pages), "available": False}
        repair_cost = None
        if model_id and form.pages:
            costs = _guide_cost_estimates(db, model_id, [(pages, pages, True) for pages in form.pages])
            if all(item["available"] for item in costs):
                estimate.update(available=True, **{
                    key: round(sum(item[key] for item in costs), 6) for key in ("total", "low", "high")
                })
                repair_cost = quote(model_id)
                if repair_cost is not None:
                    estimate["high"] = round(estimate["high"] + len(form.pages) * repair_cost, 6)
        return {"estimate": estimate, "model_id": model_id,
                **({"citation_repair_cost_per_pdf": repair_cost} if repair_cost is not None else {}),
                "model_name": (catalog.get(model_id) or {}).get("name") or model_id,
                "payer_name": getattr(payer, "name", None)}


@router.post("/papers")
async def upload_paper(request: Request, background_tasks: BackgroundTasks,
                       file: UploadFile = Depends(_composer_upload),
                       folder_id: str | None = Query(None, max_length=200),
                       article_type: bibliography.ArticleType | None = None,
                       duplicate_policy: Literal["reuse", "confirm", "add"] = "reuse", auto_guide: bool = False,
                       citation_repair_model_id: str | None = Query(None, min_length=1, max_length=300),
                       citation_repair_budget: float | None = Query(None, ge=0, allow_inf_nan=False),
                       user=Depends(get_verified_user)):
    stored = await asyncio.to_thread(storage.store_pdf, file.file, file.filename)
    prepare_guide = partial(_auto_guide, request, user, citation_repair_model_id=citation_repair_model_id,
                            citation_repair_budget=citation_repair_budget) if auto_guide else None
    result = await asyncio.to_thread(_retain, stored, str(user.id), folder_id=folder_id, duplicate_policy=duplicate_policy,
                                     prepare_guide=prepare_guide, article_type=article_type)
    result.update(await _mirror(request, user, result["id"]))
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    elif result.get("guide") == "started":
        for job in await asyncio.to_thread(service.start_auto_guides, str(user.id), result["document_id"]):
            _schedule(background_tasks, request, user, job)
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
        return _retain(stored, str(user.id), source={"kind": "file", "file_id": file.id}, folder_id=form.folder_id,
                       duplicate_policy=form.duplicate_policy, article_type=form.article_type)

    result = await asyncio.to_thread(retain_owned_file)
    result.update(await _mirror(request, user, result["id"]))
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.post("/papers/{paper_id}/replace")
async def replace_paper(request: Request, paper_id: str, background_tasks: BackgroundTasks,
                        file: UploadFile = Depends(_composer_upload),
                        duplicate_policy: Literal["confirm", "add"] = "confirm", user=Depends(get_verified_user)):
    """A new version of the PDF; the AI guide is not started, so its cost can be confirmed first."""
    stored = await asyncio.to_thread(storage.store_pdf, file.file, file.filename)

    def replace():
        try:
            with get_db() as db:
                paper, document, _, shared = service.replace_paper(db, str(user.id), paper_id, stored,
                                                                   duplicate_policy=duplicate_policy)
                job = service.enqueue_job(db, str(user.id), paper.id, "parse") if document.status == "uploaded" else None
                result = {**service.paper_dict(paper, document), "shared_group_ids": [],
                          "job": service.record_dict(job) if job else None, "shared_previous_version": shared}
                db.commit()
                return result
        except BaseException:
            storage.discard_staged_pdf(stored)
            raise

    result = await asyncio.to_thread(replace)
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.api_route("/papers/{paper_id}/versions/{document_id}/content", methods=["GET", "HEAD"])
def paper_version_content(paper_id: str, document_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        if not any(item.get("document_id") == document_id for item in (paper.metadata_json or {}).get("versions") or []):
            raise HTTPException(404, "Version not found")
        document = db.query(LibraryDocument).filter_by(id=document_id, user_id=str(user.id)).first()
        if document is None:
            raise HTTPException(404, "Version not found")
        return _pdf_response(document, "attachment")


@router.delete("/papers/{paper_id}/orphaned-corrections")
def clear_orphaned_corrections(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id, lock=True)
        paper.metadata_json = {key: value for key, value in (paper.metadata_json or {}).items()
                               if key != "orphaned_corrections"}
        db.commit()
    return {"deleted": True}


@router.get("/papers/{paper_id}")
def get_paper(paper_id: str, user=Depends(get_verified_user), reader: bool = False):
    from open_webui.utils.library.groups import (
        _guide_translation_status, _public_guide, linked_guide_state, own_shared_groups, sync_reader_published_translations,
    )
    from open_webui.utils.library.translation_source import same_language

    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        if reader and sync_reader_published_translations(db, paper, document):
            db.commit()
        shared = {} if (paper.metadata_json or {}).get("group_share_id") else own_shared_groups(db, str(user.id), [document.id])
        result = service.paper_dict(paper, document)
        if (publication_guide := linked_guide_state(db, paper, document)) is not None:
            result["metadata"]["guide"] = publication_guide
        # Older publications store the parse version only inside the complete
        # source identity. Recover it only for this exact PDF and parse revision.
        guide = result["metadata"].get("guide")
        if isinstance(guide, dict) and guide.get("source_version") == result["source_version"]:
            language = guide.get("target_language") or "zh-CN"
            if same_language((result["metadata"].get("bib") or {}).get("language"), language):
                pipeline = guide.get("pipeline") or {}
                stage = {**service.guide_translation_stage(db, paper, document, language,
                    covered=pipeline.get("recognition", {}).get("status") == "ready",
                    citation_issues=pipeline.get("translations", {}).get("citation_issues", 0)),
                    "source_version": result["source_version"]}
                guide = _guide_translation_status(guide, result["source_version"], language, stage)
                result["metadata"]["guide"] = guide
        if isinstance(guide, dict) and "parse_version" not in guide and guide.get("source_version") == result["source_version"]:
            result["metadata"]["guide"] = {**guide, "parse_version": document.parse_version}
        if reader:
            meta = result["metadata"]
            if not meta.get("group_share_id"):
                result["supplement_summary"] = supplements.composition(supplements.items_of(paper))
            result["metadata"] = {key: meta[key] for key in (
                "group_share_id", "supplement_of", "orphaned_corrections", "needs_ocr_pages", "complete") if key in meta}
            result["metadata"]["pages"] = [
                {key: page[key] for key in ("page_index", "width", "height", "rotation", "extraction") if key in page}
                for page in meta.get("pages") or [] if isinstance(page, dict)]
            if meta.get("guide"):
                result["metadata"]["guide"] = {key: value for key, value in _public_guide(meta["guide"]).items()
                    if key in {"status", "complete", "source_version", "parse_version", "pipeline"}}
        return {**result, "shared_group_ids": shared.get(document.id, [])}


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
            source={"kind": "workspace", "chat_id": form.chat_id, "path": resource.view_path}, folder_id=form.folder_id,
            duplicate_policy=form.duplicate_policy, workspace_path=resource.path)
    finally:
        upstream.release()
    if form.folder_id is None and form.duplicate_policy == "reuse":
        await asyncio.to_thread(workspace.bind_existing_pdf, str(user.id), result["id"], resource.path)
    result.update(await _mirror(request, user, result["id"]))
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
            if name == "tags":
                service.replace_paper_tags(paper, value)
                continue
            if name == "metadata":
                reserved = {"library_chat_id", "library_chat_model_id", "workspace", "group_share_id",
                            "bib", "links", "reading_status", "guide", "supplements", "supplement_sequences", "supplement_of", "supplement_copy",
                            "versions", "orphaned_corrections"}
                if reserved.intersection(value):
                    raise HTTPException(422, "Conversation links are managed by the Library")
                value = {**value, **{key: item for key, item in (paper.metadata_json or {}).items() if key in reserved}}
            setattr(paper, "metadata_json" if name == "metadata" else name, value)
        if form.model_fields_set.intersection({"title", "tags", "metadata"}):
            service.refresh_search(paper)
        paper.updated_at = int(time.time())
        db.commit()
        if form.model_fields_set == {"read_progress"} and request.headers.get("prefer") == "return=minimal":
            return Response(status_code=204)
        return service.paper_dict(paper, document)


@router.delete("/papers/{paper_id}")
def delete_paper(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        service.delete_paper(db, str(user.id), paper_id)
        db.commit()
    return {"deleted": True}


class SupplementUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, min_length=1, max_length=255)
    note: str | None = Field(None, max_length=2000)
    processing: Literal["translate", "archive", "index"] | None = None


@router.get("/papers/{paper_id}/supplements")
def list_supplements(paper_id: str, background_tasks: BackgroundTasks, user=Depends(get_verified_user), files_only: bool = False):
    with get_db() as db:
        record = db.query(LibraryPaper.metadata_json["supplements"], LibraryPaper.metadata_json["group_share_id"].as_string()).filter_by(
            id=paper_id, user_id=str(user.id), deleted_at=None).first()
        if record is None:
            raise HTTPException(404, "Paper not found")
        items, source_share = record
        items = items or []
        if not files_only and supplements.unmeasured(items):
            background_tasks.add_task(supplements.measure, LibraryPaper, paper_id)
        rows = [supplements.file_info(item) for item in items] if files_only else supplements.public_items(db, str(user.id), items)
        return {"items": rows, "can_edit": not source_share}


def _paper_supplement(user, paper_id, item, *, process=True):
    jobs = []
    with get_db() as db:
        if process and supplements.indexed(item):
            paper = service.require_paper(db, str(user.id), paper_id)
            origin = {"paper_id": paper.id, "supplement_id": item["id"], "title": paper.title}
            jobs = supplements.index_paper(db, str(user.id), item, origin, folder_id=paper.folder_id)
            db.commit()
        return supplements.public_items(db, str(user.id), [item])[0], jobs


@router.post("/papers/{paper_id}/supplements")
async def upload_supplement(request: Request, paper_id: str, background_tasks: BackgroundTasks,
                            name: str = Query(min_length=1, max_length=255),
                            processing: Literal["translate", "archive", "index"] | None = None,
                            category: Literal["wechat"] | None = None, user=Depends(get_verified_user)):
    """The raw request body is the file; it streams to disk and is stored once by content."""
    def admit():
        with get_db() as db:
            service.require_paper(db, str(user.id), paper_id)

    def commit():
        with get_db() as db:
            item = supplements.add_to_paper(db, str(user.id), paper_id, staged, processing, category)
            db.commit()
            return item

    await asyncio.to_thread(admit)
    staged = await supplements.stage(request, name)
    item = await asyncio.to_thread(supplements.retain, staged, commit)
    result, jobs = await asyncio.to_thread(_paper_supplement, user, paper_id, item)
    for job in jobs:
        _schedule(background_tasks, request, user, job)
    if supplements.unmeasured([item]):
        background_tasks.add_task(supplements.measure, LibraryPaper, paper_id)
    return result


@router.patch("/papers/{paper_id}/supplements/{supplement_id}")
async def update_supplement(request: Request, paper_id: str, supplement_id: str, form: SupplementUpdate,
                            background_tasks: BackgroundTasks, user=Depends(get_verified_user)):
    """Switching to "translate" starts the processing; switching back keeps finished results."""
    def update():
        with get_db() as db:
            item = supplements.update_on_paper(db, str(user.id), paper_id, supplement_id, form.model_dump(exclude_none=True))
            db.commit()
            return item

    item = await asyncio.to_thread(update)
    result, jobs = await asyncio.to_thread(_paper_supplement, user, paper_id, item,
                                           process=form.processing == "index")
    for job in jobs:
        _schedule(background_tasks, request, user, job)
    return result


@router.delete("/papers/{paper_id}/supplements/{supplement_id}")
def delete_supplement(paper_id: str, supplement_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        sha256 = supplements.remove_from_paper(db, str(user.id), paper_id, supplement_id)
        db.commit()
        supplements.release(db, [sha256])
    return {"deleted": True}


@router.api_route("/papers/{paper_id}/supplements/{supplement_id}/content", methods=["GET", "HEAD"])
def supplement_content(paper_id: str, supplement_id: str, download: bool = False, user=Depends(get_verified_user)):
    """Streams with Range support; media elements authenticate with the session cookie."""
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        return supplements.response(supplements.find(supplements.items_of(paper), supplement_id), download=download)


@router.post("/papers/{paper_id}/supplements/{supplement_id}/paper")
async def open_supplement(request: Request, paper_id: str, supplement_id: str, background_tasks: BackgroundTasks,
                          user=Depends(get_verified_user)):
    """Open the original PDF through the previous supplementary reader endpoint."""
    def create():
        with get_db() as db:
            paper = service.require_paper(db, str(user.id), paper_id)
            item = supplements.find(supplements.items_of(paper), supplement_id)
            opened, document, job, _ = supplements.open_as_paper(
                db, str(user.id), item, {"paper_id": paper_id, "supplement_id": supplement_id, "title": paper.title},
                folder_id=paper.folder_id)
            db.commit()
            return {**service.paper_dict(opened, document), "job": service.record_dict(job) if job else None}

    # The supplement's paper sits beside its paper, not on a bookshelf, so it is not mirrored to the workspace.
    result = await asyncio.to_thread(create)
    if result["job"]:
        _schedule(background_tasks, request, user, result["job"])
    return result


@router.post("/papers/{paper_id}/conversation")
async def paper_conversation(request: Request, paper_id: str, form: ConversationCreate,
                       user=Depends(get_verified_user)):
    from open_webui.models.agents import AgentRun, AgentSession
    from open_webui.models.chats import Chat
    from open_webui.models.storage import _begin_sqlite_write
    from open_webui.routers.dsh_web import _authorized_model_catalog, _initial_authorized_model_id, _is_dsh_draft_id
    from open_webui.utils.library.funding import conversation_payer_details, share_payer
    from starlette.concurrency import run_in_threadpool

    # The ordinary chat catalog and defaults, not the user's translation/index model.
    authorized = _authorized_model_catalog(request, user, include_images=False)
    if form.model_id and form.model_id not in authorized:
        raise HTTPException(404, "Conversation model not found")
    def paid_by(db, paper) -> dict:
        payer = share_payer(db, (paper.metadata_json or {}).get("group_share_id"), str(user.id))
        return conversation_payer_details(db, payer)

    def existing_conversation(db, paper):
        metadata = paper.metadata_json or {}
        linked_id = metadata.get("library_chat_id")
        linked = db.query(Chat.id, Chat.folder_id).filter_by(id=linked_id, user_id=str(user.id)).first() if linked_id else None
        # Replace only the empty association from early preview builds.
        if linked and not _is_dsh_draft_id(linked_id):
            admitted = db.query(AgentRun.id).filter_by(user_id=str(user.id), chat_id=linked_id).first()
            if admitted is None:
                return None
        if not linked and not _is_dsh_draft_id(linked_id):
            return None
        session_model = db.query(AgentSession.model_id).filter_by(
            user_id=str(user.id), chat_id=linked_id,
        ).first()
        candidate = (session_model[0] if session_model else None) or metadata.get("library_chat_model_id")
        model_id = _initial_authorized_model_id(request, authorized, candidate or "")
        if not model_id:
            model_id = _initial_authorized_model_id(request, authorized, form.model_id or "")
        return {"chat_id": linked_id, "model_id": model_id or None, **paid_by(db, paper),
                "folder_id": linked.folder_id if linked else paper.folder_id}

    def reusable(db, existing):
        """A new conversation is needed only once the current one has been sent."""
        return existing is not None and not (form.new and db.get(Chat, existing["chat_id"]))

    def _run():
        # Reopening is a read: it must not queue behind a Library parse/job writer.
        with get_db() as db:
            paper = service.require_paper(db, str(user.id), paper_id)
            existing = existing_conversation(db, paper)
            if reusable(db, existing):
                return existing
        with get_db() as db:
            _begin_sqlite_write(db)
            paper = service.require_paper(db, str(user.id), paper_id, lock=True)
            # A concurrent first open may have committed while this writer waited.
            existing = existing_conversation(db, paper)
            if reusable(db, existing):
                return existing
            preferred = form.model_id or ""
            model_id = (_initial_authorized_model_id(request, authorized, preferred)
                        or (_initial_authorized_model_id(request, authorized) if not form.model_id else ""))
            if not model_id:
                raise HTTPException(409, "No conversation model is available")
            folder_id = paper.folder_id or workspace.ensure_library_folder(db, str(user.id)).id
            chat_id = f"draft-{uuid.uuid4().hex}"
            paper.metadata_json = {**(paper.metadata_json or {}), "library_chat_id": chat_id, "library_chat_model_id": model_id}
            paper.updated_at = int(time.time())
            db.commit()
            return {"chat_id": chat_id, "model_id": model_id, "folder_id": folder_id, **paid_by(db, paper)}
    return await run_in_threadpool(_run)


@router.get("/papers/{paper_id}/conversations")
async def paper_conversations(paper_id: str, user=Depends(get_verified_user)):
    from starlette.concurrency import run_in_threadpool
    def _run():
        with get_db() as db:
            service.require_paper(db, str(user.id), paper_id)
        return {"items": service.paper_conversations(str(user.id), paper_id)}
    return await run_in_threadpool(_run)


def _pdf_response(document, disposition="inline", *, request: Request | None = None):
    try:
        source = open(storage.get_document_path(document), "rb")
    except FileNotFoundError as error:
        raise HTTPException(404, "Document file not found") from error
    try:
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        if request is not None:
            etag = f'"{document.sha256}"'
            headers.update({"Cache-Control": "private, no-cache", "ETag": etag,
                            "Vary": "Cookie, Authorization, X-API-Key"})
            validators = ",".join(request.headers.getlist("if-none-match"))
            if validators.strip() == "*" or any(tag.strip().removeprefix("W/") == etag
                                                for tag in validators.split(",")):
                source.close()
                return Response(status_code=304, headers=headers)
        return OpenedFileResponse(source, media_type="application/pdf", filename=document.filename,
            content_disposition_type=disposition,
            headers=headers)
    except BaseException:
        source.close()
        raise


@router.api_route("/groups/shares/{share_id}/content", methods=["GET", "HEAD"])
def share_content(share_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.groups import require_share

    with get_db() as db:
        share, _ = require_share(db, str(user.id), share_id)
        document = db.get(LibraryDocument, share.document_id)
        if document is None or document.sha256 != share.sha256:
            raise HTTPException(404, "Document file not found")
        return _pdf_response(document, "attachment")


@router.api_route("/papers/{paper_id}/content", methods=["GET", "HEAD"])
def paper_content(paper_id: str, request: Request, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        return _pdf_response(service.require_document(db, paper), request=request)


@router.get("/papers/{paper_id}/blocks")
def list_blocks(paper_id: str, page_index: int | None = Query(None, ge=0),
                 offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500),
                 user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        rows = db.query(LibraryBlock).filter_by(user_id=str(user.id), document_id=document.id,
                                               parse_version=document.parse_version)
        rows = rows.order_by(LibraryBlock.page_index, LibraryBlock.block_index)
        pages = {page["page_index"]: page for page in (document.meta or {}).get("pages") or []
                 if isinstance(page, dict) and "page_index" in page}
        if page_index is not None:
            body, notes = reader_notes.partition_page(document, page_index, rows.filter_by(page_index=page_index),
                                                      pages.get(page_index, {}))
            total, items = len(body), body[offset:offset + limit]
        else:
            # Preserve the source-block cursor for document-wide consumers.
            total = rows.count()
            items = rows.offset(offset).limit(limit).all()
            notes = []
            for index in dict.fromkeys(item.page_index for item in items):
                _, page_notes = reader_notes.partition_page(document, index,
                    (item for item in items if item.page_index == index), pages.get(index, {}))
                notes.extend(page_notes)
        return {"items": [service.block_dict(row, paper_id=paper_id) for row in items], "total": total,
                "offset": offset, "limit": limit, "parse_version": document.parse_version, "page_notes": notes}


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
                    current_translation: bool = False, reading: bool = False,
                    limit: int = Query(100, ge=1, le=500), user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        rows = db.query(LibraryArtifact).filter_by(user_id=str(user.id), paper_id=paper_id,
            document_id=document.id, source_version=f"{document.sha256}:{document.parse_version}")
        if kind:
            rows = rows.filter_by(kind=kind)
        rows = rows.filter(LibraryArtifact.data["translation_stale"].as_boolean().is_not(True))
        if page_index is not None:
            rows = rows.filter(LibraryArtifact.data["page_index"].as_integer() == page_index)
        if current_translation:
            from open_webui.utils.library.groups import effective_translation
            from open_webui.utils.library.model_gateway import cache_key, TRANSLATION_VERSION
            settings = {**service.settings_dict(db, str(user.id)), **effective_translation(db, str(user.id), paper_id)}
            rows = rows.filter(
                LibraryArtifact.kind == ("pdf_export" if kind == "pdf_export" else "translation"),
                LibraryArtifact.model_id == settings["translation_model_id"],
                LibraryArtifact.data["target_language"].as_string() == settings["target_language"],
                LibraryArtifact.data["glossary_hash"].as_string() == cache_key(settings["glossary"]),
                LibraryArtifact.data["translation_version" if kind == "pdf_export" else "version"].as_string() == TRANSLATION_VERSION,
            )
        order = [LibraryArtifact.created_at.desc(), LibraryArtifact.id]
        if reading and kind == "pdf_export" and not current_translation:
            settings = service.settings_dict(db, str(user.id))
            rows = rows.filter(LibraryArtifact.data["target_language"].as_string() == settings["target_language"])
        if reading and kind == "translation" and not current_translation:
            # Readers see every saved translation in their language, including copies
            # shared by a group; the current model and terms are listed first per block.
            from sqlalchemy import case
            from open_webui.utils.library.groups import effective_translation
            from open_webui.utils.library.model_gateway import cache_key
            settings = service.settings_dict(db, str(user.id))
            legacy = service.legacy_translation_ids(db, [(paper, document)], settings["target_language"])
            rows = rows.join(LibraryBlock, service.translation_block_match(legacy)).filter(
                LibraryBlock.parse_version == document.parse_version,
                LibraryArtifact.data["target_language"].as_string() == settings["target_language"])
            current = (LibraryArtifact.model_id == settings["translation_model_id"]) & (
                LibraryArtifact.data["glossary_hash"].as_string() == cache_key(effective_translation(db, str(user.id), paper_id)["glossary"]))
            order = [case((LibraryArtifact.data["manually_edited"].as_boolean().is_(True), 0), (current, 1), else_=2),
                     *order]
        total = rows.count()
        rows = rows.order_by(*order).offset(offset).limit(limit)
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
        # Corrections made while reading a group share apply to the group's translation.
        from open_webui.utils.library.groups import publish_translation_correction
        publish_translation_correction(db, str(user.id), paper, document, data)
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
        from open_webui.utils.library.funding import paper_task_group, require_group_payer
        from open_webui.utils.library.model_gateway import (
            DEFAULT_MODEL_TASKS, default_library_model, funded_model_catalog, guide_reasoning_selection,
            library_reasoning_effort,
        )

        with get_db() as db:
            values = form.model_dump()
            if form.kind in DEFAULT_MODEL_TASKS:
                paper = service.require_paper(db, str(user.id), paper_id, lock=True)
                group_id = paper_task_group(db, paper)
                payer = require_group_payer(db, group_id) if group_id else user
                effort = form.options.get("reasoning_effort")
                previous = db.query(LibraryJob).filter_by(user_id=str(user.id),
                    idempotency_key=form.idempotency_key).first() if form.idempotency_key else None
                if previous is not None:
                    values["model_id"] = form.model_id or previous.model_id
                else:
                    settings = service.settings_dict(db, str(user.id))
                    catalog = funded_model_catalog(request, user, payer)
                    model_id = (form.model_id or settings.get(DEFAULT_MODEL_TASKS[form.kind])
                                or default_library_model(catalog, form.kind))
                    if group_id and model_id and model_id not in catalog:
                        raise HTTPException(403, "Model not found")
                    values["model_id"] = model_id
                    # Persist the resolved effort before the background worker can claim the task.
                    if form.kind == "guide" and model_id:
                        values["reasoning_effort"], values["guide_cache_effort"] = guide_reasoning_selection(
                            catalog, settings, model_id, effort,
                            inherit_saved="reasoning_effort" not in form.options,
                        )
                    else:
                        resolved = library_reasoning_effort(catalog.get(model_id, {}), model_id, effort, user=user)
                        if effort is not None and resolved is None:
                            raise HTTPException(422, "Unsupported reasoning effort for this model")
                        values["reasoning_effort"] = resolved
                if group_id:
                    values.update(payer_id=str(payer.id), guide_group_id=group_id)
            if form.kind in {"translate", "guide"}:
                # Terms and guidance come from server-side settings, never the client payload.
                from open_webui.utils.library.groups import effective_translation
                options = dict(values["options"])
                effective = effective_translation(db, str(user.id), paper_id,
                                                  tables_off=options.pop("glossary_tables_off", None),
                                                  personal_glossary=options.pop("personal_glossary", None))
                values["options"] = {**options, "glossary": effective["glossary"],
                                     "instructions": effective["instructions"]}
            job = service.enqueue_job(db, str(user.id), paper_id, **values)
            db.commit()
            return service.record_dict(job)
    result = await asyncio.to_thread(enqueue)
    _schedule(background_tasks, request, user, result)
    return result


@router.get("/papers/{paper_id}/jobs")
def list_jobs(paper_id: str, user=Depends(get_verified_user)):
    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        service.recover_interrupted_jobs(db, str(user.id), paper_id=paper_id)
        db.commit()
        rows = db.query(LibraryJob).filter_by(user_id=str(user.id), paper_id=paper_id).order_by(
            LibraryJob.created_at.desc(), LibraryJob.id).limit(50)
        return {"items": [{**service.record_dict(row),
                           **({"retry_graph": True} if service.guide_graph_retry_available(row, document) else {})}
                          for row in rows]}


@router.get("/jobs")
def list_library_jobs(active: bool = False, limit: int = Query(50, ge=1, le=200), user=Depends(get_verified_user)):
    """Library-wide task overview; research reports keep their own list."""
    with get_db() as db:
        service.recover_interrupted_jobs(db, str(user.id))
        db.commit()
        rows = db.query(LibraryJob, LibraryPaper.title).join(LibraryPaper, LibraryPaper.id == LibraryJob.paper_id).filter(
            LibraryJob.user_id == str(user.id), LibraryPaper.deleted_at.is_(None), LibraryJob.kind != "research")
        if active:
            rows = rows.filter(LibraryJob.status.in_(("queued", "running")))
        rows = rows.order_by(LibraryJob.updated_at.desc(), LibraryJob.id).limit(limit).all()
        return {"items": [{**{key: value for key, value in service.record_dict(job).items()
                              if key not in {"options", "lease_token", "idempotency_key"}},
                           "paper_title": title, "page_count": len((job.options or {}).get("page_indices") or []) or None}
                          for job, title in rows]}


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


@router.post("/jobs/{job_id}/retry")
async def retry_job(request: Request, job_id: str, background_tasks: BackgroundTasks,
                    user=Depends(get_verified_user)):
    def enqueue():
        with get_db() as db:
            job, created = service.retry_guide_job(db, str(user.id), job_id)
            db.commit()
            return service.record_dict(job), created

    result, created = await asyncio.to_thread(enqueue)
    if created:
        _schedule(background_tasks, request, user, result)
    return result


def _settings_response(db, user, paper_id=None, *, catalog):
    from open_webui.utils.library.groups import effective_translation
    from open_webui.utils.library.model_gateway import (
        TRANSLATION_PROMPT, default_library_model, guide_reasoning_levels, guide_reasoning_selection,
    )

    user_id = str(user.id)
    settings = service.settings_dict(db, user_id)
    default_model = default_library_model(catalog, "guide")
    model_id = settings.get("translation_model_id") or default_model
    saved = guide_reasoning_selection(catalog, settings, model_id)[1] if model_id else None
    options = {model_id: {"levels": levels, "default": guide_reasoning_selection(
                    catalog, settings, model_id, inherit_saved=False)[0]}
               for model_id, model in catalog.items() if (levels := guide_reasoning_levels(model, model_id))}
    settings.pop("guide_reasoning_model_id", None)
    settings.pop(WRITING_DICTIONARY_KEY, None)
    return {**settings, "default_translation_prompt": TRANSLATION_PROMPT,
            "default_guide_model_id": default_model, "guide_reasoning_effort": saved,
            "guide_reasoning_options": options,
            "group_translation": effective_translation(db, user_id, paper_id)["groups"]}


@router.get("/settings")
def get_settings(request: Request, paper_id: str | None = None, user=Depends(get_verified_user)):
    from open_webui.utils.library.model_gateway import library_model_catalog

    catalog = library_model_catalog(request, user)
    with get_db() as db:
        return _settings_response(db, user, paper_id, catalog=catalog)


@router.put("/settings")
async def put_settings(request: Request, form: SettingsUpdate, paper_id: str | None = None, user=Depends(get_verified_user)):
    from open_webui.utils.library.model_gateway import (
        default_library_model, guide_reasoning_selection, library_model_catalog,
    )

    catalog = await asyncio.to_thread(library_model_catalog, request, user)
    with get_db() as db:
        _begin_sqlite_write(db)
        if db.get_bind().dialect.name != "sqlite":
            db.query(User.id).filter_by(id=str(user.id)).with_for_update().one()
        if paper_id:
            service.require_paper(db, str(user.id), paper_id)
        was_visible = service.folder_visible(str(user.id), db)
        record = db.get(LibrarySetting, str(user.id))
        if record is None:
            record = LibrarySetting(user_id=str(user.id))
            db.add(record)
        changes = form.model_dump(exclude_unset=True)
        for name in ("enabled", "folder_visible", "translation_instructions", "glossary_tables_off", "personal_glossary"):
            if name in changes and changes[name] is None:
                changes.pop(name)
        previous = record.data or {}
        default_model = default_library_model(catalog, "guide")
        model_id = changes.get("translation_model_id", previous.get("translation_model_id")) or default_model
        if changes.get("guide_reasoning_effort") is not None:
            if not model_id:
                raise HTTPException(422, "Choose a model before choosing a reasoning effort")
            guide_reasoning_selection(catalog, previous, model_id, changes["guide_reasoning_effort"])
            changes["guide_reasoning_model_id"] = model_id
        elif model_id != (previous.get("translation_model_id") or default_model):
            changes["guide_reasoning_effort"] = None
        if "guide_reasoning_effort" in changes and changes["guide_reasoning_effort"] is None:
            changes["guide_reasoning_model_id"] = None
        record.data = {**previous, **changes}
        record.updated_at = int(time.time())
        if form.enabled is True:
            workspace.ensure_library_folder(db, str(user.id))
        db.commit()
        result = _settings_response(db, user, paper_id, catalog=catalog)
    if form.enabled is True:
        await workspace.prepare_folder(request, user, result["folder_id"])
    if result["folder_visible"] != was_visible:
        # Until set on its own, the folder follows the Library switch.
        await _apply_folder_quota(request, user, counted=result["folder_visible"])
    return result


async def _apply_folder_quota(request: Request, user, *, counted: bool, current: list | None = None) -> bool:
    """Leave the hidden Library folder out of the workspace quota (or count it again). False when the
    workspace is offline; the next storage reading retries."""
    from open_webui.routers.agent_files import _folder_workspace_scope, _proxy_json, _request_with

    try:
        scope = await asyncio.to_thread(_folder_workspace_scope, user, workspace.library_folder_id(str(user.id)))
        roots = [root for root in (current or []) if root != scope.root] + ([] if counted else [scope.root])
        query = _request_with(request, method="PUT", body=json.dumps({"roots": roots}).encode())
        await _proxy_json(query, user, "workspace/quota-exempt")
        return True
    except HTTPException as error:
        log.warning("Library folder quota not updated yet: %s", error.detail)
        return False


@router.post("/search")
def search_papers(form: SearchForm, user=Depends(get_verified_user)):
    with get_db() as db:
        user_id = str(user.id)
        options = form.model_dump()
        if form.paper_ids and not (form.folder_id or form.tag or form.tags or form.article_type or form.favorite is not None):
            from open_webui.utils.library.groups import processed_supplements_for_search

            papers = db.query(LibraryPaper).filter(LibraryPaper.user_id == user_id,
                LibraryPaper.id.in_(form.paper_ids), LibraryPaper.deleted_at.is_(None)).all()
            links = processed_supplements_for_search(db, user_id, papers)
            options["paper_ids"] = list(dict.fromkeys([*form.paper_ids, *links]))
            options["supplement_ids"] = links
            db.commit()
        return service.search(db, user_id, **options)


@router.get("/papers/{paper_id}/evidence/{block_id}")
def get_evidence(paper_id: str, block_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.graph_analysis import citation

    with get_db() as db:
        paper = service.require_paper(db, str(user.id), paper_id)
        document = service.require_document(db, paper)
        block = db.query(LibraryBlock).filter_by(id=block_id, user_id=str(user.id),
            document_id=document.id, parse_version=document.parse_version).first()
        if block is None:
            raise HTTPException(404, "Source passage not found")
        return citation({**service.block_dict(block, paper_id=paper_id), "title": paper.title})


@router.get("/papers/{paper_id}/graph")
async def get_paper_graph(paper_id: str, user=Depends(get_verified_user)):
    from open_webui.utils.library.graph_analysis import graph_evidence
    from starlette.concurrency import run_in_threadpool
    def _run():
        with get_db() as db:
            service.require_paper(db, str(user.id), paper_id)
            return graph_evidence(db, str(user.id), [paper_id])
    return await run_in_threadpool(_run)


class GraphScope(PaperFilters):
    paper_ids: list[str] = Field(default_factory=list)
    query: str | None = Field(None, max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=MAX_FILTER_TAGS)
    group_id: str | None = Field(None, max_length=200)
    author: str | None = Field(None, max_length=300)
    sharer: Annotated[str, Field(max_length=200)] | Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=200)] | None = None
    days: int | None = Field(None, ge=1, le=366)
    collection: Literal["shared", "output", "all"] = "shared"
    role: Literal["led", "participated"] | None = None
    include_semantic_index: bool = True


@router.post("/graph", response_class=JSONResponse)
async def analyze_graph(form: GraphScope, user=Depends(get_verified_user)):
    from open_webui.utils.library.graph_analysis import analyze
    from starlette.concurrency import run_in_threadpool
    def _run():
        with get_db() as db:
            result = analyze(db, str(user.id), **form.model_dump())
            if form.group_id:
                # Shares whose sharer finished processing are filled while reading.
                db.commit()
        # The graph already contains JSON values. Encode it once in the worker thread.
        return JSONResponse(result)
    return await run_in_threadpool(_run)


@router.post("/graph/index-status")
async def graph_index_status(form: GraphScope, user=Depends(get_verified_user)):
    from open_webui.utils.library.graph_analysis import index_status
    from starlette.concurrency import run_in_threadpool
    def _run():
        with get_db() as db:
            return index_status(db, str(user.id), **form.model_dump(exclude={"include_semantic_index"}))
    return await run_in_threadpool(_run)


from open_webui.routers.library_groups import router as _groups_router  # noqa: E402
from open_webui.routers.library_note_overview import router as _note_overview_router
from open_webui.routers.library_tex_tools import router as _tex_tools_router
from open_webui.routers.library_tex_collaboration import router as _tex_collaboration_router
from open_webui.routers.library_writing import router as _writing_router

router.include_router(_groups_router)
router.include_router(_note_overview_router)
router.include_router(_tex_tools_router)
router.include_router(_tex_collaboration_router)
router.include_router(_writing_router)

from open_webui.routers.library_metadata import router as _metadata_router  # noqa: E402

router.include_router(_metadata_router)
