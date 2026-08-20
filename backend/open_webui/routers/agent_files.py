import json
import logging
import mimetypes
import uuid
from pathlib import PurePosixPath
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from open_webui.env import AGENT_DEFAULT_TERMINAL_ID, AGENT_WORKSPACE_QUOTA_BYTES
from open_webui.models.groups import Groups
from open_webui.models.projects import ProjectModel, ProjectsTable
from open_webui.models.storage import StorageLedger, StorageQuotaExceeded
from open_webui.routers.terminals import proxy_terminal
from open_webui.utils.access_control import has_connection_access
from open_webui.utils.auth import get_verified_user
from open_webui.utils.agent_workspace import workspace_key

router = APIRouter()
log = logging.getLogger(__name__)

WORKSPACE_ROOT = "/home/user/workspace"
# Native DSH attachments are kept in one product-owned directory. The caller
# never has to choose a workspace path; the directory is still inside the
# user's isolated Terminal workspace and participates in the same quota ledger.
DEFAULT_UPLOAD_DIRECTORY = ".attachments"
PROJECTS_DIRECTORY = ".projects"
Projects = ProjectsTable()


def get_agent_terminal_connection(request: Request, user) -> dict:
    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    accessible = [
        connection
        for connection in connections
        if connection.get("enabled", True)
        and isinstance(connection.get("config"), dict)
        and connection["config"].get("agent_policy_enabled")
        and has_connection_access(user, connection, group_ids)
    ]
    selected = next(
        (
            connection
            for connection in accessible
            if AGENT_DEFAULT_TERMINAL_ID
            and connection.get("id") == AGENT_DEFAULT_TERMINAL_ID
        ),
        None,
    ) or next(iter(accessible), None)
    if not selected or not selected.get("id"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab Harness workspace is unavailable",
        )
    return selected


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


def _normalize_project_id(project_id: int | None) -> int | None:
    if project_id is None:
        return None
    if not isinstance(project_id, (int, str)):
        if getattr(project_id, "default", object()) is None:
            return None
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    try:
        normalized = int(project_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    if normalized <= 0:
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    return normalized


def _project_for_user(project_id: int | None, user):
    """Resolve a project through the owner query before touching Terminal."""
    # Direct unit callers invoke endpoint functions without FastAPI dependency
    # injection, so an omitted ``Query`` default can arrive as the Query
    # sentinel itself. Treat only that exact unset value as ``None``; actual
    # ids still go through the ownership check below.
    project_id = _normalize_project_id(project_id)
    if project_id is None:
        return None
    try:
        normalized = int(project_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    project = Projects.get_project_by_id(normalized, str(user.id))
    if project is None:
        # Do not reveal whether another tenant owns this id.
        raise HTTPException(status_code=404, detail="WanglabAI project not found")
    return project


def _project_prefix(project_id: int | None) -> str:
    project_id = _normalize_project_id(project_id)
    return f"{PROJECTS_DIRECTORY}/{project_id}" if project_id is not None else ""


def _project_root(project_id: int | None) -> str:
    prefix = _project_prefix(project_id)
    return f"{WORKSPACE_ROOT}/{prefix}" if prefix else WORKSPACE_ROOT


def _terminal_path(path: str, project_id: int | None = None) -> str:
    root = _project_root(project_id)
    return root if path == "." else f"{root}/{path}"


def _workspace_path(path: object, project_id: int | None = None) -> str:
    value = str(path or "")
    root = _project_root(project_id)
    if value == root:
        return "."
    prefix = f"{root}/"
    if value.startswith(prefix):
        return value[len(prefix) :]
    # Terminal may return a project-relative path in compatibility mode. Keep
    # it relative to the already validated project root.
    if project_id is not None and not value.startswith("/"):
        return _relative_path(value, allow_root=True)
    if not value.startswith("/"):
        return _relative_path(value, allow_root=True)
    raise HTTPException(
        status_code=502, detail="Invalid Wanglab Harness workspace response"
    )


def _request_with(
    request: Request,
    *,
    method: str | None = None,
    query: dict[str, object] | None = None,
    body: bytes | None = None,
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


def _storage_workspace_id(user, project_id: int | None = None) -> str:
    base = workspace_key(str(user.id))
    project_id = _normalize_project_id(project_id)
    return base if project_id is None else f"{base}:project:{project_id}"


def _quota_bytes(project: ProjectModel | None) -> int:
    configured = int(project.quota_bytes) if project is not None else int(AGENT_WORKSPACE_QUOTA_BYTES)
    return max(1, min(configured, int(AGENT_WORKSPACE_QUOTA_BYTES)))


def _observe_entries(user, entries: list[dict], project_id: int | None = None, project=None) -> None:
    """Project terminal listing results into the WangH storage ledger.

    Terminal tools can create durable files without passing through the upload
    endpoint. Listing is the first reliable control-plane observation point;
    failures are deliberately best effort so a temporary database outage does
    not make an otherwise readable workspace disappear from the UI.
    """
    workspace_id = _storage_workspace_id(user, project_id)
    quota_bytes = _quota_bytes(project)
    for item in entries:
        if item.get("type") != "workspace_file":
            continue
        try:
            StorageLedger.observe_file(
                user_id=str(user.id),
                workspace_id=workspace_id,
                path=str(item.get("path") or ""),
                size_bytes=int(item.get("size") or 0),
                content_type=item.get("content_type"),
                metadata={"source": "terminal.listing"},
                quota_bytes=quota_bytes,
            )
        except Exception:
            log.warning(
                "Could not project workspace file %s into the storage ledger",
                item.get("path"),
                exc_info=True,
            )


async def _ensure_project_root(request: Request, user, project_id: int | None) -> None:
    if project_id is None:
        return
    # Project roots are private subdirectories inside the user's Terminal
    # workspace. Probe first so normal refreshes do not turn an existing root
    # into a noisy mkdir error; mkdir is only needed for a new project.
    probe = _request_with(request, query={"directory": _project_root(project_id)})
    try:
        await _proxy_json(probe, user, "files/list")
        return
    except HTTPException as error:
        if error.status_code != status.HTTP_404_NOT_FOUND:
            raise
    create = _request_with(
        request,
        method="POST",
        body=json.dumps({"path": _project_root(project_id)}).encode("utf-8"),
    )
    try:
        await _proxy_json(create, user, "files/mkdir")
    except HTTPException as error:
        # A concurrent first request may create the root between the probe and
        # mkdir. Re-probe before surfacing a genuine permission/terminal error.
        if error.status_code not in {status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT}:
            raise
        verify = _request_with(request, query={"directory": _project_root(project_id)})
        await _proxy_json(verify, user, "files/list")


async def _list(request: Request, user, directory: str, project_id: int | None = None, project=None) -> dict:
    await _ensure_project_root(request, user, project_id)
    proxied = _request_with(
        request,
        query={"directory": _terminal_path(directory, project_id)},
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
    _observe_entries(user, projected, project_id, project)
    return {
        "path": directory,
        "entries": projected,
    }


async def get_workspace_status(request: Request, user, project_id: int | None = None, project=None) -> dict:
    # This helper is also called by POST /runtime/warmup. The Terminal gateway
    # exposes workspace/status as GET, so do not leak the caller's method into
    # the internal proxy request.
    if project_id is not None:
        project = project or _project_for_user(project_id, user)
        await _ensure_project_root(request, user, project_id)
        # Project quotas are ledger-scoped; a Terminal status probe measures
        # the whole user container and must not be mixed into another project.
        listing = await _list(request, user, ".", project_id, project)
        observed_bytes = sum(int(item.get("size") or 0) for item in listing["entries"])
        quota = StorageLedger.quota_status(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
            quota_bytes=_quota_bytes(project),
        )
        return {
            "project_id": int(project_id),
            "used_bytes": max(observed_bytes, quota.used_bytes),
            "quota_bytes": quota.quota_bytes,
            "available_bytes": quota.available_bytes,
            "hard_quota": quota.hard_limit,
            "ledger_used_bytes": quota.used_bytes,
            "ledger_deleted_bytes": quota.deleted_bytes,
            "ledger_object_count": quota.object_count,
        }

    proxied = _request_with(request, method="GET")
    payload, _ = await _proxy_json(proxied, user, "workspace/status")
    # Reconcile direct DSH/Terminal writes against the durable ledger. The
    # gateway's filesystem measurement remains visible for diagnostics, while
    # quota consumers get the conservative ledger aggregate.
    try:
        quota = StorageLedger.reconcile_external_usage(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user),
            observed_bytes=int(payload.get("used_bytes") or 0),
            quota_bytes=int(payload.get("quota_bytes") or 0) or None,
        )
        payload["ledger_used_bytes"] = quota.used_bytes
        payload["ledger_quota_bytes"] = quota.quota_bytes
        payload["ledger_available_bytes"] = quota.available_bytes
        payload["ledger_deleted_bytes"] = quota.deleted_bytes
        payload["ledger_object_count"] = quota.object_count
        payload["used_bytes"] = max(
            int(payload.get("used_bytes") or 0), quota.used_bytes
        )
        payload["available_bytes"] = max(
            0,
            int(payload.get("quota_bytes") or quota.quota_bytes)
            - int(payload["used_bytes"]),
        )
    except Exception:
        log.warning("Could not reconcile workspace storage ledger", exc_info=True)
    return payload


@router.post("/upload")
async def upload_workspace_file(
    request: Request,
    directory: str = Query(default=DEFAULT_UPLOAD_DIRECTORY, min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    project = _project_for_user(project_id, user)
    directory = _relative_path(directory, allow_root=True)
    await _ensure_project_root(request, user, project_id)
    # Keep the multipart stream intact. The Harness gateway anchors this
    # relative directory to its own workspace and performs the durable write.
    proxied = _request_with(request, query={"directory": _terminal_path(directory, project_id)})
    payload, _ = await _proxy_json(proxied, user, "files/upload")
    path = _workspace_path(payload.get("path"), project_id)
    size = int(payload.get("size") or 0)
    try:
        StorageLedger.record_file(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
            path=path,
            size_bytes=size,
            content_type=mimetypes.guess_type(path)[0],
            metadata={"source": "web.upload"},
            quota_bytes=_quota_bytes(project),
        )
    except StorageQuotaExceeded as error:
        # The gateway has already committed the file. Remove it before
        # returning 413 so a failed ledger reservation cannot leak bytes.
        try:
            cleanup_request = _request_with(
                request,
                query={"path": _terminal_path(path, project_id)},
            )
            await _proxy_json(cleanup_request, user, "files/delete")
        except Exception:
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
    except Exception:
        # A migration/DB outage must be observable, but should not discard a
        # file that DSH has durably accepted. The next listing/status call will
        # reconcile it.
        log.warning("Could not record uploaded file in storage ledger", exc_info=True)
    return {
        "type": "workspace_file",
        "path": path,
        "name": PurePosixPath(path).name,
        "size": size,
        "content_type": mimetypes.guess_type(path)[0],
        "status": "ready",
    }


@router.get("/list")
async def list_workspace_files(
    request: Request,
    path: str = Query(default=".", min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    project = _project_for_user(project_id, user)
    return await _list(request, user, _relative_path(path, allow_root=True), project_id, project)


@router.get("/stat")
async def stat_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    project = _project_for_user(project_id, user)
    path = _relative_path(path)
    parsed = PurePosixPath(path)
    parent = str(parsed.parent)
    listing = await _list(request, user, parent, project_id, project)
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
    project_id = _normalize_project_id(project_id)
    project = _project_for_user(project_id, user)
    path = _relative_path(path)
    proxied = _request_with(
        request,
        query={
            "path": _terminal_path(path, project_id),
            "start_line": start_line,
            "end_line": end_line,
        },
    )
    payload, _ = await _proxy_json(proxied, user, "files/read")
    payload["path"] = _workspace_path(payload.get("path"), project_id)
    return payload


@router.get("/download")
async def download_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    _project_for_user(project_id, user)
    path = _relative_path(path)
    await _ensure_project_root(request, user, project_id)
    proxied = _request_with(request, query={"path": _terminal_path(path, project_id)})
    return await _proxy(proxied, user, "files/view")


@router.post("/mkdir")
async def create_workspace_directory(
    request: Request,
    user=Depends(get_verified_user),
):
    try:
        payload = await request.json()
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid request body")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    project_id = _normalize_project_id(payload.get("project_id"))
    project = _project_for_user(project_id, user)
    path = _relative_path(str(payload.get("path") or ""))
    await _ensure_project_root(request, user, project_id)
    proxied = _request_with(
        request,
        body=json.dumps({"path": _terminal_path(path, project_id)}).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/mkdir")
    normalized_result_path = _workspace_path(result.get("path"), project_id)
    try:
        StorageLedger.record_file(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
            path=normalized_result_path,
            size_bytes=0,
            object_type="directory",
            metadata={"source": "web.mkdir"},
            quota_bytes=_quota_bytes(project),
        )
    except Exception:
        log.warning("Could not record workspace directory", exc_info=True)
    return {
        "type": "directory",
        "path": normalized_result_path,
        "name": PurePosixPath(path).name,
        "size": None,
        "content_type": None,
        "status": "ready",
    }


@router.post("/move")
async def move_workspace_entry(
    request: Request,
    user=Depends(get_verified_user),
):
    try:
        payload = await request.json()
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid request body")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    project_id = _normalize_project_id(payload.get("project_id"))
    _project_for_user(project_id, user)
    source = _relative_path(str(payload.get("source") or ""))
    destination = _relative_path(str(payload.get("destination") or ""))
    await _ensure_project_root(request, user, project_id)
    proxied = _request_with(
        request,
        body=json.dumps(
            {
                "source": _terminal_path(source, project_id),
                "destination": _terminal_path(destination, project_id),
            }
        ).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/move")
    normalized_source = _workspace_path(result.get("source"), project_id)
    normalized_destination = _workspace_path(result.get("destination"), project_id)
    try:
        StorageLedger.move_prefix(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
            source=normalized_source,
            destination=normalized_destination,
        )
    except Exception:
        log.warning("Could not move workspace storage ledger entry", exc_info=True)
    return {
        "source": normalized_source,
        "destination": normalized_destination,
    }


@router.delete("/delete")
async def delete_workspace_entry(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    purge: bool = Query(default=False),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    _project_for_user(project_id, user)
    path = _relative_path(path)
    await _ensure_project_root(request, user, project_id)
    workspace_id = _storage_workspace_id(user, project_id)
    trash_id = uuid.uuid4().hex
    if purge:
        trash_ids = StorageLedger.deleted_trash_ids(
            user_id=str(user.id),
            workspace_id=workspace_id,
            path=path,
        )
        if trash_ids:
            proxied = _request_with(
                request,
                method="POST",
                body=json.dumps({"trash_ids": trash_ids}).encode("utf-8"),
            )
            await _proxy_json(proxied, user, "files/trash/purge")
            count = StorageLedger.purge_prefix(
                user_id=str(user.id),
                workspace_id=workspace_id,
                path=path,
            )
            return {
                "status": True,
                "path": path,
                "storage_status": "purged",
                "purged": count,
            }
        proxied = _request_with(request, query={"path": _terminal_path(path, project_id)})
        payload, _ = await _proxy_json(proxied, user, "files/delete")
        normalized_path = _workspace_path(payload.get("path"), project_id)
        is_directory = payload.get("type") in {"directory", "folder"}
        if is_directory:
            StorageLedger.purge_prefix(
                user_id=str(user.id), workspace_id=workspace_id, path=normalized_path
            )
        else:
            StorageLedger.purge_path(
                user_id=str(user.id), workspace_id=workspace_id, path=normalized_path
            )
        return {
            "status": True,
            "path": normalized_path,
            "type": payload.get("type"),
            "storage_status": "purged",
        }

    proxied = _request_with(
        request,
        method="POST",
        body=json.dumps(
            {"path": _terminal_path(path, project_id), "trash_id": trash_id}
        ).encode("utf-8"),
    )
    payload, _ = await _proxy_json(proxied, user, "files/trash")
    normalized_path = _workspace_path(payload.get("path"), project_id)
    try:
        is_directory = payload.get("type") in {"directory", "folder"}
        trash_metadata = {"trash_id": trash_id, "trash_root_path": normalized_path}
        if is_directory:
            StorageLedger.mark_deleted_prefix(
                user_id=str(user.id),
                workspace_id=workspace_id,
                path=normalized_path,
                metadata=trash_metadata,
            )
        else:
            StorageLedger.mark_deleted(
                user_id=str(user.id),
                workspace_id=workspace_id,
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
    }


@router.get("/quota")
async def get_workspace_quota(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    project_id = _normalize_project_id(project_id)
    project = _project_for_user(project_id, user)
    """Return quota after observing writes made directly by DSH/Terminal.

    Uploads reserve bytes through ``StorageLedger`` synchronously, but DSH's
    native ``write``/``bash`` tools can create files without crossing this
    router. A status probe is therefore the control-plane reconciliation
    point. Keep the ledger response available during a transient terminal
    outage; the next successful probe will converge the aggregate.
    """
    try:
        if project_id is None:
            await get_workspace_status(request, user)
        else:
            await get_workspace_status(request, user, project_id, project)
    except Exception:
        log.warning(
            "Could not reconcile terminal workspace before reading quota",
            exc_info=True,
        )
    try:
        return StorageLedger.quota_status(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
            **({"quota_bytes": _quota_bytes(project)} if project_id is not None else {}),
        ).model_dump()
    except Exception as error:
        log.warning("Could not read workspace quota ledger", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab workspace quota is unavailable",
        ) from error


@router.post("/purge-deleted")
async def purge_deleted_workspace_entries(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
):
    """Physically empty the private trash before releasing ledger quota."""
    try:
        project_id = _normalize_project_id(project_id)
        _project_for_user(project_id, user)
        await _ensure_project_root(request, user, project_id)
        proxied = _request_with(
            request,
            method="POST",
            body=b"{}",
        )
        physical, _ = await _proxy_json(proxied, user, "files/trash/purge")
        count = StorageLedger.purge_deleted(
            user_id=str(user.id),
            workspace_id=_storage_workspace_id(user, project_id),
        )
    except Exception as error:
        log.warning("Could not purge workspace ledger entries", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab workspace recycle bin is unavailable",
        ) from error
    return {
        "status": True,
        "purged": count,
        "physical_entries": int(physical.get("purged") or 0),
    }
