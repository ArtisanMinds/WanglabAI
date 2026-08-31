import json
import logging
import mimetypes
import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from open_webui.env import AGENT_WORKSPACE_QUOTA_BYTES
from open_webui.models.projects import ProjectModel, ProjectsTable
from open_webui.models.storage import StorageLedger, StorageQuotaExceeded
from open_webui.routers.terminals import proxy_terminal
from open_webui.utils.auth import get_verified_user
from open_webui.utils.agent_terminal import get_agent_terminal_connection
from open_webui.utils.agent_workspace import (
    AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY,
    general_workspace_path,
    project_workspace_path,
    workspace_key,
)

router = APIRouter()
log = logging.getLogger(__name__)

DEFAULT_UPLOAD_DIRECTORY = AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY
Projects = ProjectsTable()
_workspace_roots_ready: set[tuple[str, str]] = set()


def _agent_terminal_id(request: Request, user) -> str:
    return str(get_agent_terminal_connection(request, user)["id"])


def _relative_path(value: str, *, allow_root: bool = False) -> str:
    if allow_root and value == ".":
        return "."
    if not value or "\x00" in value or "\\" in value:
        raise HTTPException(status_code=400, detail="Invalid workspace path")
    path = PurePosixPath(value)
    parts = value.split("/")
    if path.is_absolute() or any(part in {"", ".", ".."} for part in parts):
        raise HTTPException(status_code=400, detail="Invalid workspace path")
    return str(path)


def _normalize_project_id(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    try:
        project_id = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    if project_id <= 0:
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    return project_id


@dataclass(frozen=True)
class WorkspaceScope:
    user_id: str
    project_id: int | None
    project: ProjectModel | None
    root: str

    @property
    def metered(self) -> bool:
        return self.project_id is not None

    @property
    def storage_id(self) -> str:
        base = workspace_key(self.user_id)
        return base if self.project_id is None else f"{base}:project:{self.project_id}"

    def terminal_path(self, path: str) -> str:
        return self.root if path == "." else f"{self.root}/{path}"

    def relative_path(self, value: object) -> str:
        path = str(value or "")
        if path == self.root:
            return "."
        prefix = f"{self.root}/"
        if path.startswith(prefix):
            return _relative_path(path[len(prefix) :], allow_root=True)
        raise HTTPException(
            status_code=502, detail="Invalid Wanglab Harness workspace response"
        )


def _workspace_scope(user, project_id: object, project=None) -> WorkspaceScope:
    project_id = _normalize_project_id(project_id)
    user_id = str(user.id)
    if project_id is not None and project is None:
        project = Projects.get_project_by_id(project_id, user_id)
        if project is None:
            raise HTTPException(status_code=404, detail="WanglabAI project not found")
    root = (
        project_workspace_path(project_id)
        if project_id is not None
        else general_workspace_path(user_id)
    )
    return WorkspaceScope(user_id, project_id, project, root)


def _request_with(
    request: Request,
    *,
    method: str | None = None,
    query: dict[str, object] | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Request:
    scope = dict(request.scope)
    if method is not None:
        scope["method"] = method.upper()
    scope["query_string"] = urlencode(
        {key: value for key, value in (query or {}).items() if value is not None}
    ).encode("utf-8")

    # A method override to GET/HEAD creates a new internal request.  Reusing
    # the caller's receive channel in that case can deadlock after middleware
    # has already consumed a POST body (for example, warmup called with `{}`).
    # Multipart uploads do not override the method and still stream through
    # the original channel.
    if body is None and method is not None and method.upper() in {"GET", "HEAD"}:
        body = b""

    if headers:
        replacements = {key.lower().encode("latin-1") for key in headers}
        scope["headers"] = [
            (key, value)
            for key, value in scope.get("headers", [])
            if key.lower() not in replacements
        ] + [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in headers.items()
        ]

    if body is None:
        return Request(scope, receive=request.receive)

    headers = [
        (key, value)
        for key, value in scope.get("headers", [])
        if key.lower() not in {b"content-length", b"content-type"}
    ]
    if body:
        headers.extend(
            [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ]
        )
    scope["headers"] = headers
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive=receive)


async def _json_body(request: Request) -> dict:
    try:
        payload = await request.json()
    except (TypeError, ValueError):
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    return payload


async def _proxy(request: Request, user, terminal_path: str):
    return await proxy_terminal(
        _agent_terminal_id(request, user),
        terminal_path,
        request,
        user,
    )


async def _response_body(response: Response) -> bytes:
    try:
        body = getattr(response, "body", None)
        if body is not None:
            return bytes(body)

        chunks = []
        async for chunk in response.body_iterator:
            chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
        return b"".join(chunks)
    finally:
        background = getattr(response, "background", None)
        if background is not None:
            response.background = None
            await background()


async def _proxy_json(request: Request, user, terminal_path: str) -> tuple[dict, int]:
    response = await _proxy(request, user, terminal_path)
    body = await _response_body(response)
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        payload = None

    if response.status_code >= 400:
        if not isinstance(payload, dict):
            payload = {"detail": body.decode("utf-8", errors="replace")[:1000]}
        raise HTTPException(
            status_code=response.status_code,
            detail=payload.get("detail")
            or payload.get("error")
            or "Wanglab Harness request failed",
        )
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="Invalid Wanglab Harness response")
    return payload, response.status_code


def _entry(directory: str, item: dict) -> dict:
    name = str(item.get("name") or "")
    path = name if directory == "." else f"{directory}/{name}"
    entry_type = "directory" if item.get("type") == "directory" else "workspace_file"
    return {
        "type": entry_type,
        "path": path,
        "name": name,
        "size": None if entry_type == "directory" else int(item.get("size") or 0),
        "content_type": (
            None if entry_type == "directory" else mimetypes.guess_type(name)[0]
        ),
        "status": "ready",
        "modified": item.get("modified"),
    }


def _quota_bytes(project: ProjectModel | None) -> int:
    configured = (
        int(project.quota_bytes)
        if project is not None
        else int(AGENT_WORKSPACE_QUOTA_BYTES)
    )
    return max(1, min(configured, int(AGENT_WORKSPACE_QUOTA_BYTES)))


def _observe_entries(scope: WorkspaceScope, entries: list[dict]) -> None:
    if not scope.metered:
        return
    for item in entries:
        if item.get("type") == "workspace_file":
            StorageLedger.observe_file(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=str(item.get("path") or ""),
                size_bytes=int(item.get("size") or 0),
                content_type=item.get("content_type"),
                metadata={"source": "terminal.listing"},
                quota_bytes=_quota_bytes(scope.project),
            )


async def _ensure_workspace_root(
    request: Request,
    user,
    scope: WorkspaceScope,
    *,
    session_id: str | None = None,
) -> None:
    cache_key = (scope.user_id, scope.root)
    if cache_key in _workspace_roots_ready:
        return
    create = _request_with(
        request,
        method="POST",
        body=json.dumps({"path": scope.root}).encode("utf-8"),
        headers={"X-Session-Id": session_id} if session_id else None,
    )
    await _proxy_json(create, user, "files/mkdir")
    _workspace_roots_ready.add(cache_key)


async def _list(request: Request, user, directory: str, scope: WorkspaceScope) -> dict:
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        query={"directory": scope.terminal_path(directory)},
    )
    payload, _ = await _proxy_json(proxied, user, "files/list")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise HTTPException(
            status_code=502, detail="Invalid Wanglab Harness directory response"
        )
    projected = [
        _entry(directory, item)
        for item in entries
        if isinstance(item, dict) and item.get("name") != ".wangh-trash"
    ]
    _observe_entries(scope, projected)
    return {"path": directory, "entries": projected}


@router.post("/upload")
async def upload_workspace_file(
    request: Request,
    directory: str = Query(
        default=DEFAULT_UPLOAD_DIRECTORY, min_length=1, max_length=4096
    ),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    return await upload_to_workspace(request, user, directory, scope)


async def upload_to_workspace(
    request: Request,
    user,
    directory: str,
    scope: WorkspaceScope,
    *,
    session_id: str | None = None,
) -> dict:
    """Stream one multipart file into an already-authorized workspace scope."""
    directory = _relative_path(directory, allow_root=True)
    if session_id:
        await _ensure_workspace_root(request, user, scope, session_id=session_id)
    else:
        await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        query={"directory": scope.terminal_path(directory)},
        headers={"X-Session-Id": session_id} if session_id else None,
    )
    payload, _ = await _proxy_json(proxied, user, "files/upload")
    path = scope.relative_path(payload.get("path"))
    size = int(payload.get("size") or 0)
    entry = {
        "type": "workspace_file",
        "path": path,
        "name": PurePosixPath(path).name,
        "size": size,
        "content_type": mimetypes.guess_type(path)[0],
        "status": "ready",
        "metered": scope.metered,
    }
    if not scope.metered:
        return entry
    try:
        StorageLedger.record_file(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=path,
            size_bytes=size,
            content_type=mimetypes.guess_type(path)[0],
            metadata={"source": "web.upload"},
            quota_bytes=_quota_bytes(scope.project),
        )
    except StorageQuotaExceeded as error:
        try:
            cleanup_request = _request_with(
                request,
                query={"path": scope.terminal_path(path)},
            )
            await _proxy_json(cleanup_request, user, "files/delete")
        except HTTPException:
            log.error(
                "Failed to remove over-quota upload %s after ledger rejection",
                path,
                exc_info=True,
            )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "message": "Wanglab workspace quota exceeded",
                "used_bytes": error.used_bytes,
                "quota_bytes": error.quota_bytes,
            },
        ) from error
    return entry


@router.get("/list")
async def list_workspace_files(
    request: Request,
    path: str = Query(default=".", min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    return await _list(request, user, _relative_path(path, allow_root=True), scope)


@router.get("/stat")
async def stat_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    path = _relative_path(path)
    parsed = PurePosixPath(path)
    listing = await _list(request, user, str(parsed.parent), scope)
    entry = next(
        (item for item in listing["entries"] if item["name"] == parsed.name), None
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Workspace path not found")
    return entry


@router.get("/read")
async def read_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    start_line: int | None = Query(default=None, ge=1),
    end_line: int | None = Query(default=None, ge=1),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    path = _relative_path(path)
    proxied = _request_with(
        request,
        query={
            "path": scope.terminal_path(path),
            "start_line": start_line,
            "end_line": end_line,
        },
    )
    payload, _ = await _proxy_json(proxied, user, "files/read")
    payload["path"] = scope.relative_path(payload.get("path"))
    return payload


@router.get("/download")
async def download_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    path = _relative_path(path)
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        query={"path": scope.terminal_path(path)},
    )
    return await _proxy(proxied, user, "files/view")


@router.post("/mkdir")
async def create_workspace_directory(
    request: Request,
    user=Depends(get_verified_user),
):
    payload = await _json_body(request)
    scope = _workspace_scope(user, payload.get("project_id"))
    path = _relative_path(str(payload.get("path") or ""))
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        body=json.dumps({"path": scope.terminal_path(path)}).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/mkdir")
    normalized_result_path = scope.relative_path(result.get("path"))
    if scope.metered:
        StorageLedger.record_file(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=normalized_result_path,
            size_bytes=0,
            object_type="directory",
            metadata={"source": "web.mkdir"},
            quota_bytes=_quota_bytes(scope.project),
        )
    return {
        "type": "directory",
        "path": normalized_result_path,
        "name": PurePosixPath(path).name,
        "size": None,
        "content_type": None,
        "status": "ready",
        "metered": scope.metered,
    }


@router.post("/move")
async def move_workspace_entry(
    request: Request,
    user=Depends(get_verified_user),
):
    payload = await _json_body(request)
    scope = _workspace_scope(user, payload.get("project_id"))
    source = _relative_path(str(payload.get("source") or ""))
    destination = _relative_path(str(payload.get("destination") or ""))
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        body=json.dumps(
            {
                "source": scope.terminal_path(source),
                "destination": scope.terminal_path(destination),
            }
        ).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/move")
    normalized_source = scope.relative_path(result.get("source"))
    normalized_destination = scope.relative_path(result.get("destination"))
    if scope.metered:
        StorageLedger.move_prefix(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            source=normalized_source,
            destination=normalized_destination,
        )
    return {
        "source": normalized_source,
        "destination": normalized_destination,
        "metered": scope.metered,
    }


@router.delete("/delete")
async def delete_workspace_entry(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    purge: bool = Query(default=False),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    path = _relative_path(path)
    await _ensure_workspace_root(request, user, scope)
    trash_id = uuid.uuid4().hex
    if purge:
        trash_ids = (
            StorageLedger.deleted_trash_ids(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=path,
            )
            if scope.metered
            else []
        )
        if trash_ids:
            proxied = _request_with(
                request,
                method="POST",
                body=json.dumps({"trash_ids": trash_ids}).encode("utf-8"),
            )
            await _proxy_json(proxied, user, "files/trash/purge")
            count = StorageLedger.purge_prefix(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=path,
            )
            return {
                "status": True,
                "path": path,
                "storage_status": "purged",
                "purged": count,
            }
        proxied = _request_with(
            request,
            query={"path": scope.terminal_path(path)},
        )
        payload, _ = await _proxy_json(proxied, user, "files/delete")
        normalized_path = scope.relative_path(payload.get("path"))
        is_directory = payload.get("type") in {"directory", "folder"}
        if scope.metered:
            if is_directory:
                StorageLedger.purge_prefix(
                    user_id=scope.user_id,
                    workspace_id=scope.storage_id,
                    path=normalized_path,
                )
            else:
                StorageLedger.purge_path(
                    user_id=scope.user_id,
                    workspace_id=scope.storage_id,
                    path=normalized_path,
                )
        return {
            "status": True,
            "path": normalized_path,
            "type": payload.get("type"),
            "storage_status": "purged",
            "metered": scope.metered,
        }

    proxied = _request_with(
        request,
        method="POST",
        body=json.dumps(
            {
                "path": scope.terminal_path(path),
                "trash_id": trash_id,
            }
        ).encode("utf-8"),
    )
    payload, _ = await _proxy_json(proxied, user, "files/trash")
    normalized_path = scope.relative_path(payload.get("path"))
    if not scope.metered:
        return {
            "status": True,
            "path": normalized_path,
            "type": payload.get("type"),
            "storage_status": "deleted",
            "trash_id": trash_id,
            "metered": False,
        }
    try:
        is_directory = payload.get("type") in {"directory", "folder"}
        trash_metadata = {"trash_id": trash_id, "trash_root_path": normalized_path}
        if is_directory:
            StorageLedger.mark_deleted_prefix(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=normalized_path,
                metadata=trash_metadata,
            )
        else:
            StorageLedger.mark_deleted(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=normalized_path,
                metadata=trash_metadata,
            )
    except Exception as error:
        # Keep the database and filesystem lifecycle aligned. If the ledger
        # cannot commit `deleted`, restore the physical entry before failing.
        try:
            restore = _request_with(
                request,
                method="POST",
                body=json.dumps({"trash_id": trash_id}).encode("utf-8"),
            )
            await _proxy_json(restore, user, "files/trash/restore")
        except Exception:
            log.critical(
                "Could not restore workspace entry %s after ledger failure",
                normalized_path,
                exc_info=True,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab workspace recycle bin is unavailable",
        ) from error
    return {
        "status": True,
        "path": normalized_path,
        "type": payload.get("type"),
        "storage_status": "deleted",
        "trash_id": trash_id,
        "metered": True,
    }


@router.get("/quota")
async def get_workspace_quota(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    if not scope.metered:
        return {
            "user_id": scope.user_id,
            "workspace_id": scope.storage_id,
            "quota_bytes": 0,
            "used_bytes": 0,
            "available_bytes": 0,
            "deleted_bytes": 0,
            "object_count": 0,
            "hard_limit": False,
            "metered": False,
            "quota_scope": "general",
        }
    await _list(request, user, ".", scope)
    quota = StorageLedger.quota_status(
        user_id=scope.user_id,
        workspace_id=scope.storage_id,
        quota_bytes=_quota_bytes(scope.project),
    )
    return quota.model_dump() | {"metered": True, "quota_scope": "project"}


@router.post("/purge-deleted")
async def purge_deleted_workspace_entries(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    scope = _workspace_scope(user, project_id)
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(request, method="POST", body=b"{}")
    physical, _ = await _proxy_json(proxied, user, "files/trash/purge")
    count = (
        StorageLedger.purge_deleted(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
        )
        if scope.metered
        else 0
    )
    return {
        "status": True,
        "purged": count,
        "physical_entries": int(physical.get("purged") or 0),
    }
