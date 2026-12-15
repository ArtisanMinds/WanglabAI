import asyncio
import hashlib
import inspect
import json
import logging
import posixpath
import time
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from pathlib import PurePosixPath
from typing import Any, AsyncIterator, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from open_webui.env import (
    AGENT_MAX_CONCURRENT_RUNS_PER_USER,
    AGENT_RUNTIME_LEASE_MS,
    AGENT_RUNTIME_MAX_ATTEMPTS,
)
from open_webui.models.agents import ACTIVE_RUN_STATUSES, AgentLeaseLost, Agents, _assert_run_lease
from open_webui.models.users import Users
from open_webui.utils.agent_runtime import (
    attach_run_metadata,
    load_agent_run_payload,
    finish_agent_run,
    verify_internal_runtime_token,
)
from open_webui.utils.auth import create_token
from open_webui.utils.harness_runtime import (
    cleanup_harness_run_relay_resources,
    connection_for_run,
)
from open_webui.utils.agent_terminal import (
    ensure_agent_runtime,
    mint_executor_route_token,
)
from open_webui.utils.agent_workspace import AGENT_WORKSPACE_ROOT, translate_moved_path, workspace_move_entries
from open_webui.env import AGENT_TERMINAL_POLICY_ID
from open_webui.utils.tools import get_tools
from open_webui.utils.dsh_file_attachments import (
    committed_attachment_path,
    lookup_owned_native_attachment_refs,
    native_file_reference,
)
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES

router = APIRouter()
log = logging.getLogger(__name__)
_tool_execution_lock_guard = asyncio.Lock()
_tool_execution_locks: dict[tuple[str, str], tuple[asyncio.Lock, int]] = {}


class ClaimForm(BaseModel):
    worker_id: str = Field(min_length=1, max_length=200)
    lease_ms: int = Field(default=AGENT_RUNTIME_LEASE_MS, ge=5_000, le=600_000)


class HeartbeatForm(ClaimForm):
    lease_generation: int = Field(ge=1)


class RecoverForm(BaseModel):
    cursor: Optional[str] = Field(default=None, max_length=100)
    limit: int = Field(default=200, ge=1, le=1000)


class ToolExecuteForm(BaseModel):
    """Run-scoped capability passed from the DSH tool adapter.

    The body is deliberately scoped to an existing AgentRun.  Tool ids are
    never accepted as authority by themselves: the endpoint reloads the
    encrypted request payload and checks both the user and Harness session
    before resolving a callable through OpenWebUI's access-control layer.
    """

    model_config = ConfigDict(extra="forbid")

    run_id: StrictStr = Field(min_length=1, max_length=200)
    name: StrictStr = Field(min_length=1, max_length=200)
    tool_id: StrictStr = Field(min_length=1, max_length=200)
    call_id: StrictStr = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ExecutorAttachmentRefForm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attachmentId: StrictStr = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    name: StrictStr = Field(min_length=1, max_length=255)
    bytes: StrictInt = Field(ge=0, le=MAX_UPLOAD_BYTES)

    @model_validator(mode="after")
    def valid_native_reference(self):
        if native_file_reference(self.model_dump()) is None:
            raise ValueError("Invalid native file reference")
        return self


class ExecutorRouteForm(BaseModel):
    """Resolve a run capability, optionally for a session-persistent PTY."""

    model_config = ConfigDict(extra="forbid")

    run_id: StrictStr = Field(min_length=1, max_length=200)
    persistent_terminal: bool = False
    context_only: bool = False
    sandbox_mode: Literal["read-only", "workspace-write", "danger-full-access"] = "workspace-write"
    target_path: Optional[StrictStr] = Field(default=None, min_length=1, max_length=4096)
    attachment_refs: list[ExecutorAttachmentRefForm] = Field(default_factory=list, max_length=64)


def _executor_attachment_paths(user, session, cwd: str, native_cwd: str, refs: list[dict]) -> list[dict]:
    """Resolve retained uploads only inside this run's currently owned file roots."""
    records = lookup_owned_native_attachment_refs(str(user.id), refs)
    if not records:
        return []
    from open_webui.routers.agent_files import shared_folder_workspace_scope

    folder = shared_folder_workspace_scope(user, session.chat_id)
    roots = [cwd, native_cwd]
    if folder is not None:
        roots.extend((folder.root, *folder.history_roots))
    roots = [root for root in dict.fromkeys(roots)
             if root != AGENT_WORKSPACE_ROOT and PurePosixPath(root).is_relative_to(AGENT_WORKSPACE_ROOT)]
    mapped = {}
    for record, ref in records:
        destinations = ((record.meta or {}).get("data") or {}).get("destinations")
        if not isinstance(destinations, dict):
            continue
        for key, destination in destinations.items():
            path = committed_attachment_path(key, destination)
            if path is None:
                continue
            root = next((root for root in roots
                         if path != root and PurePosixPath(path).is_relative_to(root)), None)
            if root is not None:
                identity = ref["attachmentId"], ref["name"], ref["bytes"]
                candidate = {**ref, "path": path, "root": root}
                existing = mapped.get(identity)
                if existing is None or (root == cwd and existing["root"] != cwd):
                    mapped[identity] = candidate
    return list(mapped.values())


def _executor_cwd(run) -> str:
    config = run.config if isinstance(run.config, dict) else {}
    cwd = str(config.get("cwd") or "").strip()
    if not cwd or "\x00" in cwd or "\\" in cwd:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent run has no valid executor workspace",
        )
    normalized = posixpath.normpath(cwd)
    try:
        contained = (
            posixpath.commonpath([AGENT_WORKSPACE_ROOT, normalized])
            == AGENT_WORKSPACE_ROOT
        )
    except ValueError:
        contained = False
    if not normalized.startswith("/") or not contained:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent run executor workspace is outside its private root",
        )
    return normalized


def _executor_target_cwd(user, session, cwd: str, target: str | None, mode: str) -> str:
    """Select an owned current-folder root for one explicit execution target."""
    if target is None or mode == "danger-full-access":
        return cwd
    path = PurePosixPath(target)
    if (
        not path.is_absolute() or "\x00" in target or "\\" in target
        or ".." in target.split("/")
        or not path.is_relative_to(AGENT_WORKSPACE_ROOT)
        or path.is_relative_to(cwd)
    ):
        return cwd
    from open_webui.routers.agent_files import shared_folder_workspace_scope

    scope = shared_folder_workspace_scope(user, session.chat_id)
    if scope is None:
        return cwd
    if scope.root != AGENT_WORKSPACE_ROOT and path.is_relative_to(scope.root):
        return scope.root
    state = getattr(session, "context_state", None) or {}
    if state.get("workspace_imported_root") == scope.root and any(
        PurePosixPath(root).is_relative_to(f"{AGENT_WORKSPACE_ROOT}/.wangh/chats")
        and path.is_relative_to(root) for root in scope.history_roots
    ):
        return scope.root
    return cwd


def _executor_moved_file_alias(user, session, cwd: str, target: str | None) -> dict[str, str]:
    """Authorize a historical path only when an owned move records its destination."""
    if target is None or not PurePosixPath(target).is_relative_to(AGENT_WORKSPACE_ROOT):
        return {}
    if PurePosixPath(target).is_relative_to(cwd) or posixpath.normpath(target) != target or "\\" in target or "\x00" in target:
        return {}
    from open_webui.routers.agent_files import shared_folder_workspace_scope

    scope = shared_folder_workspace_scope(user, session.chat_id)
    moves = scope.moves if scope is not None else workspace_move_entries(getattr(session, "context_state", None))
    moved = translate_moved_path(target, moves)
    return {target: moved[0]} if moved else {}


def _executor_native_cwd(user, session, run, cwd: str) -> str:
    """Validate a run's folder override while preserving native session identity."""
    from open_webui.routers.agent_files import shared_folder_workspace_scope
    from open_webui.utils.agent_workspace import (
        conversation_execution_root,
        normalize_workspace_root,
    )

    config = run.config if isinstance(run.config, dict) else {}
    native = config.get("native_cwd")
    if native is None or native == cwd:
        return cwd
    try:
        native = normalize_workspace_root(native)
    except ValueError as error:
        raise HTTPException(status_code=409, detail="Invalid native workspace binding") from error
    state = getattr(session, "context_state", None) or {}
    if state.get("workspace_root") != native:
        raise HTTPException(status_code=409, detail="Native workspace binding changed")
    chat_id = session.chat_id or getattr(run, "chat_id", None)
    scope = shared_folder_workspace_scope(user, chat_id)
    approved = {scope.root, *scope.history_roots} if scope else set()
    if scope is None and state.get("workspace_folder_selected") is True and chat_id:
        approved.add(
            conversation_execution_root(
                None, str(user.id), chat_id, state
            )
        )
    private_root = state.get("workspace_private_root")
    if private_root:
        try:
            approved.add(normalize_workspace_root(private_root))
        except ValueError as error:
            raise HTTPException(status_code=409, detail="Invalid private workspace binding") from error
    # Moving a conversation while its last turn settles does not retarget that
    # already admitted run. Previous roots are recorded by the owned move API.
    approved.update(state.get("workspace_roots") or [])
    if cwd not in approved:
        raise HTTPException(status_code=409, detail="Execution workspace binding changed")
    return native


@asynccontextmanager
async def _tool_execution_lock(run_id: str, call_id: str) -> AsyncIterator[None]:
    """Serialize retries for one DSH call without retaining completed locks."""

    key = (run_id, call_id)
    async with _tool_execution_lock_guard:
        lock, users = _tool_execution_locks.get(key, (asyncio.Lock(), 0))
        _tool_execution_locks[key] = (lock, users + 1)
    await lock.acquire()
    try:
        yield
    finally:
        lock.release()
        async with _tool_execution_lock_guard:
            current = _tool_execution_locks.get(key)
            if current is not None and current[0] is lock:
                remaining = current[1] - 1
                if remaining <= 0:
                    _tool_execution_locks.pop(key, None)
                else:
                    _tool_execution_locks[key] = (lock, remaining)


def _tool_receipt_key(call_id: str) -> str:
    return f"tool-executor:{call_id}:settled"


def _tool_arguments_digest(arguments: dict[str, Any]) -> str:
    encoded = json.dumps(
        arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _tool_receipt_response(
    event,
    form_data: ToolExecuteForm,
    arguments_digest: str,
    session_id: str,
) -> dict[str, Any]:
    data = event.data if isinstance(getattr(event, "data", None), dict) else {}
    if (
        data.get("name") != form_data.name
        or data.get("tool_id") != form_data.tool_id
        or data.get("session_id") != session_id
        or data.get("arguments_digest") != arguments_digest
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tool call identity conflicts with a durable receipt",
        )
    if data.get("ok") is not True:
        # Image-tool receipts keep the user-facing reason (credit, policy,
        # provider failure); other tools only record the generic failure.
        error = data.get("error")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=error if isinstance(error, str) and error else "Tool execution failed",
        )
    return {"ok": True, "result": data.get("result")}


async def _with_generated_image_data(response: dict[str, Any], user, *, name="generate_image", session=None) -> dict[str, Any]:
    """Attach authorized image bytes to the tool response, never to its receipt."""
    from open_webui.routers.agents import generated_image_data

    result = response.get("result")
    if not isinstance(result, dict) or not result.get("images"):
        return response
    if name in {"writing_read", "library_paper"}:
        from open_webui.utils.library import tools as library_tools, writing_tools

        module = writing_tools if name == "writing_read" else library_tools
        image_data = await module.read_image_data(user, session, result)
    else:
        image_data = await asyncio.to_thread(generated_image_data, result.get("images"), user)
    return {**response, "result": {**result, "image_data": image_data}}


async def _cleanup_finished_harness_run(request: Request, run) -> None:
    if run is None:
        return
    try:
        await cleanup_harness_run_relay_resources(request=request, run_id=run.id)
    except Exception as error:
        log.warning(
            "Wanglab Harness could not clean relay resources for run %s: %s",
            run.id,
            error,
        )


def _runtime_auth(
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
) -> None:
    token = x_agent_runtime_token or ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not verify_internal_runtime_token(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)


def _authorize_run_harness_session(run, session, *, failure_detail: str) -> dict | None:
    """Authorize an already-bound edit child without publishing its source history."""
    if session is not None and session.harness_session_id == run.harness_session_id:
        return None
    # An edit intentionally keeps the visible Session on its source until DSH
    # admits the replacement prompt. Its live Run already owns the fork child,
    # including the executor context assembled inside that admission RPC.
    if (
        session is not None
        and session.id == run.session_id
        and session.user_id == run.user_id
        and session.current_run_id == run.id
        and run.status in {"leased", "running"}
        and not run.cancel_requested
        and run.lease_owner
        and type(run.lease_generation) is int
        and run.lease_generation > 0
    ):
        try:
            _assert_run_lease(
                run, lease_owner=run.lease_owner, lease_generation=run.lease_generation,
            )
            payload = load_agent_run_payload(run.id)
            metadata = payload.get("metadata")
            plan = (run.config or {}).get("harness_session")
            if (
                isinstance(metadata, dict)
                and metadata.get("dsh_native") is True
                and type(metadata.get("dsh_edit_before_seq")) is int
                and metadata["dsh_edit_before_seq"] >= 0
                and metadata.get("harness_session_id") == session.harness_session_id
                and isinstance(plan, dict)
                and plan.get("mode") == "continue"
                and plan.get("session_id") == run.harness_session_id
            ):
                return payload
        except (AgentLeaseLost, TypeError, ValueError):
            pass
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=failure_detail)


@router.get("/health", dependencies=[])
async def runtime_health(
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    return {"status": True, "version": 1}


@router.post("/executor/route")
async def resolve_executor_route(
    request: Request,
    form_data: ExecutorRouteForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    """Lazily resolve the private execution world for a run capability."""

    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.get_run(form_data.run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Agent run not found"
        )
    if (
        not form_data.persistent_terminal
        and run.status not in ACTIVE_RUN_STATUSES
        and not Agents.has_active_provider_jobs(run.user_id, run_id=run.id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent run is no longer accepting executor calls",
        )
    user = await asyncio.to_thread(Users.get_user_by_id, run.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    session = Agents.get_session(run.session_id, user_id=run.user_id)
    _authorize_run_harness_session(
        run, session, failure_detail="Agent run has no matching Harness session",
    )

    if form_data.context_only:
        if form_data.persistent_terminal or form_data.target_path or form_data.attachment_refs:
            raise HTTPException(status_code=400, detail="Workspace context does not issue executor capabilities")
        cwd = _executor_cwd(run)
        native_cwd = await asyncio.to_thread(_executor_native_cwd, user, session, run, cwd)
        return {
            "cwd": cwd,
            **({"native_cwd": native_cwd} if native_cwd != cwd else {}),
            "session_id": run.harness_session_id,
            "expires_at": int(time.time()) + 120,
        }

    try:
        connection = await asyncio.to_thread(connection_for_run, request, user, run)
    except (RedisConnectionError, RedisTimeoutError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Executor configuration is temporarily unavailable. Please try again.",
        ) from error
    run_config = run.config if isinstance(run.config, dict) else {}
    context_id = str(run_config.get("terminal_context_id") or "default")
    direct_route = await ensure_agent_runtime(
        connection,
        user_id=run.user_id,
        context_id=context_id,
    )
    if direct_route is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A direct Wanglab executor route is unavailable",
        )
    route_url, route_key = direct_route
    cwd = _executor_cwd(run)
    native_cwd = await asyncio.to_thread(_executor_native_cwd, user, session, run, cwd)
    run_cwd = cwd
    approved_cwd = await asyncio.to_thread(
        _executor_target_cwd, user, session, cwd, form_data.target_path, form_data.sandbox_mode,
    )
    if approved_cwd != cwd or native_cwd != cwd:
        from open_webui.routers.agent_files import validate_executor_workspace_root

        await validate_executor_workspace_root(request, user, approved_cwd, terminal_context_id=context_id)
    cwd = approved_cwd
    attachment_paths = (
        await asyncio.to_thread(
            _executor_attachment_paths, user, session, cwd, native_cwd,
            [ref.model_dump() for ref in form_data.attachment_refs],
        ) if form_data.attachment_refs else None
    )
    file_aliases = {
        entry["path"]: entry["path"] for entry in (attachment_paths or [])
        if not PurePosixPath(entry["path"]).is_relative_to(cwd)
    }
    if form_data.sandbox_mode != "danger-full-access" and approved_cwd == run_cwd:
        file_aliases.update(await asyncio.to_thread(
            _executor_moved_file_alias, user, session, cwd, form_data.target_path,
        ))
    expires_at = int(time.time()) + 120
    return {
        "url": route_url,
        "token": mint_executor_route_token(
            route_key,
            run_id=run.id,
            session_id=run.harness_session_id,
            cwd=cwd,
            expires_at=expires_at,
            persistent_terminal=form_data.persistent_terminal,
            sandbox_mode=form_data.sandbox_mode,
            file_aliases=file_aliases,
        ),
        "cwd": cwd,
        **({"native_cwd": native_cwd} if native_cwd != cwd else {}),
        **({"workspace_imported": True} if (getattr(session, "context_state", None) or {}).get("workspace_imported_root") == cwd else {}),
        "session_id": run.harness_session_id,
        "expires_at": expires_at,
        "persistent_terminal": form_data.persistent_terminal,
        **({"attachment_paths": attachment_paths} if attachment_paths is not None else {}),
    }


@router.post("/tools/execute")
async def execute_harness_tool(
    request: Request,
    form_data: ToolExecuteForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    """Execute one WangH/OpenWebUI tool on behalf of the DSH agent loop.

    DSH remains the only component that decides *when* a tool runs and owns
    the tool-call/result events.  This endpoint is only the narrow capability
    bridge for a callable that WangH has already authorized for this run.
    """

    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.get_run(form_data.run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Agent run not found"
        )
    session = Agents.get_session(run.session_id, user_id=run.user_id)
    payload = _authorize_run_harness_session(
        run, session, failure_detail="Tool session does not match the Agent run",
    )
    if run.status not in ACTIVE_RUN_STATUSES or getattr(run, "cancel_requested", False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent run is no longer accepting tool calls",
        )

    user = await asyncio.to_thread(Users.get_user_by_id, run.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    try:
        if payload is None:
            payload = load_agent_run_payload(run.id)
    except (TypeError, ValueError) as error:
        log.warning(
            "Could not load tool authorization payload for run %s: %s", run.id, error
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent run authorization payload is unavailable",
        ) from error

    form_payload = payload.get("form_data")
    if not isinstance(form_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Invalid Agent run payload"
        )
    image_tool = form_data.tool_id == "builtin:generate_image"
    professional_tool = form_data.tool_id == "builtin:web_research"
    from open_webui.routers.dsh_browser import BROWSER_TOOL_IDS, BROWSER_TOOL_NAMES
    browser_tool = form_data.tool_id in BROWSER_TOOL_IDS
    from open_webui.utils.library.tools import LIBRARY_TOOL_NAMES

    library_names = {f"builtin:{name}": name for name in LIBRARY_TOOL_NAMES}
    library_tool = form_data.tool_id in library_names
    from open_webui.utils.library.writing_tools import WRITING_TOOL_NAMES

    writing_names = {f"builtin:{name}": name for name in WRITING_TOOL_NAMES}
    writing_tool = form_data.tool_id in writing_names
    if (library_tool or writing_tool) and not getattr(request.app.state, "enable_library", False):
        raise HTTPException(404, detail="Library is not enabled")
    builtin_tool = image_tool or professional_tool or library_tool or writing_tool or browser_tool
    expected_name = ("generate_image" if image_tool else "web_research" if professional_tool
                     else library_names.get(form_data.tool_id) or writing_names.get(form_data.tool_id)
                     or BROWSER_TOOL_IDS.get(form_data.tool_id, ""))
    if builtin_tool:
        authorization_event = await asyncio.to_thread(
            Agents.get_event_by_dedupe_key, run.id, "tools:authorization", user_id=user.id
        )
        authorization_data = getattr(authorization_event, "data", None)
        if (
            form_data.name != expected_name
            or not isinstance(authorization_data, dict)
            or authorization_data.get("session_id") != run.harness_session_id
            or expected_name not in authorization_data.get("tools", [])
        ):
            raise HTTPException(403, detail="This tool is not enabled for this run")
    elif form_data.name in {"generate_image", "web_research", *library_names.values(), *writing_names.values(), *BROWSER_TOOL_NAMES}:
        raise HTTPException(403, detail="This tool requires its session capability")
    raw_tool_ids = [form_data.tool_id] if builtin_tool else form_payload.get("tool_ids")
    if not isinstance(raw_tool_ids, list) or any(
        not isinstance(value, str) or not value for value in raw_tool_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invalid persisted tool authorization",
        )
    if len(raw_tool_ids) > 128 or len(set(raw_tool_ids)) != len(raw_tool_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invalid persisted tool authorization",
        )
    tool_ids = list(raw_tool_ids)
    if form_data.tool_id not in tool_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tool capability is not part of the persisted Agent request",
        )
    if not tool_ids:
        # Arbitrary API function schemas have no server-side implementation;
        # they must be executed by the caller, never interpreted as Python.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This tool has no WangH server implementation",
        )

    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    messages = form_payload.get("messages")
    files = form_payload.get("files")
    models = getattr(request.app.state, "MODELS", {})
    model = models.get(run.model_id) if hasattr(models, "get") else None
    user_payload = (
        user.model_dump() if hasattr(user, "model_dump") else dict(user.__dict__)
    )
    extra_params = {
        "__event_emitter__": None,
        "__event_call__": None,
        "__chat_id__": metadata.get("chat_id"),
        "__session_id__": metadata.get("session_id") or run.harness_session_id,
        "__message_id__": metadata.get("message_id"),
        "__task__": metadata.get("task"),
        "__task_body__": metadata.get("task_body"),
        "__oauth_token__": None,
        "__model__": model,
        "__user__": user_payload,
        "__metadata__": metadata,
        "__messages__": messages if isinstance(messages, list) else [],
        "__files__": files if isinstance(files, list) else [],
        "__request__": request,
    }

    # Session-authenticated local tool bridges expect a user JWT, while this
    # private route is authenticated with the runtime HMAC. Mark the delegated
    # request so the adapter refreshes the short-lived user credential at call
    # time instead of forwarding the control-plane secret.
    request.state.agent_runtime_dispatch = True
    request.state.token = SimpleNamespace(
        credentials=create_token({"id": user.id}, expires_delta=timedelta(minutes=15))
    )

    receipt_key = _tool_receipt_key(form_data.call_id)
    try:
        arguments_digest = _tool_arguments_digest(form_data.arguments)
    except (TypeError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tool arguments are not JSON serializable",
        ) from error
    async with _tool_execution_lock(run.id, form_data.call_id):
        receipt = await asyncio.to_thread(
            Agents.get_event_by_dedupe_key,
            run.id,
            receipt_key,
            user_id=user.id,
        )
        if receipt is not None:
            response = _tool_receipt_response(
                receipt, form_data, arguments_digest, run.harness_session_id
            )
            return await _with_generated_image_data(response, user, name=form_data.name, session=session) \
                if image_tool or form_data.name in {"writing_read", "library_paper"} else response

        if browser_tool:
            from open_webui.routers.dsh_browser import execute_browser_tool

            async def browser_call(**arguments):
                return await execute_browser_tool(request, user, run.chat_id, form_data.name, arguments)

            loaded = {form_data.name: {"tool_id": form_data.tool_id, "callable": browser_call}}
        elif library_tool:
            from open_webui.utils.library.tools import execute_library_tool

            async def library_call(**arguments):
                return await execute_library_tool(form_data.name, user.id, session, arguments)

            loaded = {form_data.name: {"tool_id": form_data.tool_id, "callable": library_call}}
        elif writing_tool:
            from open_webui.utils.library.writing_tools import execute_writing_tool

            async def writing_call(**arguments):
                return await execute_writing_tool(request, form_data.name, user, session, arguments)

            loaded = {form_data.name: {"tool_id": form_data.tool_id, "callable": writing_call}}
        elif professional_tool:
            from open_webui.utils.professional_search import execute_professional_search

            async def professional_search(**arguments):
                return await execute_professional_search(request, run, user, arguments, call_id=form_data.call_id)

            loaded = {form_data.name: {"tool_id": form_data.tool_id, "callable": professional_search}}
        elif image_tool:
            from open_webui.routers.agents import execute_image_generation_tool

            async def generate_image(**arguments):
                return await execute_image_generation_tool(
                    request, run, user, arguments, call_id=form_data.call_id
                )

            loaded = {form_data.name: {"tool_id": form_data.tool_id, "callable": generate_image}}
        else:
            try:
                loaded = await get_tools(request, tool_ids, user, extra_params)
            except Exception as error:
                log.warning("Could not resolve WangH tools for run %s: %s", run.id, error)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="WangH tool registry is unavailable",
                ) from error

        selected = loaded.get(form_data.name)
        if selected is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tool is not authorized for this Agent run",
            )
        selected_tool_id = str(selected.get("tool_id") or "")
        if selected_tool_id != form_data.tool_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tool capability does not match the requested tool",
            )
        if selected_tool_id not in tool_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tool is not part of the persisted Agent request",
            )
        callable_tool = selected.get("callable")
        if not callable(callable_tool):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Tool is not executable",
            )

        receipt_data: dict[str, Any] = {
            "name": form_data.name,
            "tool_id": form_data.tool_id,
            "call_id": form_data.call_id,
            "session_id": run.harness_session_id,
            "arguments_digest": arguments_digest,
        }
        if image_tool or professional_tool or form_data.name == "browser_action":
            started_key = f"tool-executor:{form_data.call_id}:started"
            started = await asyncio.to_thread(
                Agents.get_event_by_dedupe_key, run.id, started_key, user_id=user.id
            )
            if started is not None:
                if any(started.data.get(key) != value for key, value in receipt_data.items()):
                    raise HTTPException(409, detail="Tool call identity conflicts with the submitted request")
                professional_result = await asyncio.to_thread(
                    Agents.get_event_by_dedupe_key, run.id, f"professional-search:{run.id}:{form_data.call_id}", user_id=user.id
                ) if professional_tool else None
                if professional_result is None:
                    detail = ("Browser action was already submitted. Inspect the visible page before retrying."
                              if browser_tool else "Tool call was already submitted; retrying cannot create another charge")
                    raise HTTPException(409, detail=detail)
            await asyncio.to_thread(
                Agents.append_event, run.id, "tool.executor.started", receipt_data,
                dedupe_key=started_key, ignorable=True,
                lease_owner=getattr(run, "lease_owner", None),
                lease_generation=getattr(run, "lease_generation", None),
            )
        try:
            result = callable_tool(**form_data.arguments)
            if inspect.isawaitable(result):
                result = await result
            # Ensure the response can cross the DSH JSON wire. jsonable_encoder
            # preserves Pydantic/dataclass results without starting a second
            # OpenWebUI tool loop.
            encoded = jsonable_encoder(result)
            receipt_data.update({"ok": True, "result": encoded})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.info(
                "WangH tool %s failed for run %s: %s", form_data.name, run.id, error
            )
            detail = "Tool execution failed"
            if professional_tool:
                completed = await asyncio.to_thread(
                    Agents.get_event_by_dedupe_key, run.id,
                    f"professional-search:{run.id}:{form_data.call_id}", user_id=user.id
                )
                if completed is not None:
                    # Retain the successful result so settlement can retry without
                    # issuing another paid query or persisting a terminal failure.
                    raise HTTPException(503, detail="Professional search result saved; usage settlement is pending") from error
            if builtin_tool and isinstance(error, HTTPException) and isinstance(error.detail, str) and error.detail:
                detail = error.detail[:500]
            receipt_data.update({"ok": False, "error": detail})
            await asyncio.to_thread(
                Agents.append_event,
                run.id,
                "tool.executor.receipt",
                receipt_data,
                dedupe_key=receipt_key,
                ignorable=True,
                lease_owner=getattr(run, "lease_owner", None),
                lease_generation=getattr(run, "lease_generation", None),
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=detail,
            ) from error

        receipt = await asyncio.to_thread(
            Agents.append_event,
            run.id,
            "tool.executor.receipt",
            receipt_data,
            dedupe_key=receipt_key,
            ignorable=True,
            lease_owner=getattr(run, "lease_owner", None),
            lease_generation=getattr(run, "lease_generation", None),
        )
        response = _tool_receipt_response(
            receipt, form_data, arguments_digest, run.harness_session_id
        )
        return await _with_generated_image_data(response, user, name=form_data.name, session=session) \
            if image_tool or form_data.name in {"writing_read", "library_paper"} else response


@router.post("/recover")
async def recover_runs(
    request: Request,
    form_data: RecoverForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run_ids, next_cursor, has_more = Agents.recover_expired_runs(
        AGENT_RUNTIME_MAX_ATTEMPTS,
        cursor=form_data.cursor,
        limit=form_data.limit,
    )
    return {
        "run_ids": run_ids,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.get("/resource-holds")
async def active_provider_job_resource_holds(
    cursor: Optional[str] = Query(default=None, max_length=100),
    limit: int = Query(default=200, ge=1, le=1000),
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    items, next_cursor, has_more = Agents.list_active_provider_job_resource_holds(
        cursor=cursor,
        limit=limit,
    )
    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.post("/runs/{run_id}/claim")
async def claim_run(
    run_id: str,
    form_data: ClaimForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.claim_run(
        run_id,
        form_data.worker_id,
        form_data.lease_ms,
        AGENT_RUNTIME_MAX_ATTEMPTS,
        AGENT_MAX_CONCURRENT_RUNS_PER_USER,
    )
    if run is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)
    return run


@router.post("/runs/{run_id}/heartbeat")
async def heartbeat_run(
    run_id: str,
    form_data: HeartbeatForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    if not Agents.heartbeat_run(
        run_id,
        form_data.worker_id,
        form_data.lease_generation,
        form_data.lease_ms,
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)
    run = Agents.get_run(run_id)
    return {"status": True, "cancel_requested": bool(run and run.cancel_requested)}


@router.get("/runs/{run_id}")
async def runtime_get_run(
    run_id: str,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return run


@router.post("/runs/{run_id}/execute")
async def execute_run(
    request: Request,
    run_id: str,
    form_data: HeartbeatForm,
    authorization: Optional[str] = Header(default=None),
    x_agent_runtime_token: Optional[str] = Header(default=None),
):
    _runtime_auth(authorization, x_agent_runtime_token)
    run = Agents.mark_run_running(
        run_id,
        form_data.worker_id,
        form_data.lease_generation,
        form_data.lease_ms,
    )
    if run is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT)

    metadata = {"agent_run_id": run.id}
    attach_run_metadata(metadata, run)
    callback = getattr(request.app.state, "agent_execute_run", None)
    if callback is None:
        finish_agent_run(
            metadata,
            "failed",
            error={"message": "Agent execution callback is unavailable"},
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    execution = asyncio.create_task(callback(request, run))
    last_heartbeat = time.monotonic()
    try:
        while not execution.done():
            await asyncio.wait({execution}, timeout=1.0)
            current = Agents.get_run(run.id)
            if current is None or current.cancel_requested:
                execution.cancel()
                try:
                    await execution
                except asyncio.CancelledError:
                    pass
                finished = finish_agent_run(metadata, "cancelled")
                await _cleanup_finished_harness_run(request, finished)
                return {"status": False, "cancelled": True}
            if time.monotonic() - last_heartbeat >= max(5.0, form_data.lease_ms / 3000):
                if not Agents.heartbeat_run(
                    run.id,
                    form_data.worker_id,
                    form_data.lease_generation,
                    form_data.lease_ms,
                ):
                    execution.cancel()
                    raise RuntimeError("Agent run lease was lost")
                last_heartbeat = time.monotonic()

        result = await execution
        current = Agents.get_run(run.id)
        if current and current.status not in {"completed", "failed", "cancelled"}:
            metadata["agent_finished_at"] = getattr(request.state, "metadata", {}).get("agent_finished_at")
            current = finish_agent_run(metadata, "completed")
        await _cleanup_finished_harness_run(request, current)
        return result if result is not None else {"status": True}
    except BaseException as error:
        if not execution.done():
            execution.cancel()
        current = Agents.get_run(run.id)
        try:
            if current and current.cancel_requested:
                current = finish_agent_run(metadata, "cancelled")
            else:
                current = finish_agent_run(
                    metadata, "failed", error={"message": str(error)}
                )
        except AgentLeaseLost:
            pass
        await _cleanup_finished_harness_run(request, current)
        raise
