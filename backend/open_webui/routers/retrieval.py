import logging
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_db, get_session
from open_webui.models.files import Files
from open_webui.retrieval.loaders.main import Loader
from open_webui.storage.provider import Storage
from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.misc import calculate_sha256_string


log = logging.getLogger(__name__)
router = APIRouter()


class WebConfig(BaseModel):
    ENABLE_WEB_SEARCH: Optional[bool] = None


class ConfigForm(BaseModel):
    RAG_TEMPLATE: Optional[str] = None
    MINERU_API_URL: Optional[str] = None
    MINERU_API_TIMEOUT: Optional[int] = None
    MINERU_PARAMS: Optional[dict] = None
    FILE_MAX_SIZE: Optional[int] = None
    FILE_MAX_COUNT: Optional[int] = None
    FILE_IMAGE_COMPRESSION_WIDTH: Optional[int] = None
    FILE_IMAGE_COMPRESSION_HEIGHT: Optional[int] = None
    ALLOWED_FILE_EXTENSIONS: Optional[list[str]] = None
    web: Optional[WebConfig] = None


def _config_payload(request: Request) -> dict:
    config = request.app.state.config
    return {
        "RAG_TEMPLATE": config.RAG_TEMPLATE,
        "MINERU_API_URL": config.MINERU_API_URL,
        "MINERU_API_TIMEOUT": int(config.MINERU_API_TIMEOUT),
        "MINERU_PARAMS": config.MINERU_PARAMS,
        "FILE_MAX_SIZE": config.FILE_MAX_SIZE,
        "FILE_MAX_COUNT": config.FILE_MAX_COUNT,
        "FILE_IMAGE_COMPRESSION_WIDTH": config.FILE_IMAGE_COMPRESSION_WIDTH,
        "FILE_IMAGE_COMPRESSION_HEIGHT": config.FILE_IMAGE_COMPRESSION_HEIGHT,
        "ALLOWED_FILE_EXTENSIONS": config.ALLOWED_FILE_EXTENSIONS,
        "web": {
            "ENABLE_WEB_SEARCH": config.ENABLE_WEB_SEARCH,
        },
    }


@router.get("/")
async def get_status(request: Request):
    return {"status": True}


@router.get("/config")
async def get_config(request: Request, user=Depends(get_admin_user)):
    return _config_payload(request)


@router.post("/config/update")
async def update_config(
    request: Request, form_data: ConfigForm, user=Depends(get_admin_user)
):
    config = request.app.state.config
    document_fields = (
        "RAG_TEMPLATE",
        "MINERU_API_URL",
        "MINERU_API_TIMEOUT",
        "MINERU_PARAMS",
        "FILE_MAX_SIZE",
        "FILE_MAX_COUNT",
        "FILE_IMAGE_COMPRESSION_WIDTH",
        "FILE_IMAGE_COMPRESSION_HEIGHT",
        "ALLOWED_FILE_EXTENSIONS",
    )
    for field in document_fields:
        value = getattr(form_data, field)
        if value is not None:
            setattr(config, field, value)

    if form_data.web is not None:
        for field in WebConfig.model_fields:
            value = getattr(form_data.web, field)
            if value is not None:
                setattr(config, field, value)

    return _config_payload(request)


class ProcessFileForm(BaseModel):
    file_id: str
    content: Optional[str] = None


@router.post("/process/file")
def process_file(
    request: Request,
    form_data: ProcessFileForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    file = (
        Files.get_file_by_id(form_data.file_id, db=db)
        if user.role == "admin"
        else Files.get_file_by_id_and_user_id(form_data.file_id, user.id, db=db)
    )
    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )

    last_progress = {"at": 0.0, "phase": None, "mineru_status": None}

    def update_progress(progress: dict):
        phase = progress.get("phase", "processing")
        mineru_status = progress.get("mineru_status")
        now = time.monotonic()
        if (
            phase == last_progress["phase"]
            and mineru_status == last_progress["mineru_status"]
            and now - last_progress["at"] < 1
        ):
            return
        last_progress.update(at=now, phase=phase, mineru_status=mineru_status)
        with get_db() as session:
            Files.update_file_data_by_id(
                file.id,
                {
                    "status": "processing",
                    "phase": phase,
                    "progress": progress.get("progress", 0),
                    "completed_pages": progress.get("completed_pages", 0),
                    "total_pages": progress.get("total_pages", 0),
                    "queued_ahead": progress.get("queued_ahead"),
                    "mineru_task_id": progress.get("mineru_task_id"),
                    "mineru_status": mineru_status,
                },
                db=session,
            )

    try:
        Files.update_file_data_by_id(
            file.id,
            {"status": "processing", "phase": "preparing", "progress": 0},
            db=db,
        )

        if form_data.content is not None:
            text_content = form_data.content.replace("<br/>", "\n")
        else:
            if not file.path:
                raise ValueError("File path is missing")
            loader = Loader(
                MINERU_API_URL=request.app.state.config.MINERU_API_URL,
                MINERU_API_TIMEOUT=request.app.state.config.MINERU_API_TIMEOUT,
                MINERU_PARAMS=request.app.state.config.MINERU_PARAMS,
                progress_callback=update_progress,
            )
            docs = loader.load(
                file.filename,
                file.meta.get("content_type", ""),
                Storage.get_file(file.path),
            )
            text_content = "\n\n".join(doc.page_content for doc in docs)

        from open_webui.utils.credit.usage import calculator

        estimated_tokens = max(1, len(calculator.get_encoder("gpt-4o").encode(text_content)))
        file_hash = calculate_sha256_string(text_content)
        Files.update_file_data_by_id(
            file.id,
            {
                "content": text_content,
                "estimated_tokens": estimated_tokens,
                "status": "completed",
                "phase": "completed",
                "progress": 100,
            },
            db=db,
        )
        Files.update_file_hash_by_id(file.id, file_hash, db=db)
        return {
            "status": True,
            "filename": file.filename,
            "content": text_content,
            "estimated_tokens": estimated_tokens,
        }
    except Exception as error:
        log.exception(error)
        with get_db() as session:
            Files.update_file_data_by_id(
                file.id,
                {"status": "failed", "phase": "failed", "error": str(error)},
                db=session,
            )
            Files.update_file_hash_by_id(file.id, None, db=session)
        raise HTTPException(status_code=400, detail=str(error))
